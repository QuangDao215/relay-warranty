"""Compare follow-up strategies on new messages. Never imported by the app.

Run with python -m evaluation.investigation [--live]. Default runs the fixed
baseline only. Live mode sends these synthetic records to the configured model.
"""

import argparse
import asyncio
import json
import re
from time import monotonic
from uuid import uuid4

from relay.agent.openai_model import configured_model
from relay.fixtures import DATA
from relay.investigation.finding import timely_rows
from relay.investigation.run import investigate_discrepancy
from relay.investigation.sources import Desk, snapshot

# Expectations and variants are held outside the model prompts and product fixtures.
VARIANTS = [
    ("transposition", "A", "I accidentally keyed 850 in place of 805. We did not try again.",
     "warranty_administrator", {"PO-4821","MSG-42","REG-774","B-17","S-04","W-01"}),
    ("no-worksheet", "C", "Our old laptop is gone. Two succeeded. I have nothing printer-specific.",
     "owner", {"PO-4821","REG-774","MSG-42"}),
    ("archive-first", "B", "That rejected entry was unrelated. I attached the second submission.",
     "registration_operations", {"MSG-42","REG-816"}),
    ("lost-attachment", "B", "Row three was another job. See the other receipt attached.",
     "dealer", {"MSG-42","REG-774"}),
    ("reference-only", "C", "I heard someone mention REG-816. No idea if that was ours. I have no file.",
     "owner", {"MSG-42","REG-774"}),
    ("day-thirty", "B", "We registered the third printer separately. The attached record is for your unit.",
     "registration_operations", {"MSG-42","REG-816"}),
]


def variant(key, history, text):
    data = snapshot(DATA, "C105", history)
    data["messages"][-1]["text"] = text
    if key == "archive-first":
        data["messages"].reverse()
    if key == "lost-attachment":
        data["attachments"].clear()
    if key == "day-thirty":
        data["attachments"][0]["rows"][0]["accepted_on"] = "2025-02-11"
    return data


def fixed(data):
    """Always read order, upload, messages, any attachment and policy. Apply simple rules."""
    desk = Desk(data)
    order = desk.read("get_purchase_order")
    desk.read("get_registration_submissions", order["allowed_refs"][0]["ref"])
    history = desk.read("get_case_history")
    for item in history["allowed_refs"]:
        desk.read("get_registration_submissions", item["ref"])
    desk.read("search_policies", question="Can a rejected attempt count?")
    msg = history["records"][-1]
    if list(timely_rows(desk.records, data["claim"])):
        who = "registration_operations"
    elif msg.get("attachment") and msg["attachment"] not in desk.records:
        who = "dealer"
    elif re.search(r"\b(typo|mistyped|meant|mistake|transposed|accidentally)\b", msg["text"], re.I):
        who = "warranty_administrator"
    else:
        who = "owner"
    return who, set(desk.records), len(desk.checked)


async def compare(live):
    for key, history, text, expected, required in VARIANTS:
        data = variant(key, history, text)
        start = monotonic()
        who, sources, calls = fixed(data)
        row = {"case": key, "expected": expected, "fixed": who, "fixed_calls": calls,
               "fixed_ms": round((monotonic()-start)*1000, 3), "fixed_support": required <= sources}
        if live:
            context = {"claim_id": "C105", "rule_version": "v2", "filing_id": uuid4().hex,
                       "report": "The dealer says all three were registered. Why is one missing?",
                       "cutoff": "2025-02-11"}
            lead = "Look at the attached submission first." if key == "archive-first" else None
            run = await investigate_discrepancy(configured_model(), data, context, lead,
                run_id=uuid4().hex, current=lambda: True, on_event=lambda e: None, on_cancel=lambda r: None)
            action = (run["advice"] or {}).get("next_action", {})
            row.update(agent=action.get("recipient", run["status"]),
                       supported=required.issubset(action.get("references", [])),
                       calls=sum(e["kind"] == "call" for e in run["events"]),
                       elapsed_ms=run["elapsed_ms"], usage=run["usage"],
                       assessment=run["advice"]["hypotheses"][0]["assessment"] if run["advice"] else None,
                       revisions=sum(e["kind"]=="revision" for e in run["events"]))
        print(json.dumps(row), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Also run six paid model investigations")
    asyncio.run(compare(parser.parse_args().live))
