"""Demo registration operations. Resolve a request from the source files, never from a model date."""

from .evidence import inspect
from .sources import Desk


def eligible(investigation, issues):
    advice = investigation.get("advice") or {}
    basis = advice.get("basis") or {}
    dates = issues.get("registration", {}).get("acceptances", {})
    return (investigation.get("type") == "discrepancy" and investigation["status"] == "needs_review"
            and not investigation.get("historical") and investigation.get("completion", {}).get("verified")
            and advice.get("next_action", {}).get("recipient") == "registration_operations"
            and advice.get("stop_reason") == "sufficient_evidence" and basis.get("status") == "accepted"
            and basis.get("timely") is True and basis["serial"] == investigation["context"]["serial"]
            and set(issues) == {"registration"} and set(dates.values()) == {basis["accepted_on"]})


def request_correction(data, request):
    """Simulate an independent service checking its order, submissions and correspondence.

    The response is staged until the caller verifies and commits the whole operation.
    No email, external API write or change to shared fixtures occurs.
    """
    claim = data["claim"]
    if (request["claim_id"] != claim["claim_id"] or request["serial"] != claim["serial"]
            or data["registry"]["status"] != "not_registered"):
        return {"status": "declined", "reason": "The claim or registry record changed."}
    desk = Desk(data)
    for tool in ("get_purchase_order", "get_case_history"):
        if desk.read(tool)["status"] != "ok":
            return {"status": "declined", "reason": "Operations could not confirm the order or correspondence."}
    for token in desk.grants:
        if desk.read("get_registration_submissions", token)["status"] != "ok":
            return {"status": "declined", "reason": "A linked submission could not be verified."}
    facts = inspect(desk, None, {"report": ""}, scope="all_submissions")
    if (facts["missing"] or facts["conflicts"] or facts["receipt_conflicts"]
            or len(facts["rows"]) != 1 or not facts["accepted"]):
        return {"status": "declined", "reason": "Operations could not confirm a single consistent acceptance."}
    accepted = facts["accepted"][0]
    if accepted["batch"] != request["submission"] or not accepted["timely"]:
        return {"status": "declined", "reason": "The cited submission does not establish timely registration."}
    return {"status": "confirmed", **request, "record": {
        "serial": claim["serial"], "registered_on": accepted["accepted_on"], "status": "registered"}}
