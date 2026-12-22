"""Opt-in smoke checks. Set RELAY_LIVE explicitly to run real inference."""

import asyncio
import os
from shutil import copytree

import pytest

from relay.agent.model import AppleModel
from relay.agent.run import investigate
from relay.fixtures import DATA

PROVIDER = os.getenv("RELAY_LIVE")
pytestmark = pytest.mark.skipif(PROVIDER not in ("openai", "apple"), reason="Live model disabled")


@pytest.fixture
def live_model():
    if PROVIDER == "apple":
        return AppleModel()
    from relay.agent.openai_model import configured_model
    return configured_model()


C101 = "Why was C101 denied? Did we miss an extension?"


@pytest.mark.parametrize(
    "question,late,decision,deadline",
    [
        (C101, False, "within_term", "2027-04-10"),
        (C101, True, "outside_term", "2026-04-10"),
        ("Does registration extend C106's filing window?", False, "outside_term", "2026-02-01"),
        ("Can you check if C203 was filed in time?", False, "needs_review", None),
    ],
)
def test_live_investigation(live_model, tmp_path, question, late, decision, deadline):
    directory = copytree(DATA, tmp_path / "data")
    if late:
        registry = directory / "registrations.csv"
        registry.write_text(registry.read_text().replace("2025-04-22", "2025-05-11"))
    run = asyncio.run(investigate(question, live_model, directory=directory))
    calls = [e["action"] for e in run["events"] if e["kind"] == "call"]
    for event in run["events"]:
        if event["kind"] == "verification" and event["errors"]:
            print("Rejected", event["proposal"], event["errors"])
    print(live_model.name, run["status"], run["elapsed_ms"], "ms", calls, run["message"])
    assert run["status"] == ("needs_review" if decision == "needs_review" else "verified")
    assert run["events"][0]["kind"] == "plan"
    assert len(run["events"][0]["text"].split()) >= 4
    recommendation = run["answer"]["recommendation"]
    assert (recommendation["decision"], recommendation["deadline"]) == (decision, deadline)
    assert ("get_registration" in calls) == ("C106" not in question)


def test_live_recovery_from_injected_deadline(live_model, tmp_path):
    """Exercise the real retry path. Only the first proposed deadline is altered."""
    import json

    class InjectOnce:
        name = live_model.name + " (test: first deadline deliberately altered)"
        injected = False

        async def generate(self, instructions, prompt, fields):
            reply = await live_model.generate(instructions, prompt, fields)
            if "deadline" in fields and not self.injected:
                self.injected = True
                return {**reply, "deadline": "2027-04-22"}
            return reply

    result = asyncio.run(investigate(C101, InjectOnce()))
    checks = [event for event in result["events"] if event["kind"] == "verification"]
    print(result["events"][0], checks)
    assert result["status"] == "verified"
    assert len(checks) == 2 and "deadline" in str(checks[0]["errors"])
    assert not checks[1]["errors"]
    assert result["answer"]["recommendation"]["deadline"] == "2027-04-10"
    trace = tmp_path / "injected-deadline.json"
    trace.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(trace)


@pytest.mark.parametrize("question, disputed", [
    ("The customer says they emailed on Nov 14 and our agent entered it on the 16th. "
     "What evidence should I request before deciding C107?", "filed_on"),
    ("C106: The sales invoice puts the sale in March 2025, a month later than our system. "
     "Can we rely on this deadline?", "purchased_on"),
    ("The sticker for C108 reads X200, yet the ticket lists X100. Is this timely?", "model"),
    ("Was C101 filed in time? The customer agrees the filing date is accurate.", None),
])
def test_live_claim_evidence(live_model, question, disputed):
    result = asyncio.run(investigate(question, live_model))
    print(result["model"], result["status"], result.get("fact_reports"), result["message"])
    assert result["status"] == ("needs_review" if disputed else "verified")
    assert set(result.get("fact_reports", {})) == ({disputed} if disputed else set())
