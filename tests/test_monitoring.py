"""History is derived from recorded attempts, including unsuccessful outcomes."""

import json

import pytest
from fastapi.testclient import TestClient

from relay.demo import session_path
from relay.store import Store
from relay.web.app import create_app
from test_web import FixtureModel, ask


class TimeoutAfterLookup(FixtureModel):
    async def generate(self, instructions, prompt, fields):
        if json.loads(prompt).get("observations"):
            raise TimeoutError
        return await super().generate(instructions, prompt, fields)


class BadDeadline(FixtureModel):
    def __init__(self, always=False):
        self.always = always

    async def generate(self, instructions, prompt, fields):
        response = await super().generate(instructions, prompt, fields)
        if "deadline" in fields and (self.always or "correction" not in json.loads(prompt)):
            response["deadline"] = "2027-04-22"
        return response


def test_retry_after_restart_reuses_resolved_question_and_preserves_timeout(tmp_path):
    db = tmp_path / "trial.db"
    with TestClient(create_app(db, TimeoutAfterLookup)) as client:
        intro = ask(client, "Did we miss an extension?")
        first = ask(client, "C101", intro["run_id"])
        assert first["status"] == "timeout" and first["answer"] is None
        assert client.post("/api/runs/" + first["run_id"] + "/note").status_code == 409
        assert first["events"][-2]["kind"] == "observation"
    with TestClient(create_app(db, FixtureModel)) as client:
        retry = {"parent": first["run_id"], "retry": True}
        assert client.post("/api/investigate", json={**retry, "question":"C203"}).status_code == 409
        res = client.post("/api/investigate", json={**retry, "question":"C101"})
        second = json.loads(res.text.splitlines()[-1])["run"]
        assert second["resolved_question"] == "Did we miss an extension? (Claim C101)"
        assert second["status"] == "verified"
        assert client.get("/api/runs/" + second["run_id"]).json()["turns"] == [intro, first, second]
        done, timeout, clarify = client.get("/api/runs").json()
        assert done["retry_of"] == first["run_id"]
        assert done["verification"] == "passed" and done["calls"] == 6
        assert timeout["status"] == "timeout" and timeout["calls"] == 1
        assert timeout["verification"] == clarify["verification"] == "not_run"
        assert timeout["elapsed_ms"] == first["elapsed_ms"]
        assert clarify["status"] == "clarify" and clarify["calls"] == 0
        assert done["model"] == FixtureModel.name and done["rule_version"] == "v1"
        assert "events" not in done and "answer" not in done


@pytest.mark.parametrize("always,expected", [(True,"failed"), (False,"passed")])
def test_history_records_verifier_revision(tmp_path, always, expected):
    with TestClient(create_app(tmp_path / "trial", lambda: BadDeadline(always))) as client:
        run = ask(client, "C101")
        item, = client.get("/api/runs").json()
        assert item["revisions"] == 1 and item["verification"] == expected
        assert item["status"] == ("incomplete" if always else "verified")
        assert item["tool_errors"] == 0
        assert (run["answer"] is None) == always


def test_review_is_distinct_from_a_failed_tool(tmp_path):
    with TestClient(create_app(tmp_path / "trial", FixtureModel)) as client:
        result = ask(client, "C203")
        assert result["answer"]["registration_cutoff"] == "2025-07-15"
        assert result["answer"]["recommendation"]["deadline"] is None
        ask(client, "C999")
        missing, review = client.get("/api/runs").json()
        assert missing["tool_errors"] == 1 and missing["status"] == "clarify"
        assert review["tool_errors"] == 0
        assert review["status"] == "needs_review" and review["verification"] == "passed"


def test_rehearsal_reset_is_non_destructive(tmp_path):
    first = session_path(None, tmp_path)
    session = first.parent.name
    with TestClient(create_app(first, FixtureModel, demo_session=session)) as client:
        ask(client, "C101")
        assert client.get("/api/rule").headers["X-Relay-Demo"] == session
    second = session_path(None, tmp_path)
    assert second != first and Store(second).history() == []
    assert Store(session_path(session, tmp_path)).history()[0]["claim_id"] == "C101"
    for invalid in ("../../runtime", "f"*13, "bad"):
        with pytest.raises(ValueError):
            session_path(invalid, tmp_path)
