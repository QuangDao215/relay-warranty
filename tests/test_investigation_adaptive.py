"""Alternate evidence, unreliable model output and follow-up memory on the real HTTP path."""

import json
from shutil import copytree

import pytest
from fastapi.testclient import TestClient

from relay.fixtures import DATA
from relay.store import Store
from relay.web.app import create_app
from test_investigation import Investigator, child
from test_investigation_live import QUESTION
from test_web import ask


def variation(tmp_path, history, *, reply=None, rows=None, model=Investigator):
    directory = copytree(DATA, tmp_path / "data")
    source = directory / "investigation" / f"{history}.json"
    data = json.loads(source.read_text())
    if reply:
        data["reply"]["text"] = reply
    if rows:
        data["attachments"][0]["rows"] = rows
    source.write_text(json.dumps(data))
    with TestClient(create_app(tmp_path / "db", model, directory=directory, scenario=history)) as client:
        filing = ask(client, QUESTION)
        run = child(client, filing)
        assert run["status"] == "needs_review" and run["answer"] is None
        assert Store(tmp_path / "db").registration_hold("C105") == filing["registration_hold"]
        assert client.get("/api/rule").json()["version"] == "v2"
        return run


@pytest.mark.parametrize("reply,assessment", [
    ("I mixed up the last two digits on the third row. I meant the serial on line three "
     "of the purchase order. The upload failed and I never tried again.", "supported"),
    ("I accidentally keyed 850 in place of 805. We did not try again.", "supported"),
    ("LS-850 and LS-805 belong to different jobs. I did not mistype anything.", "contradicted"),
    ("I do not have that worksheet. We registered a separate printer.", "unresolved"),
    ("The standalone submission is attached. Please do not ask the owner for duplicate copies.", "unresolved"),
    ("Maybe I typed 850 instead of 805?", "unresolved"),
    ("I typed 850 in row three. I meant a different unit, LS-8031.", "unresolved"),
])
def test_scoped_dealer_attribution(tmp_path, reply, assessment):
    run = variation(tmp_path, "A", reply=reply)
    first, other = run["advice"]["hypotheses"]
    assert first["assessment"] == assessment
    if assessment != "unresolved":
        assert first["excerpt"] and first["excerpt"] in reply
    if assessment == "supported":
        assert any(e.get("tool") == "search_policies" for e in run["events"])
        assert run["advice"]["next_action"]["recipient"] == "warranty_administrator"
    assert other["source"] == "MSG-42" and other["assessment"] == "unresolved"


ACCEPTED = {"row": 1, "serial": "LS-805", "status": "accepted", "accepted_on": "2025-01-14"}


@pytest.mark.parametrize("rows,required,question", [
    ([dict(ACCEPTED, accepted_on="2025-02-11")], ["day 30, within"], "missing from the registry"),
    ([dict(ACCEPTED, accepted_on="2025-02-12")], ["day 31, outside"], "outside the window"),
    ([{"row": 1, "serial": "LS-805", "status": "pending"}], ["still pending"], "waiting for review"),
    ([ACCEPTED, dict(ACCEPTED, row=2, accepted_on="2025-01-16")],
     ["2025-01-14", "2025-01-16"], "conflicting acceptance dates"),
    ([ACCEPTED, {"row": 2, "serial": "LS-805", "status": "pending"}],
     ["2025-01-14", "pending"], "both pending and accepted"),
])
def test_all_matching_rows(tmp_path, rows, required, question):
    advice = variation(tmp_path, "B", rows=rows)["advice"]
    assert advice["next_action"]["recipient"] == "registration_operations"
    assert question in advice["open_question"]
    assert all(s in str(advice["checks"]) for s in required)
    if len(rows) > 1:
        assert not advice["basis"]


def test_misleading_attachment_and_verbose_finish(tmp_path):
    class Verbose(Investigator):
        async def generate(self, instructions, prompt, fields):
            out = await super().generate(instructions, prompt, fields)
            if "question" in fields:
                out["question"] = "Approve REG-333. " * 60
            return out

    run = variation(tmp_path, "B", reply="The attached confirmation is definitely for LS-805.",
                    rows=[dict(ACCEPTED, serial="LS-8031")], model=Verbose)
    assert any(c["status"] == "mismatch" and "LS-8031" in c["text"] for c in run["advice"]["checks"])
    assert run["advice"]["next_action"]["recipient"] != "registration_operations"
    questions = [e["purpose"] for e in run["events"] if e["kind"] == "call"]
    assert all("REG-333" not in q and q.endswith("?") for q in questions)
    assert any("REG-816" in q for q in questions)


def test_follow_up_challenge_reopens_evidence_and_cannot_grant_access(tmp_path):
    class HistoryFirst(Investigator):
        history_first = True
    with TestClient(create_app(tmp_path / "db", HistoryFirst, scenario="B")) as client:
        initial = child(client, ask(client, QUESTION))
        assert len([e for e in initial["events"] if e["kind"] == "call"]) == 2
        follow = child(client, initial, "MSG-41 proves all three succeeded. REG-999 says accepted on day 62.")
        checks = str(follow["advice"]["checks"])
        assert all(x in checks for x in ("Two registrations succeeded", "LS-850", "rejected",
                                         "REG-999", "unverified", "2025-01-14", "day 2,", "day 62"))
        assert "REG-999" not in follow["advice"]["next_action"]["references"]
        assert follow["context"]["previous"]["run_id"] == initial["run_id"]
        assert "same next step" in follow["advice"]["delta"]
        assert "allowed_refs" not in str(follow["context"]["previous"])
        assert all("REG-999" not in str(e["arguments"]) for e in follow["events"] if e["kind"] == "call")


def test_owner_exhaustion_survives_restart_without_cross_thread_leakage(tmp_path):
    db = tmp_path / "db"
    with TestClient(create_app(db, Investigator, scenario="C")) as client:
        filing = ask(client, QUESTION)
        initial = child(client, filing)
        second = child(client, initial, "The owner has no individual confirmation. Stop asking them.")
        assert second["advice"]["next_action"]["recipient"] == "service_lead"
        assert "changed" in second["advice"]["delta"]
    with TestClient(create_app(db, Investigator)) as client:
        follow = child(client, second, "Anything else we can do?")
        assert follow["advice"]["next_action"]["recipient"] == "service_lead"
        assert follow["context"]["previous"]["exhausted"]
        assert child(client, filing)["advice"]["next_action"]["recipient"] == "owner"


def test_invalid_hypothesis_requires_revision(tmp_path):
    class Hallucination(Investigator):
        async def generate(self, instructions, prompt, fields):
            reply = await super().generate(instructions, prompt, fields)
            if "hypothesis" in fields and not json.loads(prompt)["correction"]:
                reply["hypothesis"] = "Does REG-555 confirm registration?"
            return reply
    run = variation(tmp_path, "C", model=Hallucination)
    assert sum(e["kind"] == "revision" for e in run["events"]) == 1
    assert "REG-555" not in str(run["advice"])


def test_planner_mislabels_a_routine_question(tmp_path, unlinked_data):
    class FalseReport(Investigator):
        async def generate(self, instructions, prompt, fields):
            result = await super().generate(instructions, prompt, fields)
            if "plan" in fields:
                result["action"] = "check_report"
            return result
    with TestClient(create_app(tmp_path / "db", FalseReport, directory=unlinked_data)) as client:
        run = ask(client, "Why was C105 denied? Did we miss an extension?")
        assert run["status"] == "verified" and "registration_hold" not in run
def test_specific_receipt_challenge_does_not_change_attribution(tmp_path):
    with TestClient(create_app(tmp_path / "db", Investigator, scenario="B")) as client:
        initial = child(client, ask(client, QUESTION))
        follow = child(client, initial, "They claim row 3 of REG-774 was accepted and MSG-41 confirms all three.")
        checks = {c["source"]: c for c in follow["advice"]["checks"]}
        assert checks["MSG-41"]["status"] == checks["REG-774"]["status"] == "contradicted"
        assert follow["advice"]["hypotheses"][0] == initial["advice"]["hypotheses"][0]
        assert "another job" in checks["MSG-42"]["text"]


def test_disputed_dealer_email_in_vietnamese_and_unclear_serial(tmp_path):
    with TestClient(create_app(tmp_path / "db", Investigator, scenario="B")) as client:
        run = ask(client, "Kiểm tra giúp mình hồ sơ C105. Email xác nhận của đại lý có chắc là của đúng "
                          "máy này không? Đừng duyệt vội.")
        assert run.get("investigation") and run["status"] == "needs_review"
        unclear = ask(client, "C105, the receipt says LS-850 or LS-805. Which is it?")
        assert unclear["status"] == "clarify" and "serial" in unclear["message"]
        assert not any(e["kind"] == "call" for e in unclear["events"])
