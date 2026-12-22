import {calls, date, esc, icon, observed} from './views.js'

const button = (action, label, glyph, style='text-link') =>
  `<button class="${style}" data-action="${action}">${icon(glyph)}${label}</button>`
const trace = () => button('trace','View investigation','ListTree','secondary')
const recheck = () => button('recheck','Recheck registry','RotateCcw')
const sources = (style='primary') => button('records','View sources','FileText',style)
const warning = text => `<p class="hold-note">${icon('Info')}${esc(text)}</p>`
const results = run => run.events.filter(e=>e.kind==='observation').map(e=>e.result)
const records = run => results(run).flatMap(r=>r.records)
const dealer = run => records(run).find(r=>r.role==='dealer')
const days = (a,b) => Math.round((Date.parse(b)-Date.parse(a))/86400000)

export function acceptedRecords(acceptance, serial) {
  return Object.entries(acceptance).map(([key,day])=>{
    const [id,origin,row]=key.split(' · ')
    const source=origin==='attachment'?'Dealer attachment':origin==='order'?'Order file':'Registration submission'
    return `${source} ${esc(id)}${row?', '+esc(row):''} shows acceptance for ${esc(serial)} on ${date(day)}.`
  }).join('<br>')
}

export function held(run) {
  const claim=observed(run,'get_claim'), a=run.answer
  if (run.automatic) return `<h2>${esc(claim.claim_id)} is on hold</h2>
    ${run.handoff?`<p class="dispute"><strong>Flagged for you</strong> · ${esc(run.handoff)}</p>`:''}
    <p class="reason">The registry has no entry for ${esc(claim.serial)}. Registration by ${date(a.registration_cutoff)} would change the outcome. I’ll check the linked order, dealer messages and submissions.</p>
    <div class="actions">${button('investigate','Check linked records','FileSearch','primary')}${trace()}</div>`
  const earlier=run.unchanged
  if (earlier) return `<h2>The registry still has no entry for ${esc(claim.serial)}</h2>
    <p class="reason">The lookup succeeded. The registration record is unchanged, so ${esc(run.claim_id)} remains on hold.</p>
    <section class="previous-check"><small>Previous investigation　·　${esc(earlier.run_id.slice(0,8))}</small>
      <h3>${esc(earlier.step)}</h3><p class="reason">${esc(earlier.question)}</p></section>
    <div class="actions"><button class="primary" data-id="${esc(earlier.run_id)}">${icon('ArrowLeft')}Return to investigation</button>${trace()}</div>`
  const acceptance=run.open_issues?.registration?.acceptances
  if (acceptance) return `<h2>${esc(run.claim_id)} is on hold</h2>
    <section class="dispute"><strong>Registration review still open</strong>
      <p>${acceptedRecords(acceptance,claim.serial)}</p>
      <p>The registry shows no entry for ${esc(claim.serial)}. Ask registration operations to reconcile the acceptance before deciding.</p>
    </section>
    <div class="actions">${button('investigate','Investigate discrepancy','FileSearch','primary')}${trace()}</div>
    <div class="follow">${recheck()}</div>`
  const end=run.investigation.extended_deadline, standard=a.standard.deadline
  const mark=Math.max(16,Math.min(84,100*days(standard,claim.filed_on)/days(standard,end)))
  return `<h2>${esc(run.claim_id)} is on hold</h2>
    <p class="reason">The owner filed after the standard warranty ended. Registration within 30 days would extend the warranty from one year to two, but the registry has no entry for ${esc(claim.serial)}.</p>
    <div class="hold-track" style="--mark:${mark}%" aria-label="Filing window">
      ${[[standard,'Standard term ends'],[claim.filed_on,'Claim filed'],[end,'Extended term ends']].map(([day,label])=>
        `<div><b>${date(day)}</b><i></i>${label}</div>`).join('')}
    </div>
    <h3>Was ${esc(claim.serial)} registered by ${date(a.registration_cutoff)}?</h3>
    ${run.registration_hold?.reason?.includes('identity')?'<p class="reason">The printer identity is disputed. The registry alone cannot resolve the mismatch.</p>':''}
    <p class="reason">I can compare the order with the dealer’s upload and check which printers the confirmation email covers.</p>
    <div class="actions">${button('investigate','Investigate discrepancy','FileSearch','primary')}${trace()}</div>`
}

function quote(msg) {
  return `<blockquote class="dealer"><small>Dealer reply　·　${esc(msg.id)}　·　${date(msg.date)}</small>“${esc(msg.text)}”</blockquote>`
}

function comparison(order,batch) {
  const rowFor = l => batch.rows.find(r=>r.row===l.line)
  const mismatch=order.lines.find(l=>rowFor(l) && rowFor(l).serial!==l.serial)
  const serial=(value,other)=>value===other ? esc(value) :
    [...value].map((d,i)=>other?.[i]===d?esc(d):`<mark>${esc(d)}</mark>`).join('')
  return `<h2>${mismatch?'The serial numbers don’t match':'Checking the dealer’s upload'}</h2>
    <p class="reason">${esc(order.dealer)} ordered ${order.lines.length} printers. Here’s how the entries compare by row.</p>
    <table class="upload"><thead><tr><th>Order ${esc(order.id)}</th><th>Upload ${esc(batch.id)}</th><th>Registration result</th></tr></thead>
    <tbody>${order.lines.map(l=>{
      const r=rowFor(l)
      return `<tr class="${r?.serial!==l.serial?'different':''}"><td>${serial(l.serial,r?.serial)}</td>
        <td>${r?serial(r.serial,l.serial):'—'}</td><td>${esc(r?.status || 'Missing')}${r?.reason?`<small>${esc(r.reason)}</small>`:''}</td></tr>`
    }).join('')}</tbody></table>
    ${mismatch?'<h3>Could this be a typing error?</h3><p class="reason">The mismatch alone can’t tell us which printer the dealer meant.</p>':''}`
}

function progress(run) {
  const all=records(run), msg=dealer(run)
  const order=all.find(r=>r.lines), batch=all.find(r=>r.rows && r.id!==msg?.attachment)
  const latest=calls(run).at(-1)
  const last=run.events.at(-1)
  let body
  if (msg) {
    const linked=msg.attachment
    const policies=all.some(r=>r.section)
    const attachment=all.find(r=>r.id===linked)
    const header=linked?'The dealer points to another upload':policies?'Checking the correction policy':'Reviewing the dealer’s reply'
    const unavailable=linked && results(run).some(r=>r.source_ref===linked && r.status!=='ok')
    const change=unavailable?'The attachment could not be verified. Checking what is still missing.':linked ? (attachment ? 'Comparing the attached submission with the registry.' :
      'There’s a separate submission to check before assuming a typing error.') :
      policies ? 'Checking whether the approved clauses address rejected attempts.' :
      'Checking what this reply establishes about the missing registration.'
    const receipt=all.find(r=>r.role==='service')
    const accepted=batch?.rows.filter(r=>r.status==='accepted').map(r=>r.serial) || []
    const summary=receipt && accepted.length ? `<p class="reason">The successful entries in ${esc(batch.id)} are ${esc(accepted.join(' and '))}. The batch email gives a count without naming the printers.</p>` : ''
    body=`<h2>${header}</h2>${summary}${quote(msg)}<h3>${icon('ArrowRight')} ${esc(change)}</h3>`
  } else if (order && batch) body=comparison(order,batch)
  else body=`<h2>Investigating the discrepancy</h2><p class="reason">${order?'I found the linked order from '+esc(order.dealer)+'.':'I’ll check the records linked to this claim.'}</p>`
  const step=last?.kind==='revision'?'Rechecking the evidence':last?.kind==='checking'?
    'Checking the evidence behind my recommendation':last?.kind==='observation'?
    'Reviewing the records and choosing the next check':latest?.purpose || 'Planning the first check'
  return body+`<ol class="progress"><li class="active"><i></i>${esc(step)}</li></ol>`
}

function checkList(items,run) {
  if (!items?.length) return ''
  const names=new Map(records(run).map(r=>[r.id,r.rows?'Registration submission':
    r.lines?'Purchase order':r.role==='dealer'?'Dealer’s message':r.role==='service'?'Service receipt':r.title]))
  const label=source=>names.get(source.split(' · ')[0])
  return `<dl class="advice-facts">${items.map(({source,status,text})=>
    `<div><dt>${label(source)?esc(label(source))+'<small>'+esc(source)+'</small>':esc(source)}
      <small>${esc(status)}</small></dt><dd>${esc(text)}</dd></div>`).join('')}</dl>`
}

// Only the verified recommendation determines the conclusion. The source rows below
// come from tool observations and keep the dealer's words separate from Relay's.
function assessment(run,filing) {
  const {basis:b,next_action:action,stop_reason}=run.advice
  const claim=observed(filing,'get_claim')
  const cutoff=date(filing.answer.registration_cutoff)
  if (stop_reason==='conflicting_evidence') return [
    'The registration records disagree',
    'The records give conflicting accounts of the same submission. The filing deadline remains uncertain.']
  if (action.recipient==='registration_operations' && b.accepted_on) {
    if (b.timely===false) return ['The recorded acceptance falls outside the registration window',
      `The cutoff was ${cutoff}. An earlier acceptance for ${claim.serial} could change the filing decision.`]
    const policy=observed(filing,'extension_policy')
    const rule=policy ? ' under bulletin '+policy.id : ''
    const elapsed=b.days_after_purchase
    const timing=elapsed===0?'on the purchase date':elapsed+' day'+(elapsed===1?'':'s')+' after purchase'
    return [`Two records disagree about ${claim.serial}’s registration`,
      `The submission shows acceptance ${timing}, within the 30-day limit${rule}. If confirmed, the 24-month warranty would end on ${date(filing.investigation.extended_deadline)}. The owner filed on ${date(claim.filed_on)}, before that deadline.`]
  }
  if (action.recipient==='warranty_administrator') return ['A rejected entry may belong to this printer',
    `The dealer reports a serial number error. The policy leaves it unclear whether a rejected attempt counts toward the ${cutoff} cutoff.`]
  if (action.recipient==='dealer') return ['The dealer’s submission needs verification',
    `Relay could not verify that the dealer’s attachment shows acceptance for ${claim.serial} by ${cutoff}.`]
  if (action.recipient==='registration_operations') return ['Registration status needs confirmation',
    `The submission history and the registry do not establish a single acceptance date for ${claim.serial}.`]
  return ['Timely registration remains unconfirmed',
    `The available records do not show that the registration service accepted ${claim.serial} by ${cutoff}. That date determines whether the extended warranty applies.`]
}

function evidencePair(run,filing) {
  const claim=observed(filing,'get_claim'), b=run.advice.basis
  const registry=observed(filing,'get_registration')
  const matches=records(run).filter(r=>r.rows?.some(row=>row.serial===claim.serial))
  const fact=(name,value,detail,accepted=false)=>`<div><dt>${esc(name)}</dt>
    <dd class="${accepted?'accepted':''}">${esc(value)}<small>${esc(detail)}</small></dd></div>`
  const submission=matches.find(r=>r.id===b.batch)
  let primary
  if (submission && b.accepted_on) {
    primary=fact('Registration submission '+submission.id,claim.serial+' accepted',
      'Accepted on '+date(b.accepted_on)+' · Row '+b.row,true)
  } else if (run.advice.next_action.recipient==='warranty_administrator' && b.serial) {
    primary=fact('Registration submission '+b.batch,b.serial+' rejected','Row '+b.row+' · '+(b.reason || 'No reason recorded'))
  } else if (matches.length===1 && b.status) {
    primary=fact('Registration submission '+matches[0].id,claim.serial+' · '+b.status,'Submitted on '+date(matches[0].submitted_on))
  } else if (!matches.length && run.advice.stop_reason!=='conflicting_evidence') {
    const batch=records(run).find(r=>r.rows && r.id===dealer(run)?.batch)
    if (batch) primary=fact('Registration submission '+batch.id,claim.serial+' is missing',
      'Submitted on '+date(batch.submitted_on)+' · '+batch.rows.length+' entries')
  }
  const entry=registry?.status==='not_registered' ? fact('Warranty registry','No entry for '+registry.serial,
      'Checked during the filing review') : ''
  return primary && entry ? `<dl class="record-pair">${primary}${entry}</dl>` : ''
}

function advice(run,filing) {
  const a=run.advice, b=a.basis, claim=observed(filing,'get_claim')
  const [title,why]=assessment(run,filing)
  const pair=evidencePair(run,filing)
  const owner=run.memory?.owner
  const correction=owner?.supersedes && owner.source===run.run_id
  const change=correction && owner.status==='available' && !run.memory.contact?.paused
    ? 'Mina found another way to request proof. The document still needs verification.' : a.delta
  const facts=[...(a.checks || [])]
  if (run.memory?.contact?.paused) {
    facts.unshift({source:'Contact paused',status:'Reported by Mina',text:run.memory.contact.quote})
  } else if (owner && (correction || owner.source===run.run_id)) {
    facts.unshift({source:correction?'Correction':'Owner evidence',status:'Reported by Mina',
      text:owner.status==='available'?'The owner may have proof. The document still needs verification.':'Mina reports that the owner has no further proof to provide.'})
  }
  const action=b.accepted_on && b.timely && a.next_action.recipient==='registration_operations'
    ? `Share ${b.batch} and serial ${claim.serial}. Recheck the registry once the team confirms the date.`
    : a.open_question
  const original=records(run).find(r=>r.rows && r.id===dealer(run)?.batch)
  const separate=original && b.accepted_on && dealer(run)?.attachment===b.batch && b.batch!==original.id &&
    !original.rows.some(row=>row.serial===claim.serial)
  const link=separate ? `<p class="review-link">Submission ${esc(original.id)} lists other printers. The dealer attached a separate submission (${esc(b.batch)}) for ${esc(claim.serial)}.</p>` : ''
  const more=facts.length && (!pair || run.lead || !b.accepted_on)
    ? `<details class="review-checks" ${run.lead || !pair?'open':''}><summary>Relay’s checks against the records ${icon('ChevronDown',18)}</summary>
      ${checkList(facts,run)}</details>` : ''
  return `<div class="review-result">
    <div class="review-status"><span class="label">Relay’s conclusion</span><span>${icon('Clock3',15)}${esc(claim.claim_id)} on hold</span></div>
    <h2>${esc(title)}</h2>
    <p class="reason">${esc(why)}</p>
    ${change?`<p class="hint">${esc(change)}</p>`:''}
    ${pair?`<section class="review-evidence"><h3 class="label">What the records show</h3>${pair}${link}</section>`:''}
    <section class="review-next">
      <span class="label">${icon('ArrowRight',16)}Relay’s recommended next step</span>
      <h3>${esc(a.next_action.step)}</h3><p>${esc(action)}</p>
      ${a.exhausted?'<p>No further request to the owner is planned.</p>':''}
    </section>
    ${more}
    <div class="actions">${run.can_reconcile ?
      button('request-correction','Request registry correction','RotateCcw','primary')+sources('secondary') : sources()}${trace()}</div>
    <div class="follow">${button('continue','Continue investigation','MessageSquareText')}${recheck()}</div>
  </div>`
}

export function adaptive(run,filing) {
  if(run.historical) return `<h2>Historical investigation</h2>${warning('Evidence or policy changed. Check the claim again before deciding.')}
    <div class="actions">${run.type==='discrepancy'?sources():''}${recheck()}${trace()}</div>`
  if (run.investigation) return held(run)
  if (run.status==='running') return progress(run)
  const result=run.task_result ? `<h2>Evidence result</h2><p class="reason">${esc(run.task_result)}</p>` : ''
  const clarification=run.memory?.clarification ? warning(run.memory.clarification) : ''
  if (run.advice) return result+clarification+advice(run,filing)
  return result+clarification+`<h2>${run.status==='cancelled'?'Investigation stopped':'Investigation incomplete'}</h2>
    <p class="reason">${esc(run.message)}</p>
    ${run.partial?.checks.length?`<h3>Records checked so far</h3>${checkList(run.partial.checks,run)}`:''}
    ${run.partial?.missing.length?`<h3>Still to check</h3><p class="reason">${esc(run.partial.missing.join(' '))}</p>`:''}
    <div class="actions">${button('retry','Retry','RotateCcw','secondary')}${recheck()}${trace()}</div>`
}

// Render each copy with its own provenance. The same submission can appear in
// both the order index and a dealer attachment with different results.
function sourceRecord(r,origin,claim) {
  const section=(glyph,title,ref,detail,body)=>`<section class="source-document">
    <div class="source-name">${icon(glyph,18)}<h3>${esc(title)}</h3><span>${esc(ref)}</span></div>
    <small>${esc(detail)}</small>${body}</section>`
  const row=(label,serial,value,detail='')=>`<div class="${serial===claim.serial?'claim-match':''}">
    <dt>${esc(label)}</dt><dd>${esc(serial)}${serial===claim.serial?'<small>Claim printer</small>':''}</dd>
    <dd>${esc(value)}${detail?`<small>${esc(detail)}</small>`:''}</dd></div>`
  if (r.lines) return section('FileText','Printer purchase order',r.id,
    `Dealer · ${r.dealer} · Purchased on ${date(r.purchased_on)}`,
    `<dl class="source-rows">${r.lines.map(l=>row('Line '+l.line,l.serial,'Model '+l.model)).join('')}</dl>`)
  if (r.rows) {
    const title=origin==='attachment'?'Registration submission attached by the dealer':
      origin==='order'?'Registration submission from the order file':'Registration submission'
    const status={accepted:'Accepted',pending:'Pending',rejected:'Rejected'}
    return section('FileText',title,r.id,`Purchase order ${r.order} · Submitted on ${date(r.submitted_on)}`,
      `<dl class="source-rows">${r.rows.map(l=>row('Row '+l.row,l.serial,status[l.status] || l.status,
        [l.accepted_on && date(l.accepted_on),l.reason].filter(Boolean).join(' · '))).join('')}</dl>`)
  }
  if (r.role) {
    const title=r.role==='dealer'?'Dealer’s message':'Receipt from the registration service'
    const link=r.attachment?' · Attachment '+r.attachment:''
    return section('MessageSquareText',title,r.id,`About submission ${r.batch} · ${date(r.date)}${link}`,
      `<blockquote>“${esc(r.text)}”</blockquote>`)
  }
  return section('BookOpen',r.title,r.id+' §'+r.section,'Approved warranty policy',`<p>${esc(r.text)}</p>`)
}

export function evidence(run,filing) {
  const claim=observed(filing,'get_claim'), registry=observed(filing,'get_registration')
  const sources=results(run).flatMap(result=>result.records.map(record=>({record,origin:result.origin})))
  // Include the policies already read during filing even when the follow-up
  // needed only an attachment. Never fetch new records from this view.
  for (const action of ['extension_policy','standard_policy','missing_records_policy']) {
    const record=observed(filing,action)
    if (record && !sources.some(s=>s.record.id===record.id)) sources.push({record})
  }
  const group=(label,content)=>content?`<div class="source-group"><div class="label">${esc(label)}</div>${content}</div>`:''
  const render=items=>items.map(s=>sourceRecord(s.record,s.origin,claim)).join('')
  const matches=s=>s.record.rows?.some(l=>l.serial===claim.serial)
  const exact=sources.filter(matches)
  const others=sources.filter(s=>s.record.rows && !matches(s))
  const registryResult=registry?.status==='not_registered'?`<section class="source-document">
    <div class="source-name">${icon('FileSearch',18)}<h3>Warranty registry lookup</h3></div>
    <p>No registration on file for serial <strong>${esc(registry.serial)}</strong>.</p>
  </section>`:''
  const filingRecord=`<section class="source-document">
    <div class="source-name">${icon('FileText',18)}<h3>Customer’s warranty claim</h3><span>${esc(claim.claim_id)}</span></div>
    <small>Model ${esc(claim.model)} · Serial ${esc(claim.serial)} · Filed on ${date(claim.filed_on)}</small>
    <blockquote>“${esc(claim.customer_note)}”</blockquote>
  </section>`
  const missing=results(run).filter(r=>!['ok','empty'].includes(r.status))
    .map(r=>`<p>Relay could not verify ${esc(r.source_ref || 'the requested record')}.</p>`).join('')
  return `<div class="source-library">${group('Registration records for '+claim.serial,render(exact)+registryResult)}
    ${group('Claim and purchase details',filingRecord+render(sources.filter(s=>s.record.lines)))}
    ${group('Other submissions for this order',render(others))}
    ${group('Messages on file',render(sources.filter(s=>s.record.role)))}
    ${group('Unavailable records',missing)}
    ${group('Policy documents',render(sources.filter(s=>s.record.section)))}</div>`
}

export function details(run,filing,chain) {
  const entries=calls(run).map(c=>{
    const r=run.events.find(e=>e.kind==='observation' && e.number===c.number)?.result
    const facts=r?.records.map(s=>s.lines?s.id+' · '+s.lines.map(l=>l.serial).join(', '):
      s.rows?s.id+' · '+s.rows.map(row=>[row.serial,row.status,row.accepted_on].filter(Boolean).join(' ')).join(', '):
      s.role?s.id+' · '+s.text:s.id+' · '+s.title)
    const summary=facts?.length?facts.join(' / '):r?.status || 'Stopped'
    const ok=r && ['ok','empty'].includes(r.status)
    return `<details class="entry"><summary><i class="${ok?'':'error'}">${icon(ok?'Check':'CircleAlert',15)}</i><span>${esc(c.purpose)}
      <small><code>${esc(c.tool)}(${esc(c.arguments.ref || c.arguments.question || '')})</code></small>
      <small>${esc(summary)}</small></span>${icon('ChevronDown')}</summary>
      <pre>${esc(JSON.stringify(r,null,2))}</pre></details>`
  }).join('')
  const a=run.advice, linked=chain.filter(t=>t===filing || t.context?.filing_id===filing.run_id)
  const stats=list=>[list.reduce((s,t)=>s+calls(t).length,0)+' calls',
    (list.reduce((s,t)=>s+t.elapsed_ms,0)/1000).toFixed(1)+' s',
    list.reduce((s,t)=>s+(t.usage?.requests||0),0)+' model requests'].join(' · ')
  const checks=run.events.filter(e=>e.kind==='verification').map(e=>e.errors.length?
    warning('The proposed next step or its citations did not pass verification. Relay kept the filing on hold.'):'<p>Source IDs and the proposed next step were checked against the records. The filing remains on hold.</p>').join('')
  const tokens=linked.reduce((n,t)=>n+(t.usage?.input_tokens||0)+(t.usage?.output_tokens||0),0)
  return `<button class="text-link" data-id="${esc(filing.run_id)}">${icon('ArrowLeft')}Filing check ${esc(filing.run_id.slice(0,8))}</button>
    ${run.constraints?`<p class="muted">Investigation limit · ${calls(run).length} of ${esc(run.constraints.max_reads)} reads used</p>`:''}
    <div class="entries">${entries}</div>${checks}
    ${run.evidence_used?.submissions?`<p>Counted submissions · ${esc(run.evidence_used.submissions.join(', '))}</p>`:''}
    ${a?.coverage?`<h3>Evidence checked</h3><p>${a.coverage.index_read?'Order index checked':'Targeted check · Order index not searched'} · ${esc(a.coverage.submissions.join(', '))}</p>`:''}
    ${run.memory?.contact?`<h3>Owner contact · ${run.memory.contact.paused?'Paused':'Resumed'}</h3><p>${esc(run.memory.contact.quote)}</p>`:''}
    ${run.memory?.owner?`<h3>Owner evidence · Reported by Mina</h3>
      ${run.context.memory?.owner?.source===run.memory.owner.supersedes && run.memory.owner.supersedes
        ?`<p class="muted">Earlier report · “${esc(run.context.memory.owner.quote)}”</p>`:''}
      <p>“${esc(run.memory.owner.quote)}”</p>
      <p>${run.memory.owner.status==='available'?'Proof reported available · Unverified':'Proof reported unavailable'} · ${esc(run.memory.owner.source.slice(0,8))}
      ${run.memory.owner.supersedes?' · Supersedes '+esc(run.memory.owner.supersedes.slice(0,8)):''}</p>`:''}
    ${run.context.previous?`<h3>Previous investigation</h3><p>${esc(run.context.previous.step)} · ${esc(run.context.previous.run_id.slice(0,8))}</p>`:''}
    ${a?a.hypotheses.map(h=>`<h3>${esc(h.question)}</h3>
      <p>${h.source?(run.handoff_source==='source_conflict'?'Conflict check':'Agent hypothesis')+' · Unverified · '+esc(h.source):esc(h.assessment)+' · Dealer reply '+esc(dealer(run).id)}</p>
      ${h.excerpt?`<p>“${esc(h.excerpt)}”</p>`:''}`).join(''):''}
    ${a?`<h3>Open question</h3><p>${esc(a.open_question)}</p>`:''}
    <p class="muted">This run · ${stats([run])}<br>Filing check · ${stats([filing])}<br>Linked checks · ${stats(linked)}${tokens?' · '+tokens+' tokens':''}</p>`
}

export function followup() {
  return `<h2>What changed?</h2><p>Describe a new lead or a document linked to this case. Relay can check the records it can access. Your message alone can’t establish registration.</p>
    <textarea id="lead" aria-label="New evidence" maxlength="1500" rows="5" placeholder="Describe the new evidence…"></textarea>
    <button class="primary" data-action="start-linked" disabled>Start linked check</button>
    <p class="muted">Ask to recheck the registry for a fresh lookup. Earlier investigations stay in Run history.</p>`
}

export function correctionRequest(run) {
  const b=run.advice.basis
  return `<div class="claim-focus">
    <h3>Evidence for the correction</h3>
    <dl class="basis">
      <div><dt>Printer serial</dt><dd>${esc(b.serial)}</dd></div>
      <div><dt>Registration submission</dt><dd>${esc(b.batch)} · Row ${esc(b.row)}</dd></div>
      <div><dt>Acceptance date</dt><dd>${date(b.accepted_on)}</dd></div>
      <div><dt>Current registry</dt><dd>No entry</dd></div>
    </dl>
    <h3>What you’re authorizing</h3>
    <p>Relay will ask registration operations to verify this submission. If the serial and date match, Relay can correct this workspace’s registry and close the filing after checking the deadline under approved policy.</p>
    <p>If the evidence conflicts or the checks fail, the claim stays on hold. This request applies to ${esc(run.claim_id)} only.</p>
    <small>This demo simulates the response. No one is contacted, no repair is authorized and team rules stay unchanged.</small>
  </div>`
}

export function reconciliation(run) {
  const receipt=run.correction_receipt
  if (run.status==='running') {
    const request=observed(run,'request_registry_correction')
    const title=observed(run,'get_registration')?'Rechecking the filing deadline':
      request?.status==='confirmed'?'Checking the corrected record':'Reviewing registration evidence'
    return `<h2>${title}</h2><p class="hint">Simulated registration operations · ${esc(run.claim_id)}</p>
      <ol class="progress">${calls(run).map(c=>`<li class="done"><i>${icon('Check',15)}</i>
        <span>${esc(c.purpose)}</span></li>`).join('')}
      <li class="active"><i></i><span>Relay is reviewing the evidence and choosing the next action</span></li></ol>`
  }
  const prior=`<button class="text-link" data-id="${esc(run.investigation_id)}">${icon('History',18)}Original investigation</button>`
  if (!receipt) return `<h2>Registry correction unconfirmed</h2>
    <p class="reason">${esc(run.message)}</p>
    <div class="actions">${prior}${trace()}${button('claims','Check claims','FileText')}</div>`
  const r=run.answer.recommendation, c=observed(run,'get_claim'), reg=observed(run,'get_registration')
  return `<section class="review-result">
    <div class="label">${run.superseded?'Historical decision':'Closed by Relay'} · Simulated registration operations</div>
    <h2>${esc(c.claim_id)} was filed in time</h2>
    <p class="reason">Registration operations confirmed that submission ${esc(receipt.submission)} recorded acceptance for ${esc(reg.serial)} on ${date(reg.registered_on)}. Day ${reg.days_after_purchase} qualifies for the ${r.term_months}-month warranty under ${esc(r.source)}.</p>
    <dl class="record-pair"><div><dt>Claim filed</dt><dd class="accepted">${date(c.filed_on)}</dd></div>
      <div><dt>Verified filing deadline</dt><dd class="accepted">${date(r.deadline)}</dd></div></dl>
    <section class="review-next"><span class="label">${icon('CircleCheck',16)}Registry correction receipt</span>
      <h3>No entry → Registered on ${date(reg.registered_on)}</h3>
      <p>Requested by ${esc(run.authorized_by)} · ${esc(receipt.submission)} · Request ${esc(receipt.request_id.slice(0,8))}</p></section>
    <p class="hint">${run.superseded?'A later review superseded this decision. Check Claims for current status.':'This closes the filing review. Repair authorization is a separate decision.'}</p>
    <div class="actions">${button('remaining-work','What’s left?','ListTree','primary')}${button('claims','View claims','FileText','secondary')}${trace()}${prior}</div>
  </section>`
}
