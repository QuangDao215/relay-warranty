"""Per-run tool capabilities. Scope arguments on the server, never from note text."""

from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from relay.domain.policy import BULLETIN
from relay.domain.warranty import Claim, Extension, Finding, Registration, RegistryStatus, evaluate
from relay.fixtures import DATA, Clause, get_claim, get_registration, load_policies


@dataclass(frozen=True)
class Call:
    tool: str
    arguments: dict[str, str]
    purpose: str


@dataclass
class Evidence:
    claim_id: str
    claim: Claim | None = None
    policies: dict[str, Clause] = field(default_factory=dict)
    registration: Registration | None = None
    standard: Finding | None = None
    recommendation: Finding | None = None
    active_rule: Extension | None = None
    registry: Callable[[str, Path], Registration] | None = None

    @property
    def needs_registry(self) -> bool:
        return self.claim is not None and self.claim.model == BULLETIN.model

    @property
    def outage(self) -> bool:
        return self.registration is not None and self.registration.status == RegistryStatus.UNAVAILABLE

    def choices(self) -> dict[str, Call]:
        """Offer only read-only calls on this case and the relevant documents."""
        calls = {}
        if not self.claim:
            calls["get_claim"] = Call("get_claim", {"claim_id": self.claim_id}, "Check the printer and filing dates")
        for key, doc, purpose in (
            ("standard_policy", "W-01", "Identify the original warranty term"),
            ("extension_policy", "B-17", "Check whether an extension applies"),
            ("missing_records_policy", "S-04", "Check how to handle the registry outage"),
        ):
            if doc not in self.policies and (doc != "S-04" or self.outage):
                calls[key] = Call("read_policy", {"source": doc}, purpose)
        if self.claim:
            if self.needs_registry and not self.registration:
                calls["get_registration"] = Call(
                    "get_registration", {"serial": self.claim.serial}, "Check registration timing"
                )
            if "W-01" in self.policies and not self.standard:
                calls["calculate_standard"] = Call(
                    "calculate", {"basis": "v1"}, "Reconstruct the original filing window"
                )
            if (
                "B-17" in self.policies and "W-01" in self.policies
                and (not self.needs_registry or self.registration)
                and not self.recommendation
            ):
                calls["calculate_recommendation"] = Call(
                    "calculate", {"basis": "v2" if self.active_rule else "approved_policy"},
                    "Apply team rule v2" if self.active_rule else "Apply the supported filing window"
                )
        return calls

    def execute(self, action: str, directory: Path = DATA) -> dict:
        call = self.choices()[action]
        if call.tool == "get_claim":
            claim = get_claim(self.claim_id, directory)
            if claim.claim_id != self.claim_id:
                raise ValueError("Unexpected claim")
            self.claim = claim
            return asdict(claim)
        if call.tool == "read_policy":
            source = call.arguments["source"]
            clause = load_policies(directory)[source]
            self.policies[source] = clause
            return asdict(clause)
        if call.tool == "get_registration":
            record = (self.registry or get_registration)(self.claim.serial, directory)
            if record.serial != self.claim.serial:
                raise ValueError("Unexpected serial")
            self.registration = record
            days = (record.registered_on - self.claim.purchased_on).days if record.registered_on else None
            return {**asdict(record), "days_after_purchase": days}
        if action == "calculate_standard":
            self.standard = evaluate(self.claim)
            return asdict(self.standard)
        if action == "calculate_recommendation":
            self.recommendation = evaluate(self.claim, self.registration, self.active_rule or BULLETIN)
            return asdict(self.recommendation)
        raise ValueError("Unsupported tool")
