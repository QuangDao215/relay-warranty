import {acceptedRecords, adaptive, reconciliation} from './investigation.js'

const entities = {'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}
export const esc = s => String(s ?? '').replace(/[&<>"']/g, c => entities[c])
export const icon = (id, size = 20) => `<svg class="icon" width="${size}" height="${size}" aria-hidden="true"><use href="/static/icons.svg#${id}"></use></svg>`
export const date = day => new Date(day + 'T12:00:00Z').toLocaleDateString('en-GB', {
  day:'numeric', month:'short', year:'numeric', timeZone:'UTC'
})
export const time = iso => new Date(iso).toLocaleString('en-GB', {dateStyle:'medium',timeStyle:'short'})
export const agent = '<div class="brand agent"><img src="/static/logo.svg" alt="">Relay</div>'
export const calls = run => run.events.filter(e => e.kind === 'call')
export const observed = (run, action) => {
  const call = calls(run).find(c => c.action === action)
  return call && run.events.find(e => e.kind === 'observation' && e.number === call.number)?.result
}
const verdict = {outside_term:'Outside term', within_term:'Within term', needs_review:'Needs review'}

const disputeLabels = {
  identity:'Printer identity', registration:'Registration', model:'Printer model',
  purchased_on:'Purchase date', filed_on:'Filing date'
}

const reviewLabels = {pending:'Pending', needs_review:'Needs review', closed:'Closed'}

function claimRow(c, compact) {
  const issue=c.disputes.map(key=>disputeLabels[key] || key).join(', ')
  const action={needs_review:'review-claim',closed:'claim-resolution',pending:'use-claim'}[c.status]
  const outcome=c.decision ? [verdict[c.decision],c.owner,c.rule_version].filter(Boolean).join(' · ') : ''
  const reason=issue ? issue+' disputed'+(c.sources?' · '+c.reason:'') : c.reason
  return `<button class="claim-row" data-action="${action}" data-claim="${esc(c.claim_id)}">
    <span class="claim-id">${esc(c.claim_id)}</span>
    <span class="claim-product">${esc(c.model)} <small>· ${esc(c.serial)}</small></span>
    <span class="claim-filed">${date(c.filed_on)}</span>
    <span class="claim-state"><span class="claim-badge ${esc(c.status)}">${reviewLabels[c.status]}</span>
      ${outcome?`<small>${esc(outcome)}</small>`:''}</span>
    ${icon('ChevronRight',16)}
    ${reason?`<span class="claim-note claim-hold">${esc(reason)}</span>`:''}
    ${compact?'':`<span class="claim-note">${esc(c.customer_note)}</span>`}
  </button>`
}

function handoffs(run) {
  if (!run.handoffs?.length) return run.work ?
    `<p class="reason">${run.work.pending ? 'Pending filings are ready to check.' : 'No individual decisions are waiting for you in this selection.'}</p>` : ''
  const names={policy:'Review the registration rule',correction:'Check a missing registry entry',
    evidence:'Confirm the disputed evidence',review:'Review the filing',wait:'Waiting for evidence'}
  return `<section class="handoffs" aria-label="Suggested next steps">${run.handoffs.map((group,i)=>{
    const cid=group.claims[0], wait=group.kind==='wait', resume=group.resume?.[cid]
    const label=wait?'On hold':i===0?'Recommended first':'For review'
    const target=resume?`data-id="${esc(resume)}"`:`data-action="open-handoff" data-focus="${esc(cid)}"`
    return `<div class="handoff ${wait?'waiting':''}">
      <div><span class="label">${icon(wait?'History':'ArrowRight',15)}${label} · ${group.claims.map(esc).join(', ')}</span>
      <h3>${names[group.kind]}</h3><p>${esc(group.reason)}</p></div>
      ${wait?'':`<button class="${i?'secondary':'primary'}" ${target}>Review ${esc(cid)}${icon('ArrowRight',16)}</button>`}
    </div>`
  }).join('')}</section>`
}

function planUpdates(run,running=false) {
  const plan=run.events.find(e=>e.kind==='plan')
  const changes=run.events.filter(e=>e.kind==='plan_change')
  if (!plan || (!running && !changes.length)) return ''
  const items=[plan,...changes].map(e=>`<li>${esc(e.text)}</li>`).join('')
  return running?`<ol class="plan-updates">${items}</ol>`:
    `<details class="plan-log"><summary>Plan updates (${changes.length})</summary><ol class="plan-updates">${items}</ol></details>`
}

function queueChanges(run) {
  const result=run.comparison
  if (!result) return ''
  const {changes,protected:held,needs_review,preview,unchanged}=result
  const list=items=>items.map(esc).join(', ')
  const closed=changes.filter(c=>c.after==='closed').map(c=>c.claim_id)
  const flagged=changes.filter(c=>c.after==='needs_review').map(c=>c.claim_id)
  const summary=[
    closed.length && [preview?'Would close':'Newly closed',list(closed)],
    flagged.length && [preview?'Would flag':'Newly flagged',list(flagged)],
    needs_review.length && ['Needs review',list(needs_review)],
    ...Object.entries(held).map(([id,reason])=>[id+' kept on file',esc(reason)]),
    ['Unchanged status',unchanged]
  ].filter(Boolean)
  return `<div class="batch-summary">
    ${preview?'<p class="dispute">Preview only. The queue below still shows the saved decisions.</p>':''}
    <dl class="basis">${summary.map(([key,value])=>`<div><dt>${key}</dt><dd>${value}</dd></div>`).join('')}</dl>
    ${run.reused?'<p class="hint">Model unavailable. I recalculated the filing windows and reused saved note reviews only where the evidence matched exactly.</p>':''}
  </div>`
}

export function claimList(snapshot, compact=false, allowRecheck=true) {
  const {counts,rows,scope}=snapshot
  if (snapshot.missing) return `<div class="claim-overview">
    ${rows.map(c=>claimRow(c,true)).join('')}
    ${snapshot.missing.map(cid=>`<p class="hint">No filing found for ${esc(cid)}.</p>`).join('')}
  </div>`
  const resolve=counts.pending && ['all','open','pending'].includes(scope)
  return `<div class="claim-overview">
    <div class="claim-guide"><strong>${counts.all} filing reviews</strong> · ${counts.open} open
      ${scope!=='all'?'<button class="text-link all-claims" data-action="filter-claims" data-scope="all">Show all claims</button>':''}</div>
    <div class="claim-totals" role="group" aria-label="Filter filing reviews">
      ${Object.entries(reviewLabels).map(([key,label])=>`<button class="${key}" data-action="filter-claims" data-scope="${key}" aria-pressed="${scope===key}"><span>${label}</span><b>${counts[key]}</b></button>`).join('')}
    </div>
    ${resolve?`<div class="claim-action"><button class="primary" data-action="resolve-claims">${icon('FileSearch',18)}Resolve pending (${counts.pending})</button>
      <span>Relay closes clear filings under policy and flags exceptions for you.</span></div>`:''}
    ${allowRecheck && counts.all>counts.pending && ['all','open'].includes(scope)?
      `<div class="claim-action"><button class="secondary" data-action="recheck-claims">${icon('RotateCcw',18)}Recheck all claims</button>
      <span>Use the active rule. Keep saved human decisions and disputed facts intact.</span></div>`:''}
    ${rows.some(c=>c.status==='needs_review')?'<p class="claim-guide">Select a flagged claim to investigate or ask a question.</p>':''}
    ${rows.length?`<div class="claim-head"><span>Claim</span><span>Printer</span><span>Filed</span><span>Review status</span></div>
      ${rows.map(c=>claimRow(c,compact)).join('')}`:'<p class="hint">No claims match this request.</p>'}
  </div>`
}

export function caseView(run, notes) {
  if (run.status==='clarify') return ''
  const c = observed(run, 'get_claim')
  if (!c) return ''
  const original = observed(run, 'calculate_standard')
  return `<details open>
    <summary><span class="label">Warranty claim</span>
      <span class="ident">${esc(c.claim_id)} ${run.correction_receipt ? '<small class="reconciled">'+(run.superseded?'Historical':'Closed')+'</small>' :
        run.investigation || run.answer?.disputed_facts ? '<small>Needs review</small>' : c.claim_id === 'C101' || run.registration_hold ? '<small>Disputed</small>' : ''}</span>${icon('ChevronDown')}</summary>
    <div class="product"><img src="/static/assets/printer-small.png" alt=""><div><b>${esc(c.model)}</b>Label printer</div></div>
    <dl>${[['Serial number',c.serial],['Purchased',date(c.purchased_on)],['Claim filed',date(c.filed_on)]]
      .map(([k,v])=>`<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`).join('')}</dl>
    <section><h3 class="label">Customer note</h3><p>“${esc(c.customer_note)}”</p></section>
    ${run.correction_receipt ? `<section><h3 class="label">Corrected registration</h3><h2>${date(run.correction_receipt.record.registered_on)}</h2>
      <p>Confirmed by registration operations · ${esc(run.correction_receipt.submission)}</p></section>` :
      run.investigation ? `<section><h3 class="label">Registry</h3><h2>No registration on file</h2>
      <p class="muted">Filing decision on hold</p></section>` : c.claim_id.startsWith('C1') ? `<section><h3 class="label">Original decision</h3>
      <h2>${original ? verdict[original.decision] : run.status==='running'?'Checking…':'Not checked'}</h2>
      <p class="muted">12 months under team rule v1</p>
    </section>` : `<section><h3 class="label">Applied rule</h3><h2>Team rule ${esc(run.rule_version)}</h2>
      ${run.active_rule?.change_id ? `<button class="text-link" data-review="receipt">View change ${esc(run.active_rule.change_id)} ${icon('ChevronRight',16)}</button>` :
      run.rule_version==='v2'?'<p class="muted">X200 registration extension</p>':'<p class="muted">12 months from purchase</p>'}</section>`}
    ${notes.length ? `<button class="text-link notes" data-action="notes">${icon('BookmarkCheck')}Saved recommendations (${notes.length}) ${icon('ChevronRight',16)}</button>` : ''}
  </details>`
}

function timeline(claim, answer) {
  const result = answer.recommendation
  if (result.decision==='needs_review' && answer.registration_cutoff) {
    return `<section class="timeline unresolved" aria-label="Registration evidence needed">
      <div class="line-heading"><strong>What would settle this claim?</strong></div>
      <dl class="basis">
        <div><dt>Registered by ${date(answer.registration_cutoff)} (day 30)</dt><dd>Within term</dd></div>
        <div><dt>Registered later or confirmed unregistered</dt><dd>Outside term</dd></div>
      </dl></section>`
  }
  if (!result.deadline) return ''
  const original = answer.standard.deadline
  const extended = original !== result.deadline
  const start = Date.parse(claim.purchased_on)
  const elapsed = iso => Date.parse(iso) - start
  const range = Math.max(elapsed(result.deadline),elapsed(claim.filed_on))
  const x = d => 100 * elapsed(d) / range
  const mark = x(claim.filed_on)
  const end = x(result.deadline)
  const ticks = [[claim.purchased_on, 'Purchased'],[original, extended ? 'Original deadline' : 'Deadline']]
  if (extended) ticks.push([result.deadline, 'Extended deadline'])
  return `<section class="timeline" aria-label="Filing window">
    <div class="line-heading"><strong>Filing window</strong><span>${icon('CalendarDays',18)} ${result.term_months}-month term</span></div>
    <div class="track" style="--original:${x(original)}%;--end:${end}%;--filing:${mark}%">
      <div class="standard"></div><div class="extension"></div>
      ${ticks.map(([d])=>`<i style="left:${x(d)}%"></i>`).join('')}
      <div class="filed ${end < mark ? 'late' : ''}"><span>Filed ${date(claim.filed_on)}</span></div>
    </div>
    <div class="axis" style="--late-space:${100-end}%">${ticks.map(([d, label])=>`<span><b>${date(d)}</b>${label}</span>`).join('')}</div>
  </section>`
}

function response(run) {
  const a = run.answer
  const c = observed(run,'get_claim')
  const reg = observed(run,'get_registration')
  const r = a.recommendation
  const id = esc(c.claim_id)
  const extended = r.term_months === 24
  const title = r.decision === 'needs_review' ? `${id} needs review` :
    r.decision === 'within_term' ? `${id} was filed in time` : `${id} was filed outside the term`
  let reason
  if (a.disputed_facts && !run.registration_hold) {
    return `<h2>${id} is on hold ${icon('CircleAlert',26)}</h2>
      <p class="reason">The calculation uses the recorded claim. It cannot establish whether the disputed details are correct.</p>
      <div class="evidence-links">${traceLink(run)}</div>`
  }
  if (run.registration_hold) {
    const recorded=reg.registered_on ? `Registration on ${date(reg.registered_on)}` : 'No registration on file'
    return `<h2>${id} needs review ${icon('CircleAlert',26)}</h2>
      <section class="dispute"><strong>${run.registration_hold.kind==='identity'?'Printer identity disputed':'Registration evidence conflicts'}</strong>
        <p>${esc(run.registration_hold.reason)} ${run.registration_hold.kind==='identity'?'Compare the physical label with the sales documents.':'Check the dated confirmation against serial '+esc(c.serial)+' before deciding.'}</p></section>
      <dl class="basis"><div><dt>Registry</dt><dd>${recorded}</dd></div>
        <div><dt>Filing result from registry alone</dt><dd>${verdict[a.recorded_result.decision]} · ${date(a.recorded_result.deadline)}</dd></div>
        <div><dt>Registration cutoff</dt><dd>${date(a.registration_cutoff)} · Day 30</dd></div></dl>
      <div class="evidence-links"><button class="text-link" data-action="policy">${icon('BookOpen')}B-17 §3 · Registration extension</button>${traceLink(run)}</div>`
  } else if (extended) {
    const changed = a.standard.decision !== r.decision
    const lead = changed && c.claim_id.startsWith('C1') ? 'The original decision missed the X200 extension. ' : ''
    const day = reg.days_after_purchase
    const timing = day === 0 ? 'the day of purchase' : `${day} day${day===1?'':'s'} after purchase`
    reason = `${lead}This printer was registered on ${date(reg.registered_on)}, ${timing}. ${run.rule_version==='v2'?'Under team rule v2, it qualifies':'That qualifies it'} for 24 months.`
  } else if (r.reason === 'registry_unavailable') {
    reason = 'The registration service is unavailable. '
    reason += r.decision === 'needs_review' ?
      'The filing falls between the two possible deadlines. Request dated proof of registration or retry the lookup before deciding.' :
      'Both possible terms give the same filing decision. The exact deadline is still unknown.'
  } else if (r.reason === 'late_registration') {
    reason = `This X200 was registered on day ${reg.days_after_purchase}. ${run.rule_version==='v2'?'Team rule v2':'The extension'} requires registration by day 30, so the standard 12-month term applies.`
  } else if (r.reason === 'confirmed_absence') {
    reason = 'The registry has no registration on file for this printer. The standard 12-month term applies.'
  } else {
    reason = 'The registration extension applies only to X200 printers. This X100 has a 12-month term from purchase.'
  }
  const source = r.source === 'S-04' ? 'S-04 §1　·　Incomplete records' :
    c.model === 'X200' ? 'B-17 §3　·　Registration extension' : 'W-01 §2　·　Standard warranty'
  if (r.deadline) {
    const days = (Date.parse(c.filed_on)-Date.parse(r.deadline))/86400000
    if (days===0) reason+=' Filed on the final covered day.'
    if (days>0) reason+=` Filed ${days===1?'one day':days+' days'} after the ${extended?'extended ':''}deadline.`
  }
  return `<h2>${title} ${run.status==='verified'?'':icon('CircleAlert',26)}</h2>
    <p class="reason">${esc(reason)}</p>${a.scope?`<p class="hint">${esc(a.scope)}</p>`:''}${timeline(c,a)}
    <div class="evidence-links">
      <button class="text-link" data-action="policy">${icon('BookOpen',18)}${source}${icon('ChevronRight',16)}</button>
      ${traceLink(run)}
    </div>`
}

function traceLink(run) {
  const n=calls(run).length
  const label=run.type==='recall'?'View memory lookup':run.type==='knowledge'?'View lookups':'View investigation'
  return `<button class="trace" data-action="trace">${icon('ListTree',19)}${label} <small>${n} ${n===1?'call':'calls'}</small>${icon('ChevronRight',16)}</button>`
}

function recallView(run) {
  const record=observed(run,'get_claim_status')
  const cid=esc(run.claim_id)
  const status={closed:'is closed',pending:'is pending',needs_review:'still needs review',unknown:'wasn’t found'}
  const closed=record.status==='closed'
  return `<div class="label">${icon('History',16)} Workspace memory · ${time(run.created)}</div>
    <h2>${cid} ${status[record.status]}</h2>
    <p class="reason">${esc(record.summary)}</p>
    <p class="hint">${closed?'Closed '+time(record.closed)+' · Team rule '+esc(record.rule_version)+' · ':''}No new filing check</p>
    <div class="actions">
      ${closed?`<button class="primary" data-action="claim-resolution" data-claim="${cid}">${icon('FileText',17)}View saved decision</button>`:''}
      ${record.reconciliation_id?`<button class="secondary" data-id="${esc(record.reconciliation_id)}">View correction receipt</button>`:''}
      ${run.resume?`<button class="secondary" data-id="${esc(run.resume.run_id)}">${icon('ArrowLeft',17)}Return to ${esc(run.resume.claim_id)}</button>`:''}
    </div>
    <div class="evidence-links">${traceLink(run)}</div>`
}

function knowledgeView(run) {
  const questions=run.change_id && run.topic==='explain_rule' ?
    ['Which claims changed in testing?', 'Which filings were closed under this rule?'] : []
  return `<div class="label">${icon('BookOpen',16)} Workspace knowledge · ${time(run.created)}</div>
    <h2>${esc(run.title)}</h2>
    ${run.message.split('\n\n').map(p=>`<p class="reason">${esc(p)}</p>`).join('')}
    <div class="evidence-links">
      ${run.sources?`<button class="text-link" data-action="knowledge-sources">${icon('BookOpen',16)}${run.citations?.map(esc).join(' · ') || 'Browse all sources'}</button>`:''}
      ${run.change_id?`<button class="text-link" data-review="receipt">View approval ${esc(run.change_id)}</button>`:''}
      ${traceLink(run)}
    </div>
    ${questions.map(q=>`<button class="text-link return-case" data-action="ask-rule">${icon('ArrowUpRight',16)}${q}</button>`).join('')}`
}

function actions(run, notes) {
  if (run.superseded) return `<p class="dispute">Later evidence disputes this result. Check the claim again before deciding.</p>
    <div class="actions"><button class="secondary" data-action="recheck">Check ${esc(run.claim_id)} again</button></div>`
  if (run.registration_hold?.kind==='identity') return ''
  if (run.registration_hold) return `<div class="actions"><button class="secondary" data-action="retry">${icon('RotateCcw')}Recheck registry</button></div>
    <p class="hint">Saving and rule proposals are blocked pending a registry check that resolves the discrepancy.</p>`
  if (run.answer?.disputed_facts) return ''
  if (run.status !== 'verified') return '<div class="actions"><button class="primary" data-action="retry">Retry lookup</button></div>'
  const saved = notes.some(n => n.run_id === run.run_id)
  const gap=run.rule_version==='v1' && run.answer.standard.decision!==run.answer.recommendation.decision
  return (gap?`<p class="hint"><strong>Next step</strong> · ${saved?'The case is closed. Review a team rule if other filings face the same gap.':'Save this filing decision separately. Consider testing a team rule for similar filings.'}</p>`:'')+`<div class="actions">
    ${saved ? `<div class="saved">${icon('BookmarkCheck',23)}<div><b>Recommendation saved to ${esc(run.claim_id)}</b>
    <small>Filing review closed. Team rule unchanged.</small></div></div>` :
    `<button class="primary" data-action="save">${icon('Bookmark')}Save recommendation</button>`}
    <button class="secondary" data-action="proposal">${icon('FileText')}Propose team rule</button>
    <button class="secondary" data-review="receipt">${icon('BookOpen')}View active rule</button>
    </div>
    ${saved ? '' : `<p class="hint">Saving closes the filing review for ${esc(run.claim_id)} only. The team rule stays unchanged.</p>`}`
}

function progress(run) {
  const events = run.events
  const plan = events.find(e=>e.kind==='plan')
  const steps = calls(run)
  if (!plan && !steps.length) return '<h2>Reading your request</h2>'
  if (steps[0]?.tool==='get_claim_status') return '<h2>Reading workspace memory</h2>'
  const claim = observed(run,'get_claim')
  const reg = observed(run,'get_registration')
  const docs = ['standard_policy','extension_policy','missing_records_policy'].map(k=>observed(run,k)?.id).filter(Boolean)
  const outage = reg?.status==='unavailable'
  const policies = docs.includes('W-01') && docs.includes('B-17') && (!outage || docs.includes('S-04'))
  const calculated = observed(run,'calculate_standard') && observed(run,'calculate_recommendation')
  const checks = events.filter(e => e.kind === 'verification')
  const heading = checks.length ? 'Rechecking the finding' : calculated ? 'Verifying the filing deadline' :
    claim && policies && claim.model==='X200' && !reg ? 'Checking the registration date' :
    steps.length ? 'Investigating '+esc(run.claim_id || 'the claim') : 'Reading your request'
  const row = (status, name, detail) => `<li class="${status}"><i>${status==='done'?icon('Check',15):''}</i>
    <span>${esc(name)}</span><small>${esc(detail)}</small></li>`
  const rows = []
  if (plan) {
    const stage = (name, done, detail) => rows.push(row(done?'done':'waiting',name,detail || 'Waiting'))
    stage('Look up claim '+(run.claim_id || ''),claim,claim && claim.model+' · '+claim.serial)
    stage('Find applicable policies',policies,docs.join(' · '))
    if (claim?.model==='X200') stage('Check registration',reg,reg && (outage?'Unavailable':
      reg.registered_on?'Day '+reg.days_after_purchase:'No registration'))
    stage('Calculate both filing windows',calculated,calculated && (calculated.deadline ? date(calculated.deadline) : 'Deadline unknown'))
  }
  const pending = steps.at(-1)
  const task = pending && !observed(run,pending.action) ? pending.purpose :
    !plan ? 'Read your question' : calculated && policies ? 'Verify the finding' : 'Review evidence and select the next check'
  rows.push(row('active',task,'In progress'))
  const adaptation=events.findLast(e=>e.kind==='plan_change')
  return `<h2>${heading}</h2><p class="reason">${esc(adaptation?.text || plan?.text || 'Relay is identifying the claim and the checks it needs.')}</p>
    <ol class="progress">${rows.join('')}</ol>`
}

export function turn(run, latest, notes, source) {
  const bubble = run.automatic && run.type==='discrepancy' ? '' :
    `<div class="bubble">${run.unchanged?"Recheck registry":esc(run.question)}</div>`
  const open = `<article data-run="${esc(run.run_id)}">${bubble}`
  if (!latest) {
    if (run.status==='claims') return open+`<div class="past"><b>Relay</b><button class="text-link" data-id="${esc(run.run_id)}">${esc(run.message)} · View snapshot</button></div></article>`
    const label = run.automatic && run.investigation ? run.claim_id+' is on hold. The registry has no entry. Checking linked records for '+observed(run,'get_claim').serial+'.' :
      run.identity_review ? 'Identity confirmed by '+run.identity_review.reviewer+' · '+run.identity_review.reason :
      run.historical ? "Historical check · Evidence changed" : run.answer?.summary || run.message
    return open+`<div class="past"><b>Relay</b><span>${esc(label)}</span></div></article>`
  }
  let body
  if (run.type==='knowledge' && run.status==='running') {
    const check=run.events.findLast(e=>e.kind==='plan_change')
    body=`<h2>${check?'Verifying the answer':'Reading workspace knowledge'}</h2>
      <p class="reason">${esc(check?.text || 'Checking approved policy and the operating guide.')}</p>`
  }
  else if (run.type==='knowledge' && run.status==='policy') body=knowledgeView(run)
  else if (run.type==='recall' && run.status==='explanation') body=recallView(run)
  else if (run.type==='reconciliation') body=reconciliation(run)
  else if (run.type==='correction_preview') body=run.historical ?
    '<h2>Historical correction request</h2><p>This case has changed. Open Claims to see its current status.</p>' :
    `<h2>Registry correction for ${esc(run.claim_id)}</h2><p class="reason">${esc(run.message)}</p>
    <div class="actions"><button class="primary" data-action="request-correction">Review correction request</button></div>`
  else if (run.status==='claims') {
    const snapshot=observed(run,'list_claims')
    body=`${run.work?`<div class="label">${run.operation==='brief_queue'?'Workspace summary · Read only':'Open filings'} · Team rule ${esc(run.rule_version)}</div>`:''}
      <h2>${snapshot.missing?'Saved filing statuses':esc(run.message)}</h2>
      ${run.retained?.length?`<p class="hint">Reused ${run.retained.length} unchanged reviews. No repeat filing checks.</p>`:''}
      ${handoffs(run)}
      ${planUpdates(run)}
      <div class="claim-meta">${traceLink(run)}<small>Snapshot · ${time(run.created)}</small></div>
      ${queueChanges(run)}
      ${run.work?`<details class="work-board"><summary>All claims (${snapshot.counts.all})</summary>${claimList(snapshot,true)}</details>`:claimList(snapshot,true,!run.comparison || run.comparison.preview)}`
  } else if (run.type==='claims' && run.status==='clarify') {
    body=`<h2>Claim review scope</h2><p class="reason">${esc(run.message)}</p>
      <button class="text-link" data-action="claims">${icon('FileText',18)}Browse claims</button>`
  } else if (run.type==='claims' && run.status==='running') {
    const count=calls(run).filter(c=>c.tool==='check_filing').length
    const check=run.events.findLast(e=>e.kind==='plan_change')
    body=`<h2>${check?'Updating the plan':count?'Reviewing customer notes':'Checking the claim queue'}</h2>
      ${planUpdates(run,true)}<p class="reason">${count?count+' filings checked against policy. Verifying the remaining decisions…':'Reading current review status…'}</p>`
  } else if (run.type==='check' && run.status!=='running') {
    const label = {restricted:'Choose a source',saved:'Saved evidence',registry:'Registry only',message:'Message only',order:'Purchase order only'}
    body = `<h2>${label[run.scope] || 'Evidence check'}</h2><p class="reason">${esc(run.message)}</p>
      <p class="hint">${calls(run).length} new lookup${calls(run).length===1?'':'s'} · Filing and team rule unchanged</p>${traceLink(run)}`
  } else if (run.identity_review) {
    body=`<h2>Identity review recorded</h2><p class="reason">${esc(run.identity_review.reviewer)} confirmed ${esc(run.identity_review.serial)}. ${esc(run.identity_review.reason)}</p>
      <button class="primary" data-action="recheck">Check filing again</button>`
  } else if (run.investigation || run.type==='discrepancy') body = adaptive(run,source)
  else if (run.status==='running') body = progress(run)
  else if (run.status==='explanation') body = `<h2>From the ${esc(run.claim_id)} investigation</h2>
    <p class="reason">${esc(run.message)}</p>
    <div class="info">${icon('BookOpen',16)}Earlier verified result · Team rule ${esc(run.rule_version)} · No new lookup</div>`
  else if (run.status==='clarify') body = `<h2>Which claim should I check?</h2>
    <p class="reason">${esc(run.message)}</p>
    <button class="text-link" data-action="claims" aria-haspopup="dialog">${icon('FileText',18)}Browse claims</button>
    ${calls(run).length?traceLink(run):''}
    ${observed(run,'get_claim')?'<p class="hint">Lookup stopped before calculating coverage.</p>':`<div class="info">${icon('LockKeyhole',15)}No customer records opened</div>`}`
  else if (run.status==='scenario' || run.status==='policy') body = `
    <h2>${run.status==='scenario'?'Scenario not evaluated':'Approved warranty terms'}</h2>
    ${run.message.split('\n\n').map(s=>`<p class="reason">${esc(s)}</p>`).join('')}
    <div class="evidence-links"><button class="text-link" data-action="policy">${icon('BookOpen')}View warranty sources</button></div>
    <div class="info">${icon('LockKeyhole',15)}No customer records opened</div>`
  else if (run.answer) {
    const handoff=run.handoff && !run.superseded && !notes.some(n=>n.run_id===run.run_id)
    body = (handoff?`<p class="dispute"><strong>Flagged for you</strong> · ${esc(run.handoff)}</p>`:'')+response(run)+actions(run,notes)
    if (run.handoff) body+='<button class="text-link return-case" data-action="filter-claims" data-scope="open">Back to open claims</button>'
  }
  else if (run.status==='unsupported') body = `<h2>${run.operation==='outside_scope'?'Warranty workspace':'I check one filing window at a time'}</h2><p class="reason">${esc(run.message)}</p>`
  else if (run.status==='proposal') body = `<h2>Review a team rule</h2>
    <p class="reason">${run.rule_version==='v2'?'The registration extension is already active.':esc(run.message)}</p>
    <div class="actions">${run.rule_version==='v2'?'<button class="secondary" data-review="receipt">View active rule</button>':
      source?.status==='verified' ? `<button class="primary" data-action="propose-from-case">Propose team rule from ${esc(source.claim_id)}</button>`:
      '<p>Enter a claim ID to start a verified investigation.</p>'}</div>`
  else body = `<h2>${run.status==='cancelled'?'Investigation stopped':'Unable to finish this check'}</h2>
    <p class="reason">${esc(run.message)}</p><div class="actions"><button class="secondary" data-action="retry">${icon('RotateCcw')}Retry</button>
    ${run.events.length ? traceLink(run) : ''}</div>`
  if (run.type!=='claims' && run.status!=='running') body+=planUpdates(run)
  const issues=run.open_issues
  if (run.type==='discrepancy' && !run.historical && (issues?.filed_on || issues?.purchased_on || issues?.model)) {
    body+=`<section class="dispute"><strong>Claim details also disputed</strong>
      <p>Registration evidence alone cannot resolve this claim. Check the filing again to review the disputed details.</p>
      <button class="text-link" data-action="recheck">Check filing again</button></section>`
  }
  if (run.answer?.disputed_facts) {
    for (const [field,fact] of Object.entries(run.answer.disputed_facts)) {
      const review=run.fact_reviews?.find(r=>r.field===field)
      const current=issues?.[field]?.report===fact.report && !run.historical
      const recorded=field==='model'?fact.recorded:date(fact.recorded)
      body+=`<section class="dispute"><strong>${esc(fact.label)} disputed · On file ${esc(recorded)}</strong>
        <p>Reported by the reviewer · “${esc(fact.report)}”</p>
        ${review?`<p>${esc(review.reviewer)} confirmed the record. ${esc(review.reason)}</p>`:
          current?`<p>${esc(fact.instruction)}</p><button class="text-link" data-action="review-fact" data-field="${esc(field)}">Review ${esc(fact.label.toLowerCase())}</button>`:
          '<p>This review is out of date. Check the claim again.</p>'}</section>`
    }
    body+='<p class="hint">Saving and team rule changes require a fresh check after all disputes are resolved.</p>'
    if (run.fact_reviews?.length) body+='<button class="secondary" data-action="recheck">Check filing again</button>'
  }
  const dates=issues?.registration?.acceptances
  if (!run.historical && issues?.registration && !(run.investigation && dates) && (issues.identity || dates && !run.advice)) {
    body+=`<section class="dispute"><strong>Registration review still open</strong>
      <p>${dates?acceptedRecords(dates,issues.registration.registry.serial):'The registration report still conflicts with the registry.'}</p>
      <p>Registration operations must reconcile this evidence. Confirming identity alone cannot release the filing.</p></section>`
  }
  if (issues?.identity && !run.identity_review && !run.historical && run.type!=='check') {
    body+=`<div class="actions"><button class="secondary" data-action="review-identity">Review printer identity</button></div>
      <p class="hint">Identity review open. Confirm the serial for ${esc(run.claim_id)}.</p>`
  }
  if (source && run.type!=='discrepancy') body+=`<button class="text-link return-case" data-id="${esc(source.run_id)}">${icon('ArrowLeft')}Return to ${esc(source.claim_id)}</button>`
  const check = run.status==='verified' && !run.superseded ? `<span class="verified-label">${icon('CircleCheck',16)}Calculation verified</span>` : ''
  const id=run.run_id || run.attempt_id
  const meta=id && (run.type==='discrepancy'||run.investigation) ?
    `<small class="investigation-id">${run.investigation?'Filing check':'Investigation'}　/　${esc(id.slice(0,8))}</small>` : ''
  return open+`<div class="reply"><div class="reply-author">${agent}${check}${meta}</div>${body}</div></article>`
}
