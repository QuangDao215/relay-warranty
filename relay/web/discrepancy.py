"""Bind an investigation to a durable filing and immutable evidence snapshot."""

import re
from dataclasses import dataclass
from datetime import date, timedelta

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from relay.agent.intent import boundary, serials, targets, unclear_reference
from relay.domain.policy import BULLETIN
from relay.domain.warranty import add_months
from relay.investigation.tasks import COUNT
from relay.investigation.constraints import REFERENCE
from relay.investigation.sources import NoLinkedOrder, snapshot, version
from relay.store import timestamp


# A continuation is deliberately narrower than general conversation. Unrelated requests
# and ambiguous identities still go through the normal filing boundary.
REFRESH = re.compile(
    r"\b(?:registry|registration record|operations|omission|database)\b.{0,110}"
    r"\b(?:fix(?:ed)?|corrected|updated|changed|refreshed|now|again|recheck)\b"
    r"|\b(?:refresh|recheck|look up|check again|check)\b.{0,32}\b(?:the registry|registry again|current registry)\b",
    re.I | re.S)
LEAD = re.compile(
    r"\b(?:dealer|attachment|receipt|batch|upload|submission|proof|worksheet|confirmation|"
    r"serial|owner|correspondence|order|certificate|evidence|row|dispatcher|transposed|typo|dated email|REG-\d+|MSG-\d+|PO-\d+)\b", re.I)
OTHER_CASE = re.compile(r"\b(?:another|different|new|other|second|next|wrong)\s+(?:customer|caller|case|claim|client|owner)\b", re.I)


def continuation(previous, text):
    if not previous or not (previous.get("investigation") or previous.get("type") == "discrepancy"):
        return None
    claim_id = previous["claim_id"]
    correction = re.search(r"\b(?:correction|clarification|meant|my mistake|wrong person)\b.*\bthis (?:owner|customer|claim)\b", text, re.I)
    if (targets(text) - {claim_id} or (OTHER_CASE.search(text) and not correction)
            or unclear_reference(REFERENCE.sub("", text)) or boundary(text)):
        return None
    serial = (previous["registration_hold"]["registry"]["serial"] if previous.get("registration_hold")
              else previous.get("context", {}).get("serial"))
    if REFRESH.search(text) and not serials(text) - {serial}:
        return "registry"
    if (LEAD.search(text) or COUNT.search(text)) and not serials(text) - known_serials(previous):
        return "lead"
    return None


def known_serials(previous):
    known = set()
    if previous.get("registration_hold"):
        known.add(previous["registration_hold"]["registry"]["serial"])
    if previous.get("type") == "discrepancy":
        known.add(previous["context"].get("serial"))
        for event in previous["events"]:
            if event["kind"] == "observation":
                for record in event["result"]["records"]:
                    known.update(row["serial"] for row in record.get("rows", []))
    return known


class Lead(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: str | None = Field(default=None, min_length=1, max_length=1500)


@dataclass(frozen=True)
class EvidenceGap:
    """A material gap requires review even if its linked records cannot be read."""
    data: dict | None


class Investigations:
    def __init__(self, reviews, history):
        self.reviews = reviews
        self.store = reviews.store
        self.history = history or "B"

    def discover(self, cid, facts, active, *, previously_linked=False) -> EvidenceGap | None:
        """Bind only a material registry gap to records for this exact filing."""
        try:
            registry = facts.get("get_registration") or {}
            if registry.get("status") != "not_registered":
                return None
            claim = facts["get_claim"]
            filed = date.fromisoformat(claim["filed_on"])
            end = add_months(date.fromisoformat(claim["purchased_on"]), BULLETIN.term_months)
            if not date.fromisoformat(facts["calculate_standard"]["deadline"]) < filed <= end:
                return None
            data = snapshot(self.reviews.directory, cid, self.history, read_registry=self.store.registration)
            if (claim != data["claim"] or self.reviews.active() != active
                    or any(registry[k] != v for k, v in data["registry"].items())
                    or any(facts[key] not in data["policies"] for key in ("standard_policy", "extension_policy"))):
                return EvidenceGap(None)
            return EvidenceGap(data)
        except NoLinkedOrder:
            return EvidenceGap(None) if previously_linked else None
        except (OSError, KeyError, TypeError, ValueError, AttributeError):
            return EvidenceGap(None)

    @staticmethod
    def context(data, parent_id, filing_id, rule_version, report):
        claim = data["claim"]
        cutoff = date.fromisoformat(claim["purchased_on"]) + timedelta(days=BULLETIN.registration_days)
        return {"serial": claim["serial"], "parent_id": parent_id, "filing_id": filing_id,
                "claim_id": claim["claim_id"], "rule_version": rule_version,
                "report": report, "cutoff": cutoff.isoformat(), "started": timestamp(),
                "as_of": data["as_of"], "source_versions": {k: version(v) for k, v in data.items()}}

    def discover_filing(self, run, *, previously_linked=False):
        outputs = {e["number"]: e["result"] for e in run["events"] if e["kind"] == "observation"}
        facts = {e["action"]: outputs[e["number"]] for e in run["events"] if e["kind"] == "call"}
        return self.discover(run["claim_id"], facts, run["active_rule"], previously_linked=previously_linked)

    def evidence(self, filing, *, initial=False):
        if not filing.get("registration_hold") or filing["status"] != "needs_review":
            return None
        try:
            hold = filing["registration_hold"]
            if not initial and not self.active_filing(filing):
                return None
            gap = self.discover_filing(filing)
            data = gap.data if gap else None
            return data if data and data["registry"] == hold["registry"] else None
        except (OSError, KeyError, TypeError, ValueError, AttributeError):
            return None

    def active_filing(self, filing):
        active = self.store.open_issues(filing["claim_id"])
        kind = filing["registration_hold"].get("kind", "registration")
        if kind not in active:
            return False
        previous = filing.get("open_issues", {}).get(kind)
        return not previous or previous["origin"] == active[kind]["origin"]

    def mark_filing(self, run):
        data = self.evidence(run, initial=True)
        if data:
            purchased = date.fromisoformat(data["claim"]["purchased_on"])
            run["investigation"] = {"version": version(data),
                                    "extended_deadline": add_months(purchased, BULLETIN.term_months).isoformat()}

    def current(self, filing):
        return bool(filing.get("investigation") and
                    filing["investigation"]["version"] == version(self.evidence(filing)))

    def bind(self, parent_id, lead):
        try:
            previous = self.store.get(parent_id)
            filing = (self.store.get(previous["context"]["filing_id"])
                      if previous.get("type") == "discrepancy" else previous)
        except KeyError:
            raise HTTPException(404, "Investigation not found.")
        data = self.evidence(filing)
        if not data or version(data) != filing.get("investigation", {}).get("version"):
            raise HTTPException(409, "A current filing dispute is required. Recheck the registry.")
        claim_id = filing["claim_id"]
        allowed = known_serials(previous) | {data["claim"]["serial"]}
        if lead and (targets(lead) - {claim_id} or serials(lead) - allowed):
            raise HTTPException(409, "Start a new filing check for a different claim or printer.")
        context = self.context(data, parent_id, filing["run_id"], filing["rule_version"], filing["question"])
        if previous.get("type") == "discrepancy":
            context["memory"] = previous.get("memory") or previous["context"].get("memory", {})
            advice = previous.get("advice")
            if advice:
                action = advice["next_action"]
                context["previous"] = {
                    "run_id": parent_id, "step": action["step"], "recipient": action["recipient"],
                    "hypotheses": advice["hypotheses"], "references": action["references"],
                    "question": advice["open_question"], "lead": previous.get("lead"),
                    "exhausted": advice.get("exhausted", False),
                }
            elif previous["context"].get("previous"):
                context["previous"] = previous["context"]["previous"]
        return filing, data, context
