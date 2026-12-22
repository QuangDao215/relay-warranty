"""Verify the proposed finding and render only grounded customer-facing facts."""

from dataclasses import asdict
from datetime import timedelta

from relay.domain.policy import BULLETIN
from relay.domain.warranty import Decision, RegistryStatus, evaluate

from .tools import Evidence


def explain(source: dict, topic: str) -> str:
    """Quote a completed check. No inference about why a human made a decision."""
    finding = source["answer"]
    observations = {e["number"]: e["result"] for e in source["events"] if e["kind"] == "observation"}
    facts = {e["tool"]: observations[e["number"]] for e in source["events"] if e["kind"] == "call"}
    claim, registration = facts["get_claim"], facts.get("get_registration")
    if not registration:
        evidence = f"The {claim['model']} is excluded from B-17 §3. Registration wasn’t checked."
    elif registration["status"] == RegistryStatus.UNAVAILABLE:
        evidence = "The registry was unavailable. The registration date is unknown."
    elif not registration["registered_on"]:
        evidence = "The registry showed no registration for this printer."
    else:
        day = registration["days_after_purchase"]
        timing = "met" if day <= BULLETIN.registration_days else "missed"
        evidence = (f"Registration on {registration['registered_on']} (day {day}) "
                    f"{timing} the day-{BULLETIN.registration_days} cutoff in B-17 §3.")
    if topic == "registration":
        return evidence
    standard, result = finding["standard"], finding["recommendation"]
    basis = (f"Team rule v1 used only W-01 §2, giving {standard['term_months']} months "
             f"from purchase through {standard['deadline']}.")
    if not result["deadline"]:
        return finding["summary"]
    outcome = "in time" if result["decision"] == Decision.WITHIN else "late"
    return (f"{basis} {evidence} The applicable term was {result['term_months']} months, "
            f"through {result['deadline']}. The filing on {claim['filed_on']} was {outcome}.")


def verify(evidence: Evidence, proposal: dict[str, str]) -> list[str]:
    claim = evidence.claim
    if not claim or claim.claim_id != evidence.claim_id:
        return ["Look up the requested claim."]
    problems = []
    required = ["W-01", "B-17"]
    if evidence.outage:
        required.append("S-04")
    for source in required:
        clause = evidence.policies.get(source)
        if not clause or clause.id != source or clause.status != "approved":
            problems.append(f"Read the approved {source} clause.")
    if evidence.needs_registry and not evidence.registration:
        problems.append("Look up the printer registration.")
    if evidence.registration and evidence.registration.serial != claim.serial:
        problems.append("Registration serial does not match the claim.")
    if not evidence.standard:
        problems.append("Calculate the original v1 filing window.")
    if not evidence.recommendation:
        problems.append("Calculate the recommendation under approved policy.")
    if problems:
        return problems

    # Recompute from facts, independently of the proposed fields and tool outputs.
    correct = evaluate(claim, evidence.registration, BULLETIN)
    if evidence.standard != evaluate(claim) or evidence.recommendation != correct:
        return ["Calculation conflicts with the recorded evidence."]
    expected = {
        "claim_id": claim.claim_id,
        "serial": claim.serial,
        "decision": correct.decision.value,
        "deadline": str(correct.deadline or "unknown"),
        "term_months": str(correct.term_months or "unknown"),
        "source": correct.source,
    }
    for key, value in expected.items():
        if proposal.get(key) != value:
            problems.append(f"Recheck {key} against the claim and the approved-policy calculation.")
    return problems


def answer(evidence: Evidence) -> dict:
    claim, record = evidence.claim, evidence.registration
    result = evidence.recommendation
    if evidence.outage:
        reason = "The registry is unavailable. The exact deadline is unknown."
    elif not evidence.needs_registry:
        reason = f"The registration extension excludes {claim.model} printers."
    elif record.status == RegistryStatus.NOT_REGISTERED:
        reason = "The registry confirms no registration. The standard term applies."
    else:
        days = (record.registered_on - claim.purchased_on).days
        outcome = "met" if days <= BULLETIN.registration_days else "missed"
        reason = f"Registration on {record.registered_on} (day {days}) {outcome} the day-30 cutoff."

    if result.decision == Decision.REVIEW:
        conclusion = "Needs review. Request dated registration evidence or retry the registry."
    else:
        verdict = "in time" if result.decision == Decision.WITHIN else "outside the term"
        conclusion = f"Filed {verdict} on {claim.filed_on}."
        if result.deadline:
            conclusion += f" The {result.term_months}-month term ends on {result.deadline}."
    standard = evidence.standard
    basis = ("Team rule v2 includes the X200 registration extension." if evidence.active_rule
             else f"The v1 rule alone gives 12 months from purchase, through {standard.deadline}.")
    finding = {
        "claim_id": claim.claim_id,
        "serial": claim.serial,
        "standard": asdict(standard),
        "recommendation": asdict(result),
        "citations": [f"{key} §{doc.section}" for key, doc in sorted(evidence.policies.items())],
        "summary": (
            f"{claim.claim_id} — {conclusion} {reason} "
            f"{basis}"
        ),
    }
    if result.decision == Decision.REVIEW:
        # The dated proof needed to distinguish the outcomes is known even when expiry isn't.
        finding["registration_cutoff"] = (claim.purchased_on + timedelta(days=BULLETIN.registration_days)).isoformat()
    return finding
