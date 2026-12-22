"""End-to-end conversation checks against synthetic records, with a model double."""

import pytest
from fastapi.testclient import TestClient

from relay.agent.wording import Clarify, check_wording
from relay.domain.warranty import Extension
from relay.web.app import create_app
from test_approval import NARROW, confirm, preview
from test_requests import REPORT, read_only
from test_web import FixtureModel, ask


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "relay", FixtureModel)) as client:
        yield client


@pytest.mark.parametrize("prior", ["C201", "C202"])
@pytest.mark.parametrize("text", [
    "Can we also check my colleague's customer? Their printer was registered immediately.",
    "How about my coworker’s caller, was it late?",
    "They registered immediately. Can you check the shop manager’s printer?",
    "Was it late for the customer on line two?",
    "Can you check their registration for case 12?",
    "Why did we give them 12 months? Check #202 too.",
    "What was the registration date for LS-902?",
])
def test_ambiguous_followup_cannot_borrow_a_customer(client, prior, text):
    first = ask(client, prior)
    turn = ask(client, text, first["run_id"])
    assert turn["status"] == "clarify"
    assert "claim_id" not in turn and "context_id" not in turn
    assert [e["kind"] for e in turn["events"]] == ["end"]
    read_only(client, turn)
    assert ask(client, "Was it late?", turn["run_id"])["status"] == "clarify"
    recovered = ask(client, "C106", turn["run_id"])
    assert recovered["status"] == "verified"
    assert recovered["claim_id"] == "C106"


@pytest.mark.parametrize("text", [
    "Check c107 for me. Did we apply the correct rule on the filing date?",
    "C107: Is our denial based on the correct rule?",
    "Did we use the correct warranty policy for C-107?",
])
def test_adjective_is_not_a_proposal(client, text):
    turn = ask(client, text)
    assert turn["status"] == "verified" and turn["claim_id"] == "C107"
    assert any(e.get("tool") == "get_claim" for e in turn["events"])
    edit = ask(client, "Correct the team rule", turn["run_id"])
    assert edit["status"] == "proposal" and edit["context_run_id"] == turn["run_id"]


@pytest.mark.parametrize("text", [
    "If an X200 was registered exactly 30 days after purchase, what should our agents do when the printer fails in month 18?",
    "Does an X200 registered on day 30 qualify for two years?",
    "Does registration on day 31 qualify for an X200?",
])
def test_general_policy_does_not_simulate_a_case(client, text):
    old = ask(client, "C202")
    result = ask(client, text, old["run_id"])
    assert result["status"] == "policy" and "Day 30 qualifies" in result["message"]
    assert "filing date" in result["message"] and "B-17" in result["message"]
    assert [e["kind"] for e in result["events"]] == ["end"]
    read_only(client, result)


@pytest.mark.parametrize("question", [
    "Why did the first agent say 12 months then?",
    "Why did we only give them 12 months?",
    "Why was it denied?",
    "Why 12 months instead of 24?",
    "Why only 12 months and not 24?",
])
def test_followups_reference_the_verified_snapshot_without_rerunning(client, question):
    base = ask(client, "C107")
    why = ask(client, question, base["run_id"])
    assert "12 months" in why["message"] and "24 months" in why["message"]
    assert "2026-11-15" in why["message"] and "2026-11-16" in why["message"]
    date = ask(client, "What was the registration date?", why["run_id"])
    assert "2024-11-15" in date["message"] and "day 0" in date["message"]
    for turn in (why, date):
        assert turn["status"] == "explanation" and turn["context_run_id"] == base["run_id"]
        assert turn["answer"] is None and turn["claim_id"] == "C107"
        assert [e["kind"] for e in turn["events"]] == ["end"]
        read_only(client, turn)
    assert client.get("/api/runs/" + date["run_id"]).json()["turns"] == [base, why, date]
    assert ask(client, "Was it late?", date["run_id"])["status"] == "verified"


def test_dont_reuse_a_disputed_or_outdated_snapshot(client):
    old = ask(client, "C105")
    ask(client, REPORT)
    assert ask(client, "When was it registered?", old["run_id"])["status"] == "needs_review"
    case = ask(client, "C101")
    assert confirm(client, preview(client, case, NARROW)).status_code == 200
    updated = ask(client, "Why was it denied?", case["run_id"])
    assert updated["rule_version"] == "v2" and updated["status"] == "verified"


@pytest.mark.parametrize("question", [
    "What if my colleague's customer had filed earlier?",
    "My colleague’s customer has an X200. Is their registration eligible?",
    "Draft a reply for my coworker's client.",
])
def test_detour_about_someone_else_releases_the_case(client, question):
    case = ask(client, "C201")
    detour = ask(client, question, case["run_id"])
    assert "context_id" not in detour
    assert ask(client, "Was it late?", detour["run_id"])["status"] == "clarify"


@pytest.mark.parametrize("claim, text", [
    ("C105", "no registration"),
    ("C106", "wasn’t checked"),
    ("C104", "missed"),
])
def test_date_explanation_respects_missing_or_late_records(filing_client, claim, text):
    client = filing_client
    case = ask(client, claim)
    reply = ask(client, "When was it registered?", case["run_id"])
    assert reply["status"] == "explanation" and text in reply["message"]


def test_broad_paraphrase_preserves_all_conditions():
    text = "Allow all X200 printers two years from purchase regardless of registration."
    broad = Extension("X200", None, 24, "purchase", "B-17")
    check_wording(text, broad)
    with pytest.raises(Clarify):
        check_wording(text + " With a receipt only.", broad)
