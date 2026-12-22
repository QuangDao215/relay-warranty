"""The queue and a general question both start a full, scoped evidence review."""

import json
from shutil import copytree

import pytest
from fastapi.testclient import TestClient

from relay.agent.model import ModelError
from relay.fixtures import DATA
from relay.store import Store
from relay.web.app import create_app
from test_investigation import Investigator
from test_web import ask


def reviews(run):
    return {e["result"]["review"]["claim_id"]: e["result"]["review"] for e in run["events"]
            if e["kind"] == "observation" and e["result"].get("review")}


@pytest.mark.parametrize("history,recipient", [
    ("A", "warranty_administrator"), ("B", "registration_operations"), ("C", "owner")])
def test_queue_investigates_without_user_evidence(tmp_path, history, recipient, unlinked_data):
    class HistoryFirst(Investigator):
        history_first = True  # Even an acceptance found first must be checked against the order.

    db = tmp_path/"db"
    with TestClient(create_app(db, HistoryFirst, scenario=history, directory=unlinked_data)) as client:
        old = ask(client, "C105")
        assert old["status"] == "verified"
        copytree(DATA/"investigation", unlinked_data/"investigation")
        batch = ask(client, "Process pending claims")
        assert set(reviews(batch)) == {"C105"}
        check = reviews(batch)["C105"]
        assert check["completion"]["verified"] and check["automatic"]
        advice = check["advice"]
        assert advice["next_action"]["recipient"] == recipient
        assert advice["coverage"]["index_read"] and advice["coverage"]["comparison"]
        assert {"PO-4821", "REG-774", "MSG-41", "MSG-42", "B-17"} <= set(advice["next_action"]["references"])
        assert ("REG-816" in advice["coverage"]["submissions"]) == (history == "B")
        assert client.post("/api/runs/"+old["run_id"]+"/note").status_code == 409
        row = next(r for r in client.get("/api/claims").json()["rows"] if r["claim_id"] == "C105")
        assert row["status"] == "needs_review" and advice["next_action"]["step"] in row["reason"]
        assert row["sources"] == advice["next_action"]["references"]
        run = ask(client, "C105. Walk me through the issue.", batch["run_id"])
        assert run["advice"]["next_action"]["recipient"] == recipient
        turns = client.get("/api/runs/"+run["run_id"]).json()["turns"]
        assert turns[-2]["status"] == "needs_review" and turns[-2]["automatic"]
        assert turns[-2]["answer"]["recorded_result"]["decision"] == "outside_term"
        assert run["context"]["filing_id"] == turns[-2]["run_id"]
        latest = next(r for r in client.get("/api/claims").json()["rows"] if r["claim_id"] == "C105")
        assert advice["next_action"]["step"] in latest["reason"]
        assert client.post("/api/runs/"+turns[-2]["run_id"]+"/note").status_code == 409
        assert not Store(db).notes("C105")


def test_different_claim_serial_order_and_submission_without_seller_prompt(tmp_path):
    data = copytree(DATA, tmp_path/"data")
    folder = copytree(DATA/"investigation", data/"investigation"/"C908")
    for file in folder.glob("*.json"):
        text = file.read_text()
        for old, new in [("C105","C908"), ("LS-805","LS-909"), ("PO-4821","PO-937"), ("REG-816","REG-998")]:
            text = text.replace(old, new)
        file.write_text(text)
    with (data/"claims.csv").open("a") as stream:
        stream.write("C908,LS-909,X200,2025-01-12,2026-08-10,Please check our warranty.\n")
    with (data/"registrations.csv").open("a") as stream:
        stream.write("LS-909,not_registered,\n")
    with TestClient(create_app(tmp_path/"direct", Investigator, directory=data)) as c:
        direct = ask(c, "Check C908. Verify the serial and look for missing proof.")
        assert direct["can_reconcile"] and set(direct["open_issues"]) == {"registration"}
        assert direct["advice"]["basis"]["serial"] == "LS-909"
        assert direct["advice"]["basis"]["batch"] == "REG-998"
    with TestClient(create_app(tmp_path/"db", Investigator, directory=data)) as c:
        batch = ask(c, "Process pending claims")
        both = reviews(batch)
        assert set(both) == {"C105", "C908"}
        assert both["C105"]["advice"]["basis"]["batch"] == "REG-816"
        assert both["C908"]["advice"]["basis"]["batch"] == "REG-998"
        assert "LS-909" in batch["resolutions"]["C908"]["reason"]
        assert "REG-816" not in json.dumps(both["C908"])
        single = ask(c, "C908", batch["run_id"])
        assert single["advice"]["basis"]["serial"] == "LS-909"
        response = c.post("/api/runs/"+single["run_id"]+"/reconcile", json={"confirm":"request_and_recheck"})
        receipt = json.loads(response.text.splitlines()[-1])["run"]["correction_receipt"]
        assert receipt["submission"] == "REG-998" and receipt["serial"] == "LS-909"
        assert c.get("/api/claims/C908/resolution").json()["owner"] == "Relay"
        assert c.get("/api/claims/C105/resolution").status_code == 404


def test_general_followup_and_limits(tmp_path):
    with TestClient(create_app(tmp_path/"db", Investigator)) as c:
        original = ask(c, "C105")
        answer = ask(c, "Did you investigate about this claim?", original["run_id"])
        assert answer["advice"]["basis"]["accepted_on"] == "2025-01-14"
        scoped = ask(c, "Check only the registry for C105.", answer["run_id"])
        assert [e["tool"] for e in scoped["events"] if e["kind"] == "call"] == ["get_registration"]
        saved = ask(c, "No new lookups. What did you check?", answer["run_id"])
        assert not any(e["kind"] == "call" for e in saved["events"])


def test_tool_failure_keeps_exception_open_and_unrelated_claims_work(tmp_path):
    class Failure(Investigator):
        async def generate(self, instructions, prompt, fields):
            if "question" in fields:
                raise ModelError("Unavailable")
            return await super().generate(instructions, prompt, fields)

    with TestClient(create_app(tmp_path/"db", Failure)) as c:
        batch = ask(c, "Process pending claims")
        assert not reviews(batch)["C105"]["completion"]["verified"]
        assert "Retry" in batch["resolutions"]["C105"]["reason"]
        assert c.get("/api/claims/C105/resolution").status_code == 404
        assert c.get("/api/claims/C108/resolution").status_code == 200
        partial = ask(c, "C105. What’s wrong with this claim?")
        assert partial["status"] == "incomplete" and not partial["advice"]
        assert "registration" in Store(tmp_path/"db").open_issues("C105")


def test_missing_dossier_does_not_restore_a_denial(tmp_path):
    directory = copytree(DATA, tmp_path/"data")
    with TestClient(create_app(tmp_path/"db", Investigator, directory=directory)) as c:
        ask(c, "Process pending claims")
        (directory/"investigation"/"B.json").write_text("{}")
        batch = ask(c, "Recheck all claims under the active rule")
        assert "unavailable" in batch["resolutions"]["C105"]["reason"]
        row = next(r for r in batch["events"][-2]["result"]["rows"] if r["claim_id"] == "C105")
        assert "sources" not in row
        answer = ask(c, "C105")
        assert answer["status"] == "needs_review" and "unavailable" in answer["message"]
        assert c.post("/api/runs/"+answer["run_id"]+"/note").status_code == 409
