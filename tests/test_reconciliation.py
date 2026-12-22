"""Agent choices and correction receipts, using the real tools and an isolated SQLite workspace."""

import json
from shutil import copytree

import pytest
from fastapi.testclient import TestClient

from relay.fixtures import DATA
from relay.investigation import operations
from relay.store import Store
from relay.web.app import create_app
from test_investigation import Investigator
from test_web import ask

CONFIRM = {"confirm": "request_and_recheck"}


def endpoint(parent):
    return f"/api/runs/{parent['run_id']}/reconcile"


def request(c, parent):
    response = c.post(endpoint(parent), json=CONFIRM)
    assert response.status_code == 200
    events = [json.loads(e) for e in response.text.splitlines()]
    assert events[-1]["kind"] == "complete"
    result = events[-1]["run"]
    assert events[:-1] == result["events"]
    return result


def claim(c):
    return next(r for r in c.get("/api/claims").json()["rows"] if r["claim_id"] == "C105")


def test_application_restart_history_reset_and_scope(tmp_path):
    db = tmp_path/"db"
    with TestClient(create_app(db, Investigator, scenario="B")) as c:
        parent = ask(c, "C105. Investigate this claim")
        assert parent["can_reconcile"]
        preview = ask(c, "Ask operations to fix it.", parent["run_id"])
        assert preview["type"] == "correction_preview"
        assert claim(c)["status"] == "needs_review"
        assert c.post(endpoint(parent), json={**CONFIRM,"serial":"LS-850"}).status_code == 422
        assert c.post(endpoint(parent), json={}).status_code == 422
        assert c.post(endpoint(parent), json=CONFIRM, headers={"origin":"https://external.example"}).status_code == 403
        old = ask(c, "List open claims")
        before = c.get("/api/rule").json()
        result = request(c, parent)
        receipt = result["correction_receipt"]
        assert receipt["investigation_id"] == parent["run_id"]
        assert receipt["record"] == {"serial":"LS-805", "status":"registered", "registered_on":"2025-01-14"}
        assert receipt["previous"]["status"] == "not_registered"
        assert result["answer"]["recommendation"]["deadline"] == "2027-01-12"
        assert c.post(endpoint(parent), json=CONFIRM).status_code == 409
        assert c.get("/api/runs/"+parent["run_id"]).json()["turns"][-1]["historical"]
        assert c.get("/api/claims/C105/resolution", params={"at":old["run_id"]}).status_code == 404
        assert not Store(db).open_issues("C105")
        assert c.get("/api/rule").json() == before
    with TestClient(create_app(db, Investigator)) as c:
        assert claim(c)["status"] == "closed"
        recorded = c.get("/api/claims/C105/resolution").json()
        assert recorded["owner"] == "Relay" and recorded["correction_receipt"] == receipt
        assert ask(c, "C105")["answer"]["recommendation"]["decision"] == "within_term"
        assert ask(c, "Recheck all claims under the active rule")["comparison"]["protected"]["C105"]
        assert claim(c)["status"] == "closed"
        assert c.post("/api/reset", json={"confirm":"reset"}).status_code == 200
        assert claim(c)["status"] == "pending"
        assert Store(db).registration("LS-805", DATA).registered_on is None


@pytest.mark.parametrize("history", ["A","C"])
def test_no_automatic_correction_for_missing_or_rejected_evidence(tmp_path,history):
    with TestClient(create_app(tmp_path/"db", Investigator, scenario=history)) as c:
        parent = ask(c, "C105. Investigate this claim")
        assert not parent["can_reconcile"]
        assert c.post(endpoint(parent), json=CONFIRM).status_code == 409
        assert claim(c)["status"] == "needs_review"


@pytest.mark.parametrize("fault", ["serial","date","request","decline","timeout"])
def test_reject_wrong_or_missing_operations_reply(tmp_path, monkeypatch, fault):
    service = operations.request_correction

    def faulty(data, payload):
        reply = service(data, payload)
        if fault == "serial":
            reply["record"]["serial"] = "LS-850"
        if fault == "date":
            reply["record"]["registered_on"] = "2025-01-15"
        if fault == "request":
            reply["request_id"] = "another request"
        if fault == "decline":
            return {"status":"declined"}
        if fault == "timeout":
            raise TimeoutError
        return reply

    db = tmp_path/"db"
    with TestClient(create_app(db, Investigator)) as c:
        parent = ask(c, "C105. Investigate this claim")
        monkeypatch.setattr(operations, "request_correction", faulty)
        attempt = request(c, parent)
        assert attempt["status"] == "incomplete" and not attempt.get("correction_receipt")
        assert claim(c)["status"] == "needs_review"
        assert Store(db).registration("LS-805", DATA).registered_on is None
        monkeypatch.setattr(operations, "request_correction", service)
        assert request(c, parent)["status"] == "verified"


@pytest.mark.parametrize("behavior", ["hold","wrong_batch","wrong_date","revise","invented"])
def test_model_can_abstain_or_revise_but_cannot_force_closure(tmp_path, behavior):
    class Model(Investigator):
        async def generate(self, instructions, prompt, fields):
            reply = await super().generate(instructions,prompt,fields)
            if "submission" in fields:
                state = json.loads(prompt)
                if behavior in ("hold","invented") and "get_registration" in state["observations"]:
                    reply["action"] = "keep_on_hold" if behavior == "hold" else "override_policy"
                if behavior == "wrong_batch" and reply["action"]=="request_registry_correction":
                    reply["submission"]="REG-774"
                if "deadline" in fields and (behavior=="wrong_date" or behavior=="revise" and not state.get("revision")):
                    reply["deadline"]="2099-01-01"
            return reply

    db = tmp_path/"db"
    with TestClient(create_app(db, Model)) as c:
        parent = ask(c, "C105. Investigate this claim")
        result = request(c, parent)
        if behavior=="revise":
            assert result["status"]=="verified" and any(e["kind"]=="revision" for e in result["events"])
            assert claim(c)["status"]=="closed"
        else:
            assert result["status"]=="incomplete" and claim(c)["status"]=="needs_review"
            assert Store(db).registration("LS-805", DATA).registered_on is None


def test_stale_case_and_second_dispute(tmp_path):
    directory = copytree(DATA,tmp_path/"data")
    with TestClient(create_app(tmp_path/"db", Investigator,directory=directory)) as c:
        parent = ask(c, "C105. Investigate this claim")
        file = directory/"investigation/B.json"
        original = file.read_text()
        file.write_text(original.replace("2025-01-14","2025-01-15"))
        assert c.post(endpoint(parent),json=CONFIRM).status_code==409
        file.write_text(original)
        ask(c,"C105. The filing date is wrong.")
        assert c.post(endpoint(parent),json=CONFIRM).status_code==409
        assert "filed_on" in claim(c)["disputes"]


def test_evidence_change_after_operations_reply_cannot_publish_closure(tmp_path):
    directory = copytree(DATA, tmp_path / "data")
    file = directory / "investigation/B.json"
    db = tmp_path / "db"

    class Model(Investigator):
        async def generate(self, instructions, prompt, fields):
            reply = await super().generate(instructions, prompt, fields)
            if reply.get("action") == "close_review":
                file.write_text(file.read_text().replace("2025-01-14", "2025-01-15"))
            return reply

    with TestClient(create_app(db, Model, directory=directory)) as c:
        parent = ask(c, "C105. Investigate this claim")
        result = request(c, parent)
        assert result["status"] == "incomplete"
        assert result["events"][-1]["status"] == "incomplete"
        assert "correction_receipt" not in result and not result["answer"]
        assert claim(c)["status"] == "needs_review"
        assert Store(db).registration("LS-805", directory).registered_on is None
