"""Evaluate the filing window only. All dates are local calendar dates."""

from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum


class RegistryStatus(StrEnum):
    REGISTERED = "registered"
    NOT_REGISTERED = "not_registered"
    UNAVAILABLE = "unavailable"


class Decision(StrEnum):
    WITHIN = "within_term"
    OUTSIDE = "outside_term"
    REVIEW = "needs_review"


@dataclass(frozen=True)
class Claim:
    claim_id: str
    serial: str
    model: str
    purchased_on: date
    filed_on: date
    customer_note: str

    def __post_init__(self):
        if self.model not in ("X100", "X200"):
            raise ValueError(f"Unsupported printer model: {self.model}")
        if self.filed_on < self.purchased_on:
            raise ValueError("Claim filed before purchase")


@dataclass(frozen=True)
class Registration:
    serial: str
    status: RegistryStatus
    registered_on: date | None = None

    def __post_init__(self):
        if not isinstance(self.status, RegistryStatus):
            raise ValueError("Unknown registry status")
        if (self.status == RegistryStatus.REGISTERED) != (self.registered_on is not None):
            raise ValueError("Registration date and registry status disagree")


@dataclass(frozen=True)
class Extension:
    """An explicit None cutoff means every printer of this model qualifies."""

    model: str
    registration_days: int | None
    term_months: int
    start_from: str
    source: str

    def __post_init__(self):
        if self.model not in ("X100", "X200"):
            raise ValueError("Unknown extension model")
        if type(self.term_months) is not int or self.term_months <= 12:
            raise ValueError("An extension must exceed the standard 12 months")
        days = self.registration_days
        if days is not None and (type(days) is not int or days < 0):
            raise ValueError("Invalid registration cutoff")
        if self.start_from not in ("purchase", "registration"):
            raise ValueError("Unknown term start")
        if self.start_from == "registration" and days is None:
            raise ValueError("A registration start requires registration")


@dataclass(frozen=True)
class Finding:
    decision: Decision
    deadline: date | None
    term_months: int | None
    source: str
    reason: str


def add_months(start: date, months: int) -> date:
    year, month_index = divmod(start.year * 12 + start.month - 1 + months, 12)
    month = month_index + 1
    return date(year, month, min(start.day, monthrange(year, month)[1]))


def evaluate(
    claim: Claim,
    registration: Registration | None = None,
    extension: Extension | None = None,
) -> Finding:
    """Apply W-01 alone (v1) or with one proposed extension.

    A missing lookup is distinct from a completed lookup reporting an outage.
    """
    purchase = claim.purchased_on
    if registration is not None:
        if registration.serial != claim.serial:
            raise ValueError("Registration belongs to another serial")
        if registration.registered_on and registration.registered_on < purchase:
            raise ValueError("Registration predates purchase")

    def result(start: date, months: int, source: str, reason: str) -> Finding:
        deadline = add_months(start, months)
        decision = Decision.WITHIN if claim.filed_on <= deadline else Decision.OUTSIDE
        return Finding(decision, deadline, months, source, reason)

    def standard(reason: str) -> Finding:
        return result(purchase, 12, "W-01", reason)

    if extension is None or extension.model != claim.model:
        return standard("standard_term")

    cutoff = extension.registration_days
    if cutoff is None:
        return result(purchase, extension.term_months, extension.source, "all_of_model")
    if registration is None:
        raise ValueError("Registration lookup required")
    if registration.status == RegistryStatus.NOT_REGISTERED:
        return standard("confirmed_absence")
    if registration.status == RegistryStatus.UNAVAILABLE:
        # S-04 permits a verdict only when every possible deadline agrees.
        latest_start = purchase
        if extension.start_from == "registration":
            latest_start += timedelta(days=cutoff)
        if claim.filed_on <= add_months(purchase, 12):
            decision = Decision.WITHIN
        elif claim.filed_on > add_months(latest_start, extension.term_months):
            decision = Decision.OUTSIDE
        else:
            decision = Decision.REVIEW
        return Finding(decision, None, None, "S-04", "registry_unavailable")

    registered = registration.registered_on
    assert registered is not None  # Registration enforces the status/date invariant.
    if (registered - purchase).days > cutoff:
        return standard("late_registration")
    start = purchase if extension.start_from == "purchase" else registered
    return result(start, extension.term_months, extension.source, "registered_in_time")
