from dataclasses import replace
from datetime import date, timedelta

import pytest

from relay.domain.policy import BULLETIN, policy_issues
from relay.domain.warranty import Decision, Registration, RegistryStatus, add_months, evaluate
from relay.fixtures import get_claim, get_registration


def test_c101_distinguishes_historical_decision_and_policy_finding():
    claim = get_claim("C101")
    registry = get_registration(claim.serial)
    old = evaluate(claim)
    corrected = evaluate(claim, registry, BULLETIN)
    assert (registry.registered_on - claim.purchased_on).days == 12
    assert (old.decision, old.deadline, old.source) == (
        Decision.OUTSIDE, date(2026, 4, 10), "W-01"
    )
    assert (corrected.decision, corrected.deadline, corrected.source) == (
        Decision.WITHIN, date(2027, 4, 10), "B-17"
    )
    assert evaluate(claim) == old


@pytest.mark.parametrize("day,months", [(0, 24), (30, 24), (31, 12)])
def test_registration_cutoff_with_other_evidence_held_fixed(day, months):
    claim = get_claim("C101")
    reg = Registration(
        claim.serial, RegistryStatus.REGISTERED, claim.purchased_on + timedelta(days=day)
    )
    finding = evaluate(claim, reg, BULLETIN)
    assert finding.term_months == months
    assert finding.decision == (Decision.WITHIN if months == 24 else Decision.OUTSIDE)


@pytest.mark.parametrize(
    "claim_id,deadline,decision",
    [
        ("C103", "2026-11-15", Decision.WITHIN),   # extended anniversary
        ("C107", "2026-11-15", Decision.OUTSIDE),  # one day later
        ("C108", "2026-07-01", Decision.WITHIN),   # standard anniversary
        ("C112", "2025-02-28", Decision.WITHIN),   # leap day
    ],
)
def test_inclusive_calendar_deadline(claim_id, deadline, decision):
    claim = get_claim(claim_id)
    finding = evaluate(claim, get_registration(claim.serial), BULLETIN)
    assert finding.deadline == date.fromisoformat(deadline)
    assert finding.decision == decision


def test_month_end_uses_the_target_month():
    assert add_months(date(2024, 1, 31), 1) == date(2024, 2, 29)
    assert add_months(date(2024, 2, 29), 48) == date(2028, 2, 29)


def test_x100_never_needs_registration():
    claim = get_claim("C106")
    assert evaluate(claim, extension=BULLETIN) == evaluate(claim)
    assert evaluate(claim, get_registration(claim.serial), BULLETIN).term_months == 12


def test_no_lookup_is_distinct_from_confirmed_absence():
    claim = get_claim("C105")
    with pytest.raises(ValueError, match="lookup required"):
        evaluate(claim, extension=BULLETIN)
    result = evaluate(claim, get_registration(claim.serial), BULLETIN)
    assert result.reason == "confirmed_absence"
    assert result.deadline == date(2026, 1, 12)


@pytest.mark.parametrize(
    "filed,decision",
    [
        ("2026-06-15", Decision.WITHIN),
        ("2026-06-16", Decision.REVIEW),
        ("2027-06-15", Decision.REVIEW),
        ("2027-06-16", Decision.OUTSIDE),
    ],
)
def test_unavailable_registry_never_invents_a_deadline(filed, decision):
    claim = replace(get_claim("C203"), filed_on=date.fromisoformat(filed))
    finding = evaluate(claim, get_registration(claim.serial), BULLETIN)
    assert finding.decision == decision
    assert finding.deadline is None and finding.term_months is None
    assert finding.source == "S-04"


@pytest.mark.parametrize(
    "claim_id,decision,deadline",
    [
        ("C201", Decision.WITHIN, date(2027, 6, 15)),
        ("C202", Decision.OUTSIDE, date(2026, 6, 15)),
        ("C203", Decision.REVIEW, None),
    ],
)
def test_fresh_claims_outside_replay(claim_id, decision, deadline):
    claim = get_claim(claim_id)
    finding = evaluate(claim, get_registration(claim.serial), BULLETIN)
    assert (finding.decision, finding.deadline) == (decision, deadline)


def test_inconsistent_evidence_is_rejected():
    claim = get_claim("C101")
    reg = get_registration(claim.serial)
    with pytest.raises(ValueError, match="another serial"):
        evaluate(claim, get_registration("LS-802"), BULLETIN)
    with pytest.raises(ValueError, match="before purchase"):
        replace(claim, filed_on=date(2025, 4, 9))
    with pytest.raises(ValueError, match="predates purchase"):
        evaluate(claim, replace(reg, registered_on=date(2025, 4, 9)), BULLETIN)
    with pytest.raises(ValueError, match="disagree"):
        replace(reg, status=RegistryStatus.UNAVAILABLE)
    with pytest.raises(ValueError, match="disagree"):
        replace(reg, registered_on=None)


@pytest.mark.parametrize(
    "change", [
        {"model": "X100"}, {"term_months": 25}, {"start_from": "registration"},
        {"registration_days": 31}, {"registration_days": None}, {"source": "W-01"},
    ]
)
def test_bulletin_checks_each_supported_field(change):
    assert policy_issues(replace(BULLETIN, **change))


@pytest.mark.parametrize(
    "change", [
        {"model": "X300"}, {"term_months": 12}, {"registration_days": -1},
        {"registration_days": True}, {"start_from": "filing"},
        {"registration_days": None, "start_from": "registration"},
    ]
)
def test_impossible_drafts_are_not_simulated(change):
    with pytest.raises(ValueError):
        replace(BULLETIN, **change)
