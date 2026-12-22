"""Disputes about the source claim, independent of the registration lookup."""

import re

# Only fields that the filing calculator actually consumes. Never take replacement
# values from the model or use the report to edit the source record.
FACTS = {
    "filed_on": ("Filing date", "Request the original submission with its timestamp and the intake log. "
                  "Confirm which event counts as filing before deciding."),
    "purchased_on": ("Purchase date", "Check the dated sales receipt or invoice against the printer serial."),
    "model": ("Printer model", "Compare the model on the printer label with the invoice and serial number."),
}

ASSESS = (
    "Compare the user's report with get_claim. For each disputed_* field select 'none' or the "
    "ID of the user statement in report_sources that challenges that specific recorded fact. "
    "Include conflicting evidence even without the word 'wrong', such as a submission before "
    "staff logged it, a different date on a receipt, or a different printer model. "
    "Separate filing from registration, failure, and purchase. A disputed outcome, a question "
    "alone, matching facts, hypothetical changes and negated conflicts are not disputes. "
    "Never infer a report from the stored customer note. Do not change the calculation."
)

# Explicit challenges remain actionable even when the model misses one.
_EXPLICIT = {
    "filed_on": r"(?:filing|submission|claim|intake) date|date (?:we |they )?(?:filed|submitted)",
    "purchased_on": r"(?:purchase|sale|transaction) date|date of purchase",
    "model": r"(?:printer )?model(?: number)?",
}
_CHALLENGE = r"wrong|incorrect|inaccurate|disputed|unreliable|mistaken|off by|doesn['’]t match|conflicts with"
_DELAY = re.compile(
    r"\b(?:filed|submitted|e-?mailed|sent|reported|received)\b.{0,100}\b"
    r"(?:before|earlier than|later|afterwards)\b.{0,40}\b(?:entered|logged|recorded|keyed|processed)\b", re.I)
_INTAKE = re.compile(
    r"\b(?:filed|submitted|e-?mailed|sent|received)\b(?P<submission>.{1,70})"
    r"\b(?:entered|logged|recorded|keyed|processed)\b(?P<intake>.{1,60})", re.I)
_DAY = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\b", re.I)
_NONASSERTION = re.compile(
    r"^(?:is|was|could|can|might|did|does|what if|suppose|if|check whether)\b|"
    r"\b(?:not|never|no|isn['’]t|wasn['’]t|didn['’]t|whether|if)\b", re.I)


def delayed_intake(part):
    if re.search(r"\b(?:register\w*|registration|enrollment|same day|same date)\b", part, re.I):
        return False
    if _DELAY.search(part):
        return True
    # Compare only explicit, distinct day numbers. Never turn them into a
    # replacement filing date. The model handles less direct testimony.
    match = _INTAKE.search(part)
    if not match:
        return False
    sent, logged = (_DAY.findall(chunk) for chunk in match.groups())
    return (len(sent) == len(logged) == 1 and 1 <= int(sent[0]) <= 31
            and 1 <= int(logged[0]) <= 31 and int(sent[0]) != int(logged[0]))


def explicit_reports(text):
    """Conservative fallback for direct statements, never a standalone question."""
    reports = {}
    for clause in re.split(r"[.!?;\n]+", text):
        part = re.sub(r"^(?:(?:regarding |claim )?C\d+\s*[:—, -]*)", "", clause.strip(), flags=re.I)
        if not part or _NONASSERTION.search(part):
            continue
        for key, field in _EXPLICIT.items():
            if re.search(rf"\b(?:(?:{field}) (?:is |was |looks )?(?:{_CHALLENGE})|"
                         rf"(?:wrong|incorrect|inaccurate) (?:{field}))\b", part, re.I):
                reports[key] = part
        if delayed_intake(part):
            reports["filed_on"] = part
    return reports


def report_sources(question):
    """Bind selectable references to the operator's words, never a generated quote."""
    parts = re.split(r"(?<=[.!?;])\s+|\n+", question.strip())
    return {f"s{i}": part for i, part in enumerate(parts, 1) if part.strip()}


def withhold_facts(finding, reports, claim):
    """Keep the calculated result inspectable, without presenting it as a decision."""
    finding.setdefault("recorded_result", finding["recommendation"])
    finding["recommendation"] = dict(finding["recorded_result"], decision="needs_review",
                                     reason="disputed_claim", deadline=None, term_months=None)
    checks = {}
    for field, quote in reports.items():
        label, instruction = FACTS[field]
        checks[field] = dict(label=label, recorded=str(getattr(claim, field)),
                             report=quote, instruction=instruction)
    finding["disputed_facts"] = checks
    prefix = finding["summary"] if "registration_cutoff" in finding else f"{claim.claim_id} is on hold."
    finding["summary"] = prefix + " " + " ".join(
        f"{c['label']} disputed (recorded as {c['recorded']}). {c['instruction']}" for c in checks.values()
    )
