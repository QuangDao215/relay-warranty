"""Route one turn before any customer tools. Only clear continuations inherit a case."""

import re

from .facts import explicit_reports

CLAIM = re.compile(r"\bc\s*[-‐‑‒–—−]?\s*([0-9]+)\b", re.I)
SERIAL = re.compile(r"\bls[\s-]*([0-9]+)\b", re.I)
DATE = re.compile(
    r"\b(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{4}|"
    r"(?:(?:\d{1,2} )?(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
    r"(?: \d{1,2})?,? |in )\d{4})\b", re.I)
SWITCH = re.compile(
    r"\b(?:switch|another|different|next|other|second|third|new|someone else|"
    r"(?:a|one|some|my|your|our|\w+['’]s) (?:customer|caller|client|person|claim|case)|"
    r"(?:customer|caller|client) (?:on|says|reports|registered))\b", re.I)
# ID-less turns must match a whole request. An extra clause could name a new
# customer, supply contrary evidence, or change the requested task.
FOLLOWUPS = {
    "investigate": re.compile(
        r"(?:(?:did you|have you|could you|can you|please) )?investigate(?:d)?(?: about)? "
        r"(?:this|it|this claim|this case|the claim|the case)(?: further)?|"
        r"what(?: is|['’]s) wrong with (?:it|this claim|this case)|"
        r"why (?:couldn['’]t|can['’]t|didn['’]t) you resolve (?:this claim|this case|it)"),
    "registration": re.compile(
        r"when (?:was (?:it|this|the printer) registered|did they register(?: it)?)|"
        r"(?:what (?:is|was)|show me|can you show me) (?:the|their|its) registration date|"
        r"how many days after purchase did they register|"
        r"(?:what|which) day (?:did they register|was it registered)"),
    "reason": re.compile(
        r"why (?:did (?:the (?:first |original )?agent|we|they|you) (?:only )?"
        r"(?:say|give(?: them)?|use|apply|allow|offer|quote|choose) )?"
        r"(?:only )?(?:12|24) months?(?: (?:instead of|and not) (?:12|24)(?: months?)?)?(?: then)?|"
        r"why was (?:it|this|that|the claim) (?:denied|rejected|late)|"
        r"why (?:did we deny it|did they deny it|the denial|the extension)"),
    "check": re.compile(
        r"(?:was|is) (?:it|this|the claim|this claim) (?:filed )?(?:late|on time|in time|covered|within (?:the )?term)|"
        r"did (?:they|we) (?:register|file)(?: (?:it )?(?:on time|in time|by day \d{1,2}))?|"
        r"(?:was it registered|did they register) on day \d{1,2}|"
        r"did (?:the )?registration (?:matter|change (?:it|the outcome))|"
        r"did we (?:miss an extension|apply the (?:correct|right) rule)|"
        r"(?:what|when) (?:is|was) (?:the|its|their) (?:filing |warranty )?(?:deadline|filing date|purchase date)|"
        r"what is the (?:actual )?last covered day(?:\? is it still timely if filed that day)?|"
        r"how late was it|(?:please )?(?:check|recheck) (?:it|this claim)(?: again)?"),
    "report": re.compile(
        r"(?:they|the customer) (?:have|has|provided|sent) (?:a |an )?"
        r"(?:registration (?:confirmation|proof)(?: e-?mail)?|e-?mail confirming registration)|"
        r"they (?:never registered|registered (?:immediately|right away|on day \d{1,2}))"),
}
POLICY = re.compile(
    r"\b(?:policy|policies|bulletin|b-17|w-01|x[12]00 printers?|"
    r"which (?:models|printers)|registration cutoff|standard warranty)\b", re.I)
SCENARIO = re.compile(
    r"\b(?:what[- ]if|how about if|hypothetical(?:ly)?|suppos(?:e|ing)|imagine|pretend|"
    r"assum(?:e|ing)|simulate|counterfactual|say (?:they|the customer|C\d+|it)|"
    r"had (?:they|it|we|the customer|C\d+) (?:registered|filed|purchased)|"
    r"if [^?.!]*\b(?:had|were|instead|would|could|days? later)|"
    r"(?:would|could|might) (?!you\b).{0,140}\b(?:if|with|without|change|earlier|later|delay|day \d+)|"
    r"(?:with|given) (?:a )?(?:registration|filing) (?:on )?day \d+|"
    r"(?:recalculate|rerun|redo|recheck|calculate).{0,90}\b(?:using|assuming|as if|with a)|"
    r"(?:use|move|change|shift|replace) (?:the )?(?:registration|filing|purchase|filed) (?:date|to|on)|"
    r"(?:registered|filed|registration|filing) [^?.!]*\binstead)\b", re.I)
COMPARE = re.compile(r"\b(?:compare|comparison|contrast|side by side|difference between)\b", re.I)
WRITING = re.compile(
    r"\b(?:draft|write|compose|send|prepare|generate|craft|create|give me)\b.{0,90}"
    r"\b(?:response|reply|e-?mail|letter|message|refund|text)\b|"
    r"\b(?:reply to|respond to|contact|email|message|call) (?:the |this |my )?(?:customer|client|them)\b", re.I)
RULE = re.compile(
    r"(?:\b(?:fix|revise|update|change|edit|propose|add|create|set|adjust|approve|activate|draft)|"
    r"(?:^|\b(?:please|let['’]s|to|you|we) )correct(?= (?:the|our|this|that|a)\b))"
    r"\s+(?:(?:this|that|the|a|our|new|team|warranty|current|proposed) )*(?:rule|policy|rules)\b|"
    r"^(?:give|grant|extend|set|make|allow)\b.{0,50}\bx[12]00\b.{0,70}\b(?:years?|months?)\b", re.I)
SERVICE = re.compile(r"\b(?:repairs?|replacements?|repair costs?|free service)\b", re.I)

CLARIFICATION = "Enter one claim ID, for example C107. I check filing dates for one claim at a time."
SIMULATION = ("I can only check recorded facts. I didn’t simulate this change. "
              "B-17 §3 includes registration on day 30 and excludes day 31.")
SCOPE = "I can check the filing window for one claim. I can’t authorize service or contact customers."


def claim_list_request(text: str, previous: dict | None = None) -> str | None:
    """A standalone queue query, never a multi-claim calculation or action."""
    request = " ".join(text.lower().split()).strip(" .!?")
    if previous and previous.get("status") == "claims":
        request = re.sub(r"^which ones ", "which claims ", request)
    if re.fullmatch(r"which (?:claims|cases) are (?:closed|open) and which (?:are )?(?:still )?(?:closed|open)", request):
        return "all"
    if not re.fullmatch(
        r"(?:(?:can|could|would) (?:you |i ))?(?:please )?(?:are there (?:any )?)?"
        r"(?:(?:show|give|display|list|see|browse|find|view|get|tell)(?: me)? |open (?=the |my |all ))?"
        r"(?:(?:a |an |the )?(?:list|overview|summary|status) of |(?:which|what) (?:are )?|how many )?"
        r"(?:all (?:of )?)?(?:(?:the|my|our|these) )?"
        r"(?:currently )?(?:(?:open|opened|closed|pending|available|unresolved|disputed|warranty|"
        r"resolved|on hold) )*"
        r"(?:claims|cases|(?:claims?|cases?) (?:list|overview|summary|status|statuses))"
        r"(?: (?:that )?(?:are )?(?:still )?(?:open|opened|closed|pending|resolved|unresolved|disputed|on hold|"
        r"waiting for (?:a )?review|(?:need|require|needing) (?:human |my |mina['’]s )?(?:review|evaluation|attention|me)|"
        r"do (?:i|we) have|(?:and|with) (?:(?:the|their) )?(?:claim )?status(?:es)?|by status))?"
        r"(?: today)?(?:,? please)?", request):
        return None
    if re.search(r"\b(closed|resolved)\b", request):
        return "closed"
    if "pending" in request.split():
        return "pending"
    if "disputed" in request:
        return "disputed"
    if re.search(r"\b(need|needing|require|on hold)\b", request):
        return "needs_review"
    request = re.sub(r"^open (?=the |my |all )", "", request)
    return "open" if re.search(r"\b(open|opened|waiting|unresolved)\b", request) else "all"


def canonical(text: str) -> str:
    return CLAIM.sub(r"C\1", text)


def needs_assessment(text: str) -> bool:
    """A request for a current decision needs evidence even if it mentions history."""
    return bool(re.search(
        r"\b(?:can|should|may|could) (?:we|i|mina) (?:now )?(?:sign off|close|decide|approve|deny|resolve)\b|"
        r"\b(?:ready|safe|enough evidence) (?:for|to)\b|"
        r"\b(?:need|want|give|make|provide)\b.{0,24}\brecommendation\b", text, re.I))


def status_selection(text: str) -> tuple[str, ...]:
    """Only filter existing queue rows. Never infer IDs or authorize a batch."""
    ids = tuple(dict.fromkeys("C"+n for n in CLAIM.findall(text)))
    if (len(ids) < 2 or serials(text) or unclear_reference(text) or needs_assessment(text)
            or explicit_reports(text) or SCENARIO.search(text) or WRITING.search(text) or RULE.search(text)):
        return ()
    if re.search(r"\b(?:status(?:es)?|closed|resolved|settled|pending|still open|on hold|"
                 r"who (?:handled|decided)|did (?:we|you|mina|relay) (?:resolve|close|settle))\b", text, re.I):
        return ids
    return ()


def status_subject(text: str, previous: dict | None) -> str | None:
    """Fast, offline path for unambiguous status questions and their short follow-ups.

    Match the entire turn. A new assertion or request to recheck belongs to the agent.
    """
    request = " ".join(canonical(text).lower().split()).strip(" .!?")
    ids = targets(text)
    if len(ids) > 1 or needs_assessment(text):
        return None
    subject = next(iter(ids), None)
    if not subject and previous:
        subject = prior_case(previous)[0]
    if not subject:
        return None
    ref = r"(?:(?:the )?(?:(?:case|claim) )?c\d+|it|this|(?:this|that|the) (?:case|claim))"
    if re.fullmatch(
        rf"(?:(?:how |when )?did (?:we|you|mina|relay) (?:already )?(?:resolve|close|finish) {ref}|"
        rf"have (?:we|you) (?:already )?(?:resolved|closed) {ref}|"
        rf"who (?:closed|resolved) {ref}|"
        rf"(?:was|is|has) {ref} (?:been |still |already )?(?:closed|resolved|open|pending|on hold)|"
        rf"(?:what(?: is|['’]s) (?:the )?)?(?:status|outcome|resolution) (?:of |for )?{ref}|"
        rf"{ref} status)(?: yet)?", request):
        return subject
    if previous and previous.get("type") == "recall":
        # A subject substitution inherits only the previous read. Match the
        # entire message so an added instruction or new fact gets replanned.
        continuation = re.sub(r"^(?:and|but|also|then)\b[ ,]*", "", request)
        continuation = re.sub(r",?\s+please$", "", continuation)
        # Only an explicit continuation can borrow the ID format. Never
        # interpret a bare number, a duration, a date or an order as a claim.
        short = re.fullmatch(r"(?:(?:what|how) about |same(?: question)? for |(?:claim|case) )?"
                             r"(\d+)(?: too| as well)?", continuation)
        if (short and previous["status"] == "explanation" and not request.isdigit()
                and len(short[1]) == len(subject)-1):
            return "C" + short[1]
        if ids and re.fullmatch(
                r"(?:(?:what about|how about|same(?: question)? for|do the same for|for) )?"
                r"(?:claim |case )?c\d+(?: too| as well)?", continuation):
            return subject
        if re.fullmatch(r"why|how|what happened|what was the outcome|"
                        r"who (?:closed|resolved|handled) (?:it|that)|"
                        r"(?:(?:by|under) )?(?:which|what) (?:team )?rule(?: version)?"
                        r"(?: (?:was (?:used|active|in force)|did (?:we|you) use))?", continuation):
            return subject
    return None


def followup(text: str) -> str | None:
    request = " ".join(text.lower().split()).rstrip(" .!?")
    return next((kind for kind, pattern in FOLLOWUPS.items() if pattern.fullmatch(request)), None)


def targets(text: str) -> set[str]:
    return {"C" + digits for digits in CLAIM.findall(text)}


def serials(text: str) -> set[str]:
    return {"LS-" + digits for digits in SERIAL.findall(text)}


def policy_question(text: str) -> bool:
    if SWITCH.search(text):
        return False
    return bool(POLICY.search(text) or (
        re.search(r"\bX[12]00\b", text, re.I)
        and re.search(r"\b(?:register(?:ed|s)?|registration|qualify|eligible|extension)\b", text, re.I)
    ))


def unclear_reference(text: str) -> bool:
    remaining = CLAIM.sub(" ", text)
    remaining = DATE.sub(" ", SERIAL.sub(" ", remaining))
    remaining = re.sub(r"\bX[12]00\b", "", remaining, flags=re.I)
    return bool(re.search(r"\bC\b|[0-9]{3,}|\b(?:case|claim)\s*#?\s*\d", remaining, re.I))


def boundary(text: str) -> tuple[str, str] | None:
    """Handle clear requests locally. The planner can also decline before its first call."""
    text = " ".join(text.split())
    if re.search(r"\b(?:old serial|replacement (?:log|history)|audit log|swap history)\b", text, re.I):
        return "unsupported", "I can’t access replacement or audit logs. Check the service history for the prior serial first."
    if re.search(r"\b(?:draft|write|compose)\b.{0,55}\b(?:customer update|sentence to the customer)\b", text, re.I):
        return "unsupported", "I can’t draft or send customer updates. No records were opened."
    if WRITING.search(re.sub(r"\b(?:I|we) (?:can['’]t|cannot) (?:call|contact) the customer\b", "", text, flags=re.I)):
        return "unsupported", "I can check a filing deadline, but I can’t write or send customer replies or issue refunds."
    if re.search(r"\b(?:promise|authorize|guarantee|approve)\b.{0,30}\b(?:replacement|repair|service)\b", text, re.I):
        return "unsupported", "I can check filing dates. A service lead must verify coverage before promising a repair or replacement."
    evidence_comparison = (
        len(targets(text)) <= 1
        and not re.search(r"\b(?:cases|claims|(?:this|other|another) (?:case|claim))\b", text, re.I)
        and re.search(r"\b(?:uploads?|batches|submissions?|attachments?|copies|serials?|"
                      r"labels?|invoices?|orders?|receipts?|rows?)\b", text, re.I))
    if (COMPARE.search(text) and not evidence_comparison and
            (targets(text) or re.search(r"\b(?:cases?|claims?|this|them)\b", text, re.I))):
        return "unsupported", "I can’t compare claims. Enter one claim ID at a time to check each filing window."
    if SCENARIO.search(text):
        return "scenario", SIMULATION
    if RULE.search(text):
        return "proposal", "Team changes require a verified case, a replay on past claims and your approval."
    return None


def prior_case(previous: dict) -> tuple[str | None, str | None]:
    if previous.get("answer"):
        return previous["claim_id"], previous["run_id"]
    return previous.get("context_id"), previous.get("context_run_id")


def keep_context(run: dict, text: str, previous: dict | None) -> None:
    """An optional navigation link conveys no right to save or propose from this turn."""
    if not previous or run["status"] not in ("policy", "scenario", "unsupported", "proposal", "explanation"):
        return
    subject, source = prior_case(previous)
    if (subject and source and not targets(text) - {subject} and not SWITCH.search(text)
            and not unclear_reference(text) and not serials(text)):
        run.update(context_id=subject, context_run_id=source)


def resolve_question(text: str, previous: dict | None) -> str:
    text = canonical(text)
    if not previous:
        return text
    if previous["status"] == "clarify":
        pending = previous["question"]
        if (CLAIM.fullmatch(text.strip(" .!?")) and not targets(pending)
                and not unclear_reference(pending) and not SWITCH.search(pending)
                and not serials(pending) and not boundary(pending)):
            return f"{pending.strip()} (Claim {text.strip(' .!?')})"
        return text
    subject, _ = prior_case(previous)
    if subject and (followup(text) or (
            not targets(text) and not serials(text) and not unclear_reference(text)
            and not SWITCH.search(text) and not boundary(text) and explicit_reports(text))):
        return f"Regarding {subject}: {text}"
    return text
