"""Synthetic records for the local demo. No evaluation data is read here."""

import csv
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .domain.warranty import Claim, Registration, RegistryStatus

DATA = Path(__file__).resolve().parents[1] / "data"


@dataclass(frozen=True)
class Clause:
    id: str
    section: str
    title: str
    status: str
    text: str


def load_policies(directory: Path = DATA) -> dict[str, Clause]:
    raw = json.loads((directory / "policies.json").read_text(encoding="utf-8"))
    standard = {"source": "W-01", "models": ["X100", "X200"], "term_months": 12}
    if raw["initial_rule_version"] != "v1" or raw["active_rules"] != [standard]:
        raise ValueError("Expected a v1 seed with the W-01 standard term")
    clauses = {}
    for row in raw["documents"]:
        clause = Clause(**row)
        if clause.id in clauses:
            raise ValueError(f"Duplicate policy: {clause.id}")
        clauses[clause.id] = clause
    for key, section in (("W-01", "2"), ("B-17", "3"), ("S-04", "1")):
        clause = clauses.get(key)
        if not clause or clause.section != section or clause.status != "approved" or not clause.text.strip():
            raise ValueError(f"Missing approved clause: {key} §{section}")
    return clauses


def _record(path: Path, key: str, value: str) -> dict[str, str]:
    if not value.strip():
        raise ValueError(f"Empty {key}")
    with path.open(encoding="utf-8", newline="") as stream:
        rows = [row for row in csv.DictReader(stream) if row[key] == value]
    if not rows:
        raise KeyError(f"No {key} {value} in {path.name}")
    if len(rows) > 1:
        raise ValueError(f"Duplicate {key} {value} in {path.name}")
    row = rows[0]
    if None in row or None in row.values():
        raise ValueError(f"Malformed record for {value} in {path.name}")
    return row


def _claim(row: dict) -> Claim:
    claim_id = row["claim_id"]
    if not row["serial"].strip():
        raise ValueError(f"Missing serial for {claim_id}")
    return Claim(
        claim_id=claim_id,
        serial=row["serial"],
        model=row["model"],
        purchased_on=date.fromisoformat(row["purchased_on"]),
        filed_on=date.fromisoformat(row["filed_on"]),
        customer_note=row["customer_note"],
    )


def get_claim(claim_id: str, directory: Path = DATA) -> Claim:
    return _claim(_record(directory / "claims.csv", "claim_id", claim_id))


def list_claims(directory: Path = DATA) -> list[Claim]:
    """Read the case directory without opening registry or evaluation records."""
    with (directory / "claims.csv").open(encoding="utf-8", newline="") as stream:
        claims = [_claim(row) for row in csv.DictReader(stream)]
    if len({c.claim_id for c in claims}) != len(claims) or any(not c.claim_id.strip() for c in claims):
        raise ValueError("Claim IDs must be unique and nonempty.")
    return claims


def get_registration(serial: str, directory: Path = DATA) -> Registration:
    row = _record(directory / "registrations.csv", "serial", serial)
    return Registration(
        serial=serial,
        status=RegistryStatus(row["registry_status"]),
        registered_on=date.fromisoformat(row["registered_on"]) if row["registered_on"] else None,
    )
