import {caseView, claimList, esc, icon, observed, turn} from './views.js'
import {claimQuestion, history, investigation, resolution, savedNotes, sources} from './drawers.js'
import {evidence, details, followup, correctionRequest} from './investigation.js'
import {ruleReview} from './review.js'

const $ = selector => document.querySelector(selector)
const dialog = $('dialog'), input = $('#question'), send = $('#send'), panel = $('#case')
const compact = matchMedia('(max-width: 840px)')
let turns = [], notes = [], pending, toastTimer
const latest = () => turns.at(-1)
const parentId = () => turns.findLast(t => t.run_id)?.run_id
const sourceCase = run => run?.context_run_id && turns.find(t=>t.run_id===run.context_run_id && t.claim_id===run.context_id)
const reminder = $('footer').textContent

document.querySelectorAll('[data-icon]').forEach(i=>i.outerHTML = icon(i.dataset.icon))
function notify(message) {
  clearTimeout(toastTimer)
  $('#notice').textContent = message
  $('#notice').hidden = false
  toastTimer = setTimeout(()=>$('#notice').hidden = true,5000)
}

async function api(path, method='GET') {
  const res = await fetch('/api/'+path,{method})
  const payload = await res.json()
  if (!res.ok) throw new Error(payload.detail || 'Unable to complete the request.')
  return payload
}

function controls() {
  $('#claims').disabled = Boolean(pending)
  $('#reset-demo').disabled = Boolean(pending)
  send.disabled = !pending && !input.value.trim()
  send.innerHTML = pending ? '<span class="stop"></span>' : icon('ArrowUp',25)
  send.setAttribute('aria-label',pending ? 'Stop investigation' : 'Send question')
  input.readOnly = Boolean(pending)
}

function render() {
  const run = latest()
  const intro = !run
  const html = run && caseView(run.status==='explanation' || run.type==='check' || run.type==='discrepancy' ? sourceCase(run) || run : run, notes)
  const hadCase = !panel.hidden
  const keepOpen = hadCase && panel.querySelector('details').open
  panel.hidden = !html
  panel.innerHTML = html || ''
  if (html) {
    panel.querySelector('details').open = !compact.matches || keepOpen
    panel.querySelector('summary').tabIndex = compact.matches ? 0 : -1
  }
  document.body.classList.toggle('home',intro)
  document.body.classList.toggle('with-case',!!html)
  $('#intro').hidden = $('#suggestions').hidden = !intro
  $('#thread').hidden = $('#new').hidden = intro
  $('#messages').innerHTML = turns.map(t=>turn(t,t===run,notes,t===run?sourceCase(t):null)).join('')
  input.placeholder = intro ? 'List open claims, check C101 or ask about policy…' :
    run?.status==='claims' ? 'Ask about a claim or filter by status…' : run?.type==='recall' ? 'Ask about another decision or request a fresh check…' :
    run?.type==='knowledge' ? 'Ask about a policy, a rule change or a claim…' :
    html ? 'Ask a follow-up about '+run.claim_id+'…' : 'Enter a claim ID such as C107…'
  $('footer').textContent = pending ? 'Use the stop button to cancel this investigation.' :
    run?.status==='clarify' ? 'Enter to send　·　Shift + Enter for a new line' : reminder
  controls()
  if (run) showLatest()
}

function showLatest() {
  const stream = $('#thread')
  const current = $('#messages article:last-child')
  const overflow = stream.scrollHeight - stream.clientHeight
  // Keep the latest question visible, without clipping a previous reply at the top.
  if ((latest()?.type==='discrepancy'||latest()?.unchanged) && turns.length>1) {
    current.classList.add('linked-turn')
    current.style.minHeight=Math.max(0,stream.clientHeight-38)+'px'
    stream.scrollTop=current.offsetTop-12
    return
  }
  stream.scrollTop = overflow <= 0 ? 0 : Math.min(overflow, current.offsetTop - 12)
}
window.addEventListener('resize',()=>{if (latest()?.type==='discrepancy') showLatest()})
compact.addEventListener('change',()=>{
  if (panel.hidden) return
  panel.firstElementChild.open = !compact.matches
  panel.querySelector('summary').tabIndex = compact.matches ? 0 : -1
  showLatest()
})

function interrupt() {
  const current = pending
  if (!current) return
  pending = null
  current.abort()
  Object.assign(latest(),{status:'cancelled',message:latest().type==='reconciliation' ?
    'Check Claims for the latest status before requesting a correction again.':'No recommendation was saved.'})
  $('#status').textContent = 'Investigation stopped.'
  render()
  input.focus()
}

function isProposal(text) {
  return /^(?:give|extend|grant|change|update|propose|make|set|allow)\b/i.test(text)
    && /\bX[12]00\b/i.test(text) && /\b(?:years?|months?)\b/i.test(text)
    && !/\?|\b(?:me|claim|case|deadline|filed|filing|when|why|whether)\b|\bc[\s\W]*\d/i.test(text)
}

async function ask(question,retry=false,dispute=null,correction=null) {
  const text = question.trim()
  if (!text || pending) return
  if (!dispute && !retry && latest()?.status==='verified' && isProposal(text)) {
    try {
      if (!await review.start(latest(),text)) return
      input.value=''
      controls()
    } catch(err) {notify(err.message)}
    return
  }
  const prior = latest()
  const parent = correction?.run_id || dispute?.parent || parentId()
  const controller = new AbortController()
  pending = controller
  input.value = ''
  let run = {question:text,events:[],status:'running',rule_version:review.active.version,retry_of:retry?parent:null}
  if (correction) {
    Object.assign(run,{type:'reconciliation',claim_id:correction.claim_id,investigation_id:parent})
  } else if (dispute) {
    const filing=latest().type==='discrepancy'?sourceCase(latest()):latest()
    Object.assign(run,{type:'discrepancy',context_id:filing.claim_id,context_run_id:filing.run_id,
      claim_id:filing.claim_id,lead:dispute.lead,disputeParent:parent})
  } else notes = []
  turns.push(run)
  render()
  $('#status').textContent = 'Reading your request'
  try {
    const path=correction?'/api/runs/'+parent+'/reconcile':
      dispute?'/api/runs/'+parent+'/investigate-discrepancy':'/api/investigate'
    const res = await fetch(path,{
      method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(correction?{confirm:'request_and_recheck'}:
        dispute?{question:dispute.lead || undefined}:{question:text,parent,retry}),signal:controller.signal
    })
    if (!res.ok) {
      const {detail} = await res.json()
      if (dispute && res.status===409) {
        if (detail.startsWith('Start a new filing')) {
          turns.pop()
          notify(detail)
          return
        }
        run.historical=true
      }
      throw new Error(typeof detail==='string'?detail:'Check the question and try again.')
    }
    // A streamed attempt may be saved by the server even if the final event is lost.
    // The server routes chat leads and explicit registry refreshes through the same endpoints.
    if (res.headers.get('X-Relay-Type')==='discrepancy' && !dispute) {
      const filing=['check','discrepancy'].includes(prior.type)?sourceCase(prior):prior
      Object.assign(run,{type:'discrepancy',context_id:filing.claim_id,context_run_id:filing.run_id,
        claim_id:filing.claim_id,lead:text,disputeParent:parent})
    } else if (res.headers.get('X-Relay-Type')!=='discrepancy' && dispute) {
      for (const key of ['type','context_id','context_run_id','lead','disputeParent']) delete run[key]
    }
    if (res.headers.get('X-Relay-Type')==='claims') run.type='claims'
    if (res.headers.get('X-Relay-Type')==='knowledge') run.type='knowledge'
    run.attempt_id=res.headers.get('X-Relay-Run')
    run.rule_version=res.headers.get('X-Relay-Rule') || run.rule_version
    const reader = res.body.pipeThrough(new TextDecoderStream()).getReader()
    let buffer = ''
    while (true) {
      const {done,value} = await reader.read()
      if (controller!==pending) return
      if (done) throw new Error('Connection interrupted. Retry this investigation.')
      const lines = (buffer + value).split('\n')
      buffer = lines.pop()
      for (const line of lines) {
        const event = JSON.parse(line)
        if (event.kind==='failed') throw new Error(event.message)
        if (event.kind==='continuation') {
          const filing=Object.assign(run,event.filing)
          run={type:'discrepancy',status:'running',automatic:true,events:[],attempt_id:event.child_id,
            context_id:filing.claim_id,context_run_id:filing.run_id,claim_id:filing.claim_id,
            disputeParent:filing.run_id,rule_version:filing.rule_version,question:'Review linked records'}
          turns.push(run)
          continue
        }
        if (event.kind==='complete') {
          Object.assign(run,event.run)
          notes = event.notes
          return
        }
        run.events.push(event)
        if (event.kind==='call' && event.tool==='get_claim') run.claim_id=event.arguments.claim_id
      }
      render()
    }
  } catch (err) {
    if (!controller.signal.aborted) Object.assign(run,{status:'incomplete',
      message:err instanceof TypeError?'Connection interrupted. Retry to finish the check.':err.message})
  } finally {
    if (pending===controller) {
      pending = null
      render()
      $('#status').textContent = run.message || ''
      if (!dialog.open) input.focus({preventScroll:true})
    }
  }
}

function drawer(title, subtitle, html, buttons) {
  $('#drawer-title').textContent = title
  $('#subtitle').textContent = subtitle
  $('.drawer-body').innerHTML = html
  $('.drawer-footer').innerHTML = buttons ||
    `<button class="secondary" data-action="close">${icon('ArrowLeft')}Back to conversation</button>`
  dialog.showModal()
  $('.drawer-body').scrollTop = 0
}

let claimBoard, claimScroll
function showClaims(snapshot) {
  claimBoard=snapshot
  drawer('Claims','Warranty filing reviews · Larkspur Label Systems',claimList(snapshot))
}

async function saveNote(run) {
  const path='runs/'+run.run_id
  try {
    return await api(path+'/note','POST')
  } catch {
    // A response can be lost after the note has already committed.
    const result=await api(path).catch(()=>null)
    if (result?.notes.some(n=>n.run_id===run.run_id)) return result.notes
    throw new Error(result?'Note was not saved. Retry saving.':'Could not confirm the save. Retrying is safe.')
  }
}

async function retryAttempt(run) {
  if (!run.run_id && run.attempt_id) {
    const result=await api('runs/'+run.attempt_id).catch(()=>null)
    if (latest()!==run) return
    if (result) {
      Object.assign(run,result.turns.at(-1))
      notes=result.notes
      render()
      if (run.advice || run.answer || run.status==='claims' || ['clarify','unsupported','scenario','policy','proposal','explanation'].includes(run.status)) {
        notify('Restored the completed check from run history.')
        return
      }
    }
  }
  if (run.type==='discrepancy') return ask(run.question,false,{parent:run.run_id||run.disputeParent,lead:run.lead})
  await ask(run.question,Boolean(run.run_id || run.retry_of))
}

// Other open tabs of the same demo must drop their old previews and draft text too.
const resets = new BroadcastChannel('relay-demo-reset')
function restartWorkspace() {
  review.clearDrafts()
  input.value=''
  window.location.reload()
}
resets.onmessage=restartWorkspace

function confirmReset() {
  if (pending || review.testing || review.saving) return notify('Finish the current review before resetting.')
  const version=review.active.seeded?'v2':'v1'
  dialog.classList.add('confirmation','reset')
  dialog.addEventListener('close',()=>dialog.classList.remove('confirmation','reset'),{once:true})
  drawer('Reset this demo?', 'Relay · Current workspace',
    `<p>All sample claims will return to Pending and team rule ${version} will be active.</p>
     <p>This clears conversations, run history, disputes, saved recommendations, drafts and rule changes in this workspace. You can’t undo this reset.</p>
     <p id="reset-error" role="alert" hidden></p>`,
    `<button class="secondary" data-action="close">Cancel</button>
     <button class="primary" data-action="confirm-reset">${icon('RotateCcw',18)}Reset demo</button>`)
  dialog.querySelector('[data-action="close"].secondary').focus()
}

async function resetDemo(button) {
  const warning=$('#reset-error')
  const preventClose=e=>e.preventDefault()
  dialog.addEventListener('cancel',preventClose)
  dialog.querySelectorAll('button').forEach(b=>b.disabled=true)
  button.textContent='Resetting…'
  try {
    const res=await fetch('/api/reset',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({confirm:'reset'})})
    const result=await res.json()
    if (!res.ok || !result.reset) throw Error(result.detail || 'Could not confirm the reset.')
    resets.postMessage('reset')
    restartWorkspace()
  } catch(error) {
    warning.textContent=error instanceof TypeError?'Connection interrupted. Reload to check the demo state.':error.message
    warning.hidden=false
    dialog.querySelectorAll('button').forEach(b=>b.disabled=false)
    button.textContent='Reset demo'
  } finally {
    dialog.removeEventListener('cancel',preventClose)
  }
}

async function act(action,button) {
  const run = latest()
  switch(action) {
    case 'ask-rule':
      if (input.value.trim()) return notify('Send or clear your draft first.')
      return ask(button.textContent)
    case 'browse-knowledge':
      if (pending || review.saving) return
      if (input.value.trim()) return notify('Send or clear your draft first.')
      dialog.close()
      return ask('Show me the knowledge base')
    case 'knowledge-sources': {
      const docs=observed(run,'read_warranty_sources') || observed(run,'read_knowledge_library')
      drawer('Knowledge sources','Recorded at the time of this answer',
        run.sources.map(id=>{
          const doc=docs[id]
          const kind=doc.section?'Approved policy · '+doc.id+' §'+doc.section:
            doc.module?'Relay operating guide':'Workspace configuration'
          return `<section><h3 class="label">${esc(kind)}</h3>
            <h2>${esc(doc.title)}</h2><p>${esc(doc.text)}</p>
            ${doc.module?`<small class="muted">${esc(doc.module)}</small>`:''}</section>`
        }).join(''))
      break
    }
    case 'work-open':
    case 'open-handoff':
    case 'remaining-work': {
      if (pending || review.saving) return
      if (input.value.trim()) return notify('Send or clear your draft first.')
      if (!$('#review').hidden) review.leave()
      if (action==='open-handoff') {
        const cid=button.dataset.focus
        const board=await api('claims')
        if (latest()!==run || pending) return
        if (!board.rows.some(r=>r.claim_id===cid && r.status==='needs_review')) {
          notify('The review has changed. Showing current work.')
          return ask('What still needs my attention?')
        }
        return ask(cid+'. Investigate this claim')
      }
      return ask(action==='work-open'?'Work through open filings under the active rule':'What still needs my attention?')
    }
    case 'request-correction': {
      const investigation=run.type==='correction_preview'?turns.find(t=>t.run_id===run.anchor_id):run
      if (!investigation?.can_reconcile || pending) return notify('Recheck the investigation before requesting a correction.')
      drawer('Request registry correction?', 'Claim '+run.claim_id+' · Simulated registration operations',
        correctionRequest(investigation),`<button class="secondary" data-action="close">Cancel</button>
          <button class="primary" data-action="confirm-correction">Request and recheck ${icon('ArrowRight',17)}</button>`)
      break
    }
    case 'confirm-correction': {
      const investigation=run.type==='correction_preview'?turns.find(t=>t.run_id===run.anchor_id):run
      if (pending || !investigation?.can_reconcile || !dialog.open) return
      const draft=input.value
      dialog.close()
      await ask('Request a registry correction and re-evaluate '+run.claim_id,false,null,investigation)
      if (!input.value && draft) {input.value=draft; controls()}
      break
    }
    case 'close': dialog.close(); break
    case 'reset-demo': confirmReset(); break
    case 'confirm-reset': await resetDemo(button); break
    case 'claims': showClaims(await api('claims')); break
    case 'filter-claims': {
      const scope=button.dataset.scope
      if (pending || review.saving) return
      if (dialog.open) {
        const board=await api('claims')
        if (!dialog.open) return
        if (scope!=='all') board.rows=board.rows.filter(row=>row.status===scope)
        showClaims({...board,scope})
      } else {
        if (input.value.trim()) return notify('Send or clear your draft first.')
        await ask(scope==='needs_review'?'Which claims need human review?':'Show '+scope+' claims')
      }
      break
    }
    case 'claim-resolution':
    case 'review-claim': {
      if (pending || review.saving) return
      const id=button.dataset.claim
      const manual=dialog.open
      const back=!manual && run.type==='recall' ? '' :
        `<button class="secondary" data-action="${manual?'back-claims':'close'}">${icon('ArrowLeft')}Back to claims</button>`
      if (manual) claimScroll=$('.drawer-body').scrollTop
      if (action==='claim-resolution') {
        const data=await api('claims/'+encodeURIComponent(id)+'/resolution'+(manual?'':'?at='+run.run_id))
        if (!button.isConnected || dialog.open!==manual || pending) return
        const claim=data.trace.find(step=>step.action==='get_claim').result
        drawer(id+' · Filing decision',claim.model+'　/　'+claim.serial,resolution(data),back)
      } else {
        const board=manual?claimBoard:observed(run,'list_claims')
        const row=board.rows.find(c=>c.claim_id===id)
        drawer('Ask about '+id,row.model+'　/　'+row.serial,claimQuestion(row),
          back+`<button class="primary" id="ask-claim" data-claim="${esc(id)}" data-action="ask-claim">Investigate ${icon('ArrowUp',18)}</button>`)
        const field=$('#claim-question')
        const submit=$('#ask-claim')
        field.addEventListener('input',()=>{
          const ids=[...field.value.matchAll(/\bc\s*[-‐‑‒–—−]?\s*(\d+)\b/ig)]
          const mismatch=ids.some(match=>'C'+match[1]!==id)
          $('#claim-warning').textContent=mismatch?'This review is for '+id+'. Ask about one claim at a time.':''
          submit.disabled=mismatch
        })
        field.addEventListener('keydown',e=>{
          if (e.key==='Enter' && !e.shiftKey && !e.isComposing) {
            e.preventDefault()
            submit.click()
          }
        })
        field.focus({preventScroll:true})
      }
      break
    }
    case 'back-claims': {
      showClaims(claimBoard)
      $('.drawer-body').scrollTop=claimScroll
      break
    }
    case 'suggest-claim': {
      const field=$('#claim-question')
      field.value=button.textContent
      field.dispatchEvent(new Event('input'))
      field.focus()
      break
    }
    case 'ask-claim': {
      const question=$('#claim-question').value.trim() || 'Investigate this claim'
      if (pending || review.saving) return
      const draft=input.value
      dialog.close()
      if (!$('#review').hidden) review.leave()
      const scoped=/\bc\s*[-‐‑‒–—−]?\s*\d+\b/i.test(question) ? question : button.dataset.claim+'. '+question
      await ask(scoped)
      if (!input.value && draft) {input.value=draft; controls()}
      break
    }
    case 'recheck-claims':
    case 'resolve-claims': {
      if (pending || review.saving) return
      if (dialog.open) dialog.close()
      if (input.value.trim()) return notify('Send or clear your draft first.')
      if (!$('#review').hidden) review.leave()
      await ask(action==='recheck-claims'?'Recheck all claims under the active rule':'Process pending claims')
      break
    }
    case 'use-claim': {
      const id=button.dataset.claim
      const draft=input.value.trim()
      if (pending || review.saving) return
      if (dialog.open) dialog.close()
      if (!$('#review').hidden) review.leave()
      const question=draft ? id+'. '+draft : 'Was '+id+' filed in time?'
      if (question.length>input.maxLength || /\bc\s*[-‐‑‒–—−]?\s*\d+\b/i.test(draft)) {
        notify('Your draft is unchanged. Use '+id+' in your question.')
      } else {
        input.value=question
        controls()
      }
      input.focus()
      break
    }
    case 'policy': {
      const policies = await api('policies')
      const active=await review.refresh()
      drawer('Warranty sources','Larkspur Label Systems'+(run?.claim_id?'　/　Claim '+run.claim_id:''),sources(policies,run,active),
        `<button class="secondary" data-action="close">Back to conversation</button>
        <button class="primary" data-action="browse-knowledge">Browse knowledge base</button>`)
      break
    }
    case 'review-fact': {
      const field=button.dataset.field, fact=run.answer.disputed_facts[field]
      drawer('Review '+fact.label.toLowerCase(),run.claim_id+'　/　Mina',
        `<p>${esc(fact.instruction)} If the evidence disagrees, leave the claim on hold and request a correction to the source record.</p>
        <label>${esc(fact.label)} on the evidence<input id="fact-value" maxlength="40" autocomplete="off" placeholder="${field==='model'?'Model number':'YYYY-MM-DD'}"></label>
        <label>Evidence checked<textarea id="fact-note" maxlength="500" rows="4" placeholder="Identify the document and how it confirms the record."></textarea></label>
        <p role="alert" id="fact-error"></p>
        <button class="primary" data-action="confirm-fact" data-field="${esc(field)}" disabled>Confirm recorded value and recheck</button>`)
      const value=$('#fact-value'), note=$('#fact-note')
      value.oninput=note.oninput=()=>{
        $('[data-action=confirm-fact]').disabled=!value.value.trim() || note.value.trim().length<10
      }
      value.focus()
      break
    }
    case 'confirm-fact': {
      button.disabled=true
      try {
        const response=await fetch('/api/runs/'+run.run_id+'/confirm-fact',{
          method:'POST',headers:{'Content-Type':'application/json'},
          body:JSON.stringify({field:button.dataset.field,value:$('#fact-value').value.trim().toUpperCase(),reason:$('#fact-note').value.trim()})
        })
        const result=await response.json()
        if(!response.ok) throw Error(typeof result.detail==='string'?result.detail:'Check the recorded value and evidence note.')
        dialog.close()
        if(run===latest()) await ask(run.claim_id)
      } catch (err) {
        $('#fact-error').textContent=err.message
        button.disabled=false
      }
      break
    }
    case 'review-identity': {
      drawer('Printer identity review',run.claim_id+'　/　Mina',
        `<p>Compare the label on the printer with the sales documents. Confirm only if both match the claim. A fresh check is still required before saving. ${run.open_issues?.registration?'The separate registration dispute will stay open.':''}</p>
          <label>Serial on the physical label<input id="checked-serial" maxlength="40" autocomplete="off" placeholder="LS-…"></label>
          <label>What did you check?<textarea id="identity-note" maxlength="500" rows="4" placeholder="Record the documents and the result."></textarea></label>
          <p role="alert" id="identity-error"></p>
          <button class="primary" data-action="confirm-identity" disabled>Confirm identity and recheck filing</button>`)
      const serial=$('#checked-serial'), note=$('#identity-note')
      serial.oninput=note.oninput=()=>{
        $('[data-action=confirm-identity]').disabled=!/^LS-\d+$/i.test(serial.value.trim()) || note.value.trim().length<10
      }
      serial.focus()
      break
    }
    case 'confirm-identity': {
      button.disabled=true
      try {
        const issue=run.open_issues?.identity
        const response=await fetch('/api/runs/'+(issue?.review_run || run.run_id)+'/resolve-identity',{
          method:'POST',headers:{'Content-Type':'application/json'},
          body:JSON.stringify({identity_origin:issue?.origin,serial:$('#checked-serial').value.trim().toUpperCase(),reason:$('#identity-note').value.trim()})
        })
        const result=await response.json()
        if(!response.ok) throw Error(typeof result.detail==='string'?result.detail:'Check the serial and review note.')
        run.identity_review=result
        dialog.close()
        if(run===latest()) await ask(run.claim_id)
      } catch (err) {
        $('#identity-error').textContent=err.message
        button.disabled=false
      }
      break
    }
    case 'investigate':
      await ask('Investigate discrepancy',false,{parent:run.run_id})
      break
    case 'continue':
      drawer('Continue investigation',run.claim_id+'　/　Follow-up to '+run.run_id.slice(0,8),followup())
      $('#lead').oninput=()=>{ $('[data-action="start-linked"]').disabled=!$('#lead').value.trim() }
      $('#lead').focus()
      break
    case 'start-linked': {
      const lead=$('#lead').value.trim()
      if (!lead) return
      dialog.close()
      await ask(lead,false,{parent:run.run_id,lead})
      break
    }
    case 'records':
    case 'trace':
      if (run.type==='discrepancy') {
        const filing=sourceCase(run), isTrace=action==='trace'
        const alt=isTrace?'records':'trace'
        const subtitle=isTrace?'Run '+(run.run_id?.slice(0,8)||'interrupted'):
          'Printer '+observed(filing,'get_claim').serial+' · Evidence from this investigation'
        drawer(isTrace?'Investigation details':'Source records',
          'Claim '+run.claim_id+' · '+(run.historical?'Historical · ':'')+subtitle,
          isTrace?details(run,filing,turns):evidence(run,filing),
          `<button class="text-link" data-action="close">${icon('ArrowLeft')}Back to claim</button>
           <button class="text-link" data-action="${alt}">${isTrace?'View sources':'View investigation'}</button>`)
        break
      }
      drawer(run.type==='recall'?'Memory lookup':run.type==='knowledge'?'Knowledge lookup':'Investigation details',[run.claim_id,run.run_id && 'Run '+run.run_id.slice(0,8),'Team rule '+run.rule_version].filter(Boolean).join('　/　'), investigation(run))
      break
    case 'save':
      button.disabled = true
      try {
        const saved = await saveNote(run)
        if (latest()!==run) return
        notes = saved
        render()
        $('#status').textContent = 'Recommendation saved to '+run.claim_id+' only.'
        $('.saved').scrollIntoView({block:'nearest'})
      } catch (error) {
        if (latest()===run) {
          button.textContent='Retry save'
          $('.reply .hint').textContent=error.message
          $('#status').textContent=error.message
          button.disabled=false
          button.focus()
        }
      } finally {button.disabled=false}
      break
    case 'notes': drawer('Saved recommendations',run.claim_id+'　/　Case notes only',savedNotes(notes)); break
    case 'retry': await retryAttempt(run); break
    case 'recheck': await ask(run.claim_id); break
    case 'propose-from-case': {
      const source=sourceCase(run)
      if (source?.status==='verified') {
        await reopen(source.run_id)
        if (latest()?.run_id===source.run_id && !latest().superseded) await review.start(latest())
      }
      break
    }
    case 'proposal':
      await review.start(run)
      break
  }
}

async function reopen(id) {
  const data = await api('runs/'+id)
  interrupt()
  review.leave()
  turns = data.turns
  notes = data.notes
  $('#status').textContent = latest()?.message || ''
  input.value = ''
  render()
  input.focus({preventScroll:true})
}

function newChat() {
  interrupt()
  notes=[];turns=[];input.value=''
  $('#status').textContent=''
  render()
  input.focus()
}

const review=ruleReview({drawer,notify,render,newChat,
  hasNote:id=>notes.some(n=>n.claim_id===id)})

document.addEventListener('click', async e=>{
  const b=e.target.closest('button')
  if (!b) return
  try {
    if (b.dataset.id) { dialog.close(); await reopen(b.dataset.id) }
    else if (b.dataset.action) await act(b.dataset.action,b)
    else if (b.id==='history') {
      const items=await api('runs')
      drawer('Run history','Most recent '+items.length+' runs　/　Newest first',history(items),
        '<button class="secondary" data-action="close">Back to workspace</button>')
    } else if (b.dataset.filter) {
      dialog.querySelector('.history-summary').textContent=b.dataset.summary
      for (const filter of dialog.querySelectorAll('[data-filter]')) filter.setAttribute('aria-pressed',filter===b)
      for (const row of dialog.querySelectorAll('.history-item')) {
        row.hidden=b.dataset.filter!=='all' && !row.dataset.groups.split(' ').includes(b.dataset.filter)
      }
    }
    else if (b.id==='new') {
      review.leave()
      newChat()
    } else if (b.closest('#suggestions')) ask(b.textContent)
  } catch (error) {notify(error.message)}
})
dialog.addEventListener('click',e=>{
  if (!review.saving && !dialog.classList.contains('reset') && e.target===dialog && e.clientX<dialog.getBoundingClientRect().left) dialog.close()
})
$('#composer').addEventListener('submit',e=>{
  e.preventDefault()
  if (pending) interrupt()
  else ask(input.value)
})
input.addEventListener('input',controls)
input.addEventListener('keydown',e=>{
  if (e.key==='Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault()
    if (!pending) ask(input.value)
  }
})
render()
