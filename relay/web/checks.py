"""One-source questions do not authorize a filing or a full investigation."""

import json
from dataclasses import asdict
from time import monotonic

from relay.agent.intent import boundary, serials, targets, unclear_reference
from relay.fixtures import get_registration
from relay.investigation.sources import Desk
from relay.investigation.constraints import REFERENCE, ReadBudget, SOURCES, references
from relay.investigation.tasks import COUNT, saved_answer
from .discrepancy import OTHER_CASE, known_serials
from relay.store import timestamp


def check(grant, question, previous, run_id, directory, scenario, active, emit, registry=get_registration):
    kind = grant.scope
    budget = ReadBudget(grant)
    started = monotonic()
    events = []
    run = dict(run_id=run_id, constraints=grant.public(), question=question, type="check", scope=kind, model="Evidence check",
               events=events, rule_version=active["version"], answer=None)

    def event(kind, **details):
        item = dict(kind=kind, elapsed_ms=round((monotonic()-started)*1000), **details)
        events.append(item)
        emit(item)

    def finish(message, complete=False):
        run["completion"] = {"verified": complete, "operation": kind, "reads": budget.used}
        status = "explanation" if complete else "clarify"
        event("end", status=status, message=message)
        run.update(message=message, status=status, elapsed_ms=events[-1]["elapsed_ms"])
        return run

    hold = (previous or {}).get("registration_hold", {})
    context = (previous or {}).get("context", {})
    serial = hold.get("registry", {}).get("serial") or context.get("serial")
    cid = (previous or {}).get("claim_id")
    allowed = known_serials(previous) if previous and kind == "saved" else {serial}
    if (not serial or not cid or OTHER_CASE.search(question) or targets(question) - {cid} or serials(question) - allowed
            or unclear_reference(REFERENCE.sub("", question)) or boundary(question)):
        return finish("Open one disputed filing and confirm its printer first. No new records were read.")
    run.update(claim_id=cid, anchor_id=previous["run_id"], context_id=cid,
               context_run_id=context.get("filing_id", previous["run_id"]))
    if kind == "restricted":
        return finish("No records were opened. For a limited lookup, choose the registry, purchase order or one message ID.")
    if kind == "saved":
        event("plan", text="Use only the saved observations from this investigation.")
        run["evidence_used"] = {"run_id": previous["run_id"]}
        result, complete = saved_answer(previous, question, run["evidence_used"])
        return finish("Saved evidence only. " + result, complete)

    tool = SOURCES[kind]
    refs = references(question)
    if kind == "message" and (len(refs) != 1 or not refs[0].startswith("MSG-")):
        return finish("Please name one message to check. No records were read.")
    arguments = {"serial": serial} if kind == "registry" else {"claim_id": cid}
    if kind == "message":
        arguments["message_id"] = refs[0]
    purpose = f"Check only the requested {kind} for {cid}."
    event("plan", text=purpose)
    if not budget.allow(tool, arguments.get("message_id")):
        return finish("This source is outside the permitted scope. No lookup was made.")
    event("call", number=1, tool=tool, action=tool, arguments=arguments, purpose=purpose)
    try:
        if kind == "registry":
            record = registry(serial, directory)
            if (record.serial != serial or record.status.value == "unavailable"
                    or (record.status.value == "registered") != bool(record.registered_on)):
                raise ValueError
            result = json.loads(json.dumps(asdict(record), default=str))
            message = (f"The registry shows {serial} registered on {record.registered_on}."
                       if record.registered_on else f"The registry still shows no registration for {serial}.")
        else:
            folder = directory/"investigation"
            common = json.loads((folder/"order.json").read_text())
            if common["claim_id"] != cid:
                raise ValueError
            if kind == "order":
                order = common["order"]
                # Bind the order to the original filing, without granting access to uploads.
                claim = previous.get("bound_claim")
                if not claim:
                    raise ValueError
                desk = Desk(dict(claim=claim, order=order, as_of=common["as_of"]))
                if desk.read(tool)["status"] != "ok" or set(refs) - {order["id"]}:
                    raise ValueError
                result = order
                lines = ", ".join(f"line {r['line']} · {r['serial']}" for r in order["lines"])
                message = f"{order['id']} lists {lines}. This order alone cannot establish registration."
            else:
                reply = json.loads((folder/(scenario+".json")).read_text())["reply"]
                messages = [m for m in (common["receipt"], reply) if m["id"] == refs[0]]
                if len(messages) != 1:
                    raise ValueError
                desk = Desk(dict(claim={"claim_id": cid}, messages=messages, as_of=common["as_of"]))
                if desk.read("get_case_history")["status"] != "ok":
                    raise ValueError
                result = messages[0]
                named = "names" if serial in serials(result["text"]) else "does not explicitly name"
                message = (f'{refs[0]} {named} {serial}. “{result["text"]}” '
                           "This message alone cannot verify a serial error or registration.")
        run["evidence_used"] = {"source": result.get("id", result.get("serial"))}
        event("observation", number=1, result=result, observed_at=timestamp())
        if COUNT.search(question):
            return finish(message + " I can’t calculate the requested count from this source alone.")
        return finish(message, True)
    except (KeyError, ValueError, TypeError, OSError, AttributeError):
        event("tool_error", number=1, error="Unavailable or inconsistent source")
        return finish(f"I couldn’t verify the requested {kind}. No other source was opened.")
