"""Team rules and policy reads are independent of claim investigations and queue writes."""
import json

import pytest
from fastapi.testclient import TestClient

from relay.store import Store
from relay.web.app import create_app
from test_web import FixtureModel, ask
from test_approval import NARROW, confirm, preview

QUESTION = "What is the team rule v2 about?"


def offline():
    pytest.fail("An explicit rule lookup should work offline")


def tools(r):
    return [e["tool"] for e in r["events"] if e["kind"] == "call"]


def test_rule_question_before_approval_and_seeded_workspace(tmp_path):
    for scenario in (None, "B"):
        with TestClient(create_app(tmp_path/(scenario or "empty"), offline, scenario=scenario)) as c:
            result = ask(c, QUESTION)
            assert result["type"] == "knowledge" and result["status"] == "policy"
            assert result["title"] == ("Team rule v2 · active" if scenario else "Team rule v2 · not active")
            assert "24 months from purchase" in result["message"] and "30 inclusive" in result["message"]
            assert tools(result) == ["get_team_rule", "read_warranty_sources"]
            assert "claim_id" not in result and "change_id" not in result
            assert result["citations"] == ["W-01 §2", "B-17 §3"]
            receipt = ask(c, "Who approved it?", result["run_id"])
            assert "Mina" not in receipt["message"]
            assert ("no approval receipt" if scenario else "not been activated") in receipt["message"]
            assert "Unknown" in ask(c, "What is rule v3?")["title"]
            assert c.post("/api/runs/"+result["run_id"]+"/note").status_code == 409
            assert c.post("/api/previews",json={"run_id":result["run_id"],"text":NARROW}).status_code == 409


def test_history_and_real_decisions_are_separate_across_restart(tmp_path):
    db = tmp_path/"workspace"
    with TestClient(create_app(db, FixtureModel)) as c:
        ask(c, "Process pending claims")
        case = ask(c, "C101")
        assert confirm(c, preview(c, case, NARROW)).status_code == 200
        ask(c, "Work through open filings under the active rule")
        before = Store(db).claim_progress()
        rule = c.get("/api/rule").json()
    with TestClient(create_app(db, offline)) as c:
        detail = ask(c, QUESTION, case["run_id"])
        assert detail["context_id"] == "C101" and "claim_id" not in detail
        assert detail["change_id"] == rule["change_id"]
        receipt = ask(c, "When was it activated?", detail["run_id"])
        assert rule["approved_at"][:10] in receipt["message"] and rule["approved_by"] in receipt["message"]
        replay = ask(c, "Which claims changed in testing?", receipt["run_id"])
        assert "12 of 12" in replay["message"] and "C201" not in replay["message"]
        actual = ask(c, "Which filings were closed under this rule?", replay["run_id"])
        assert tools(actual) == ["get_team_rule", "list_rule_decisions"]
        assert sorted(actual["events"][-2]["result"]["ids"]) == ["C101","C102","C103","C201"]
        earlier = ask(c, "Which claims were closed under v1?")
        assert len(earlier["events"][-2]["result"]["ids"]) == 9
        assert "C201" not in earlier["message"]
        comparison = ask(c, "Compare team rule v1 and v2")
        assert "V1 applied 12" in comparison["message"] and "V2 adds" in comparison["message"]
        assert Store(db).claim_progress() == before and c.get("/api/rule").json() == rule
        assert c.get("/api/runs/"+actual["run_id"]).json()["turns"][-1] == actual


def test_explicit_sources_are_scoped_and_read_only(tmp_path):
    with TestClient(create_app(tmp_path/"db", offline)) as c:
        for q, source in [("What claims are covered by B-17?", "B-17"), ("Explain S-04", "S-04"),
                          ("What does W-01 say?", "W-01")]:
            resp = c.post("/api/investigate", json={"question":q})
            assert resp.headers["X-Relay-Type"] == "knowledge"
            r = json.loads(resp.text.splitlines()[-1])["run"]
            assert r["status"] == "policy" and not r.get("resolutions")
            assert list(r["events"][-2]["result"]) == [source]
            assert c.get("/api/policies").json()[source]["text"] in r["message"]


def test_model_can_request_knowledge_and_claim_commands_keep_their_routes(tmp_path):
    class Model(FixtureModel):
        async def generate(self, instructions, prompt, fields):
            if "queue_request" in json.loads(prompt) and "signed off" in prompt:
                assert "rule_history" in fields["action"]
                return dict(action="rule_history", authority="read", scope="unspecified", policy="active")
            return await super().generate(instructions,prompt,fields)

    with TestClient(create_app(tmp_path/"db", Model)) as c:
        r = ask(c, "Who signed off on our extended warranty?")
        assert r["topic"] == "rule_history" and r["model"] == Model.name
        assert ask(c, "Change the team rule to give every printer 24 months")["status"] == "proposal"
        assert ask(c, "Was C103 filed on time under rule v1?")["claim_id"] == "C103"
        assert ask(c, "Recheck all claims under the active rule")["operation"] == "recheck_claims"


def test_library_is_browsable_without_inference(tmp_path):
    with TestClient(create_app(tmp_path/"db",offline)) as c:
        r = ask(c, "Show me the knowledge base")
        docs = r["events"][-2]["result"]
        assert r["topic"] == "library"
        assert {"W-01","S-04","B-17","approval","evidence","verification","automatic"} <= set(docs)
        assert docs["B-17"] == c.get("/api/policies").json()["B-17"]
        assert docs["approval"]["status"] == "operating guide"
        assert "C101" not in json.dumps(docs)


@pytest.mark.parametrize("support", ["supported","unsupported","missing","invalid_key"])
def test_general_answers_must_be_supported_and_have_no_authority(tmp_path, support):
    class Model(FixtureModel):
        async def generate(self, instructions, prompt, fields):
            data = json.loads(prompt)
            if "queue_request" in data:
                assert "ask_knowledge" in fields["action"]
                return dict(action="ask_knowledge", authority="read", scope="unspecified", policy="active")
            if "primary" in fields:
                assert "S-04" in fields["primary"] and "outage" in fields["primary"]
                assert "claim_id" not in data and "approval" in data["sources"]
                return dict(primary="S-04" if support!="invalid_key" else "external",
                            second="outage", third="none",
                            response="Hold the claim if registration changes the outcome." if support=="supported"
                            else "Authorize every repair immediately.")
            assert set(data["sources"]) == {"S-04","outage"}
            return {"support": support}

    db = tmp_path / "db"
    with TestClient(create_app(db, Model)) as c:
        before = Store(db).claim_progress()
        r = ask(c,"How are we supposed to handle the registration portal being down?")
        assert r["topic"] == "ask_knowledge" and r["answer"] is None
        assert "Authorize every repair" not in json.dumps(r)
        if support != "invalid_key":
            check = next(e for e in r["events"] if e["kind"] == "source_check")
            assert check["support"] == support and check["citations"] == ["S-04 §1", "Unavailable registry"]
        if support == "supported":
            assert r["support"] == "checked" and r["sources"] == ["S-04","outage"]
            assert "Hold the claim" in r["message"]
        elif support=="unsupported":
            assert r["support"] == "passages_only" and "S-04 §1" in r["message"]
        elif support=="missing":
            assert r["title"] == "No supporting rule found"
        else:
            assert r["title"] == "Answer unavailable"
        assert Store(db).claim_progress() == before
        assert c.post("/api/runs/"+r["run_id"]+"/note").status_code == 409
