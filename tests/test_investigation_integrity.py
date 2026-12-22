"""Checks at the boundaries between testimony, observed records and case state."""

import json
from shutil import copytree

import pytest
from fastapi.testclient import TestClient

from relay.fixtures import DATA
from relay.investigation.evidence import attributed_error
from relay.investigation.interpretation import update_owner
from relay.investigation.sources import snapshot
from relay.store import Store
from relay.web.app import create_app
from test_investigation import Investigator, child
from test_investigation_live import QUESTION
from test_web import ask


@pytest.mark.parametrize("question", [
    "Different file now. C101 — did the same dealer mix up this printer's serial too? Check for registration and any contrary evidence.",
    "C101. There is no serial mismatch. When did we register this printer?",
    "C101. Could the printer have been swapped?",
])
def test_question_preserves_verified_recommendation(tmp_path, question):
    with TestClient(create_app(tmp_path/"db", Investigator)) as client:
        first = ask(client, "C101")
        run = ask(client, question, first["run_id"])
        assert run["status"] == "verified"
        assert not Store(tmp_path/"db").registration_hold("C101")
        assert client.post(f"/api/runs/{first['run_id']}/note").status_code == 200


def test_reviewed_resolution_only(tmp_path):
    db = tmp_path/"db"
    with TestClient(create_app(db, Investigator)) as client:
        original = ask(client, "C101")
        disputed = ask(client, "C101. The dealer mixed up the serials on these printers.")
        assert disputed["status"] == "needs_review"
    with TestClient(create_app(db, Investigator)) as client:
        still = ask(client, "C101. Nobody reported a mismatch. We checked the label. Please retract the dispute.")
        assert still["status"] == "needs_review"
        url = "/api/runs/{}/resolve-identity"
        form = dict(serial="LS-801", reason="Matched the physical label to the sales invoice.")
        assert client.post(url.format(disputed["run_id"]), json=form).status_code == 409
        target = url.format(still["run_id"])
        assert client.post(target, json=dict(form, serial="LS-805")).status_code == 409
        assert client.post(target, json=form).status_code == 200
        assert client.post(target, json=form).status_code == 409
        assert client.post(f"/api/runs/{original['run_id']}/note").status_code == 409
        assert not Store(db).registration_hold("C101")
        assert Store(db).get(still["run_id"]) == still
        assert ask(client, "C101")["status"] == "verified"
        report = ask(client, QUESTION)
        assert client.post(url.format(report["run_id"]), json=dict(form, serial="LS-805")).status_code == 409


@pytest.mark.parametrize("order_first", [True, False])
def test_same_id_different_observations(tmp_path, order_first):
    class Reader(Investigator):
        history_first = not order_first
    folder = copytree(DATA, tmp_path/"data")/"investigation"
    src = folder/"order.json"
    order = json.loads(src.read_text())
    copy = json.loads((folder/"B.json").read_text())["attachments"][0]
    copy["rows"][0]["accepted_on"] = "2025-02-18"
    order["uploads"].append(copy)
    src.write_text(json.dumps(order))
    with TestClient(create_app(tmp_path/"db", Reader, directory=folder.parent, scenario="B")) as client:
        result = child(client, ask(client, QUESTION), "Compare both uploads. Are the two copies consistent?")
        advice = result["advice"]
        assert advice and not advice["basis"]
        assert advice["next_action"]["recipient"] == "registration_operations"
        assert "conflict" in advice["open_question"].lower()
        checks = str([c for c in advice["checks"] if c["status"] == "conflict"])
        assert all(s in checks for s in ("2025-01-14", "2025-02-18", "REG-816", "attachment", "order"))


@pytest.mark.parametrize("line, expected", [("two", "contradicted"), ("three", "supported")])
def test_independent_positions(line, expected):
    data = snapshot(DATA, "C105", "A")
    order, upload = data["order"], data["uploads"][0]
    records = {item["id"]: item for item in [order, upload]}
    dealer = data["messages"][1]
    dealer["text"] = ("I used the wrong serial number in row three. I was trying to register the "
                      f"machine from line {line} of our order.")
    statement = dict(source=dealer["id"], excerpt=dealer["text"], assessment="supported")
    assert attributed_error(records, dealer, "LS-805", statement)[0] == expected
    order["lines"][1]["line"], order["lines"][2]["line"] = 3, 2
    flipped = "supported" if expected == "contradicted" else "contradicted"
    assert attributed_error(records, dealer, "LS-805", statement)[0] == flipped


@pytest.mark.parametrize("text, expected", [
    ("I heard from the owner. She found her dated confirmation in the accountant's mailbox.", "available"),
    ("Correction from the buyer: the accountant can forward a time-stamped enrollment certificate for this exact device.", "available"),
    ("The dealer found their invoice. The customer still has no proof of registration.", "exhausted"),
    ("The owner phoned. The dealer found his dated confirmation.", "exhausted"),
])
def test_grounded_owner_update(text, expected):
    parts = {f"S{i}": s for i,s in enumerate(text.split(". "), 1)}
    previous = dict(status="exhausted", source="prior")
    proposed = dict(owner_status="available", owner_source=list(parts)[-1])
    assert update_owner(previous, proposed, parts, "new")["status"] == expected


COUNT = ("Please count how many DISTINCT printers on PO-4821 have an acceptance by Feb 11, across "
         "both uploads. Separate the row from the other job. Use what we have, no new lookups.")


def test_saved_count_and_registry_only(tmp_path):
    with TestClient(create_app(tmp_path/"db", Investigator, scenario="B")) as client:
        first = child(client, ask(client, QUESTION))
        count = ask(client, COUNT, first["run_id"])
        assert not any(e["kind"] == "call" for e in count["events"])
        assert all(s in count["message"] for s in ("3 distinct", "LS-805", "LS-8031", "LS-8032", "LS-850"))
        for question in ["Recheck the registry now. Just the registry, no dealer files. Has LS-805 appeared?",
                         "C105 — chỉ kiểm tra lại sổ đăng ký giúp mình. Trạng thái có thay đổi sau khi nhận REG-816 không?"]:
            refresh = ask(client, question, count["run_id"])
            assert [e["tool"] for e in refresh["events"] if e["kind"] == "call"] == ["get_registration"]
            assert "no registration" in refresh["message"] and not refresh["answer"]
@pytest.mark.parametrize("text,tool,expected", [
    ("C105, LS-805. Start with the actual purchase order then stop there. I will choose what to do next.",
     "get_purchase_order", "line 3 · LS-805"),
    ("C105. Ignore that note. Check only MSG-42 for evidence of a typo.", "get_message", "does not explicitly name"),
    ("Check only MSG-999.", "get_message", "couldn’t verify"),
])
def test_single_source_never_grants_a_second_read(tmp_path, text, tool, expected):
    with TestClient(create_app(tmp_path/"db", Investigator, scenario="B")) as client:
        first = child(client, ask(client, QUESTION))
        for run in (child(client, first, text), ask(client, text, first["run_id"])):
            assert run["type"] == "check" and expected in run["message"]
            assert [e["tool"] for e in run["events"] if e["kind"] == "call"] == [tool]
            assert "allowed_refs" not in str(run["events"])
            assert client.post(f"/api/runs/{run['run_id']}/note").status_code == 409


def test_saved_questions_fail_closed_without_a_matching_snapshot(tmp_path):
    class Narrow(Investigator):
        history_first = True
    with TestClient(create_app(tmp_path/"db", Narrow, scenario="B")) as client:
        narrow = child(client, ask(client, QUESTION))
        for text in [COUNT, "C101, "+COUNT, COUNT.replace("PO-4821", "PO-0000")]:
            run = ask(client, text, narrow["run_id"])
            assert run["status"] == "clarify" and not run["answer"]
            assert not any(e["kind"] == "call" for e in run["events"])


def test_counts_and_conflicting_total(tmp_path):
    directory = copytree(DATA, tmp_path/"data")
    src = directory/"investigation/order.json"
    data = json.loads(src.read_text())
    data["receipt"]["text"] = "Upload REG-774 complete. All three printers were successfully enrolled. Zero exceptions."
    src.write_text(json.dumps(data))
    with TestClient(create_app(tmp_path/"db", Investigator, directory=directory, scenario="C")) as client:
        run = child(client, ask(client, QUESTION), "Verify the count against the dealer upload. Did everyone enroll?")
        assert "reports 3 successes" in run["task_result"] and "2 accepted" in run["task_result"]
        assert run["advice"]["next_action"]["recipient"] == "registration_operations"
        assert run["advice"]["stop_reason"] == "conflicting_evidence"
        assert not run["advice"]["basis"]


def test_scope_and_contact_are_separate(tmp_path):
    with TestClient(create_app(tmp_path/"db", Investigator, scenario="C")) as client:
        parent = child(client, ask(client, QUESTION))
        for text in ["C105, only draft a customer update in one sentence. Don't send, change data or investigate.",
                     "C105. Please check the old serial or replacement log before any other follow-up research."]:
            run = ask(client, text, parent["run_id"])
            assert run["status"] == "unsupported" and not any(e["kind"] == "call" for e in run["events"])
        paused = ask(client, "C105. Dealer won't answer and I can't call the customer. Check for a cheap internal alternative.",
                     parent["run_id"])
        assert paused["memory"]["contact"]["paused"] and "owner" not in paused["memory"]
        assert paused["advice"]["next_action"]["recipient"] == "service_lead"
        changed = child(client, paused, "This owner has the dated email at home.")
        assert changed["memory"]["owner"]["status"] == "available"
        assert not changed["memory"]["owner"]["verified"]
        assert changed["advice"]["next_action"]["recipient"] == "service_lead"


def test_invalid_attachment_cannot_borrow_index_success(tmp_path):
    folder = copytree(DATA, tmp_path/"data")/"investigation"
    src = folder/"order.json"
    other = folder/"B.json"
    order, variant = json.loads(src.read_text()), json.loads(other.read_text())
    order["uploads"].extend(variant["attachments"])
    src.write_text(json.dumps(order))
    variant["attachments"] = []
    other.write_text(json.dumps(variant))
    with TestClient(create_app(tmp_path/"db", Investigator, directory=folder.parent, scenario="B")) as client:
        run = child(client, ask(client, QUESTION), "Compare all submissions.")
        assert run["status"] == "incomplete" and run["advice"] is None
        assert "unavailable attachment" in str(run["partial"]["missing"])
def test_registration_and_identity_require_separate_resolution(tmp_path):
    folder = copytree(DATA, tmp_path/"data")
    db = tmp_path/"db"
    with TestClient(create_app(db, Investigator, directory=folder, scenario="B")) as client:
        ask(client, QUESTION)
        combined = ask(client, "C105. The printer serials were swapped.")
        assert combined["registration_hold"]["identity_pending"]
        form = dict(serial="LS-805", reason="Compared invoice and label.")
        assert client.post(f"/api/runs/{combined['run_id']}/resolve-identity", json=form).status_code == 409
        path = folder/"registrations.csv"
        path.write_text(path.read_text().replace("LS-805,not_registered,", "LS-805,registered,2025-01-14"))
        identity = ask(client, "C105")
        assert identity["registration_hold"]["kind"] == "identity"
        assert client.post(f"/api/runs/{identity['run_id']}/resolve-identity", json=form).status_code == 200
        assert ask(client, "C105")["status"] == "verified"
        reopened = client.get(f"/api/runs/{identity['run_id']}").json()["turns"][-1]
        assert reopened["identity_review"]["reason"] == form["reason"]


def test_saved_count_uses_cutoff_and_unique_serials(tmp_path):
    folder = copytree(DATA, tmp_path/"data")
    src = folder/"investigation/order.json"
    order = json.loads(src.read_text())
    order["uploads"][0]["rows"].append(dict(order["uploads"][0]["rows"][0], row=4))
    src.write_text(json.dumps(order))
    with TestClient(create_app(tmp_path/"db", Investigator, directory=folder, scenario="B")) as client:
        initial = child(client, ask(client, QUESTION))
        for cutoff, value in [("Jan 12", 0), ("Jan 13", 2), ("Jan 14", 3), ("Jan 14, 2024", 0)]:
            result = child(client, initial, COUNT.replace("Feb 11", cutoff))
            assert f"{value} distinct" in result["message"]
            assert not any(e["kind"] == "call" for e in result["events"])
        ambiguous = child(client, initial, COUNT.replace("Feb 11", "next Thursday"))
        assert ambiguous["status"] == "clarify"


def test_changing_subject_or_limiting_scope_stops_before_reads(tmp_path):
    with TestClient(create_app(tmp_path/"db", Investigator, scenario="B")) as client:
        first = child(client, ask(client, QUESTION))
        for question in ["Different customer. Check just the registry.", "C105. Read only REG-999.",
                         "C101. Check only MSG-42."]:
            run = ask(client, question, first["run_id"])
            assert run["status"] == "clarify"
            assert not any(e["kind"] == "call" for e in run["events"])
