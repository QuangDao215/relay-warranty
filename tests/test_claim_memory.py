"""Status questions read the workspace's existing decisions, including across chats."""

import json

from fastapi.testclient import TestClient

from relay.store import Store
from relay.web.app import create_app
from test_investigation import Investigator
from test_web import FixtureModel, ask, client


def memory(run):
    assert run["type"] == "recall" and run["status"] == "explanation"
    assert not run["answer"]
    assert [e["tool"] for e in run["events"] if e["kind"] == "call"] == ["get_claim_status"]
    return next(e["result"] for e in run["events"] if e["kind"] == "observation")


def test_cross_chat_followups_return_and_reset(tmp_path):
    path = tmp_path / "workspace"
    with TestClient(create_app(path, Investigator, scenario="B")) as c:
        ask(c, "Process pending claims")
        review = ask(c, "C105. Investigate this claim")
        reply = c.post(f"/api/runs/{review['run_id']}/reconcile", json={"confirm": "request_and_recheck"})
        resolved = json.loads(reply.text.splitlines()[-1])["run"]
        other = ask(c, "C203. Investigate this claim")
        before = Store(path).claim_progress()

    def no_model():
        raise AssertionError("A direct request for saved status should work offline")

    with TestClient(create_app(path, no_model)) as c:
        first = ask(c, "Did we resolve the C105?", other["run_id"])
        row = memory(first)
        assert first["resume"]["run_id"] == other["run_id"]
        assert row["status"] == "closed" and row["source_id"] == resolved["run_id"]
        assert "REG-816" in row["summary"] and "2027-01-12" in row["summary"]
        saved = c.get("/api/claims/C105/resolution", params={"at": first["run_id"]}).json()
        assert saved["correction_receipt"] == resolved["correction_receipt"]
        assert c.get("/api/claims/C103/resolution", params={"at": first["run_id"]}).status_code == 404
        second = ask(c, "How about C103?", first["run_id"])
        assert memory(second)["status"] == "closed"
        assert second["resume"] == first["resume"]
        assert memory(ask(c, "Did we resolve it?", second["run_id"]))["claim_id"] == "C103"
        assert memory(ask(c, "Is C-203 still open?"))["status"] == "needs_review"
        assert memory(ask(c, "Did we resolve C105?")) == row
        assert Store(path).claim_progress() == before
        assert c.post("/api/reset", json={"confirm":"reset"}).status_code == 200
        assert memory(ask(c, "Did we resolve C105?"))["status"] == "pending"


def test_calculation_is_not_closure_and_new_disputes_win(client):
    check = ask(client, "C101")
    assert check["status"] == "verified"
    assert memory(ask(client, "Status of C101"))["status"] == "pending"
    assert client.post("/api/runs/" + check["run_id"] + "/note").status_code == 200
    saved = ask(client, "How did we resolve C101?")
    assert memory(saved)["owner"] == "Mina"
    assert memory(ask(client, "Did we resolve C999?"))["status"] == "unknown"
    ask(client, "C101. The filing date is wrong.")
    current = memory(ask(client, "Is C101 closed?"))
    assert current["status"] == "needs_review" and "filed_on" in current["disputes"]
    assert "source_id" not in current
    snapshot = client.get("/api/claims/C101/resolution", params={"at": saved["run_id"]})
    assert snapshot.json()["run_id"] == check["run_id"]


def test_agent_can_choose_memory_but_explicit_recheck_still_works(tmp_path):
    class Model(FixtureModel):
        async def generate(self, instructions, prompt, fields):
            data = json.loads(prompt)
            if "recall_previous" in fields.get("action", []) and "put it to bed" in data["queue_request"]:
                return dict(action="recall_previous", scope="unspecified", authority="read", policy="active")
            if "get_claim_status" in fields.get("action", []) and "where we landed" in data["question"]:
                return {"plan": "Look up the recorded decision", "action": "get_claim_status"}
            return await super().generate(instructions, prompt, fields)

    with TestClient(create_app(tmp_path / "db", Model)) as c:
        ask(c, "Process pending claims")
        answer = ask(c, "Remind me where we landed on C104.")
        assert memory(answer)["decision"] == "outside_term"
        assert answer["model"] == Model.name
        implicit = ask(c, "Were we able to put it to bed?", answer["run_id"])
        assert memory(implicit) == memory(answer)
        fresh = ask(c, "Recheck C104 from scratch", answer["run_id"])
        assert fresh["status"] == "verified" and fresh["answer"]
        assert any(e.get("action") == "get_registration" for e in fresh["events"])
        pair = ask(c, "Did we resolve C104 and C105?")
        assert pair["status"] == "claims" and pair["operation"] == "list_claims"
        assert set(pair["selected_ids"]) == {"C104", "C105"}
        assert "resolutions" not in pair
        assert ask(c, "What if C104 was registered on day 2?")["status"] == "scenario"


def test_memory_retry_stays_read_only(client, monkeypatch):
    from relay.web import claims

    ask(client, "Process pending claims")
    before = client.get("/api/claims").json()
    with monkeypatch.context() as patch:
        def broken(*args):
            raise ValueError("Inconsistent receipt")
        patch.setattr(claims, "recorded_closure", broken)
        failed = ask(client, "Did we resolve C104?")
        assert failed["status"] == "incomplete" and failed["type"] == "recall"
    retry = {"parent": failed["run_id"], "question": failed["question"], "retry": True}
    response = client.post("/api/investigate", json=retry)
    run = json.loads(response.text.splitlines()[-1])["run"]
    assert memory(run)["status"] == "closed" and run["retry_of"] == failed["run_id"]
    assert client.get("/api/claims").json() == before
    retry["question"] = "Recheck C104"
    assert client.post("/api/investigate", json=retry).status_code == 409
