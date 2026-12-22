"""Test the workspace with real tools, SQLite and a deterministic model double."""

import json

import pytest
from fastapi.testclient import TestClient

from relay.agent.model import ModelError
from relay.web.app import create_app


class FixtureModel:
    name = "workspace tests"

    async def generate(self, instructions, prompt, fields):
        data = json.loads(prompt)
        if "available_reviews" in data:
            return {"first_claim": fields["first_claim"][0]}
        if "submission" in fields:
            menu = data["menu"]
            action = next(key for key in menu if key not in ("get_purchase_order", "get_case_history", "keep_on_hold"))
            reply = dict(action=action, submission="none")
            if action == "request_registry_correction":
                reply["submission"] = next(b["id"] for b in data["submissions"]
                    if any(r["serial"] == data["registry_before"]["serial"] and r["status"] == "accepted"
                           for r in b["rows"]))
            if "deadline" in fields:
                calc = data["observations"]["calculate_recommendation"]
                reply.update(decision=calc["decision"], deadline=calc["deadline"])
            return reply
        if "question" in fields or "serial_intent" in fields or "citations" in fields:
            from test_investigation import Investigator
            return await Investigator().generate(instructions, prompt, fields)
        if "queue_request" in data:
            text = data["queue_request"].lower()
            reply = dict(action="other_turn", scope="unspecified", authority="read", policy="active")
            if text.startswith(("resolve what you can", "clear my backlog", "handle whatever")):
                reply.update(action="delegate_open", scope="open", authority="apply")
            if text.startswith("where did we leave off"):
                reply.update(action="brief_queue", scope="open")
            if "recommended_review" in data and text == "go ahead":
                reply.update(action="open_review")
            if "open_correction" in data and text.startswith("ask operations to fix"):
                reply.update(action="review_correction")
            if text.startswith(("resolve all claims", "process open claims", "process all claims", "resolve open claims")):
                reply.update(action="process_pending", scope="open" if "open" in text else "all", authority="apply")
            if text.startswith("resolve them") and data["previous_list"]:
                reply.update(action="process_pending", scope="listed", authority="apply")
            if text.startswith("rework on all") or text.startswith("recheck all"):
                reply.update(action="recheck_claims", scope="all", authority="apply")
            return reply
        if "filings" in data:
            return {cid: "routine" for cid in fields}
        if "proposal" in data:
            assert set(data) == {"proposal"}
            draft = data["proposal"]
            return {
                "action": "clarify" if draft == "unclear" else "parse_extension",
                "model": "X200", "term_months": "24",
                "registration_days": "30" if "30 days" in draft else "none",
                "start_from": "registration" if "from registration" in draft else "purchase",
            }
        if "action" in fields:
            response = {"action": fields["action"][0]}
            response.update({key: "none" for key in fields if key.startswith("disputed_")})
            if "plan" in fields:
                response["plan"] = "Check claim dates and read the applicable policy."
            return response
        return {key: data.get(key) or data["calculate_recommendation"][key] for key in fields}


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "db.sqlite", FixtureModel)) as c:
        yield c


def ask(client, question, parent=None):
    response = client.post("/api/investigate", json={"question": question, "parent": parent})
    assert response.status_code == 200
    events = [json.loads(line) for line in response.text.splitlines()]
    assert events[-1]["kind"] == "complete"
    if any(e["kind"] == "continuation" for e in events):
        i = next(i for i, e in enumerate(events) if e["kind"] == "continuation")
        assert events[:i] == events[i]["filing"]["events"]
        assert events[i]["child_id"] == events[-1]["run"]["run_id"]
        events = events[i+1:]
    assert events[:-1] == events[-1]["run"]["events"]
    return events[-1]["run"]


def test_workspace_serves_only_public_assets(client):
    assert "What would you like to check?" in client.get("/").text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/.env").status_code == 404
    assert client.get("/evaluation/expected.csv").status_code == 404
    assert client.get("/api/policies").json()["B-17"]["section"] == "3"
    assert client.post("/api/investigate", headers={"origin": "https://other.example"},
                       json={"question": "C101"}).status_code == 403
    assert client.get("/", headers={"host":"other.example"}).status_code == 400


@pytest.mark.parametrize("prompt", [
    "Give me the list of open claims", "Give me the list of opened claims",
    "Please list all claims.", "Which claims are waiting for a review today?",
    "What claims are open?", "Can you show me the claim list?", "Open cases",
    "What are the open claims?", "Can I get a list of all currently open claims?",
])
def test_browse_claims_without_a_model(tmp_path, prompt):
    def no_model():
        pytest.fail("Browsing should never start a model")

    with TestClient(create_app(tmp_path/"db", no_model)) as c:
        run = ask(c, prompt)
        assert run["status"] == run["type"] == "claims"
        result = run["events"][-2]["result"]
        assert result["rows"] == c.get("/api/claims").json()["rows"]
        assert len({r["claim_id"] for r in result["rows"]}) == 15
        assert result["counts"]["open"] == result["counts"]["pending"] == 15
        assert all(not r["disputes"] for r in result["rows"])
        assert c.get("/api/runs/"+run["run_id"]).json()["turns"] == [run]


def test_queue_resolution_and_manual_review(client):
    first = ask(client, "List me the open claims")
    batch = ask(client, "Resolve them based on the policy", first["run_id"])
    assert batch["status"] == "claims"
    board = client.get("/api/claims").json()
    assert board == batch["events"][-2]["result"]
    assert board["counts"] == dict(all=15, closed=9, open=6, needs_review=6, pending=0, disputed=0)
    cases = {r["claim_id"]: r for r in board["rows"]}
    followup = ask(client, "Which ones need my attention?", batch["run_id"])
    assert followup["scope"] == "needs_review"
    assert "B-17" in cases["C101"]["reason"]
    assert "seller" in cases["C105"]["reason"]
    assert "Registry" in cases["C203"]["reason"]
    assert cases["C107"]["owner"] == "Relay"
    assert cases["C107"]["decision"] == "outside_term"
    assert cases["C108"]["decision"] == "within_term"
    assert len(ask(client, "Which claims need human evaluation?")["events"][-2]["result"]["rows"]) == 6
    assert len(ask(client, "Show closed claims")["events"][-2]["result"]["rows"]) == 9
    again = ask(client, "Resolve open claims based on the approved policy")
    assert "resolutions" not in again
    assert client.get("/api/claims").json() == board
    manual = ask(client, "Was C101 filed in time?", batch["run_id"])
    assert client.get("/api/claims").json() == board
    assert client.post("/api/runs/"+manual["run_id"]+"/note").status_code == 200
    current = ask(client, "List open claims")["events"][-2]["result"]
    assert len(current["rows"]) == 5 and "C101" not in {r["claim_id"] for r in current["rows"]}
    assert client.get("/api/rule").json()["version"] == "v1"
    assert client.get("/api/runs/"+first["run_id"]).json()["turns"] == [first]
    ask(client, "C107. The filing date is wrong.")
    assert client.get("/api/claims").json()["counts"]["needs_review"] == 6
    assert "resolutions" not in ask(client, "Process pending claims")


def test_closure_is_read_only_and_bound_to_recorded_evidence(client):
    before = ask(client, "List open claims")
    batch = ask(client, "Process all claims")
    listed = ask(client, "Show closed claims")
    history = client.get("/api/runs").json()
    path = "/api/claims/C104/resolution"
    assert client.get(path, params={"at": before["run_id"]}).status_code == 404
    assert client.get("/api/claims/C101/resolution").status_code == 404
    for claim in listed["events"][-2]["result"]["rows"]:
        cid = claim["claim_id"]
        r = client.get(f"/api/claims/{cid}/resolution", params={"at": listed["run_id"]}).json()
        assert r["owner"] == "Relay" and r["run_id"] == batch["run_id"]
        assert r["finding"] == batch["resolutions"][cid]["finding"]
        assert r["trace"][0]["result"]["claim_id"] == cid
        assert r["status"] == "closed"
    assert history == client.get("/api/runs").json()
    ask(client, "C104. The filing date is wrong.")
    assert client.get(path).status_code == 404
    assert client.get(path, params={"at": listed["run_id"]}).json()["run_id"] == batch["run_id"]
    manual = ask(client, "C101. What is wrong with this claim?")
    assert manual["status"] == "verified" and "B-17" in manual["handoff"]
    assert client.post("/api/runs/"+manual["run_id"]+"/note").status_code == 200
    saved = client.get("/api/claims/C101/resolution").json()
    assert saved["owner"] == "Mina" and saved["run_id"] == manual["run_id"]
    assert saved["finding"] == manual["answer"]["recommendation"]


def test_queue_with_extension_active(tmp_path):
    class Appeals(FixtureModel):
        async def generate(self, instructions, prompt, fields):
            if "queue_request" in json.loads(prompt):
                return await super().generate(instructions, prompt, fields)
            return {cid: "appeal" if cid == "C101" else "routine" for cid in fields}

    with TestClient(create_app(tmp_path/"seeded", Appeals, scenario="A")) as c:
        batch = ask(c, "Process open claims under the current policy")
        assert batch["rule_version"] == "v2"
        assert batch["resolutions"]["C101"]["reason"]
        assert not batch["resolutions"]["C102"]["reason"]
        assert batch["events"][-2]["result"]["counts"]["closed"] == 12


def test_queue_handoff_and_model_failure(tmp_path):
    class Reviewer(FixtureModel):
        async def generate(self, instructions, prompt, fields):
            if "filings" in json.loads(prompt):
                return {cid: ("conflict" if cid == "C108" else "routine") for cid in fields}
            return await super().generate(instructions, prompt, fields)

    db = tmp_path/"db"
    with TestClient(create_app(db, Reviewer)) as c:
        ask(c, "C107. The filing date is wrong.")
        batch = ask(c, "Resolve all claims")
        assert "C107" not in batch["resolutions"]
        assert batch["resolutions"]["C108"]["reason"]
    with TestClient(create_app(db, Reviewer)) as c:
        assert c.get("/api/claims").json()["counts"]["closed"] == 7

    class Failed:
        name = "failed"
        async def generate(self, *args):
            return {}
    with TestClient(create_app(tmp_path/"failure", Failed)) as c:
        assert ask(c, "Resolve all claims")["status"] == "incomplete"
        assert c.get("/api/claims").json()["counts"]["pending"] == 15


@pytest.mark.parametrize("prompt", ["Resolve them", "Do not resolve all claims", "Resolve all claims except C101",
                                    "Resolve C101", "Resolve open claims and approve repairs"])
def test_batch_requires_explicit_scope(client, prompt):
    assert "resolutions" not in ask(client, prompt)
    assert client.get("/api/claims").json()["counts"]["pending"] == 15


def test_claim_list_shows_only_current_disputes(client):
    run = ask(client, "C107. The filing date is wrong.")
    ask(client, "C105. The owner registered right away.")
    ask(client, "C203")

    def held():
        return {c["claim_id"]: c["disputes"] for c in client.get("/api/claims").json()["rows"] if c["disputes"]}

    assert held() == {"C107": ["filed_on"], "C105": ["registration"]}
    response = client.post(f"/api/runs/{run['run_id']}/confirm-fact", json={
        "field": "filed_on", "value": "2026-11-16", "reason": "Checked the original dated submission."})
    assert response.status_code == 200
    assert held() == {"C105": ["registration"]}


@pytest.mark.parametrize("prompt", [
    "Compare claims C101 and C107",
    "List claims and issue refunds", "Check open claim C105", "Which claims were denied?",
])
def test_list_navigation_does_not_swallow_other_requests(client, prompt):
    r = client.post("/api/investigate", json={"question": prompt})
    assert r.headers["X-Relay-Type"] == "filing"


def test_clarification_followup_and_switch(client):
    first = ask(client, "Did we miss an extension?")
    assert first["status"] == "clarify"
    assert [event["kind"] for event in first["events"]] == ["end"]
    second = ask(client, "C101", first["run_id"])
    assert second["resolved_question"] == "Did we miss an extension? (Claim C101)"
    assert second["answer"]["recommendation"]["deadline"] == "2027-04-10"
    third = ask(client, "Did registration matter?", second["run_id"])
    assert "C101" in third["resolved_question"]
    last = ask(client, "What about C106?", third["run_id"])
    assert last["claim_id"] == "C106"
    assert "C101" not in json.dumps(last)
    assert "get_registration" not in [e.get("tool") for e in last["events"]]
    thread = client.get("/api/runs/" + last["run_id"]).json()
    assert thread["turns"] == [first, second, third, last]


def test_save_is_idempotent_scoped_and_survives_restart(client, tmp_path):
    run = ask(client, "Why was C101 denied?")
    url = "/api/runs/" + run["run_id"]
    notes = client.post(url + "/note").json()
    assert len(notes) == 1
    assert notes[0]["author"] == "Mina" and notes[0]["rule_version"] == "v1"
    assert notes[0]["finding"] == run["answer"]
    assert client.post(url + "/note", json={"claim_id": "C106", "author": "Other"}).json() == notes
    with TestClient(create_app(tmp_path / "db.sqlite", FixtureModel)) as fresh:
        assert fresh.get(url).json() == {"turns": [run], "notes": notes}
        assert fresh.get("/api/runs").json()[0]["id"] == run["run_id"]
        later = ask(fresh, "C101")
        assert later["answer"]["standard"]["decision"] == "outside_term"
        assert fresh.get("/api/runs/" + later["run_id"]).json()["notes"] == notes
        other = ask(fresh, "C106")
        assert fresh.get("/api/runs/" + other["run_id"]).json()["notes"] == []


@pytest.mark.parametrize("question", ["C203", "C999", "C101 and C102", "No claim"])
def test_unverified_and_unresolved_results_cannot_be_saved(client, question):
    run = ask(client, question)
    assert client.post("/api/runs/" + run["run_id"] + "/note").status_code == 409


def test_missing_config_and_invalid_requests(client, tmp_path):
    def missing():
        raise ModelError("No API key")
    with TestClient(create_app(tmp_path / "db.sqlite", missing)) as empty:
        assert empty.post("/api/investigate", json={"question":"C101"}).status_code == 503
    assert client.post("/api/investigate", json={"question":"  "}).status_code == 422
    assert client.post("/api/investigate", json={"question":"C101","parent":"a"*32}).status_code == 404
    assert client.get("/api/runs/unknown").status_code == 404
    assert client.post("/api/runs/unknown/note").status_code == 404
