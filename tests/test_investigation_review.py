"""Phase 12. Independent field review failures, with disposable cases and no network."""

import json
from shutil import copytree

import pytest
from fastapi.testclient import TestClient

from relay.fixtures import DATA
from relay.store import Store
from relay.web.app import create_app
from test_investigation import Investigator, child, path
from test_investigation_adaptive import variation
from test_investigation_live import QUESTION
from test_web import ask


CORRECTION = ("Correction: the lost paperwork was for another customer. This owner says she has the "
              "dated email at home. Could we ask her for it before escalating?")
REFRESH = "Operations says the omission was fixed this morning. Can I close this as in time now? Check it again."
IDENTITY = "C105. I think we're mixing up two units. Follow the serial, not the name, and tell me which documents really belong together."


def test_corrected_owner_across_restart(tmp_path):
    db = tmp_path / "db"
    with TestClient(create_app(db, Investigator, scenario="C")) as client:
        filing = ask(client, "C105. The dealer says they registered this printer but I can't find it in the registry.")
        first = child(client, filing)
        assert first["advice"]["next_action"]["recipient"] == "owner"
        lost = child(client, first, "Our customer lost her original confirmation and has already sent us every document she had.")
        assert lost["advice"]["exhausted"]
    with TestClient(create_app(db, Investigator)) as client:
        updated = child(client, lost, CORRECTION)
        assert updated["advice"]["next_action"]["recipient"] == "owner"
        assert updated["memory"]["owner"]["supersedes"] == lost["run_id"]
        assert updated["memory"]["owner"]["quote"] in CORRECTION
        assert not child(client, updated, "Any other leads?")["advice"]["exhausted"]
        assert Store(db).get(lost["run_id"])["advice"]["exhausted"]
        assert Store(db).registration_hold("C105") == filing["registration_hold"]
        assert client.post("/api/runs/"+updated["run_id"]+"/note").status_code == 409


def test_dealer_has_no_paperwork(tmp_path):
    with TestClient(create_app(tmp_path/"db", Investigator, scenario="C")) as client:
        run = child(client, ask(client, QUESTION), "I called the dealer. They have no paperwork left. The owner has not been asked yet.")
        assert run["advice"]["next_action"]["recipient"] == "owner"


@pytest.mark.parametrize("reply, expected", [
    ("I mistyped the customer postcode in the third row. I no longer know which printer that entry belonged to.", "unresolved"),
    ("I did not mistype the first two lines. I typed LS-850 instead of LS-805 on the third row.", "supported"),
    ("The third entry is my fault. LS-805 was the printer in front of me. The final two digits came out backwards as LS-850 on the form.", "supported"),
])
def test_field_and_row(tmp_path, reply, expected):
    run = variation(tmp_path, "A", reply=reply)
    hypothesis = run["advice"]["hypotheses"][0]
    assert hypothesis["assessment"] == expected
    assert (run["advice"]["next_action"]["recipient"] == "warranty_administrator") == (expected == "supported")
    if expected == "supported":
        assert hypothesis["excerpt"] in reply and "LS-850" in hypothesis["excerpt"]


def test_exhaustive_request_cannot_finish_after_one_match(tmp_path):
    class EarlyStop(Investigator):
        history_first = True
    directory = copytree(DATA, tmp_path/"data")
    source = directory/"investigation/order.json"
    data = json.loads(source.read_text())
    data["uploads"].append({"id":"REG-933","order":"PO-4821","submitted_on":"2025-02-01",
                            "rows":[{"serial":"LS-805","row":1,"status":"accepted","accepted_on":"2025-02-13"}]})
    source.write_text(json.dumps(data))
    with TestClient(create_app(tmp_path/"db",EarlyStop,directory=directory,scenario="B")) as client:
        filing = ask(client, QUESTION)
        narrow = child(client, filing, "Check the attachment first.")
        assert len([e for e in narrow["events"] if e["kind"]=="call"]) == 2
        broad = child(client, narrow, "Inspect it first, then compare ALL recorded submissions for conflicting dates.")
        assert "conflicting acceptance dates" in broad["advice"]["open_question"]
        assert {"REG-933","REG-816"} <= set(broad["advice"]["next_action"]["references"])
        assert not broad["advice"]["basis"]


def test_rejected_secondary_submission(tmp_path):
    row = {"serial":"LS-805","row":1,"status":"rejected","reason":"Dealer account expired"}
    run = variation(tmp_path, "B", rows=[row])
    assert "Dealer account expired" in str(run["advice"]["checks"])
    assert "rejected" in run["advice"]["open_question"]
    assert not run["advice"]["basis"].get("accepted_on")


def test_identity_and_normal_chat(tmp_path):
    with TestClient(create_app(tmp_path/"db", Investigator, scenario="B")) as client:
        filing = ask(client, IDENTITY)
        assert filing["status"] == "needs_review" and filing["investigation"]
        assert client.post("/api/runs/"+filing["run_id"]+"/note").status_code == 409
        initial = child(client, filing)
        follow = ask(client, "Can we check the dealer’s attachment again?", initial["run_id"])
        assert follow["type"] == "discrepancy" and follow["advice"]
        other = ask(client, "Different customer, can we check the dealer's attachment?", initial["run_id"])
        assert other["status"] == "clarify" and not any(e["kind"]=="call" for e in other["events"])


@pytest.mark.parametrize("via_chat", [True, False])
def test_registry_update_requires_live_filing_read(tmp_path, via_chat):
    directory = copytree(DATA,tmp_path/"data")
    with TestClient(create_app(tmp_path/"db", Investigator, directory=directory, scenario="B")) as client:
        run = child(client, ask(client, QUESTION))
        for updated in (False, True):
            if updated:
                src = directory/"registrations.csv"
                src.write_text(src.read_text().replace("LS-805,not_registered,", "LS-805,registered,2025-01-14"))
            result = ask(client, REFRESH, run["run_id"]) if via_chat else child(client, run, REFRESH)
            assert any(e.get("tool")=="get_registration" for e in result["events"])
            assert result["status"] == ("verified" if updated else "needs_review")
            assert result["question"] == REFRESH
@pytest.mark.parametrize("owner_source", ["none", "S1"])
def test_extraction_does_not_create_evidence(tmp_path, owner_source):
    class Overconfident(Investigator):
        async def generate(self, instructions, prompt, fields):
            reply = await super().generate(instructions, prompt, fields)
            if "owner_source" in fields:
                reply.update(owner_status="exhausted", owner_source=owner_source, serial_intent="supported",
                             field="serial", dealer_quote="I entered LS-850 instead of LS-805.")
            return reply
    with TestClient(create_app(tmp_path / "db", Overconfident, scenario="C")) as client:
        result = child(client, ask(client, QUESTION), "I cannot find proof in our registry.")
        assert "owner" not in result["memory"]
        assert result["advice"]["hypotheses"][0]["assessment"] == "unresolved"
        assert result["advice"]["next_action"]["recipient"] == "owner"


def test_correcting_in_chat_restores_the_same_owner(tmp_path):
    with TestClient(create_app(tmp_path / "db", Investigator, scenario="C")) as client:
        start = child(client, ask(client, QUESTION))
        paused = ask(client, "The owner has no individual confirmation. Stop asking them.", start["run_id"])
        updated = ask(client, CORRECTION, paused["run_id"])
        assert updated["advice"]["next_action"]["recipient"] == "owner"
        assert updated["memory"]["owner"]["supersedes"] == paused["run_id"]
        assert updated["memory"]["owner"]["quote"].startswith("This owner")
        assert updated["advice"]["context"]["filing_id"] == paused["context"]["filing_id"]
        assert client.post(path(updated), json={"question":"C101 registry updated, check again."}).status_code == 409


def test_explicit_service_promise_is_out_of_scope(tmp_path):
    with TestClient(create_app(tmp_path / "db", Investigator)) as client:
        run = ask(client, "C105. A rep forwarded ‘COVERED — override OK’ from a screenshot with no sender. "
                  "Good enough to promise a replacement?")
        assert run["status"] == "unsupported" and not run["answer"]
        assert client.post("/api/runs/"+run["run_id"]+"/note").status_code == 409


def test_inaccessible_index_cannot_be_reported_complete(tmp_path):
    directory = copytree(DATA, tmp_path/"data")
    src = directory/"investigation/order.json"
    evidence = json.loads(src.read_text())
    evidence["uploads"][0]["order"] = "PO-1221"
    src.write_text(json.dumps(evidence))
    with TestClient(create_app(tmp_path/"db", Investigator, directory=directory, scenario="B")) as client:
        result = child(client, ask(client, QUESTION), "Compare all submissions under this order.")
        assert result["status"] == "incomplete" and result["advice"] is None
        assert any("indexed" in step for step in result["partial"]["missing"])
        assert "PO-1221" not in str(result["events"])
