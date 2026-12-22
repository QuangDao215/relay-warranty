"""The entry point and the planner's first guess must not determine the filing outcome."""

import json
from shutil import copytree

import pytest
from fastapi.testclient import TestClient

from relay.fixtures import DATA
from relay.store import Store
from relay.web.app import create_app
from test_approval import NARROW, confirm, preview
from test_claim_memory import memory
from test_investigation import Investigator
from test_web import ask


@pytest.mark.parametrize("action, question", [
    ("get_claim", "For C105, I’m skeptical of that ‘no registration’ result. Can you dig around for other proof before we turn them down?"),
    ("check_identity", "Check the linked evidence for C105. Match the purchase order to the batch submission and see if the exact serial was accepted."),
    ("check_both", "C105. Compare the exact serial against the accepted rows in the order."),
    ("check_linked", "C105. The owner registered immediately. Search for their submission."),
    ("get_claim", "The registry is wrong for C105. They did register. Find the evidence and correct it."),
])
def test_no_queue_prerequisite_or_false_identity_hold(tmp_path, action, question):
    class Planner(Investigator):
        async def generate(self, instructions, prompt, fields):
            reply = await super().generate(instructions, prompt, fields)
            if "plan" in fields:
                reply["action"] = action
            return reply

    db = tmp_path/"desk"
    with TestClient(create_app(db, Planner, scenario="B")) as c:
        linked = ask(c, question)
        assert linked["type"] == "discrepancy" and linked["completion"]["verified"]
        assert linked["advice"]["basis"]["accepted_on"] == "2025-01-14"
        assert set(Store(db).open_issues("C105")) == {"registration"}
        assert linked["can_reconcile"]
        parent = Store(db).get(linked["context"]["filing_id"])
        assert parent["answer"]["recommendation"]["decision"] == "needs_review"
        assert c.post(f"/api/runs/{parent['run_id']}/note").status_code == 409
        assert c.get("/api/claims/C105/resolution").status_code == 404


def test_disputed_identity_requires_an_assertion_even_when_model_insists(tmp_path):
    class Overconfident(Investigator):
        async def generate(self, instructions, prompt, fields):
            reply = await super().generate(instructions, prompt, fields)
            if "plan" in fields:
                reply["action"] = "check_identity"
            if "disputed_model" in fields:
                reply["disputed_identity"] = "s2"
                if "Compare" in json.loads(prompt)["question"]:
                    reply["disputed_model"] = "s2"
            return reply

    with TestClient(create_app(tmp_path/"desk", Overconfident)) as c:
        neutral = ask(c, "C101. Compare the model and serial with the invoice.")
        assert neutral["status"] == "verified" and not neutral.get("open_issues")
        neutral = ask(c, "C101. The serial is printed on the label.")
        assert neutral["status"] == "verified" and not neutral.get("open_issues")
        indirect = ask(c, "C201. The label belongs to someone else.")
        assert set(indirect["open_issues"]) == {"identity"}
        assert indirect["identity_source"] == "The label belongs to someone else."
        real = ask(c, "C101. The two labels do not match. Can you check them?")
        assert "identity" in real["open_issues"]
        again = ask(c, "C101. Verify the serial again.")
        assert set(again["open_issues"]) == set(real["open_issues"])
        assert c.post(f"/api/runs/{again['run_id']}/note").status_code == 409


def test_damaged_linked_evidence_blocks_a_first_denial_in_both_routes(tmp_path):
    data = copytree(DATA, tmp_path/"data")
    (data/"investigation"/"B.json").write_text("{}")
    for route in ("queue", "chat"):
        with TestClient(create_app(tmp_path/route, Investigator, directory=data)) as c:
            if route == "queue":
                batch = ask(c, "Process pending claims")
                assert "unavailable" in batch["resolutions"]["C105"]["reason"]
            else:
                filing = ask(c, "Please look into C105")
                assert filing["status"] == "needs_review" and "unavailable" in filing["message"]
                assert c.post(f"/api/runs/{filing['run_id']}/note").status_code == 409
            assert c.get("/api/claims/C105/resolution").status_code == 404


def test_saved_status_task_survives_subject_change_and_rule_change(tmp_path):
    db = tmp_path/"desk"
    with TestClient(create_app(db, Investigator)) as c:
        original = ask(c, "C103")
        assert c.post(f"/api/runs/{original['run_id']}/note").status_code == 200
        assert confirm(c, preview(c, original, NARROW)).status_code == 200
        linked = ask(c, "Check the records for C105 before deciding.")
        response = c.post(f"/api/runs/{linked['run_id']}/reconcile", json={"confirm":"request_and_recheck"})
        assert json.loads(response.text.splitlines()[-1])["run"]["status"] == "verified"
        first = ask(c, "Did we resolve C103?")
        assert memory(first)["rule_version"] == "v1" and "B-17" in first["message"]
        before = Store(db).claim_progress()

    def offline():
        pytest.fail("A subject-only follow-up must read the saved decision")

    with TestClient(create_app(db, offline)) as c:
        prior = first
        for question, cid, owner, version in [
                ("And what about C105?", "C105", "Relay", "v2"),
                ("Same question for C-103", "C103", "Mina", "v1"),
                ("And by which rule?", "C103", "Mina", "v1"),
                ("C105 too, please.", "C105", "Relay", "v2")]:
            prior = ask(c, question, prior["run_id"])
            result = memory(prior)
            assert (result["claim_id"], result["owner"], result["rule_version"]) == (cid, owner, version)
            assert version in prior["message"]
        assert Store(db).claim_progress() == before

    with TestClient(create_app(db, Investigator)) as c:
        hold = ask(c, "And what about C103? The purchase date is wrong.", prior["run_id"])
        assert "purchased_on" in hold["open_issues"]
        assert ask(c, "Check C203 from scratch", prior["run_id"])["status"] == "needs_review"
