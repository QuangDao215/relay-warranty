"""Shared queue snapshots for chat, run history and the Claims drawer."""

from collections import Counter
from time import monotonic

from relay.agent.model import ModelError
from relay.agent.delegation import choose_focus, handoffs, inputs_version, plan_open
from relay.agent.queue import triage
from relay.fixtures import list_claims
from relay.investigation.run import investigate_discrepancy
from relay.store import timestamp

LABELS = ("all", "open", "disputed", "pending", "needs_review", "closed")


def snapshot(rows, scope):
    counts = Counter(r["status"] for r in rows)
    counts["open"] = len(rows) - counts["closed"]
    counts["all"] = len(rows)
    counts["disputed"] = sum(bool(r["disputes"]) for r in rows)
    matches = [r for r in rows if scope in ("all", r["status"])
               or (scope == "open" and r["status"] != "closed")
               or (scope == "disputed" and r["disputes"])]
    order = ("needs_review", "pending", "closed")
    # Put customer challenges and missing evidence ahead of routine rule exceptions.
    matches.sort(key=lambda row: (order.index(row["status"]),
                                  row["status"] == "needs_review" and row.get("classification") == "routine"))
    return dict(scope=scope, counts={k: counts[k] for k in LABELS}, rows=matches)


def evidence_summary(advice):
    basis = advice["basis"]
    explanation = advice["open_question"]
    if basis.get("accepted_on"):
        explanation = (f"{basis['batch']} records acceptance for {basis['serial']} "
                       f"on {basis['accepted_on']}, but the registry has no entry.")
    return f"{explanation} {advice['next_action']['step']}."


def disposition(row, result):
    row.pop("sources", None)
    if result["reason"]:
        row.update(status="needs_review", reason=result["reason"], decision=None,
                   classification=result.get("classification"))
        if result.get("sources"):
            row["sources"] = result["sources"]
    else:
        finding = result["finding"]
        row.update(status="closed", owner="Relay", decision=finding["decision"],
                   deadline=finding["deadline"], reason=None)


def overview(store, directory, scope="all", *, progress=None):
    progress = progress or store.claim_progress()
    saved, decisions = progress["saved"], progress["decisions"]
    rows = []
    for claim in list_claims(directory):
        cid = claim.claim_id
        filing = progress["filings"].get(cid)
        row = dict(claim_id=cid, serial=claim.serial, model=claim.model,
                   filed_on=claim.filed_on.isoformat(), customer_note=claim.customer_note,
                   disputes=progress["disputes"].get(cid, []), status="pending", reason=None, decision=None)
        if row["disputes"]:
            row.update(status="needs_review", reason="Resolve the disputed evidence.")
            if advice := progress["advice"].get(cid):
                row.update(reason=evidence_summary(advice), sources=advice["next_action"]["references"])
        elif (filing and filing["status"] == "needs_review"
              and decisions.get(cid, {}).get("filing_run") != filing["run_id"]):
            reason = filing["answer"]["recommendation"].get("reason")
            row.update(status="needs_review", reason="Registry unavailable. Retry or request dated proof."
                       if reason == "registry_unavailable" else "Recheck the filing after confirming the evidence.")
        elif (closed := progress["reconciled"].get(cid)) and closed["answer"]["recommendation"] == filing["answer"]["recommendation"]:
            result = closed["answer"]["recommendation"]
            row.update(status="closed", owner="Relay", decision=result["decision"], deadline=result["deadline"],
                       reconciliation_id=closed["run_id"])
        elif cid in saved and filing and saved[cid]["recommendation"] == filing["answer"]["recommendation"]:
            result = saved[cid]["recommendation"]
            row.update(status="closed", owner="Mina", decision=result["decision"], deadline=result["deadline"])
        elif cid in decisions:
            disposition(row, decisions[cid])
        rows.append(row)
    return snapshot(rows, scope)


def select_claims(plan, board, progress):
    """Collect only the requested records. Protected decisions never enter batch inference."""
    candidates = snapshot(board["rows"], plan.scope)["rows"]
    selected, protected = [], {}
    for row in candidates:
        cid = row["claim_id"]
        if plan.selection is not None and cid not in plan.selection:
            continue
        if plan.action == "process_pending" and row["status"] != "pending":
            continue
        filing = progress["filings"].get(cid)
        if row["disputes"]:
            protected[cid] = "Disputed evidence"
        elif row.get("owner") == "Mina":
            protected[cid] = "Saved by Mina"
        elif row.get("reconciliation_id"):
            protected[cid] = "Closed after registry correction"
        elif (filing and filing["status"] == "needs_review"
              and filing["answer"]["recommendation"].get("reason") != "registry_unavailable"):
            protected[cid] = "Individual evidence review required"
        else:
            selected.append(row)
    return selected, protected


def compare_batch(selected, results, protected, preview):
    changes = []
    for row in selected:
        cid = row["claim_id"]
        old = row["status"]
        proposed = dict(row)
        disposition(proposed, results[cid])
        if old != proposed["status"]:
            changes.append(dict(claim_id=cid, before=old, after=proposed["status"],
                                decision=proposed["decision"], reason=proposed["reason"]))
        if not preview:
            row.clear()
            row.update(proposed)
    return dict(checked=len(selected), protected=protected, changes=changes, preview=preview,
                unchanged=len(selected)-len(changes),
                needs_review=[cid for cid, item in results.items() if item["reason"]])


async def investigate_exceptions(investigations, run, active, results, checks, prior, model_factory, event, lookup):
    """Keep a read-only evidence review inside the batch. Never release a handoff here."""
    for cid, item in results.items():
        if not item["finding"]:
            continue
        facts = {step["action"]: step["result"] for step in checks[cid]["trace"]}
        earlier = prior.get(cid, {}).get("initial_reason")
        gap = investigations.discover(cid, facts, active, previously_linked=bool(earlier))
        if not gap:
            continue
        data = gap.data
        if data is None:
            item["initial_reason"] = earlier or "Linked records could change the filing outcome."
            item["reason"] = "Linked evidence is unavailable. Recheck the records before deciding."
            continue
        parent = run["run_id"]
        context = investigations.context(data, parent, parent, active["version"], "")
        context["proactive"] = True
        item["initial_reason"] = item["reason"] or "Linked records could change the filing outcome."
        item["reason"] = item["initial_reason"]
        event("plan_change", text=f"Checking linked records for {cid}", claim_id=cid)
        review = None
        if not item["reused"]:
            try:
                review = await investigate_discrepancy(
                    model_factory(), data, context, None, run_id=f"{parent}:{cid}",
                    current=lambda: investigations.discover(cid, facts, active) == gap,
                    on_event=lambda e: None, on_cancel=lambda r: None)
            except ModelError:
                pass
        if review:
            run["usage"] = dict(Counter(run.get("usage", {})) + Counter(review["usage"]))
        if review and review["completion"]["verified"]:
            advice = review["advice"]
            item["advice"] = advice
            item["sources"] = advice["next_action"]["references"]
            item["reason"] += " " + evidence_summary(advice)
        else:
            item["reason"] += " Linked records still need verification. Retry the investigation."
        lookup("investigate_evidence:"+cid, {"review": review, "summary": item["reason"]},
               "Compare order, correspondence, submissions and policy", claim_id=cid)


async def recommend_work(run, groups, focus, results, model_factory, event, lookup):
    """Make planning visible. Prioritization cannot add or close a filing."""
    if any(g["kind"] == "wait" for g in groups):
        event("plan_change", text="The registry is unavailable for a filing. Keeping it on hold without assuming a denial.")
    if any(g["kind"] == "correction" for g in groups):
        event("plan_change", text="Acceptance evidence conflicts with the registry. A correction requires Mina’s approval.")
    first = None
    if focus is not None and sum(len(g["claims"]) for g in groups if g["kind"] != "wait") > 1:
        try:
            first = await choose_focus(groups, run["question"], model_factory(), run.setdefault("usage", {}))
        except ModelError:
            pass
    if first:
        groups.sort(key=lambda g: first not in g["claims"])
        ids = groups[0]["claims"]
        ids.insert(0, ids.pop(ids.index(first)))
        event("plan_change", text=f"Start with {first}. " + groups[0]["reason"])
    run["handoffs"] = groups
    if focus is not None:
        briefing = run["operation"] == "brief_queue"
        checked = len(results)
        closed = sum(not r["reason"] for r in results.values())
        remaining = sum(len(g["claims"]) for g in groups)
        waiting = sum(len(g["claims"]) for g in groups if g["kind"] == "wait")
        pending = sum(r["status"] == "pending" for r in focus)
        run["work"] = dict(checked=checked, closed=closed, pending=pending, review=remaining,
                           waiting=waiting, first=first)
        message = (f"{remaining} for review · {pending} pending" if briefing else
                   f"{checked} checked · {closed} newly closed · {remaining} for review")
        if waiting and waiting == remaining and not pending:
            message = (f"{waiting} waiting for evidence" if briefing or not checked else
                       f"{closed} newly closed · {waiting} waiting for evidence")
        lookup("recommend_next_steps", {"first": first, "groups": groups, "summary": message},
               "Separate decisions from missing evidence and prioritize the next review")
        return message


async def queue_run(store, directory, plan, question, run_id, active, emit, model_factory, started,
                    investigations):
    events = []
    scope, action = plan.scope, plan.action
    run = dict(run_id=run_id, type="claims", model="Claim records", question=question,
               rule_version=active["version"], answer=None, events=events, scope=scope, operation=action)

    def event(kind, **data):
        entry = dict(kind=kind, elapsed_ms=round((monotonic()-started)*1000), **data)
        events.append(entry)
        emit(entry)

    def lookup(action, result, purpose, **arguments):
        number = len(events)
        event("call", number=number, action=action, tool=action.split(":")[0],
              arguments=arguments, purpose=purpose)
        event("observation", number=number, result=result, observed_at=timestamp())

    def finish(status, message):
        event("end", status=status, message=message)
        run.update(status=status, message=message, elapsed_ms=events[-1]["elapsed_ms"])
        return run

    if plan.planner:
        run["planner"] = plan.planner
        run["usage"] = dict(plan.usage or {})
    if plan.offline:
        run["offline"] = True
    if plan.interpretation:
        run["interpretation"] = plan.interpretation
        event("intent", interpretation=plan.interpretation)
    if action in ("clarify_queue", "incomplete"):
        return finish("clarify" if action == "clarify_queue" else action, plan.reason)
    if action == "outside_scope":
        return finish("unsupported", "That’s outside my work as a warranty assistant. I can check filing dates, "
                      "explain warranty policy or look up saved decisions. No claims were opened.")
    preview = action == "preview_recheck"
    delegated = action == "delegate_open"
    briefing = action == "brief_queue"
    recheck = action in ("recheck_claims", "preview_recheck")
    operation = "Preview" if preview else "Recheck"
    group = "previously listed" if plan.selection is not None else scope.replace("_", " ")
    if delegated:
        description = "Read prior decisions, check new or changed open filings and bring unresolved decisions to Mina."
    elif briefing:
        description = "Read saved handoffs and separate decisions from cases waiting for evidence."
    elif recheck:
        description = (f"{operation} {group} claims under {active['version']}. Keep human decisions and disputes "
                       "intact. Compare new findings with the previous review.")
    elif action == "process_pending":
        description = "Check pending filings against policy, review customer notes and set exceptions aside for Mina."
    else:
        description = "Check filing records, saved decisions and current disputes."
    event("plan", text=description)
    try:
        progress = store.claim_progress()
        board = overview(store, directory, progress=progress)
        results, fingerprints, focus = {}, {}, None
        if delegated or briefing:
            focus = [r for r in snapshot(board["rows"], scope)["rows"] if r["status"] != "closed"
                     and (plan.selection is None or r["claim_id"] in plan.selection)]
            run["selected_ids"] = [r["claim_id"] for r in focus]
            lookup("read_queue_memory", {"counts": board["counts"], "ids": run["selected_ids"],
                   "summary": f"{len(focus)} open in scope · {board['counts']['closed']} closed in workspace"},
                   "Check recorded decisions and outstanding work")
            if board["counts"]["closed"]:
                event("plan_change", text=f"Keeping {board['counts']['closed']} closed filings intact.")
        if briefing:
            message = "Outstanding decisions"
        elif action == "list_claims":
            board = snapshot(board["rows"], scope)
            if plan.selection is not None:
                indexed = {r["claim_id"]: r for r in board["rows"]}
                selected = [indexed[cid] for cid in plan.selection if cid in indexed]
                board = snapshot(selected, scope)
                board["missing"] = [cid for cid in plan.selection if cid not in indexed]
                run["selected_ids"] = [row["claim_id"] for row in selected]
                for row in selected:
                    if row["status"] == "closed":
                        record = recorded_closure(store, row["claim_id"], row)
                        row["rule_version"] = record["rule_version"]
            n = len(board["rows"])
            noun = "claim" if n == 1 else "claims"
            label = "" if scope == "all" else scope+" "
            message = (f"{n} {noun} for human review" if scope == "needs_review"
                       else f"{n} {label}{noun}")
            if plan.selection is not None:
                details = [r["claim_id"] + " · " + (f"Closed by {r['owner']} under {r['rule_version']}"
                           if r["status"] == "closed" else r["status"].replace("_", " ")) for r in selected]
                details.extend(cid + " · Unknown claim" for cid in board["missing"])
                message = "\n".join(details) or "No matching claims."
        else:
            if progress["revision"]["rules"] and active["version"] == "v1":
                raise ValueError("Team policy changed. Retry the batch.")
            selected, protected = select_claims(plan, board, progress)
            if delegated:
                selected = [r for r in selected if r["status"] != "closed"]
            fingerprints = {r["claim_id"]: inputs_version(investigations, r["claim_id"], active)
                            for r in selected}
            if delegated:
                selected, retained = plan_open(selected, progress["decisions"], fingerprints)
                run["retained"] = retained
                if retained:
                    event("plan_change", text="Evidence and policy unchanged. Keeping the prior review for "
                          + ", ".join(retained) + ".")
                if protected:
                    event("plan_change", text="Leaving protected reviews with Mina: " + ", ".join(protected) + ".")
            else:
                run["selected_ids"] = [r["claim_id"] for r in selected]
            lookup("select_claims", {"ids": [r["claim_id"] for r in selected], "protected": protected},
                   "Select eligible filings and protect human reviews", scope=group, rule=active["version"])
            if selected:
                model = None if plan.offline else model_factory()
                run["model"] = model.name if model else "Saved note reviews"

                checks = {}

                def report(cid, check):
                    checks[cid] = check
                    lookup("check_filing:"+cid, check, "Verify filing against approved policy", claim_id=cid)

                results = await triage(model, selected, directory, active, report, prior=progress["decisions"],
                                       read_run=store.get, offline=plan.offline, registry=store.registration)
                if any(item["reused"] for item in results.values()):
                    run["model"] = "Saved note reviews"
                    run["reused"] = True
                if set(results) != {r["claim_id"] for r in selected}:
                    raise ValueError("Incomplete batch")
                if hasattr(model, "usage"):
                    run["usage"] = dict(Counter(run.get("usage", {})) + Counter(model.usage))
                for cid, result in results.items():
                    result["filing_run"] = progress["filings"].get(cid, {}).get("run_id")
                    checked = {step["action"]: step["result"] for step in checks[cid]["trace"]}
                    if (result["finding"] and not active["rule"] and
                            checked["calculate_standard"]["decision"] != result["finding"]["decision"]):
                        result["policy_gap"] = True
                if any(item.get("policy_gap") for item in results.values()):
                    event("plan_change", text="B-17 changes filing outcomes under v1. Grouping the affected claims for policy review.")
                lookup("route_exceptions", {cid: dict(item) for cid, item in results.items()},
                       "Check customer notes and enforce review requirements")
                await investigate_exceptions(investigations, run, active, results, checks, progress["decisions"],
                                             model_factory, event, lookup)
                for cid, result in results.items():
                    if result["finding"] and (not result.get("initial_reason") or result.get("advice")):
                        result["inputs_version"] = fingerprints[cid]
            comparison = compare_batch(selected, results, protected, preview)
            if recheck:
                run["comparison"] = comparison
                lookup("compare_reviews", comparison, "Compare statuses with the prior review")
                message = f"{operation} under {active['version']} · {len(selected)} claims"
            else:
                closed = sum(not r["reason"] for r in results.values())
                reviews = sum(r["status"] == "needs_review" for r in board["rows"])
                summary = f"{reviews} {'needs' if reviews == 1 else 'need'} review"
                message = (f"Relay closed {closed} · {summary}" if selected else f"No pending claims · {summary}")
            board = snapshot(board["rows"], "all")
            run["scope"] = "all"
        if not preview and action != "list_claims":
            scope_ids = run["selected_ids"] if delegated or briefing else [r["claim_id"] for r in board["rows"]]
            groups = handoffs(board, progress, results, active, scope_ids)
            summary = await recommend_work(run, groups, focus, results, model_factory, event, lookup)
            if summary:
                message = summary
            if any(inputs_version(investigations, cid, active) != signature
                   for cid, signature in fingerprints.items()):
                raise ValueError("The evidence changed during review")
            if results:
                run.update(resolutions=results, queue_revision=progress["revision"])
        lookup("list_claims", board, "Show the claim overview", scope=board["scope"])
        return finish("claims", message)
    except (ModelError, TimeoutError):
        return finish("incomplete", "I couldn’t review the customer notes. No claims were changed. Please retry.")
    except (KeyError, ValueError, TypeError, AttributeError, OSError):
        return finish("incomplete", "I couldn’t verify the queue. No claims were changed. Please retry.")


def closure(store, directory, claim_id, at=None):
    """Project one recorded decision. A historical queue cannot borrow a later review."""
    if at:
        run = store.get(at)
        if run.get("type") == "recall" and run.get("claim_id") == claim_id:
            row = next(e["result"] for e in run["events"] if e["kind"] == "observation")
            record = recorded_closure(store, claim_id, row, at)
            if record["run_id"] != row["source_id"]:
                raise ValueError("Closure source changed")
            return record
        if run.get("status") != "claims":
            raise KeyError(at)
        board = next(e["result"] for e in reversed(run["events"]) if e["kind"] == "observation")
    else:
        board = overview(store, directory)
    row = next((r for r in board["rows"] if r["claim_id"] == claim_id), None)
    return recorded_closure(store, claim_id, row, at)


def recorded_closure(store, claim_id, row, at=None):
    if not row or row["status"] != "closed":
        raise KeyError(claim_id)
    previous_run = None
    if row.get("reconciliation_id"):
        source = store.get(row["reconciliation_id"])
        closed = source["created"]
        previous_run = source["correction_receipt"]["investigation_id"]
        finding = source["answer"]["recommendation"]
        observations = {e["number"]: e["result"] for e in source["events"] if e["kind"] == "observation"}
        trace = [dict(e, result=observations[e["number"]]) for e in source["events"] if e["kind"] == "call"]
    elif row["owner"] == "Relay":
        batch = store.batch_for_claim(claim_id, at)
        decision = batch["resolutions"][claim_id]
        previous_run = decision.get("previous_run")
        if decision["reason"] or decision["classification"] != "routine":
            raise ValueError("No automatic decision")
        steps = batch["events"]
        number = next(e["number"] for e in steps if e.get("action") == "check_filing:"+claim_id)
        check = next(e["result"] for e in steps if e["kind"] == "observation" and e["number"] == number)
        trace, finding = check["trace"], decision["finding"]
        if check["reason"] or check["finding"] != finding:
            raise ValueError("Unverified calculation")
        source, closed = batch, batch["created"]
    else:
        cutoff = store.get(at)["created"] if at else None
        note = next(n for n in store.notes(claim_id) if not cutoff or n["created"] <= cutoff)
        source, closed = store.get(note["run_id"]), note["created"]
        if source["status"] != "verified" or source["answer"] != note["finding"]:
            raise ValueError("Missing verified recommendation")
        finding = source["answer"]["recommendation"]
        observations = {e["number"]: e["result"] for e in source["events"] if e["kind"] == "observation"}
        trace = [dict(e, result=observations[e["number"]]) for e in source["events"] if e["kind"] == "call"]
    facts = {step["action"]: step["result"] for step in trace}
    if (facts["get_claim"]["claim_id"] != claim_id or finding != facts["calculate_recommendation"]
            or any(row[key] != finding[key] for key in ("decision", "deadline"))):
        raise ValueError("Decision does not match the recording")
    return dict(claim_id=claim_id, status="closed", owner=row["owner"], closed=closed,
                run_id=source["run_id"], rule_version=source["rule_version"], model=source["model"],
                finding=finding, trace=trace, previous_run=previous_run,
                **({"correction_receipt": source["correction_receipt"], "authorized_by": source.get("authorized_by")}
                   if row.get("reconciliation_id") else {}))


def rule_decisions(store, directory, version):
    """Only current, trace-verified closures count. Never infer usage from today's active rule."""
    ids = []
    for row in overview(store, directory)["rows"]:
        if row["status"] != "closed":
            continue
        record = recorded_closure(store, row["claim_id"], row)
        if record["rule_version"] == version:
            ids.append(row["claim_id"])
    return dict(ids=ids, version=version, summary=f"{len(ids)} closed filing reviews recorded under {version}")


def get_claim_status(store, directory, claim_id):
    """Read the same current state and immutable decision as Claims, without running filing tools."""
    progress = store.claim_progress()
    rows = overview(store, directory, progress=progress)["rows"]
    row = next((r for r in rows if r["claim_id"] == claim_id), None)
    if not row:
        return dict(status="unknown", claim_id=claim_id, summary=f"I couldn't find {claim_id} in this workspace.")
    status = row["status"]
    result = dict(claim_id=claim_id, status=status)
    if status == "closed":
        record = recorded_closure(store, claim_id, row)
        finding = record["finding"]
        receipt = record.get("correction_receipt")
        filed = next(s["result"]["filed_on"] for s in record["trace"] if s["action"] == "get_claim")
        timing = "in time" if finding["decision"] == "within_term" else "outside the warranty term"
        reason = (f"Submission {receipt['submission']} confirmed registration for {receipt['serial']} "
                  f"on {receipt['record']['registered_on']}. Relay corrected the missing registry entry. " if receipt else "")
        deadline = (f"The {finding['term_months']}-month filing deadline was {finding['deadline']}."
                    if finding["deadline"] else "Both possible terms give the same result.")
        basis = f"Team rule {record['rule_version']} was active."
        if finding["source"] == "B-17":
            basis += " The B-17 registration extension applied."
        result.update(owner=record["owner"], closed=record["closed"], source_id=record["run_id"],
                      rule_version=record["rule_version"], decision=finding["decision"], deadline=finding["deadline"],
                      summary=f"{record['owner']} closed {claim_id}. {basis} {reason}The claim was filed {timing} on {filed}. {deadline}")
        if receipt:
            requester = record.get("authorized_by")
            request_id = receipt["request_id"][:8]
            if requester:
                result["summary"] = (f"{requester} requested the registry correction for {claim_id} "
                                     f"(receipt {request_id}). " + result["summary"])
            result.update(requested_by=requester, request_id=receipt["request_id"])
            result["reconciliation_id"] = record["run_id"]
    elif status == "needs_review":
        result.update(summary=f"{claim_id} still needs review. {row['reason']}", disputes=row["disputes"])
    else:
        filing = progress["filings"].get(claim_id)
        if filing and filing["status"] == "verified":
            result.update(source_id=filing["run_id"],
                          summary=f"{claim_id} is still open. Relay checked the filing, but no closure was recorded.")
        else:
            result["summary"] = f"{claim_id} is pending. There’s no recorded decision yet."
    return result


def recall_status(store, directory, claim_id, previous, question, run_id, active, started, emit, *, planner, usage):
    """A read-only turn can be reopened without replaying the underlying investigation."""
    events = []

    def event(kind, **data):
        events.append(dict(kind=kind, elapsed_ms=round((monotonic()-started)*1000), **data))
        emit(events[-1])

    event("plan", text="Read the claim status and any saved decision from this workspace.")
    event("call", action="get_claim_status", tool="get_claim_status", number=1,
          arguments={"claim_id": claim_id}, purpose="Read the recorded claim status")
    try:
        result = get_claim_status(store, directory, claim_id)
        event("observation", number=1, result=result, observed_at=timestamp())
        status, message = "explanation", result["summary"]
    except (KeyError, StopIteration, ValueError, TypeError, OSError):
        event("tool_error", number=1, error="Unreadable decision record")
        status, message = "incomplete", "I couldn’t verify the saved decision. Check Claims or retry the lookup."
    event("end", status=status, message=message)
    run = dict(type="recall", task="get_claim_status", run_id=run_id, claim_id=claim_id, question=question,
               context_id=claim_id, answer=None, rule_version=active["version"],
               model=planner, usage=dict(usage or {}),
               status=status, message=message, events=events, elapsed_ms=events[-1]["elapsed_ms"])
    if previous:
        if previous.get("type") == "recall":
            resume = previous.get("resume")
        elif previous.get("claim_id") and (previous.get("answer") or previous.get("advice")):
            resume = {"claim_id": previous["claim_id"], "run_id": previous["run_id"]}
        else:
            resume = None
        if resume and resume["claim_id"] != claim_id:
            run["resume"] = resume
    return run
