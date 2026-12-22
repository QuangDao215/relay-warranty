"""Keep reported registration evidence separate from the authoritative calculation."""

import re
from datetime import timedelta

from relay.issues import IDENTITY_REASON, reconciles
from relay.domain.policy import BULLETIN
from relay.domain.warranty import RegistryStatus, add_months
from .tools import Evidence

IDENTITY = re.compile(
    r"\b(?:serials?|serial numbers?|labels?)\b.{0,24}\b(?:wrong|incorrect|do not match|doesn['’]t match|differ|conflict)\b|"
    r"\b(?:wrong|incorrect|different) (?:printer|unit|serial(?: number)?|machine|device)s?\b|"
    r"\b(?:mix(?:ed|ing)? up|mix-up|swapped|confused|mismatch(?:ed)?|transposed)\b.{0,45}"
    r"\b(?:printers?|units?|serials?|digits?|machines?)\b"
    r"|\b(?:serials?|printers?|units?)\b.{0,40}\b(?:mixed up|mismatch|don't match|swapped|transposed)\b", re.I)
NEGATIVE = re.compile(r"\b(?:never registered|did(?:n['’]t| not) register|not registered|no registration)\b", re.I)
POSITIVE = re.compile(
    r"\b(?:e-?mail|thư)\s+xác nhận\b.{0,65}\b(?:đại lý|đăng ký|máy)\b|"
    r"\b(?:they|we|i|customer|owner|client|buyer) (?:says? |said |claims? |insists? )?"
    r"(?:they |it |we )?(?:had |have |was )?registered\b|"
    r"\bregistration (?:was |is )?(?:successful|confirmed|complete)|"
    r"\b(?:registration|registered)\b.{0,80}\b(?:confirmation|proof|e-?mail|receipt|certificate)\b|"
    r"\b(?:confirmation|proof|e-?mail|receipt|certificate)\b.{0,80}\b(?:registration|registered)\b", re.I)
TIMELY = re.compile(r"\b(?:on time|immediately|right away|straight away|timely|day after|at checkout|within 30 days)\b", re.I)
DAY = re.compile(r"\b(?:registered|registration) (?:was )?(?:on )?day (\d+)\b", re.I)
QUESTION = re.compile(
    r"^(?:can|could|would|might|did|does|do|is|are|was|were|has|have|had|should|"
    r"who|what|why|when|how|where|whether|if|which|check|verify|investigate|tell me|"
    r"look into|find out|rule out|compare|match|search|inspect|review|confirm whether|"
    r"cross[- ]?check|look for|validate|double[- ]?check|make sure)\b", re.I)
NEGATED_IDENTITY = re.compile(
    r"\b(?:no|never|nobody|no one|not|nothing|isn['’]t|ruled out|without)\b[^,]{0,45}"
    r"\b(?:mix|mismatch|swap|wrong|transpos|confus|incorrect)", re.I)
BATCH_REPORT = re.compile(r"\b(?:dealer|reseller|owner|customer|they)\b.{0,70}"
                          r"\b(?:filed together|uploaded|enrolled|registered|submitted together)\b", re.I)
# A batch confirmation can omit the word "registration". It warrants a serial
# check, but cannot establish that this particular printer was accepted.
BATCH_CONFIRMATION = re.compile(
    r"\b(?:confirmation(?: e-?mail)?|e-?mail|receipt) (?:proves|says|shows|confirms|states) (?:that )?"
    r"(?:both|all(?: (?:\d+|two|three|four|five|six|seven|eight|nine|ten))?) "
    r"(?:(?:printers|units|machines|serials|entries|rows) )?(?:were|are|got|have been) accepted\b", re.I)
REPORT = re.compile(r"\b(?:registration|registered|enroll\w*|signed|upload\w*|paperwork|portal|"
                    r"submitted|confirmation|receipt|certificate|proof|e-?mail)\b|đăng ký|xác nhận", re.I)


def statements(text):
    """Separate speech acts so a follow-up question cannot erase an earlier report."""
    parts = re.split(r"[.!?;\n]+|(?:,|\band\b|\bbut\b)\s+(?=(?:can|could|did|will|is|would|"
                     r"when|why|how|what|please|check|I wonder|the owner|the dealer)\b)", text, flags=re.I)
    for part in parts:
        clause = re.sub(r"^(?:(?:regarding |for |claim )?C\d+\s*[:—, -]*|please\s+)+", "", part.strip(), flags=re.I)
        if not clause:
            continue
        if ((QUESTION.search(clause) and not re.match(r"^C\d+\s+(?:has|had|is|was)\b", part.strip(), re.I))
                or re.search(r"\b(?:wonder|check|ask)\s+(?:if|whether)\b", clause, re.I)):
            yield "question", clause
        elif NEGATED_IDENTITY.search(clause) and IDENTITY.search(clause):
            yield "negation", clause
        else:
            yield "report", clause


def assertions(text):
    """Only declarative operator evidence can support a persistent dispute."""
    return [part for kind, part in statements(text) if kind == "report"]


def identity_report(text):
    return any(IDENTITY.search(part) for part in assertions(text))


def identity_evidence(text):
    """Require a reported discrepancy, even when the planner asks to check identity."""
    return any(
        not NEGATED_IDENTITY.search(part)
        and re.search(r"\b(?:serials?|labels?|devices?|printers?|units?|machines?)\b", part, re.I)
        and re.search(r"\b(?:another|elsewhere|unrelated|belongs? to someone else|"
                      r"disagree\w*|inconsistent|not the same|not ours|not theirs|other than)\b", part, re.I)
        for part in assertions(text)
    )


def registration_report(text):
    """A newly asserted registration is material to a linked no-entry investigation."""
    return any(kind == "report" and not NEGATIVE.search(part)
               and (POSITIVE.search(part) or BATCH_REPORT.search(part) or BATCH_CONFIRMATION.search(part))
               for kind, part in statements(text))


def conflict(evidence: Evidence, text: str, active: dict | None, reported: bool,
             identity_statement: str | None = None) -> dict | None:
    claim, record = evidence.claim, evidence.registration
    if not record or evidence.outage:
        return None
    if not evidence.standard.deadline < claim.filed_on <= add_months(claim.purchased_on, BULLETIN.term_months):
        return None
    snapshot = {"serial": claim.serial, "status": record.status.value,
                "registered_on": str(record.registered_on) if record.registered_on else None}
    active = active or {}
    # Selecting an identity check is never testimony about a mismatch.
    identity = ("identity" in active or identity_report(text)
                or (identity_statement and identity_evidence(identity_statement)))
    prior = active.get("registration")
    reason = prior["reason"] if prior and not reconciles(prior, snapshot) else None
    registered = record.status == RegistryStatus.REGISTERED
    cutoff = claim.purchased_on + timedelta(days=BULLETIN.registration_days)
    eligible = registered and record.registered_on <= cutoff
    for part in assertions(text):
        day = DAY.search(part)
        if NEGATIVE.search(part):
            if eligible:
                reason = "The customer reports no registration."
        elif day:
            if (int(day[1]) <= BULLETIN.registration_days) != eligible:
                reason = f"The reported registration on day {day[1]} would change the filing decision."
        elif not registered and BATCH_CONFIRMATION.search(part):
            reason = reason or "Does the batch confirmation show that this printer’s registration was accepted?"
        elif (not eligible and (not registered or TIMELY.search(part) or reported)
              and (POSITIVE.search(part) or BATCH_REPORT.search(part) or (reported and REPORT.search(part)))):
            reason = reason or "The customer reports evidence of registration that could change the filing decision."
    if reason:
        return {"registry": snapshot, "kind": "registration", "reason": reason,
                **({"identity_pending": True} if identity else {})}
    if identity:
        return {"registry": snapshot, "kind": "identity", "reason": IDENTITY_REASON}
    return None


def withhold(finding: dict, hold: dict, evidence: Evidence) -> None:
    """Preserve the reproducible registry result without issuing it as a recommendation."""
    record, claim = evidence.registration, evidence.claim
    observed = (f"The registry shows registration on {record.registered_on}."
                if record.registered_on else "The registry shows no registration.")
    finding["recorded_result"] = finding["recommendation"]
    finding["recommendation"] = dict(finding["recorded_result"], decision="needs_review",
                                     reason="conflicting_evidence", deadline=None, term_months=None)
    finding["registration_cutoff"] = (claim.purchased_on + timedelta(days=BULLETIN.registration_days)).isoformat()
    instruction = ("Compare the physical label with the sales documents and record the identity review."
                   if hold.get("kind") == "identity" else
                   f"Check the dated confirmation against serial {claim.serial} before deciding.")
    finding["summary"] = (
        f"{claim.claim_id} needs review. {observed} {hold['reason']} "
        f"{instruction}"
    )
