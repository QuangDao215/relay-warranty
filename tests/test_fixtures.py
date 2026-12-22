import json
from shutil import copytree

import pytest

from relay.domain.policy import BULLETIN
from relay.fixtures import DATA, get_claim, get_registration, load_policies
from relay.review.replay import compare


def test_unknown_ids_do_not_fall_back_to_other_cases():
    with pytest.raises(KeyError):
        get_claim("C999")
    with pytest.raises(KeyError):
        get_registration("LS-999")


def test_duplicate_serial_is_ambiguous(tmp_path):
    records = (DATA / "registrations.csv").read_text().splitlines()
    (tmp_path / "registrations.csv").write_text("\n".join(records + [records[1]]))
    with pytest.raises(ValueError, match="Duplicate serial"):
        get_registration("LS-801", tmp_path)


def test_invalid_calendar_date(tmp_path):
    records = (DATA / "claims.csv").read_text()
    (tmp_path / "claims.csv").write_text(records.replace("2025-04-10", "2025-02-29"))
    with pytest.raises(ValueError):
        get_claim("C101", tmp_path)


def test_replay_requires_an_approved_bulletin(tmp_path):
    assert load_policies()["B-17"].section == "3"
    raw = json.loads((DATA / "policies.json").read_text())
    for doc in raw["documents"]:
        if doc["id"] == "B-17":
            doc["status"] = "draft"
    (tmp_path / "policies.json").write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="B-17"):
        compare(BULLETIN, directory=tmp_path)


def test_replay_uses_actual_registration_records(tmp_path):
    directory = copytree(DATA, tmp_path / "fixtures")
    registry = directory / "registrations.csv"
    registry.write_text(registry.read_text().replace("2025-04-22", "2025-05-11"))
    result = compare(BULLETIN, directory=directory)
    assert result.proposed_correct == 11
    assert result.affected("corrected") == ("C102", "C103")
    assert result.rows[0].proposed.reason == "late_registration"
