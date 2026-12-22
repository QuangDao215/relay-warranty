import json
from concurrent.futures import ThreadPoolExecutor
from shutil import copytree

import pytest
from fastapi.testclient import TestClient

from relay.fixtures import DATA
from relay.review.replay import ANSWER_KEY, REPLAY_IDS
from relay.review.workflow import Reviews
from relay.store import Store
from relay.web.app import create_app
from test_web import FixtureModel, ask

BROAD = "Give every X200 printer a 24-month warranty."
NARROW = "Give X200 printers registered within 30 days 24 months from purchase."


@pytest.fixture
def workspace(tmp_path):
    db = tmp_path / "db"
    directory = copytree(DATA, tmp_path / "data")
    labels = tmp_path / "expected.csv"
    labels.write_bytes(ANSWER_KEY.read_bytes())
    with TestClient(create_app(db, FixtureModel, directory=directory, answer_key=labels)) as client:
        run = ask(client, "Why was C101 denied?")
        yield client, run, db, directory, labels


def preview(client, run, text, **options):
    response = client.post("/api/previews", json={"run_id": run["run_id"], "text": text, **options})
    assert response.status_code == 200
    events = [json.loads(line) for line in response.text.splitlines()]
    assert events[0]["kind"] == "interpreting"
    assert [e["checked"] for e in events if e["kind"] == "progress"] == list(range(1, 13))
    assert events[-1]["kind"] == "complete"
    return events[-1]["preview"]


def confirm(client, draft):
    return client.post(f"/api/previews/{draft['id']}/activate", json={"confirm": "activate"})


def test_flow_and_persistence(workspace):
    client, run, db, *_ = workspace
    path = "/api/runs/" + run["run_id"]
    before = client.post(path + "/note").json()
    a = preview(client, run, BROAD)
    assert a["report"]["matches"] == 10 and not a["report"]["eligible"]
    assert [r["claim_id"] for r in a["report"]["rows"] if r["effect"] == "regression"] == ["C104", "C105"]
    assert confirm(client, a).status_code == 409
    b = preview(client, run, a["suggestion"], previous=a["id"], use_suggestion=True)
    assert b["prior"]["text"] == BROAD and b["draft"] == "B"
    assert b["report"]["matches"] == 12 and b["report"]["eligible"]
    assert tuple(r["claim_id"] for r in b["report"]["rows"]) == REPLAY_IDS
    assert client.get("/api/rule").json()["version"] == "v1"
    url = f"/api/previews/{b['id']}/activate"
    assert client.post(url).status_code == 422
    assert client.post(url, json={"confirm": "activate", "rule": {}}).status_code == 422
    receipt = confirm(client, b).json()
    assert receipt["version"] == "v2" and receipt["approved_by"] == "Mina"
    assert receipt["corrected"] == ["C101", "C102", "C103"]
    with TestClient(create_app(db, FixtureModel)) as fresh:
        assert confirm(fresh, b).json() == receipt == fresh.get("/api/rule").json()
        assert fresh.get(path).json() == {"turns": [run], "notes": before}
        assert run["answer"]["active_result"]["decision"] == "outside_term"
        assert ask(fresh, "C101")["answer"]["active_result"]["decision"] == "within_term"
        for key, decision in (("C201", "within_term"), ("C202", "outside_term"), ("C203", "needs_review")):
            result = ask(fresh, key)
            assert result["rule_version"] == "v2"
            assert result["active_rule"] == receipt
            assert result["answer"]["active_result"]["decision"] == decision
            assert any(e.get("arguments") == {"basis":"v2"} for e in result["events"])


def test_wrong_start_blocked_even_when_all_verdicts_match(workspace):
    client, run, *_ = workspace
    draft = preview(client, run, NARROW.replace("from purchase", "from registration"))
    assert draft["report"]["matches"] == 12
    assert draft["report"]["issues"] == ["Count the term from purchase."]
    assert confirm(client, draft).status_code == 409


@pytest.mark.parametrize("changed", ["policy", "registration", "label", "partial", "discard", "edit"])
def test_invalidated_or_stale_cannot_activate(workspace, changed):
    client, run, db, directory, labels = workspace
    draft = preview(client, run, NARROW)
    if changed == "policy":
        policy = directory / "policies.json"
        policy.write_text(policy.read_text().replace("Day 30 qualifies.", "Day 30 is eligible."))
    elif changed == "registration":
        registry = directory / "registrations.csv"
        registry.write_text(registry.read_text().replace("2025-04-22", "2025-04-23"))
    elif changed == "label":
        labels.write_text(labels.read_text().replace("C102,replay,within", "C102,replay,outside"))
    elif changed == "partial":
        labels.write_text(labels.read_text().replace("C102,replay", "C102,holdout"))
    elif changed == "discard":
        assert client.delete("/api/previews/" + draft["id"]).status_code == 200
    else:
        preview(client, run, BROAD, previous=draft["id"])
    assert confirm(client, draft).status_code == 409
    assert Reviews(Store(db)).active()["version"] == "v1"


def test_concurrent_duplicate_activation_and_other_tab(workspace):
    client, run, db, *_ = workspace
    draft = preview(client, run, NARROW)
    other = preview(client, ask(client, "C102"), NARROW)
    with ThreadPoolExecutor(max_workers=2) as pool:
        one, two = pool.map(Reviews(Store(db)).activate, [draft["id"]]*2)
    assert one == two
    assert confirm(client, other).status_code == 409
    with Store(db).connect() as connection:
        assert connection.execute("SELECT count(*) FROM rule_changes").fetchone()[0] == 1


def test_stale_preview_stays_invalid_after_input_is_restored(workspace):
    client, run, _, directory, _ = workspace
    draft = preview(client, run, NARROW)
    registry = directory / "registrations.csv"
    initial = registry.read_text()
    registry.write_text(initial.replace("2025-04-22", "2025-04-23"))
    assert "registration for C101 changed" in confirm(client, draft).json()["detail"]
    registry.write_text(initial)
    assert confirm(client, draft).status_code == 409
    assert confirm(client, preview(client, run, NARROW)).status_code == 200


def test_unsupported_request_and_incomplete_replay(workspace):
    client, run, db, _, labels = workspace
    for text in ("unclear", BROAD):
        labels.write_text("")
        response = client.post("/api/previews", json={"run_id":run["run_id"], "text":text})
        assert json.loads(response.text.splitlines()[-1])["kind"] == "failed"
    with Store(db).connect() as conn:
        assert conn.execute("SELECT count(*) FROM previews").fetchone()[0] == 0
