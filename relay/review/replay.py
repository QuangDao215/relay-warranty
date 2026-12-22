"""Score the fixed replay cohort. Keep the answer key inside this module."""

import csv
from dataclasses import dataclass
from pathlib import Path

from relay.domain.policy import policy_issues
from relay.domain.warranty import Decision, Extension, Finding, evaluate
from relay.fixtures import DATA, get_claim, get_registration, load_policies

ANSWER_KEY = DATA.parent / "evaluation" / "expected.csv"
# Explicit membership prevents a mislabeled holdout from entering a comparison.
REPLAY_IDS = tuple(f"C{i}" for i in range(101, 113))


def _labels(path: Path) -> dict[str, Decision]:
    labels = {}
    with path.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            if row["split"] != "replay":
                continue
            key = row["claim_id"]
            if key not in REPLAY_IDS or key in labels:
                raise ValueError(f"Unexpected or duplicate replay ID: {key}")
            labels[key] = Decision(row["expected_decision"])
    missing = set(REPLAY_IDS) - labels.keys()
    if missing:
        raise ValueError(f"Incomplete replay labels: {sorted(missing)}")
    return labels


@dataclass(frozen=True)
class Row:
    claim_id: str
    baseline: Finding
    proposed: Finding
    expected: Decision

    @property
    def effect(self) -> str:
        if self.baseline.decision == self.proposed.decision:
            if self.baseline.deadline != self.proposed.deadline:
                return "deadline_only"
            return "unchanged"
        if self.proposed.decision == self.expected:
            return "corrected"
        if self.baseline.decision == self.expected:
            return "regression"
        return "still_wrong"


@dataclass(frozen=True)
class Comparison:
    rows: tuple[Row, ...]
    issues: tuple[str, ...]

    @property
    def baseline_correct(self) -> int:
        return sum(row.baseline.decision == row.expected for row in self.rows)

    @property
    def proposed_correct(self) -> int:
        return sum(row.proposed.decision == row.expected for row in self.rows)

    def affected(self, effect: str) -> tuple[str, ...]:
        return tuple(row.claim_id for row in self.rows if row.effect == effect)


def compare(
    draft: Extension,
    *,
    baseline: Extension | None = None,
    directory: Path = DATA,
    answer_key: Path = ANSWER_KEY,
) -> Comparison:
    """Produce a complete preview or fail. Never update claims or activate a rule."""
    load_policies(directory)
    issues = policy_issues(draft)
    rows = [row for _, _, row in replay_rows(draft, baseline, directory, answer_key)]
    return Comparison(tuple(rows), issues)


def replay_rows(draft: Extension, baseline: Extension | None, directory: Path, answer_key: Path):
    """Yield the exact records used so the UI can report progress and audit changes."""
    labels = _labels(answer_key)
    for key in REPLAY_IDS:
        claim = get_claim(key, directory)
        registration = get_registration(claim.serial, directory)
        before = evaluate(claim, registration, baseline)
        after = evaluate(claim, registration, draft)
        yield claim, registration, Row(key, before, after, labels[key])
