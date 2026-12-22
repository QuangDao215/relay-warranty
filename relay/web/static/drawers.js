import {calls, esc, icon, observed, time, date} from './views.js'

const pretty = obj => esc(JSON.stringify(obj,null,2))
const rows = events => events.map(e=>`<pre>${pretty(e)}</pre>`).join('')
const duration = ms => ms==null?'Duration unavailable':ms<1000?ms+' ms':(ms/1000).toFixed(1)+' s'
const outcomes = {
  claims:'Claim overview', verified:'Verified', needs_review:'Needs review', clarify:'Clarification', timeout:'Timed out',
  cancelled:'Stopped', incomplete:'Incomplete', unsupported:'Out of scope',
  policy:'Policy lookup', scenario:'Scenario declined', proposal:'Rule guidance', explanation:'Explanation'
}

function comparison(run) {
  if (!run.answer) return ''
  const {standard,recommendation,active_result}=run.answer
  const describe = r=>esc(r.decision.replaceAll('_',' '))+(r.deadline?' · '+date(r.deadline):' · Deadline unknown')
  const captures = run.rule_version==='v2'
    ? [['Standard v1',standard],['Automatic v2',active_result]]
    : [['Automatic v1',standard],['Investigation',recommendation]]
  return `<dl class="basis">${captures.map(([label,result])=>
    `<div><dt>${label}</dt><dd>${describe(result)}</dd></div>`).join('')}</dl>`
}

function summary(r) {
  if (!r) return 'No result returned'
  if (Array.isArray(r)) return r.map(item=>item.id).join(', ') || 'No records returned'
  if (r.status==='confirmed' && r.record) return r.submission+' · Operations confirmed '+r.serial+' on '+date(r.record.registered_on)
  if (r.status==='declined') return 'Correction declined · '+r.reason
  if (r.summary) return r.summary
  if (r.version && 'rule' in r) return 'Active '+r.version+(r.change_id?' · '+r.change_id:'')
  if (r.automatic?.status==='workspace') return Object.keys(r).length+' reference entries · Policy, operating guide and workspace configuration'
  if (Object.values(r)[0]?.section) return Object.values(r).map(doc=>doc.id+' §'+doc.section).join(' · ')
  if (r.ids) return r.ids.length+' selected'
  if (r.changes) return r.changes.length+' status changes · '+r.unchanged+' unchanged'
  if (r.trace) return r.reason || 'Verified · '+r.finding.source+' · '+date(r.finding.deadline)
  if (Object.values(r)[0]?.classification) return Object.keys(r).length+' filings routed'
  if (r.counts && r.rows) return r.rows.length+' matched · '+r.counts.all+' claims in the workspace'
  if (r.model) return `${r.model} · ${r.serial} · Filed ${date(r.filed_on)}`
  if (r.title) return `${r.id} §${r.section} · ${r.title}`
  if (r.lines) return r.id+' · '+r.lines.length+' order lines'
  if (r.role) return r.id+' · '+r.role
  if (r.registered_on && r.days_after_purchase==null) return date(r.registered_on)
  if (r.registered_on) return `${date(r.registered_on)} · Day ${r.days_after_purchase}`
  if (r.status) return r.status === 'unavailable' ? 'Registry unavailable' : 'No registration confirmed'
  return r.deadline ? `${r.term_months} months from purchase · Ends ${date(r.deadline)}` : 'Deadline unconfirmed'
}

export function investigation(run) {
  const log = run.events.filter(e=>['call','verification','revision','tool_error','dispute','plan_change','source_check'].includes(e.kind))
  const entries = log.map(e=>{
    const result = observed(run,e.action)
    const failed = e.errors?.length || e.kind==='tool_error' || e.kind==='revision' || (e.kind==='call' && !result)
    let title, detail
    if (e.kind==='call') {
      title = e.tool+'('+Object.values(e.arguments).join(', ')+')'
      detail = e.purpose+' · '+summary(result)
    } else if (e.kind==='plan_change') {
      title='Plan updated'
      detail=e.text
    } else if (e.kind==='source_check') {
      title='Source check'
      detail=(e.support==='supported'?'The model found support for the answer in ':'Answer withheld after checking ')+e.citations.join(' · ')
    } else if (e.kind==='dispute') {
      title='Evidence requires human review'
      detail=e.message
    } else if (e.kind==='verification') {
      title = 'verify_decision('+run.claim_id+')'
      detail = failed ? e.errors.join(' ') : 'The calculation matches the recorded inputs. Disputes are checked separately.'
    } else {
      title = e.kind==='revision' ? 'Revision requested' : 'Tool failed'
      detail = e.issues?.join(' ') || e.error
    }
    const warning=failed || e.kind==='dispute' || (e.kind==='source_check' && e.support!=='supported')
    return `<details class="entry"><summary><i class="${warning?'error':''}">${icon(warning?'CircleAlert':'Check',14)}</i>
       <span><code>${esc(title)}</code><small>${esc(detail)}</small></span>${icon('ChevronDown',16)}</summary>
       ${rows(result ? [e,result]:[e])}</details>`
  })
  const revisions=log.filter(e=>e.kind==='revision').length
  return `<div class="run-context">
    <strong>${outcomes[run.status]}${revisions && run.answer?' after revision':''}</strong>
    <small>${esc(run.model || 'Model unavailable')} · ${duration(run.elapsed_ms)}</small></div>
    ${run.constraints?`<h3>Operator limits</h3>
      <p>${esc(run.constraints.message_id || run.constraints.scope)} · ${calls(run).length} of ${esc(run.constraints.max_reads)} reads used</p>
      <p class="muted">${run.completion?.verified?'Answered within the selected scope':'No verified answer in this scope'}</p>`:''}
    ${run.evidence_used?.submissions?`<p>Counted submissions · ${esc(run.evidence_used.submissions.join(', '))}</p>`:''}
    ${!run.answer?`<p>${esc(run.message)}</p>`:''}
    ${run.retry_of?`<button class="text-link previous" data-id="${esc(run.retry_of)}">Open previous attempt ${icon('ChevronRight',16)}</button>`:''}
    ${run.planner?`<h3>Request interpretation</h3><p>${esc(run.operation.replaceAll('_',' '))} · ${esc((run.interpretation?.scope || run.scope).replaceAll('_',' '))} · Team rule ${esc(run.rule_version)}</p><small>${esc(run.planner)}</small>`:''}
    <h3>Tool calls <span class="count">${calls(run).length}</span></h3>
    <p class="muted">Verification and review steps appear in sequence and don’t count as tool calls.</p>
    <div class="entries">${entries.join('')}</div>
    <section><h3>${['recall','knowledge'].includes(run.type)?'Lookup plan':'Initial investigation plan'}</h3><p>${esc(run.events.find(e=>e.kind==='plan')?.text || 'No plan returned.')}</p>
    </section>
    <section><h3>Memory used</h3><p>Team rule ${esc(run.rule_version || 'v1')} · ${esc(run.resolved_question || run.question)}</p>
    ${comparison(run)}
    ${run.active_rule?.change_id ? `<button class="text-link" data-review="receipt">View change ${esc(run.active_rule.change_id)}</button>`:''}
    <p class="info">${icon('LockKeyhole',15)}${run.correction_receipt?'Demo registry corrected and filing closed. Team policy unchanged.':
      run.resolutions?'Filing reviews updated. Team policy unchanged.':'The investigation itself made no changes.'}</p></section>`
}

export function sources(policies,run,active) {
  const show = (id, label) => {
    const clause = policies[id]
    return `<section><h3 class="label">${label}</h3><h2>${esc(clause.title)}</h2>
      <p>${esc(clause.text)}</p><p class="muted">${id} §${esc(clause.section)}</p></section>`
  }
  const current=active.version==='v2'
  return show('W-01',current?'Standard warranty　/　W-01':'Active team rule　/　v1')+
    show('B-17',current?'Active team rule　/　v2':'Approved bulletin　/　B-17 §3')+
    (active.seeded ? '<p>Already active at the start of this rehearsal.</p>' : current ? `<button class="text-link" data-review="receipt">View change ${esc(active.change_id)} ${icon('ChevronRight')}</button>` :
    run?.answer?.recommendation.source==='B-17' ? `<div class="saved">${icon('Info')}This extension is missing from v1. Relay consulted the bulletin for ${esc(run.claim_id)}.</div>`:'')+
    show('S-04','Incomplete records　/　S-04 §1')
}

export function history(items) {
  if (!items.length) return '<p>No investigations yet. Ask a question to get started.</p>'
  const groups = [
    ['all','All',()=>true],
    ['verified','Verified',r=>r.status==='verified'],
    ['review','Needs review',r=>r.status==='needs_review'],
    ['interrupted','Interrupted',r=>['timeout','incomplete','cancelled'].includes(r.status)],
    ['errors','Tool errors',r=>r.tool_errors>0],
    ['revised','Revised',r=>r.revisions>0],
    ['retry','Retries',r=>Boolean(r.retry_of)]
  ]
  function stats(rows) {
    const sorted=rows.filter(r=>r.calls>0).map(r=>r.elapsed_ms).sort((a,b)=>a-b)
    if(!sorted.length) return '0 tool calls · No investigations with tool calls'
    const middle=Math.floor(sorted.length/2)
    const median=sorted.length%2?sorted[middle]:Math.round((sorted[middle-1]+sorted[middle])/2)
    const callsTotal=rows.reduce((sum,r)=>sum+r.calls,0)
    return `${callsTotal} tool ${callsTotal===1?'call':'calls'} · Median ${duration(median)} for ${sorted.length} ${sorted.length===1?'run':'runs'} with tools`
  }
  const filters=groups.map(([key,label,accept])=>{
    const rows=items.filter(accept)
    return rows.length?`<button data-filter="${key}" data-summary="${stats(rows)}" aria-pressed="${key==='all'}">${label} <b>${rows.length}</b></button>`:''
  }).join('')
  return `<div class="history-summary">${stats(items)}</div>
    <div class="run-filters" role="group" aria-label="Filter runs">${filters}</div>`+
    items.map(r=>{
      const labels=groups.filter(([,,accept])=>accept(r)).map(([key])=>key)
      const details=[r.rule_version,r.model,duration(r.elapsed_ms),r.calls+' call'+(r.calls===1?'':'s')]
      if(r.type==='discrepancy') details.unshift('Investigation · Linked to '+r.parent.slice(0,8))
      if(r.type==='recall') details.unshift('Workspace memory')
      if(r.type==='knowledge') details.unshift('Workspace knowledge')
      if(r.tool_errors) details.push(r.tool_errors+' tool error'+(r.tool_errors===1?'':'s'))
      if(r.revisions) details.push('Revised')
      if(r.retry_of) details.push('Retry')
      if(r.verification==='failed') details.push('Verification failed')
      return `<button class="history-item" data-id="${esc(r.id)}" data-groups="${labels.join(' ')}">
        <span><span class="run-line"><b>${esc(r.claim_id || (r.type==='claims'?'Claims':'Question'))}</b>
        <span class="outcome ${r.status}">${r.status==='verified'?(r.type==='reconciliation'?'Closed by Relay':'Calculation verified'):outcomes[r.status]}</span><small>${time(r.created)}</small></span>
        ${esc(r.question)}<small>${esc(details.join(' · '))}</small></span>${icon('ChevronRight')}</button>`
    }).join('')
}

export function savedNotes(notes) {
  return notes.map(n=>`<section><h3>${time(n.created)} · ${esc(n.author)}</h3>
    <p>${esc(n.finding.summary)}</p><p class="muted">Team rule ${esc(n.rule_version)} · ${esc(n.finding.citations.join(', '))}</p>
    <button class="text-link" data-id="${esc(n.run_id)}">Open original investigation ${icon('ChevronRight',16)}</button></section>`).join('')
}

export function claimQuestion(row) {
  return `<div class="claim-focus">
    <span class="claim-badge needs_review">Needs review</span>
    <h3>Why Relay paused</h3>
    <p>${esc(row.reason)}</p>
    ${row.sources?.length?`<p class="muted">Records checked · ${row.sources.map(esc).join(' · ')}</p>`:''}
    <div class="customer-quote"><strong>Customer note</strong><p>“${esc(row.customer_note)}”</p></div>
    <label for="claim-question">Optional question</label>
    <textarea id="claim-question" rows="3" maxlength="1490" placeholder="Leave blank to investigate ${esc(row.claim_id)} or ask a specific question…"></textarea>
    <small id="claim-warning" role="alert"></small>
    <div class="question-options">
      ${["What’s wrong with this claim?", "Why couldn’t you resolve this claim?"]
        .map(q=>`<button data-action="suggest-claim">${q}</button>`).join('')}
    </div>
  </div>`
}

export function resolution(record) {
  const {finding:f, trace, owner}=record
  const evidence=Object.fromEntries(trace.map(step=>[step.action,step.result]))
  const claim=evidence.get_claim, reg=evidence.get_registration
  const within=f.decision==='within_term'
  const auto=owner==='Relay'
  const delta=Math.round((Date.parse(claim.filed_on)-Date.parse(f.deadline))/86400000)
  const when=delta===0?'on the deadline':Math.abs(delta)+' day'+(Math.abs(delta)===1?'':'s')+(delta>0?' after':' before')+' the deadline'
  const term=trace.find(step=>step.tool==='read_policy' && step.result.id===f.source).result
  const registration=!reg ? `The X200 extension does not apply to this ${esc(claim.model)}. No registry lookup was needed.` :
    reg.status==='unavailable' ? 'The registry was unavailable.' :
    !reg.registered_on ? 'The registry confirmed no registration for this serial number.' :
    `Registered on ${date(reg.registered_on)}, day ${esc(reg.days_after_purchase)} after purchase. This ${reg.days_after_purchase<=30?'met':'missed'} the 30-day cutoff.`
  return `<div class="claim-focus">
    <div class="run-context"><span class="claim-badge closed">Closed by ${esc(owner)}</span><small>${time(record.closed)}</small></div>
    <h2>${within?'Filed within the warranty term':'Filed outside the warranty term'}</h2>
    <p>Filed on ${date(claim.filed_on)}, ${f.deadline?when:'with the same outcome under both possible terms'}.</p>
    <dl class="basis">${[['Purchased',date(claim.purchased_on)],['Applicable term',f.term_months?f.term_months+' months':'Unconfirmed'],
      ['Filing deadline',f.deadline?date(f.deadline):'Unknown'],['Policy',term.id+' §'+term.section+' · '+term.title]]
      .map(([name,value])=>`<div><dt>${name}</dt><dd>${esc(value)}</dd></div>`).join('')}</dl>
    <h3>How ${esc(owner)} reached this decision</h3>
    <ol class="closure-steps">
      <li>${registration}</li>
      ${record.correction_receipt?`<li>Mina requested a registry correction. Simulated registration operations confirmed submission ${esc(record.correction_receipt.submission)} for ${esc(reg.serial)}.</li>
        <li>Relay checked the corrected registration and verified the filing deadline under approved policy before closing the review.</li>`:
        auto?'<li>Relay verified the filing calculation. The active rule and approved policy agreed on the filing outcome.</li><li>The model classified the customer note as routine. No unresolved dispute blocked closure.</li>':
        '<li>Mina saved the verified recommendation for this claim.</li>'}
    </ol>
    <div class="record-meta">Team rule ${esc(record.rule_version)} · ${esc(record.model)} · Run ${esc(record.run_id.slice(0,8))}</div>
    <details class="claim-proof"><summary>${icon('ListTree',18)}Recorded tool calls (${trace.length})${icon('ChevronDown',16)}</summary>
      <div class="entries">${trace.map(step=>`<details class="entry">
        <summary><i>${icon('Check',14)}</i><span><code>${esc(step.tool)}(${esc(Object.values(step.arguments).join(', '))})</code>
        <small>${esc(summary(step.result))}</small></span>${icon('ChevronDown',16)}</summary>
        ${rows([step])}</details>`).join('')}</div>
    </details>
    <div class="customer-quote"><strong>Customer note</strong><p>“${esc(claim.customer_note)}”</p></div>
    ${record.correction_receipt?`<button class="text-link" data-id="${esc(record.run_id)}">${icon('FileText',16)}View correction receipt</button>`:''}
    ${record.previous_run?`<button class="text-link" data-id="${esc(record.previous_run)}">${icon('History',16)}View previous review</button>`:''}
    <small>Original filing review only. No repair authorization.</small>
  </div>`
}
