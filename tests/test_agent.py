import asyncio
import json
from dataclasses import replace

import pytest

from relay.agent import run
from relay.agent.model import ModelError
from relay.agent.tools import Evidence
from relay.agent.verify import verify


C101 = "Why was C101 denied?"
ACTIONS = (
    "get_claim", "standard_policy", "calculate_standard",
    "extension_policy", "get_registration", "calculate_recommendation",
)
FINDING = {
    "claim_id": "C101", "serial": "LS-801", "decision": "within_term",
    "deadline": "2027-04-10", "term_months": "24", "source": "B-17",
}


class Script:
    """A model double only. All real fixture tools and checks still run."""
    name = "scripted-test"

    def __init__(self, *turns):
        self.turns = iter(turns)
        self.prompts = []

    async def generate(self, instructions, prompt, fields):
        self.prompts.append(json.loads(prompt))
        turn = next(self.turns)
        if isinstance(turn, Exception):
            raise turn
        if isinstance(turn, dict):
            return turn
        if "plan" in fields:
            return {"plan": "Check the printer, read the policy and compare deadlines.", "action": turn}
        return {"action": turn, **{k: "none" for k in fields if k.startswith("disputed_")}}


def investigate(model, question=C101, **kwargs):
    return asyncio.run(run.investigate(question, model, **kwargs))


def test_plan_real_tools_and_serializable_trace():
    # A second valid order starts with the bulletin instead of a customer record.
    model = Script("extension_policy", "get_claim", "get_registration",
                   "standard_policy", "calculate_standard", "calculate_recommendation", FINDING)
    events = []
    result = investigate(model, on_event=events.append)
    assert result["status"] == "verified"
    assert json.loads(json.dumps(result))["events"] == events
    assert events[0]["kind"] == "plan"
    assert events[-2]["kind"] == "verification" and not events[-2]["errors"]
    assert [e["number"] for e in events if e["kind"] == "call"] == list(range(1, 7))
    assert result["answer"]["standard"]["deadline"] == "2026-04-10"
    assert result["answer"]["recommendation"]["deadline"] == "2027-04-10"
    assert result["answer"]["citations"] == ["B-17 §3", "W-01 §2"]
    assert "day 12" in result["message"]
    assert "get_registration" not in model.prompts[0]["menu"]
    assert model.prompts[2]["menu"]["get_registration"]["arguments"] == {"serial": "LS-801"}
    assert not any(word in json.dumps(model.prompts) for word in ("C102", "expected_decision", "C203"))


@pytest.mark.parametrize("question", ["Which claim?", "C101 vs C102", "XC101", ""])
def test_ambiguous_request_never_reaches_model_or_tools(question):
    model = Script()
    result = investigate(model, question)
    assert not model.prompts
    assert result["status"] == "clarify"
    assert [e["kind"] for e in result["events"]] == ["end"]


def test_unknown_id_is_not_guessed():
    result = investigate(Script("get_claim"), "Did c999 qualify?")
    assert result["status"] == "clarify"
    assert result["answer"] is None


def test_unrelated_request_stops_without_reading_records():
    result = investigate(Script("unsupported"), "Give C101 a refund.")
    assert result["status"] == "unsupported"
    assert not any(e["kind"] == "call" for e in result["events"])


@pytest.mark.parametrize("field,value", [
    ("claim_id", "C102"), ("serial", "LS-802"), ("decision", "outside_term"),
    ("deadline", "2027-04-22"), ("term_months", "12"), ("source", "W-01"),
])
def test_verifier_rejects_each_wrong_field_and_requests_a_revision(field, value):
    model = Script(*ACTIONS, {**FINDING, field: value}, FINDING)
    result = investigate(model)
    assert result["status"] == "verified"
    assert field in model.prompts[-1]["correction"][0]
    checks = [e for e in result["events"] if e["kind"] == "verification"]
    assert checks[0]["errors"] and not checks[1]["errors"]
    assert result["answer"]["serial"] == "LS-801"


def test_early_submission_requires_an_additional_tool_call():
    model = Script("get_claim", "extension_policy", "standard_policy", "get_registration",
                   "calculate_recommendation", "finish", FINDING, "calculate_standard", FINDING)
    result = investigate(model)
    assert result["status"] == "verified"
    assert "v1" in model.prompts[-2]["correction"]["fix"][0]


def test_two_bad_proposals_never_render_an_answer():
    bad = {**FINDING, "source": "W-01"}
    result = investigate(Script(*ACTIONS, bad, bad))
    assert result["status"] == "incomplete" and result["answer"] is None
    assert sum(e["kind"] == "revision" for e in result["events"]) == 1


def test_disagreeing_calculation_is_detected():
    evidence = Evidence("C101")
    for action in ACTIONS:
        evidence.execute(action)
    evidence.recommendation = replace(evidence.recommendation, term_months=36)
    assert verify(evidence, FINDING) == ["Calculation conflicts with the recorded evidence."]


@pytest.mark.parametrize("response", [
    "activate_rule", "get_registration", {"action": "get_claim", "plan": "Read", "serial": "LS-802"},
    ModelError("Model unavailable"),
])
def test_unauthorized_or_failed_action_stops_without_a_tool(response):
    result = investigate(Script(response))
    assert result["status"] == "incomplete"
    assert not any(e["kind"] == "call" for e in result["events"])


def test_budget_and_timeout_are_terminal(monkeypatch):
    monkeypatch.setattr(run, "MAX_CALLS", 1)
    result = investigate(Script("get_claim", "standard_policy"))
    assert result["status"] == "incomplete" and result["answer"] is None
    assert sum(e["kind"] == "call" for e in result["events"]) == 1

    class Stalled(Script):
        async def generate(self, *args):
            await asyncio.sleep(2)

    assert investigate(Stalled(), timeout=0.01)["status"] == "timeout"


def test_missing_registry_file_does_not_become_an_absence(tmp_path):
    from relay.fixtures import DATA
    (tmp_path / "claims.csv").write_bytes((DATA / "claims.csv").read_bytes())
    result = investigate(Script("get_claim", "get_registration"), directory=tmp_path)
    assert result["status"] == "incomplete"
    assert result["answer"] is None
    assert result["events"][-2]["kind"] == "tool_error"


def test_outage_requests_evidence_and_does_not_assert_a_deadline():
    model = Script(
        "get_claim", "get_registration", "missing_records_policy", "standard_policy",
        "calculate_standard", "extension_policy", "calculate_recommendation",
        {"claim_id": "C203", "serial": "LS-903", "decision": "needs_review",
         "source": "S-04", "term_months": "unknown", "deadline": "unknown"},
    )
    result = investigate(model, "Was C203 filed in time?")
    assert result["status"] == "needs_review"
    assert result["answer"]["recommendation"]["deadline"] is None
    assert "S-04 §1" in result["answer"]["citations"]
    assert "Request dated registration evidence" in result["message"]


def test_cancel_preserves_the_partial_trace():
    events = []

    class Waiting(Script):
        async def generate(self, *args):
            await asyncio.sleep(10)

    async def stop():
        task = asyncio.create_task(run.investigate(C101, Waiting(), on_event=events.append))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(stop())
    assert events[-1]["status"] == "cancelled"
