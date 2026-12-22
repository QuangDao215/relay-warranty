import {agent, date, esc, icon, time} from './views.js'

const verdict = {outside_term:'Outside term',within_term:'Within term',needs_review:'Needs review'}
const effects = {corrected:'Corrected',regression:'New error',deadline_only:'Deadline only',unchanged:'Unchanged',still_wrong:'Still wrong'}
const ids = rows => rows.map(r=>r.claim_id)
const list = items => new Intl.ListFormat('en').format(items)
const matching = (rows,effect) => rows.filter(r=>r.effect===effect)
const count = (n,s) => n+' '+s+(n===1?'':'s')
const link = (action,s,arrow='') => `<button class="text-link" data-review="${action}">${s}${arrow ? icon(arrow,18):''}</button>`
const button = (action,s,i='ArrowRight',style='primary') => `<button class="${style}" data-review="${action}">${icon(i)}${s}</button>`
const tag = (s,ok) => `<span class="tag ${ok?'good':'bad'}">${icon(ok?'CircleCheck':'CircleAlert',17)}${s}</span>`
const back = (s,action='back') => `<button class="text-link" data-review="${action}">${icon('ArrowLeft',19)}${esc(s)}</button>`
const top = (label,action) => `<div class="review-nav">${back(label,action)}
  <span>${icon('BookOpen',18)} Team rule v1 active</span></div>`
const railHeading = model => `<div class="printer-heading">
  <div><div class="label">Warranty term</div><h2>${esc(model)} printers</h2></div>
  <img src="/static/assets/printer-small.png" alt=""></div>`

export function draftBody(text,editing,demo) {
  return `<section><h3 class="label">Current rule　/　v1</h3><h2>12 months for X100 and X200 printers</h2></section>
   <section><h2><label for="draft">What should change?</label></h2>
    <p>Include the model, total months, start date and any registration cutoff. Relay tests one extension against 12 past claims.</p>
    ${editing?'<p>Testing a new draft replaces the previous results. Cancel to keep them.</p>':''}
    <div id="draft-warning" role="alert"></div>
    <textarea id="draft" rows="5" maxlength="1500" required>${esc(text)}</textarea>
    <details class="builder"><summary>Build a draft from fields</summary>
      <form id="build-rule">
        <label>Printer model<select name="model"><option>X200</option><option>X100</option></select></label>
        <label>Total months<input type="number" name="months" min="13" max="999" required value="24"></label>
        <label>Start date<select name="basis"><option value="purchase">Purchase</option><option value="registration">Registration</option></select></label>
        <label>Register by day<input type="number" name="cutoff" min="0" max="9999" value="30" placeholder="No cutoff"></label>
        <small>Leave the cutoff empty for all printers of this model. Registration starts require a cutoff.</small>
        <button class="secondary" type="submit">Replace draft with these fields</button>
      </form>
    </details>
    ${demo?link('example','Use rehearsal example') : ''}
    <p class="muted">B-17 §3 gives X200 printers 24 months from purchase if registered by day 30, inclusive.</p>
    ${link('template','Replace with B-17 wording')}
   </section><p class="draft-note muted">Team rule v1 stays active until you review the results and approve a change.</p>`
}
export const draftActions = button('test','Preview impact','ListTree') + link('cancel-edit','Cancel')

export function testing(claimId,text,progress) {
  const {total=12,checked=0,issues,description,rule} = progress
  const step = (done,title,hint,warning=false) => `<li>
    <i class="${warning?'bad':done?'good':'working'}">${icon(warning?'CircleAlert':done?'Check':'Clock3',22)}</i>
    <div><h3>${title}</h3><p>${esc(hint)}</p></div></li>`
  return `<div class="review-main">${top(claimId,'stop')}
    <h1>Testing your proposal</h1><p class="lead">Relay is comparing your draft with the approved policy and past claims.</p>
    <ol class="testing">
      ${step(rule, rule?'Read the proposed change':'Reading the proposed change',description || 'Identifying the model, registration condition and warranty term.')}
      ${step(issues, issues?.length?'Found a conflict with B-17 §3':'Check against B-17 §3',issues?.length?issues.join(' '):issues?'The condition matches the bulletin.':'Waiting for the proposed rule.',issues?.length)}
      ${step(checked===total,'Replay past claims',rule?`${checked} of ${total} checked against expected decisions`:'Waiting for the policy check.')}
    </ol><div class="test-actions"><progress max="${total}" value="${checked}"></progress>
    <p class="info">${icon('LockKeyhole',16)} Preview only. No claim records or team rules will change.</p>
    ${button('stop','Stop test','X','secondary')}</div></div>
    <aside class="review-aside">${railHeading(rule?.model || 'Label')}
    <p class="label">Your draft　/　Testing</p><h3 class="rule-text">${esc(text)}</h3>
    <div class="review-source">${icon('BookOpen',19)} B-17 §3　/　Approved policy</div>
    <p>“X200 printers registered within 30 calendar days of purchase receive 24 calendar months of coverage from purchase.”</p></aside>`
}

function matrix(preview) {
  const {report:{rows},prior,draft} = preview
  const cell = (ok,fixed) => `<span class="tile ${fixed?'fixed':ok?'good':'bad'}">${icon(ok?'Check':'X',18)}</span>`
  function line(label,records,field) {
    let score=0
    const cells=records.map(r=>{
      const ok=r[field].decision===r.expected
      if(ok) score++
      const fixed=ok && field==='proposed' && r.baseline.decision!==r.expected
      return `<td aria-label="${r.claim_id} ${fixed?'corrected':ok?'correct':'wrong'}">${cell(ok,fixed)}</td>`
    })
    return `<tr><th scope="row">${label}</th>${cells.join('')}<td>${score} / ${records.length}</td></tr>`
  }
  return `<div class="matrix-wrap" tabindex="0" role="region" aria-label="Decisions by claim">
    <table class="matrix"><thead><tr><th class="label">Rule</th>${rows.map(r=>`<th>${r.claim_id}</th>`).join('')}<th class="label">Correct</th></tr></thead>
    <tbody>${line('Current v1',rows,'baseline')}${prior?line('Draft '+prior.draft,prior.rows,'proposed'):''}${line('Draft '+draft,rows,'proposed')}</tbody></table></div>
    <p class="scroll-hint">Scroll sideways to see all 12 claims →</p>
    <div class="legend">${cell(true,false)}Match ${cell(true,true)}Fixed decision ${cell(false,false)}Wrong <span>Decisions only</span></div>`
}

function rail(preview) {
  const {report:r,draft,text,suggestion} = preview
  const ready = r.eligible
  const checks = ['Matches bulletin B-17 §3', 'All '+r.rows.length+' expected decisions match','No new errors compared with v1']
  return `<aside class="review-aside">${railHeading(r.rule.model)}
    <p class="label">Draft ${draft}　/　Original wording</p>
    <p class="original-text">“${esc(text)}”</p>
    <p class="label">Tested interpretation</p>
    <h3 class="rule-text">${esc(r.description)}</h3>
    ${r.rule.registration_days==null?'':`<p class="cutoff-reading">Day ${r.rule.registration_days} qualifies. Day ${r.rule.registration_days+1} does not.</p>`}
    ${ready?`
      <section class="checks">${agent}${checks.map(s=>`<p>${icon('Check',19)}${s}</p>`).join('')}</section>` :
    `<div class="conflict"><b>${icon('BookOpen',18)}${r.issues.length?'Policy conflict · B-17 §3':'Replay incomplete or incorrect'}</b>
      <p>${esc(r.issues.join(' ') || 'The proposed decisions do not match all expected results.')}</p></div>
      <div class="suggestion">${agent}<p>${esc(suggestion || 'Check the affected records before proposing another change.')}</p></div>`}
    <div class="rail-actions">
      ${ready?`<p class="info">${icon('LockKeyhole',16)}Only you can activate this rule.</p>${button('confirm','Review activation')}`:
        suggestion?button('revise','Test revised rule','ListTree'):''}
      <div>${link('edit','Edit draft')}${link('discard','Discard')}</div>
    </div></aside>`
}

function impact(rows) {
  const groups = [
    ['corrected','CircleCheck','decision','corrected','Outside term becomes within term.'],
    ['deadline_only','CalendarDays','deadline','extended','The filing deadlines move, but the decisions stay the same.'],
    ['unchanged','Check','claim','unchanged','Same decisions and deadlines.']
  ]
  return groups.map(([type,i,noun,change,hint])=>{
    const subset=matching(rows,type)
    if (!subset.length) return ''
    return `<div class="impact-row"><b>${icon(i,19)}${count(subset.length,noun)} ${change}</b>
      <div>${type==='unchanged'?'':list(ids(subset))}<p>${hint}</p></div></div>`
  }).join('')
}

function errors(rows,wrong,draft) {
  const reg = r => r.day===null?'No registration':'Registered on day '+r.day
  const subtitle = r => r.day===null?'Confirmed by the registry':r.day===31?'One day past the cutoff':r.claim.model+' printer'
  return wrong.map(r=>`<div class="error-row">
      <b>${icon('CircleAlert',21)}${r.claim_id}</b>
      <div>${reg(r)}<small>${subtitle(r)}</small></div>
      <div>${verdict[r.baseline.decision]}<small>Current v1</small></div>
      ${icon('ArrowRight',18)}
      <div>${verdict[r.proposed.decision]}<small>Draft ${draft}</small></div>
    </div>`).join('') +
    `<div class="corrected">Corrected by draft ${draft} <span>${list(ids(matching(rows,'corrected'))) || 'None'}</span></div>`
}

const deadlineMismatch = row => row.proposed.deadline !== row.policy_deadline

export function results(preview) {
  const {claim_id,draft,report:{rows,eligible,issues,matches}} = preview
  const wrong=matching(rows,'regression')
  const mismatches=rows.filter(deadlineMismatch)
  const fixed=matching(rows,'corrected').length
  const n=wrong.length
  const title = eligible?'All 12 decisions match': n===2?'Two new errors block approval':
    n?count(n,'new error')+(n===1?' blocks':' block')+' approval':'Approval is blocked'
  const subtitle = eligible ? `Draft ${draft} corrects ${fixed} decisions and keeps the other ${rows.length-fixed} unchanged.` :
    n?`Draft ${draft} fixes ${fixed} claims but introduces errors on ${list(ids(wrong))}.` :
    `${matches} of ${rows.length} decisions match. ${issues.length?'The proposed rule conflicts with the approved bulletin.':'Check the remaining errors.'}`
  return `<div class="review-main">${top(claim_id)}
    <div class="review-heading"><h1>${title}</h1>${tag(eligible?'Ready for review':'Needs changes',eligible)}</div>
    <p class="lead">${esc(subtitle)}${mismatches.length ? ' Deadlines differ from policy for '+list(ids(mismatches))+'.':''}</p>
    ${matrix(preview)}
    <div class="impact-heading"><h2>${eligible?'What changes from v1':n?'New errors':'Review the differences'}</h2>
    ${wrong.some(r=>r.claim_id==='C104')?link('boundary','Compare day 30 and day 31','ArrowRight'):link('all','View all 12 claims','ArrowRight')}</div>
    ${eligible?impact(rows):n?errors(rows,wrong,draft):`<p class="lead">${esc(issues.join(' ') || 'The replay exposed unresolved errors.')}</p>`}
    <div class="review-extra">${wrong.some(r=>r.claim_id==='C104')?link('all','View all 12 claims','ArrowRight'):''}
      ${link('details','Review test details','ChevronRight')}</div>
    </div>${rail(preview)}`
}

export function boundary(preview) {
  const pair=['C102','C104'].map(id=>preview.report.rows.find(r=>r.claim_id===id))
  const fields=[
    ['Claim',r=>r.claim_id],
    ['Registered',r=>date(r.registration.registered_on)],
    ['Policy deadline',r=>date(r.policy_deadline)],
    ['Expected decision',r=>verdict[r.expected]],
    ['Draft '+preview.draft,r=>verdict[r.proposed.decision]+(r.proposed.decision===r.expected?' ✓':' ✕')]
  ]
  return `<div class="review-main boundary">${top('Back to draft '+preview.draft,'results')}
    <h1>One day changes the outcome</h1>
    <p class="lead">Both X200 printers were purchased on ${date(pair[0].claim.purchased_on)}. Both claims were filed on ${date(pair[0].claim.filed_on)}. Only the registration dates differ.</p>
    <section class="cutoff"><div><b>Registration cutoff</b><small>Purchase is day 0</small></div>
    <div class="cutoff-axis">${[28,29,30,31,32].map(day=>`<div><strong>${pair.find(r=>r.day===day)?.claim_id||''}</strong><i></i>Day ${day}</div>`).join('')}</div></section>
    <table class="compare"><tbody>${fields.map(([s,fn])=>`<tr><th>${s}</th>${pair.map(r=>`<td>${fn(r)}</td>`).join('')}</tr>`).join('')}</tbody></table>
    <p class="cutoff-hint">C104 keeps the standard 12 months because day 31 falls outside the window.</p>
  </div>${rail(preview)}`
}

export function allClaims(preview) {
  const {report:r,draft} = preview
  const headers = ['Claim','Model','Registration','v1 decision','Draft '+draft,'Expected','New deadline','Effect']
  return `<section class="review-main all-claims">${back('Back to draft '+draft,'results')}
    <div class="review-heading"><h1>All 12 claims</h1>${tag(r.eligible?'Ready for review':'Approval blocked',r.eligible)}
      ${r.eligible?button('confirm','Review activation'):''}</div>
    <p class="lead">Draft ${draft} · ${r.matches}/${r.rows.length} decisions match. ${esc(r.issues.join(' '))}</p>
    <table class="records"><thead><tr>${headers.map(s=>`<th>${s}</th>`).join('')}</tr></thead>
      <tbody>${r.rows.map(row=>{
        const {claim_id,claim,day,proposed,expected,effect,baseline}=row
        const mismatch=deadlineMismatch(row)
        const deadline=proposed.deadline?date(proposed.deadline):'Unknown'
        const dates=mismatch?`<span>Draft ${deadline}<br>Policy ${row.policy_deadline?date(row.policy_deadline):'Unknown'}</span>`:deadline
        const columns=[claim_id,claim.model,day===null?'None confirmed':'Day '+day,verdict[baseline.decision],
          verdict[proposed.decision]+icon(proposed.decision===expected?'Check':'X',17),
          verdict[expected],dates,mismatch?(effect==='regression'?'New error · ':'')+'Deadline mismatch':effects[effect]]
        return `<tr class="${mismatch?'mismatch':effect}">${columns.map((item,i)=>`<td data-label="${headers[i]}">${item}</td>`).join('')}</tr>`
      }).join('')}</tbody></table>
      ${r.eligible?`<p class="info">${icon('Info',18)} C107 still missed its deadline by one day. C111 was already within the original 12 months.</p>`:''}
  </section>`
}

export function details(preview) {
  const {report:r,prior}=preview
  return `<section><h3>Your wording</h3><p>${esc(preview.text)}</p>
    <h3>Interpreted condition</h3><p>${esc(r.description)}</p><small>${esc(preview.interpreter)}</small>
    <pre>${esc(JSON.stringify(r.rule,null,2))}</pre></section>
    <section><h3>Bulletin B-17 §3</h3><p>${esc(r.sources['B-17'].text)}</p>
    <p>${esc(r.issues.join(' ') || 'The proposed fields match the bulletin.')}</p></section>
    <section><h3>Replay against v1</h3><p>${r.matches} of ${r.rows.length} expected decisions match. Fresh claims C201–C203 were excluded.</p>
    <p>${r.eligible?'Ready for human review.':'Approval is blocked.'}</p></section>
    ${prior?`<section><h3>Earlier proposal</h3><p>${esc(prior.text)}</p></section>`:''}`
}

export function confirmBody(preview) {
  return `<p>Future warranty checks will use this rule across the team.</p>
    <p class="original-text"><b>Draft ${preview.draft}</b> · “${esc(preview.text)}”</p>
    <div class="condition"><h3>X200 registration extension</h3><p>${esc(preview.report.description)} Day 30 qualifies.</p></div>
    <div class="checkline">${icon('BookOpen')} Matches B-17 §3</div>
    <div class="checkline">${icon('CircleCheck')} Draft ${preview.draft} matched 12 of 12 expected decisions.</div>
    <p class="scope">Past decisions and any notes on ${preview.claim_id} stay unchanged. No customer will be contacted.</p>`
}
export const confirmActions = button('activate','Activate team rule v2','Check')+link('cancel-confirm','Go back')
export const staleActions = button('rerun','Run tests again','RotateCcw')+link('back','Back to case')

export function conflict(active,preview) {
  return `<section class="review-main all-claims">${tag('Approval conflict',false)}
    <h1>Your ${esc(preview.claim_id)} draft was not applied</h1>
    <p class="lead">Another review activated team rule v2 from ${esc(active.origin)}. Only that change is active.</p>
    <div class="receipt-actions">${button('receipt','View active receipt')}${link('back','Back to workspace')}</div></section>`
}

export function receipt(active,hasNote=false) {
  const fields = [['Change',active.change_id],['Approved by',active.approved_by],['Source','B-17 §3'],
      ['Draft '+active.draft,active.matches+' of '+active.total+' correct'],['Origin',active.origin]]
  return `<div class="review-main receipt">
    ${tag('Active',true)}
    <h1>Team rule v2 is active</h1>
    <p class="lead">Relay will apply the registration extension to future warranty checks. You can verify it in a new conversation.</p>
    <div class="condition">${icon('BookOpen',23)}<div><h3>X200 registration extension</h3>
      <p>${esc(active.description)}</p></div></div>
    <h2>Historical replay results</h2>
    <p>V2 corrected the filing outcome for ${list(active.corrected)} in testing. Activation left the saved decisions unchanged.</p>
    ${hasNote?`<p class="checkline">${icon('BookmarkCheck')}Your saved recommendation is still on ${esc(active.origin)}.</p>`:''}
    <p class="hint">Next, check open filings against v2. Saved decisions and disputed facts stay protected.</p>
    <div class="receipt-actions"><button class="primary" data-action="work-open">Check open filings under v2</button>
      ${button('fresh','Check a new claim','SquarePen')}${link('back','Back to workspace')}</div>
  </div>
  <aside class="review-aside">${railHeading('X200')}
    <h2>Change history</h2><div class="version-log"><h3>v2　/　Active</h3>
      <dl>${fields.map(([k,v])=>`<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`).join('')}</dl>
      <small>${time(active.approved_at)}</small>
      <h3>v1　/　Previous</h3><p>12 months for X100 and X200 printers under W-01 §2.</p>
    </div>
  </aside>`
}
