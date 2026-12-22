"""Regression cases from exploratory QA, including plausible incorrect LLM outputs."""

import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from relay.agent.wording import Clarify, check_wording
from relay.domain.policy import BULLETIN
from relay.store import Store
from relay.web.app import create_app
from test_approval import NARROW, confirm, preview
from test_web import FixtureModel, ask


@pytest.fixture
def workspace(tmp_path):
    db = tmp_path / "intent.sqlite"
    with TestClient(create_app(db, FixtureModel)) as client:
        yield client, ask(client, "Why was C101 denied?"), db


@pytest.mark.parametrize("question, target, result", [
    ("Now check C-202 instead. Was this one filed on time?", "C202", "outside_term"),
    ("Please look at claim C 201 next. Is that filing too late?", "C201", "within_term"),
    ("Give me the warranty deadline for c‑202.", "C202", "outside_term"),
    ("Check C – 106", "C106", "outside_term"),
    ("Did registration matter?", "C101", "within_term"),
])
def test_bound_target(workspace, question, target, result):
    client, first, _ = workspace
    run = ask(client, question, first["run_id"])
    assert run["question"] == question
    assert target in run["resolved_question"]
    assert run["answer"]["claim_id"] == run["claim_id"] == target
    assert run["answer"]["recommendation"]["decision"] == result
    assert [e["arguments"]["claim_id"] for e in run["events"]
            if e.get("tool") == "get_claim"] == [target]
    if target != "C101":
        assert "C101" not in json.dumps(run)


@pytest.mark.parametrize("question", [
    "C-202 and C 201", "C101 vs 202", "What about 202?", "Was XC202 filed in time?",
    "Was claim #202 late?", "Next claim please", "Check a different case", "Was C/202 late?",
    "What about #42, was it late?",
])
def test_never_inherit_ambiguous_target(workspace, question):
    client, first, _ = workspace
    run = ask(client, question, first["run_id"])
    assert run["status"] == "clarify" and "claim_id" not in run
    assert [e["kind"] for e in run["events"]] == ["end"]
    assert ask(client, "C-106", run["run_id"])["claim_id"] == "C106"


def test_unknown_claim_and_bad_plan(workspace, tmp_path):
    client, first, _ = workspace
    unknown = ask(client, "Is C-999 late?", first["run_id"])
    assert unknown["status"] == "clarify" and unknown["claim_id"] == "C999"

    class WrongPlan(FixtureModel):
        async def generate(self, instructions, prompt, fields):
            return {"plan": "Check C-202 then calculate its deadline.", "action": "get_claim"}

    with TestClient(create_app(tmp_path / "plan.sqlite", WrongPlan)) as other:
        run = ask(other, "C101")
        assert run["status"] == "incomplete"
        assert [e["kind"] for e in run["events"]] == ["end"]


@pytest.mark.parametrize("question, status", [
    ("Which X200 printers qualify for the extended warranty?", "policy"),
    ("What if the customer had registered on day 31 instead? Would the claim still have been filed in time?", "scenario"),
    ("Assume the printer was never registered.", "scenario"),
    ("For C101, use registration on day 31 instead.", "scenario"),
    ("Would it qualify if they registered late?", "scenario"),
])
def test_explanation_only_turn(workspace, question, status):
    client, first, _ = workspace
    run = ask(client, question, first["run_id"])
    assert run["status"] == status and "B-17 §3" in run["message"]
    assert run["answer"] is None and "claim_id" not in run
    assert [e["kind"] for e in run["events"]] == ["end"]
    assert client.post(f"/api/runs/{run['run_id']}/note").status_code == 409
    assert client.post("/api/previews", json={"run_id": run["run_id"], "text": NARROW}).status_code == 409
    assert ask(client, "Was it late?", run["run_id"])["claim_id"] == "C101"


RECEIPT = ("Give X200 printers 24 months from purchase if registered within 30 days "
           "AND only if the purchaser can provide a dated paper receipt.")


@pytest.mark.parametrize("text", [
    RECEIPT, NARROW + " Online purchases only.", NARROW + " Except business customers.",
    NARROW + " Exclude resellers.", NARROW + " Or within 45 days.",
    NARROW.replace("X200", "X100"), NARROW.replace("24 months", "36 months"),
    NARROW.replace("registered", "not registered"), NARROW + " No registration needed.",
    NARROW.replace("30 days", "29 days"), NARROW.replace("within 30 days", "before day 30"),
    NARROW.replace("30 days", "-30 days"),
])
def test_extractor_cannot_silently_change_proposal(workspace, text):
    client, run, db = workspace
    response = client.post("/api/previews", json={"run_id":run["run_id"], "text":text})
    assert [json.loads(line)["kind"] for line in response.text.splitlines()] == ["interpreting", "failed"]
    with Store(db).connect() as connection:
        assert not connection.execute("SELECT 1 FROM previews").fetchone()


def test_legacy_preview_rechecked_before_activation(workspace):
    client, run, db = workspace
    draft = preview(client, run, NARROW)
    draft["text"] = RECEIPT
    with Store(db).connect() as connection:
        connection.execute("UPDATE previews SET payload=? WHERE id=?", (json.dumps(draft), draft["id"]))
    assert confirm(client, draft).status_code == 409
    assert client.get("/api/rule").json()["version"] == "v1"


def test_supported_variants_and_strict_boundary():
    check_wording("Give all X200 printers a two-year warranty. No registration needed.",
                  replace(BULLETIN, registration_days=None))
    check_wording("Give the X200 two years starting at registration if they register "
                  "within 30 days of purchase. All others keep one year.",
                  replace(BULLETIN, start_from="registration"))
    strict = "Give X200 printers 24 months from purchase if registered before day 30."
    check_wording(strict, replace(BULLETIN, registration_days=29))
    with pytest.raises(Clarify):
        check_wording(strict, BULLETIN)


INCLUSIVE = "Give X200 printers 24 months from the purchase date if registered before day 30, inclusive."


@pytest.mark.parametrize("phrase, last", [
    ("before day 30, inclusive", 30), ("before day 30", 29),
    ("before day 45 (inclusive)", 45), ("by day 14, exclusive", 13),
    ("on or before day 30", 30), ("within 30 calendar days of purchase, inclusive", 30),
    ("through day 15", 15), ("up to and including day 28", 28),
])
def test_registration_cutoff_qualifiers(phrase, last):
    text = INCLUSIVE.replace("before day 30, inclusive", phrase)
    check_wording(text, replace(BULLETIN, registration_days=last))
    with pytest.raises(Clarify):
        check_wording(text, replace(BULLETIN, registration_days=last + 1))


def test_agent_rechecks_boundary_once_and_preserves_original(tmp_path):
    class Rechecking(FixtureModel):
        attempted = []

        async def generate(self, instructions, prompt, fields):
            reply = await super().generate(instructions, prompt, fields)
            if "registration_days" in fields:
                self.attempted.append(json.loads(prompt)["proposal"])
                reply["registration_days"] = "30" if "Recheck the registration boundary" in instructions else "29"
            return reply

    with TestClient(create_app(tmp_path/"retry", Rechecking)) as client:
        run = ask(client, "C101")
        draft = preview(client, run, INCLUSIVE)
        assert Rechecking.attempted == [INCLUSIVE, INCLUSIVE]
        assert draft["text"] == INCLUSIVE and "Rechecked" in draft["interpreter"]
        assert draft["report"]["eligible"] and draft["report"]["matches"] == 12
        cases = {r["claim_id"]: r["proposed"]["decision"] for r in draft["report"]["rows"]}
        assert cases["C102"] == "within_term" and cases["C104"] == "outside_term"
        assert client.get("/api/rule").json()["version"] == "v1"
        assert confirm(client, draft).json()["version"] == "v2"


@pytest.mark.parametrize("extra", [" Only with a dated receipt.", " Except dealers.", " Or within 60 days."])
def test_explicit_boundary_does_not_hide_other_conditions(workspace, extra):
    client, run, _ = workspace
    response = client.post("/api/previews", json={"run_id":run["run_id"], "text":INCLUSIVE + extra})
    assert [json.loads(line)["kind"] for line in response.text.splitlines()] == ["interpreting", "failed"]
