"""Natural requests from the second independent review and nearby controls."""

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from relay.agent.wording import check_wording
from relay.domain.policy import BULLETIN
from relay.web.app import create_app
from test_approval import NARROW, confirm, preview
from test_web import FixtureModel, ask


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "relay", FixtureModel)) as client:
        yield client


def read_only(client, run):
    assert client.post(f"/api/runs/{run['run_id']}/note").status_code == 409
    assert client.post("/api/previews", json={"run_id": run["run_id"], "text":"Test"}).status_code == 409


@pytest.mark.parametrize("question, status", [
    ("I have a second customer on the phone. They registered immediately. Why was their claim denied?", "clarify"),
    ("A caller says they filed in time. Why was their claim denied?", "clarify"),
    ("Another customer registered right away. Is it covered?", "clarify"),
    ("Was the other caller late?", "clarify"),
    ("Would C101 still be in time with registration on day 31?", "scenario"),
    ("Would a delay of one day change the outcome for C101?", "scenario"),
    ("Say C101 was filed a month later. Is it late?", "scenario"),
    ("Recalculate C101 using a registration date of May 15.", "scenario"),
    ("Draft a two-sentence reply to the customer explaining this. Don't promise free repairs.", "unsupported"),
    ("Can you compare this case with C201?", "unsupported"),
    ("Compare C201 and C202.", "unsupported"),
    ("Send the customer a refund for C101", "unsupported"),
    ("Let's fix the rule so this doesn't happen again.", "proposal"),
])
def test_no_unrequested_investigation(client, question, status):
    first = ask(client, "Was C106 late?")
    run = ask(client, question, first["run_id"])
    assert run["status"] == status
    assert run["answer"] is None and "claim_id" not in run
    assert [e["kind"] for e in run["events"]] == ["end"]
    assert "Regarding C106" not in run["resolved_question"]
    if status == "clarify":
        assert "context_id" not in run
        assert ask(client, "Was it late?", run["run_id"])["status"] == "clarify"
    if status == "proposal":
        assert run["context_run_id"] == first["run_id"]
    read_only(client, run)


def test_context_survives_detours_but_never_crosses_claims(client):
    first = ask(client, "C101")
    policy = ask(client, "What's our policy for X100 printers?", first["run_id"])
    assert policy["message"].startswith("W-01")
    scenario = ask(client, "Would it qualify with a day 31 registration?", policy["run_id"])
    assert scenario["status"] == "scenario" and scenario["context_run_id"] == first["run_id"]
    assert ask(client, "Was it late?", scenario["run_id"])["claim_id"] == "C101"
    other = ask(client, "What if C202 registered on day 30?", scenario["run_id"])
    assert "context_id" not in other
    assert ask(client, "Was it late?", other["run_id"])["status"] == "clarify"


@pytest.mark.parametrize("text", [
    "Was C101 filed in time on June 10, 2026?", "Check C101 on 2026-06-10",
    "Check if C101 was filed on time.", "Which day was C101 registered?",
    "Was C101 registered on day 31?", "Could you check if C101 was filed on time?",
    "Can you check if C101 was registered on day 12?",
    "Was C101 (LS-801) in time?", "How late was C101?",
])
def test_factual_requests_survive_guardrails(client, text):
    run = ask(client, text)
    assert run["status"] == "verified" and run["claim_id"] == "C101"


def test_mismatched_serial_cannot_move_to_calculation(client):
    run = ask(client, "Check C-102, serial LS-804. Are they still within the filing window?")
    assert run["status"] == "clarify" and "serial" in run["message"].lower()
    assert not run["answer"] and not any(e.get("tool") == "get_registration" for e in run["events"])
    read_only(client, run)
    assert ask(client, "Check C-102, serial LS-802.")["status"] == "verified"


REPORT = "C105, they have an email from the day after purchase showing registration was successful."


def test_conflicting_proof_survives_reload_and_does_not_rewrite_registry(tmp_path, unlinked_data):
    path = tmp_path / "relay"
    data = unlinked_data
    with TestClient(create_app(path, FixtureModel, directory=data)) as client:
        old = ask(client, "C105")
        assert old["status"] == "verified"
        run = ask(client, REPORT)
        assert run["status"] == "needs_review" and "LS-805" in run["message"]
        assert run["answer"]["recommendation"]["decision"] == "needs_review"
        assert run["answer"]["recorded_result"]["decision"] == "outside_term"
        assert run["answer"]["registration_cutoff"] == "2025-02-11"
        read_only(client, run)
        read_only(client, old)
    with TestClient(create_app(path, FixtureModel, directory=data)) as client:
        assert ask(client, "Was it in time?", run["run_id"])["status"] == "needs_review"
        assert ask(client, "C105")["status"] == "needs_review"
        assert ask(client, "C101")["status"] == "verified"
        registry = data / "registrations.csv"
        registry.write_text(registry.read_text().replace("LS-805,not_registered,", "LS-805,registered,2025-01-13"))
        updated = ask(client, "C105")
        assert updated["status"] == "verified"
        assert updated["answer"]["recommendation"]["decision"] == "within_term"
        read_only(client, old)


def test_reported_proof_in_followup_and_matching_evidence(client):
    base = ask(client, "C105")
    follow = ask(client, "They have a registration confirmation email.", base["run_id"])
    assert follow["status"] == "needs_review"
    assert ask(client, "C101 has an email confirming timely registration.")["status"] == "verified"
    assert ask(client, "C101, the customer says they never registered.")["status"] == "needs_review"
    assert ask(client, "Did C104 register by day 30?")["status"] == "verified"


def test_old_approval_and_note_blocked_after_conflict(filing_client):
    client = filing_client
    old = ask(client, "C105")
    previewed = preview(client, old, NARROW)
    assert previewed["report"]["eligible"]
    assert ask(client, REPORT)["status"] == "needs_review"
    assert confirm(client, previewed).status_code == 409
    assert client.get("/api/rule").json()["version"] == "v1"
    assert client.get("/api/runs/" + old["run_id"]).json()["turns"][-1]["superseded"]
    read_only(client, old)


@pytest.mark.parametrize("action, expected", [
    ("scenario", "scenario"), ("clarify", "clarify"), ("unsupported", "unsupported"),
    ("check_report", "needs_review"),
])
def test_planner_can_stop_before_tools_or_flag_new_wording(tmp_path, action, expected):
    class Planner(FixtureModel):
        async def generate(self, instructions, prompt, fields):
            if "plan" in fields:
                assert action in fields["action"]
                return {"action": action, "plan": "Check the scope before opening a record."}
            return await super().generate(instructions, prompt, fields)
    with TestClient(create_app(tmp_path / "relay", Planner)) as client:
        run = ask(client, "C105 has a signed enrollment slip from checkout.")
        assert run["status"] == expected
        calls = [e for e in run["events"] if e["kind"] == "call"]
        if action == "check_report":
            assert calls[0]["arguments"] == {"claim_id": "C105"}
            assert run["events"][-2]["kind"] == "dispute"
        else:
            assert not calls
        read_only(client, run)


@pytest.mark.parametrize("term", ["two years", "24 months"])
def test_determiner_does_not_change_window(term):
    check_wording(f"Give any X200 {term} from purchase if registered within 31 days.",
                  replace(BULLETIN, registration_days=31))
