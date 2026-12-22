"""Read-only questions about the warranty documents, team rule and recorded decisions."""

import re
from dataclasses import asdict
from time import monotonic

from relay.domain.policy import BULLETIN, policy_issues
from relay.domain.warranty import Extension
from relay.fixtures import load_policies
from relay.store import timestamp
from .intent import keep_context
from .model import ModelError
from .reference import answer_question, label, library

READS = ("explain_rule", "rule_history", "rule_replay", "rule_decisions", "ask_knowledge")
ROUTING = """
Use explain_rule for an overview of the current team rule, v1/v2 or how versions differ.
Use rule_history for who approved a change, when, why, or the originating case.
Use rule_replay for actual historical regression results or which examples the change fixed.
Use rule_decisions for actual filings already closed under a version, not test results.
Use ask_knowledge for ANY general question about warranties, deadlines, registration,
evidence, exceptions, unavailable services, dealer statements, evidence standards,
how Relay or Mina works, permissions, verification, human approvals, or memory.
This includes indirect questions, applying a clause in general, how tests work,
reasons a draft might be blocked, limits of authority, and follow-ups. Distinguish "How do we handle this
kind of problem?" from "Check this customer's claim". Use ask_knowledge even if the
requested policy may be absent. These reads use scope unspecified, authority read.
Use the prior rule topic to interpret short follow-ups. Never use a batch operation for
a question about what a rule means or did. A request to change a rule is other_turn."""
VERSION = re.compile(r"\bv(?:ersion)?\s*[-.]?\s*(\d+)\b", re.I)
DOC = re.compile(r"\b([bws])[- ]?(\d{2})\b", re.I)
RULE = re.compile(r"\b(?:(?:team|active|current|previous|new|old|automatic|warranty) rules?|"
                  r"(?:which|what) rule|rule versions?|(?:active|current) policy)\b", re.I)
EXECUTION = re.compile(
    r"\b(?:recheck|revisit|reassess|process|resolve|clear|apply|run|rerun|rework|redo|reprocess|"
    r"investigate|simulate|preview|activate|approve|change|edit|replace|update|create|switch|"
    r"propose|draft|override|disable|reset|delete|ignore|instead|would|could have)\b", re.I)


def general_explanation(text):
    """Permit a read-only how/why question even when it mentions a restricted action."""
    return (re.match(r"^(?:why|how|when|what (?:does|are|is|if)|under what|which|can relay)\b", text, re.I)
            and not re.search(r"\b(?:their|they|instead|it|(?:this|that|my|the) (?:case|claim|customer)|"
                              r"colleague|another customer)\b", text, re.I))


def direct_read(text, previous):
    """Offline navigation for explicit rule and document references. Other wording goes to the planner."""
    if re.fullmatch(r"(?:(?:show|list|browse|open)(?: me)? (?:the |your )?)?"
                    r"(?:knowledge base|warranty sources|approved policies|operating guide)[.!? ]*", text, re.I):
        return "library"
    if EXECUTION.search(text):
        return None
    context = previous and previous.get("type") == "knowledge" and re.search(
        r"\b(?:it|this|that|these|its|the change|testing|replay|the rule|the version)\b", text, re.I)
    named = RULE.search(text) or VERSION.search(text)
    if named or (context and previous.get("topic") in ("rule_history", "rule_replay", "explain_rule", "rule_decisions")):
        if re.search(r"\b(?:closed|decided|resolved|processed|adjudicated)\b", text, re.I):
            return "rule_decisions"
        if re.search(r"\b(?:replay|regression|tests?|testing|historical|corrected|fixed|improved|affected)\b", text, re.I):
            return "rule_replay"
        if re.search(r"\b(?:approved|activated|approver|approval|signed off|triggered|introduced|receipt|origin)\b", text, re.I):
            return "rule_history"
    if DOC.search(text) and not re.search(r"\b(?:does|can|why|how|should|under|if)\b", text, re.I):
        return "warranty_sources" if not named else "explain_rule"
    if DOC.search(text) and re.fullmatch(r"what does .+ say[?.! ]*", text, re.I):
        return "warranty_sources"
    if named and re.fullmatch(
            r"(?:(?:what(?: is| are|['’]s)|which|explain|describe|compare|tell me about|what about|show me|"
            r"what changed (?:in|with)|what (?:is|are) the differences? between) )?"
            r"(?:(?:the|our|team|automatic|active|current|previous|old|new|warranty|and|vs|versus|rule|rules|"
            r"policy|v(?:ersion)?\s*\d+|about|now|in use|mean|means)\b[ ,.?]*)+", text, re.I):
        return "explain_rule"
    if previous and previous.get("topic") in ("rule_history", "rule_replay", "explain_rule") and re.fullmatch(
            r"(?:and )?(?:what (?:changed|about the old one)|why|how is it different)[?.! ]*", text, re.I):
        return "explain_rule"
    return None


def requested_version(text, previous, active):
    versions = {"v" + n for n in VERSION.findall(text)}
    if versions - {"v1", "v2"}:
        return "unknown"
    if len(versions) > 1:
        return "compare"
    if versions:
        return versions.pop()
    if re.search(r"\b(?:original|previous|old) (?:one|rule|version)\b", text, re.I):
        return "v1"
    if previous and previous.get("type") == "knowledge" and not RULE.search(text):
        if previous.get("subject_version") in ("v1", "v2"):
            return previous["subject_version"]
    return active["version"]


async def knowledge_run(plan, previous, text, run_id, reviews, decisions, started, emit, model_factory):
    """Only trusted tool outputs supply facts. No prompt-derived queries or policy edits."""
    events = []
    topic = plan.action
    run = dict(type="knowledge", run_id=run_id, question=text, model=plan.planner or "Workspace knowledge",
               topic=topic, answer=None, events=events, usage=plan.usage or {})

    def event(kind, **data):
        entry = dict(kind=kind, elapsed_ms=round((monotonic()-started)*1000), **data)
        events.append(entry)
        emit(entry)

    def read(tool, purpose, arguments, fn):
        number = len(events)
        event("call", action=tool, tool=tool, number=number, arguments=arguments, purpose=purpose)
        result = fn()
        event("observation", number=number, result=result, observed_at=timestamp())
        return result

    def finish(title, *paragraphs):
        message = "\n\n".join(p for p in paragraphs if p)
        event("end", status="policy", message=message)
        run.update(title=title, status="policy", message=message, elapsed_ms=events[-1]["elapsed_ms"])
        keep_context(run, text, previous)
        return run

    event("plan", text="Check the workspace rule and the records supporting this question.")
    active = read("get_team_rule", "Read the active rule and its saved approval", {}, reviews.active)
    current = run["rule_version"] = active["version"]
    subject = run["subject_version"] = requested_version(text, previous, active)
    if subject == "unknown":
        return finish("Unknown team rule", f"This workspace supports v1 and v2. Team rule {current} is active.")
    version = "v2" if subject == "compare" else subject
    if topic == "rule_decisions":
        records = read("list_rule_decisions", "Find current closures by recorded rule version",
                       {"version": version}, lambda: decisions(version))
        ids = ", ".join(records["ids"])
        return finish(f"Filing decisions under {version}", records["summary"] + (f" — {ids}." if ids else "."),
                      "This counts saved closures, including standard-term decisions. Replay examples are excluded.")

    if active["rule"] and policy_issues(Extension(**active["rule"])):
        raise ValueError("The saved rule cannot be verified against the bulletin")
    if topic in ("ask_knowledge", "library"):
        docs = read("read_knowledge_library", "Read warranty clauses and Relay’s operating guide", {},
                    lambda: library(reviews.directory, active))
        run["sources"] = list(docs)
        if topic == "library":
            return finish("Relay’s knowledge base",
                          "Warranty policy covers the standard term, the registration extension and incomplete records.",
                          "The operating guide explains evidence checks, disputes, corrections, approvals, automatic closure, verification and memory.")
        try:
            model = model_factory()
            run["model"] = model.name
            try:
                response, refs = await answer_question(model, text, previous, docs, event)
            finally:
                for k, v in getattr(model, "usage", {}).items():
                    run["usage"][k] = run["usage"].get(k, 0) + v
        except (ModelError, TimeoutError):
            return finish("Answer unavailable", "I couldn’t verify an answer. You can still browse the policy and operating guide.")
        if not refs:
            return finish("No supporting rule found",
                          "The available policy and operating guide don’t establish that. Ask the service lead for a ruling.")
        run["sources"] = list(refs)
        run["citations"] = list(map(label, refs.values()))
        run["support"] = "checked" if response else "passages_only"
        if not response:
            return finish("Relevant source passages", "Here is the source wording I could verify.",
                          *(label(d)+" · "+d["text"] for d in refs.values()))
        return finish(next(iter(refs.values()))["title"], response)
    documents = list(dict.fromkeys(k.upper()+"-"+n for k,n in DOC.findall(text)))
    if any(key not in ("B-17", "W-01", "S-04") for key in documents):
        return finish("Unknown warranty source", "I can read W-01, B-17 and S-04 in this workspace.")
    keys = documents or ["W-01", "B-17"]
    if topic == "warranty_sources" and not documents:
        keys = ["B-17", "W-01", "S-04"]
    if topic != "warranty_sources":
        keys = list(dict.fromkeys(["W-01", "B-17", *keys]))
    docs = read("read_warranty_sources", "Read approved warranty clauses", {"sources": ", ".join(keys)},
                lambda: {k: asdict(v) for k,v in load_policies(reviews.directory).items() if k in keys})
    run["citations"] = [f"{k} §{docs[k]['section']}" for k in keys]
    run["sources"] = keys
    if topic == "warranty_sources":
        return finish("Approved warranty terms", *(f"{key} §{docs[key]['section']} · {docs[key]['text']}" for key in keys),
                      f"Team rule {current} is active. The filing date determines timing. Service approval is separate.")

    if version == "v1":
        return finish("Team rule v1", "W-01 §2 · " + docs["W-01"]["text"],
                      "The original automatic rule applied the standard term without the B-17 registration extension.",
                      f"Team rule {current} is active. V1 was the starting rule and has no approval receipt.")
    state = "active" if current == "v2" else "not active"
    title = "Team rule v2 · " + state
    extension = Extension(**active["rule"]) if active["rule"] else BULLETIN
    terms = (f"V2 adds the {extension.model} registration extension in B-17 §3. Registration on days 0 through "
             f"{extension.registration_days} inclusive gives {extension.term_months} months from purchase. "
             "X100 printers and X200 printers with late or absent registration keep the standard 12 months under W-01 §2.")
    history = (f"{active['approved_by']} approved v2 on {active['approved_at'][:10]} after reviewing "
               f"{active['origin']} ({active['change_id']})." if active.get("change_id") else
               "This workspace started with v2 active. It has no approval receipt." if active.get("seeded") else
               "Team rule v1 is still active. B-17 is approved policy, but v2 has not been activated here.")
    if active.get("change_id"):
        run["change_id"] = active["change_id"]
    replay = ""
    if topic in ("rule_replay", "rule_history") and active.get("change_id"):
        corrected = ", ".join(active["corrected"]) or "none"
        replay = (f"The approval replay matched {active['matches']} of {active['total']} expected outcomes. "
                  f"Corrected in testing — {corrected}. Activation did not reopen or close those filings.")
    if subject == "compare":
        title = "Team rules v1 and v2"
        terms = "V1 applied 12 months from purchase to both printer models. " + terms
    if topic == "rule_replay":
        return finish(title, replay, history)
    if topic == "rule_history":
        return finish(title, history, "V2 added the B-17 registration extension missing from v1." if active.get("change_id") else "")
    return finish(title, terms, history)
