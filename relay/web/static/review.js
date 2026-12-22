import {icon, esc} from './views.js'
import * as view from './review-views.js'

export function ruleReview({hasNote,drawer,notify,render,newChat}) {
  const dialog = document.querySelector('dialog')
  const root = document.querySelector('#review')
  let active = {version:'v1'}, preview, controller, saving=false, origin, text='', editing=false
  const suggestions=document.querySelector('#suggestions')
  const initial=suggestions.innerHTML
  let session=''
  const draftKey=()=>session+'draft-'+origin.claim_id

  function clearDrafts() {
    const prefix=session+'draft-'
    for (const key of Object.keys(sessionStorage)) {
      if (key.startsWith(prefix) && /^C[0-9]+$/.test(key.slice(prefix.length))) sessionStorage.removeItem(key)
    }
  }

  function setActive(value) {
    if (value.version!==active.version) {
      const prompts=value.seeded ? [
        'Check C105. The dealer says they registered all three printers together. The customer got a confirmation email the next day. Why is this one missing, and what should I do?'
      ] : ['Was C201 filed in time?', 'Does C202 qualify for the extension?', 'Can we verify C203’s registration?']
      prompts.unshift('Resolve what you can and show me what needs my attention.')
      suggestions.innerHTML=value.version==='v2' ? `<h2 class="label" id="suggested">Work under team rule v2</h2>`+
        prompts.map(s=>`<button>${icon('FileSearch')}<span>${s}</span>${icon('ArrowUpRight')}</button>`).join('') : initial
    }
    document.body.classList.toggle("seeded",Boolean(value.seeded))
    active=value
    document.querySelector('.rule').innerHTML=icon('BookOpen',18)+'Team rule '+active.version
    document.body.classList.toggle('extended',active.version==='v2')
  }

  async function refresh() {
    const res=await fetch('/api/rule')
    if (!res.ok) throw new Error('Unable to read the active rule. Retry.')
    const demo=res.headers.get('X-Relay-Demo')
    if (demo) {
      session=demo+'-'
      document.querySelector('.company').textContent='Rehearsal · '+demo
      document.title='Relay · Rehearsal '+demo
    }
    setActive(await res.json())
    return active
  }

  function show(html) {
    if (dialog.open) dialog.close()
    document.querySelector('main').hidden=true
    root.hidden=false
    root.innerHTML=html
    root.scrollTop=0
    root.focus({preventScroll:true})
  }

  function leave() {
    controller?.abort()
    controller=null
    if (dialog.open) dialog.close()
    root.hidden=true
    root.replaceChildren()
    document.querySelector('main').hidden=false
    document.querySelector('#status').textContent=''
    render()
  }

  function presentReceipt() {
    if (active.seeded) {
      drawer('Team rule v2','Synthetic rehearsal', '<p>Team rule v2 was active at the start of this rehearsal. The rule grants 24 months from purchase for X200 printers registered within 30 days.</p>')
      return
    }
    if (active.version!=='v2') return leave()
    show(view.receipt(active,hasNote(active.origin)))
    document.querySelector('#status').textContent='Team rule v2 is active. Change '+active.change_id+'.'
  }

  function editor(warning='') {
    editing=Boolean(preview)
    drawer(editing?'Edit proposed rule':'Propose a team rule',
      'From '+origin.claim_id+'　/　Preview only',view.draftBody(text,editing,session),view.draftActions)
    document.querySelector('#draft-warning').textContent=warning
    const form=document.querySelector('#build-rule')
    const {basis,cutoff,model,months}=form.elements
    basis.onchange=()=>{cutoff.required=basis.value==='registration'}
    form.onsubmit=event=>{
      event.preventDefault()
      const condition=cutoff.value?` if registered within ${cutoff.valueAsNumber} days of purchase`:''
      replaceDraft(`Give ${model.value} printers ${months.valueAsNumber} months from ${basis.value}${condition}.`)
    }
    document.querySelector('#draft').focus()
  }

  function replaceDraft(value) {
    document.querySelector('.builder').open=false
    document.querySelector('#draft-warning').textContent=''
    const input=document.querySelector('#draft')
    input.value=value
    input.focus()
  }

  async function start(run,proposal) {
    await refresh()
    if (active.version!=='v1') {
      notify('Team rule v2 is already active. Open Team rule to review it.')
      return false
    }
    origin=run
    preview=null
    text=proposal ?? sessionStorage.getItem(draftKey()) ?? ''
    editor()
    return true
  }

  async function invalidate() {
    if (!preview) return
    const res=await fetch('/api/previews/'+preview.id,{method:'DELETE'})
    if (!res.ok) throw new Error('Could not discard this preview. Retry.')
  }

  async function test(useSuggestion=false) {
    if (controller) return
    const task=new AbortController()
    controller=task
    sessionStorage.setItem(draftKey(),text)
    const progress={}
    show(view.testing(origin.claim_id,text,progress))
    try {
      const res=await fetch('/api/previews',{
        method:'POST',headers:{'Content-Type':'application/json'},signal:task.signal,
        body:JSON.stringify({run_id:origin.run_id,text,previous:preview?.id,use_suggestion:useSuggestion})
      })
      if(!res.ok) {
        const {detail}=await res.json()
        throw new Error(typeof detail==='string'?detail:'Unable to test this draft.')
      }
      const reader=res.body.pipeThrough(new TextDecoderStream()).getReader()
      let buffer=''
      while (true) {
        const {done,value}=await reader.read()
        if (controller!==task) return
        if (done) throw new Error('Test interrupted. Retry to finish all checks.')
        const lines=(buffer+value).split('\n')
        buffer=lines.pop()
        for(const line of lines) {
          const event=JSON.parse(line)
          if (event.kind==='complete') {
            preview=event.preview
            show(view.results(preview))
            document.querySelector('#status').textContent=preview.report.eligible?'Ready for review':'Approval blocked'
            return
          }
          if (event.kind==='failed') throw new Error(event.message)
          Object.assign(progress,event)
        }
        root.innerHTML=view.testing(origin.claim_id,text,progress)
      }
    } catch(error) {
      if (!task.signal.aborted) {
        leave()
        editor(error.message)
      }
    } finally {
      if (controller===task) controller=null
    }
  }

  function modal(title,subtitle,body,actions) {
    dialog.classList.add('confirmation')
    drawer(title,subtitle,body,actions)
    dialog.addEventListener('close',()=>dialog.classList.remove('confirmation'),{once:true})
  }

  function reconcileActivation() {
    if (active.preview_id!==preview.id) {
      show(view.conflict(active,preview))
      document.querySelector('#status').textContent='Another review activated v2. Your draft was not applied.'
      return
    }
    sessionStorage.removeItem(draftKey())
    presentReceipt()
  }

  async function activate() {
    if (saving || !preview?.report.eligible) return
    saving=true
    const primary=dialog.querySelector('[data-review="activate"]')
    primary.textContent='Activating…'
    dialog.querySelectorAll('button').forEach(b=>b.disabled=true)
    try {
      const res=await fetch('/api/previews/'+preview.id+'/activate',{
        method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({confirm:'activate'})
      })
      if (res.status===409) {
        const {detail}=await res.json()
        await refresh()
        if (active.version==='v2') return reconcileActivation()
        preview.report.eligible=false
        root.querySelectorAll('[data-review="confirm"]').forEach(b=>b.remove())
        dialog.addEventListener('close',()=>{
          if (!controller && !root.hidden && active.version==='v1') leave()
        },{once:true})
        document.querySelector('#drawer-title').textContent='This preview is out of date'
        document.querySelector('.drawer-body').innerHTML=`<p>${esc(detail)}</p><div class="saved">${icon('LockKeyhole')}Your draft is saved. Team rule v1 is still active.</div>`
        document.querySelector('.drawer-footer').innerHTML=view.staleActions
        dialog.querySelector('[data-review="rerun"]').focus()
        return
      }
      if (!res.ok) throw new Error()
      const receipt=await res.json()
      if (receipt.version!=='v2' || receipt.preview_id!==preview.id) throw new Error()
      setActive(receipt)
      reconcileActivation()
    } catch {
      try {
        await refresh()
        if (active.version==='v2') return reconcileActivation()
      } catch { /* unknown write outcome: retrying the same ID is idempotent */ }
      primary.textContent='Retry activation'
      document.querySelector('.scope').textContent='Could not confirm activation. Retry this same request to check again.'
    } finally {
      saving=false
      dialog.querySelectorAll('button').forEach(b=>b.disabled=false)
    }
  }

  dialog.addEventListener('cancel',e=>{if(saving) e.preventDefault()})
  async function handle(action) {
    if (saving) return
    switch(action) {
      case 'example': return replaceDraft('Give every X200 printer a 24-month warranty.')
      case 'template': return replaceDraft('Give X200 printers 24 months from purchase if registered within 30 days of purchase.')
      case 'test': {
        const input=document.querySelector('#draft')
        text=input.value.trim()
        if (!text) {document.querySelector('#draft-warning').textContent='Describe the change first.';input.focus();return}
        return test()
      }
      case 'cancel-edit': case 'cancel-confirm': dialog.close(); break
      case 'stop': leave();editor('Test stopped. No change was activated.');break
      case 'back': leave();break
      case 'discard':
        await invalidate()
        sessionStorage.removeItem(draftKey())
        preview=null
        leave()
        break
      case 'edit':
        text=preview.text
        editor()
        break
      case 'revise': text=preview.suggestion;return test(true)
      case 'rerun': text=preview.text;return test()
      case 'boundary': show(view.boundary(preview));break
      case 'all': show(view.allClaims(preview));break
      case 'results': show(view.results(preview));break
      case 'details':
        drawer('Test details','Draft '+preview.draft+'　/　Team rule v1',view.details(preview),
          '<button class="secondary" data-action="close">Back to results</button>')
        break
      case 'confirm':
        modal('Activate team rule v2?','Team rule　/　v1 to v2',view.confirmBody(preview),view.confirmActions)
        break
      case 'activate': return activate()
      case 'fresh': leave();newChat();break
      case 'receipt': await refresh();presentReceipt();break
    }
  }
  document.addEventListener('click',e=>{
    const action=e.target.closest('[data-review]')?.dataset.review
    if(action) handle(action).catch(err=>notify(err.message))
  })
  refresh().catch(err=>notify(err.message))
  window.addEventListener('focus',()=>refresh().catch(err=>notify(err.message)))
  return {start,leave,refresh,presentReceipt,clearDrafts,get testing(){return Boolean(controller)}, get active(){return active}, get saving(){return saving}}
}
