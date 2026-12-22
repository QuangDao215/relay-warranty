"""Independent field review reproducers using disposable databases and the real tool boundary."""

from shutil import copytree

import pytest
from fastapi.testclient import TestClient

from relay.fixtures import DATA
from relay.store import Store
from relay.web.app import create_app
from test_investigation import Investigator, child
from test_investigation_live import QUESTION
from test_web import ask

IDENTITY = "C105. The warehouse mixed up two printer serials. Please check this claim."
REVIEW = dict(serial="LS-805", reason="Compared label and invoice. Both match.")


def tools(run):
    return [e["tool"] for e in run["events"] if e["kind"] == "call"]


def test_registration_discovered_after_identity(tmp_path, unlinked_data):
    db = tmp_path/"db"
    directory = unlinked_data
    with TestClient(create_app(db, Investigator, directory=directory, scenario="B")) as client:
        old = ask(client, "C105")
        copytree(DATA/"investigation", directory/"investigation")
        original = ask(client, IDENTITY)
        found = child(client, original)
        assert found["advice"]["basis"]["accepted_on"] == "2025-01-14"
        assert set(found["open_issues"]) == {"registration", "identity"}
        assert found["open_issues"]["registration"]["origin"] == found["run_id"]
        # History must still allow resolving the original identity report.
        url = "/api/runs/"+original["run_id"]
        assert not client.get(url).json()["turns"][-1].get("historical")
        assert client.post(url+"/resolve-identity", json=REVIEW).status_code == 200
        assert client.post(url+"/resolve-identity", json=REVIEW).status_code == 409
    with TestClient(create_app(db, Investigator, directory=directory)) as client:
        run = ask(client, "C105", original["run_id"])
        assert run["status"] == "needs_review"
        assert set(run["open_issues"]) == {"registration"}
        for source in [old, original, found, run]:
            assert client.post(f"/api/runs/{source['run_id']}/note").status_code == 409
        assert not Store(db).notes("C105")
        reg = directory/"registrations.csv"
        reg.write_text(reg.read_text().replace("LS-805,not_registered,", "LS-805,registered,2025-02-28"))
        assert ask(client, "C105")["status"] == "needs_review"
        reg.write_text(reg.read_text().replace("2025-02-28", "2025-01-14"))
        assert ask(client, "C105")["status"] == "verified"
        assert not Store(db).registration_hold("C105")
        assert client.post(f"/api/runs/{old['run_id']}/note").status_code == 409


@pytest.mark.parametrize("text, expected", [
    ("I can confirm the dealer mixed up the serials. Is the filing timely?", "identity"),
    ("I confirm the dealer mixed up the serials. Is the filing timely?", "identity"),
    ("The serial is wrong. Re-run the filing check.", "identity"),
    ("Was our printer swapped?", None),
    ("Has anyone reported a serial mismatch?", None),
    ("The owner never registered. When was registration due?", "registration"),
    ("The owner never registered and I wonder when registration was due.", "registration"),
    ("The serials do not match, can you check?", "identity"),
])
def test_assertions_and_questions_do_not_cancel_each_other(tmp_path, text, expected):
    with TestClient(create_app(tmp_path/"db", Investigator)) as client:
        run = ask(client, "C101. "+text)
        assert run.get("registration_hold", {}).get("kind") == expected
        assert client.post(f"/api/runs/{run['run_id']}/note").status_code == (409 if expected else 200)


@pytest.mark.parametrize("report", [
    "For C105 I have a customer insisting the confirmation proves all three were accepted.",
    "C105. The dealer's email says both printers were accepted.",
])
def test_batch_confirmation_requires_serial_evidence(tmp_path, report):
    with TestClient(create_app(tmp_path/"db", Investigator, scenario="A")) as client:
        run = ask(client, report+" Was this filing in time?")
        assert run["status"] == "needs_review"
        assert run["answer"]["recorded_result"]["decision"] == "outside_term"
        assert run["answer"]["recommendation"]["decision"] == "needs_review"
        assert "LS-805" in run["message"] and "confirmation" in run["message"]
        assert set(run["open_issues"]) == {"registration"}
        assert client.post(f"/api/runs/{run['run_id']}/note").status_code == 409
        order = ask(client, "Look at the purchase order only for now. Is our printer on it?", run["run_id"])
        assert tools(order) == ["get_purchase_order"] and "LS-805" in order["message"]


@pytest.mark.parametrize("text", [
    "Does the confirmation prove all three were accepted?",
    "The confirmation doesn't prove all three were accepted.",
    "The order confirmation shows all three payments were accepted.",
])
def test_no_registration_assertion_from_batch_question_or_unrelated_confirmation(tmp_path, text, unlinked_data):
    with TestClient(create_app(tmp_path/"db", Investigator, scenario="A", directory=unlinked_data)) as client:
        run = ask(client, "C105. "+text+" Was this filing in time?")
        assert run["status"] == "verified"
        assert not run.get("open_issues")


def test_ambiguous_filing_with_typo_request(tmp_path):
    with TestClient(create_app(tmp_path/"db", Investigator, scenario="C")) as client:
        r = ask(client, "C105. Dealer swears all three were filed together. Check for typos in the serial and tell me whether I can honor this.")
        assert r["status"] in ("needs_review", "clarify")
        assert client.post(f"/api/runs/{r['run_id']}/note").status_code == 409


@pytest.mark.parametrize("lead", [
    "Look only at MSG-42. Did the dealer confirm a transposition or is that my guess?",
    "Only check MSG-42. Was the worksheet available?",
    "Read MSG-42 only.",
    "For MSG-42, tell me what the dealer actually said. You have permission for exactly one read. No other sources.",
])
def test_read_grant_does_not_depend_on_word_order(tmp_path, lead):
    with TestClient(create_app(tmp_path/"db", Investigator, scenario="C")) as client:
        original = ask(client, QUESTION)
        for run in [ask(client, lead, original["run_id"]), child(client, original, lead)]:
            assert tools(run) == ["get_message"]
            assert "worksheet" in run["message"] and "MSG-41" not in str(run["events"])
            assert run["constraints"]["max_reads"] == 1
            assert not run.get("usage", {}).get("requests")


def test_clarification_keeps_safe_anchor(tmp_path):
    with TestClient(create_app(tmp_path/"db", Investigator, scenario="C")) as client:
        original = child(client, ask(client, QUESTION))
        first = ask(client, "Investigate discrepancy. I only have time for one lookup. Pull the strongest evidence that a typo caused this and stop.", original["run_id"])
        assert len(tools(first)) <= 1
        paused = ask(client, "Could you give me both sides? Don't open anything new.", first["run_id"])
        assert not tools(paused)
        follow = ask(client, "Check only the registry for C105.", paused["run_id"])
        assert tools(follow) == ["get_registration"]
        for text in ("is the rejected serial definitely a typo?", "is LS-850 definitely a typo?"):
            saved = ask(client, "No more lookups. Based solely on what you have already seen, "+text, follow["run_id"])
            assert not tools(saved) and "typo" in saved["message"] and "cutoff" not in saved["message"]
        other = ask(client, "Different customer. Read MSG-42 only.", follow["run_id"])
        assert not tools(other) and not other.get("anchor_id")


@pytest.mark.parametrize("ref,count", [("REG-774 alone",2), ("REG-816 alone",1), ("both uploads",3)])
def test_subset_and_read_permissions(tmp_path, ref, count):
    with TestClient(create_app(tmp_path/"db", Investigator, scenario="B")) as client:
        original = child(client, ask(client, QUESTION))
        request = f"How many distinct printers were accepted on {ref} by Feb 11?"
        for suffix in ["No new lookups.", "Work strictly from the evidence already on screen. Do not run any tools or fetch more records."]:
            saved = child(client, original, request+" "+suffix)
            assert not tools(saved) and f"{count} distinct" in saved["message"]
            assert saved["completion"]["verified"]
            if count == 1:
                assert "LS-8031" not in saved["message"] and "REG-774" not in saved["message"]
        live = child(client, original, request)
        assert f"{count} distinct" in live["task_result"]
def test_independent_review_and_old_rule_approval(tmp_path, unlinked_data):
    from test_approval import NARROW, confirm, preview
    db = tmp_path/"db"
    with TestClient(create_app(db, Investigator, directory=unlinked_data)) as client:
        old = ask(client, "C105")
        draft = preview(client, old, NARROW)
        registration = ask(client, QUESTION)
        both = ask(client, "C105. The serial is wrong.", registration["run_id"])
        assert set(both["open_issues"]) == {"identity", "registration"}
        identity = both["open_issues"]["identity"]
        url = f"/api/runs/{identity['review_run']}/resolve-identity"
        assert client.post(url, json={**REVIEW, "identity_origin": "a"*32}).status_code == 409
        assert client.post(url, json={**REVIEW, "identity_origin": identity["origin"]}).status_code == 200
        assert set(Store(db).open_issues("C105")) == {"registration"}
        assert client.post("/api/previews", json=dict(run_id=old["run_id"], text=NARROW)).status_code == 409
        assert confirm(client, draft).status_code == 409
        assert client.get("/api/rule").json()["version"] == "v1"


def test_migration_recovers_unresolved_registration_from_legacy_observations(tmp_path):
    import json
    import sqlite3
    with TestClient(create_app(tmp_path/"original", Investigator, scenario="B")) as client:
        first = ask(client, IDENTITY)
        second = child(client, first)
    db = tmp_path/"legacy"
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE runs(id TEXT PRIMARY KEY,parent TEXT,created TEXT,claim_id TEXT,question TEXT,status TEXT,payload TEXT)")
        con.execute("CREATE TABLE identity_reviews(run_id TEXT PRIMARY KEY,serial TEXT,reason TEXT,reviewer TEXT,reviewed_at TEXT)")
        for run in [first, second]:
            run.pop("open_issues")
            con.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?)", (
                run["run_id"], None, run["created"], run["claim_id"], run["question"], run["status"], json.dumps(run)))
        con.execute("INSERT INTO identity_reviews VALUES (?,?,?,?,?)",
                    (first["run_id"], "LS-805", REVIEW["reason"], "Mina", second["created"]))
    for _ in range(2):
        store = Store(db)
        assert set(store.open_issues("C105")) == {"registration"}
        assert store.get(first["run_id"]) == first
        with store.connect() as con:
            assert con.execute("SELECT count(*) FROM issue_events").fetchone()[0] == 3


def test_permission_is_checked_at_dispatch():
    from relay.investigation.constraints import ReadBudget, permission
    budget = ReadBudget(permission("Please only check MSG-42."))
    assert not budget.allow("get_case_history")
    assert not budget.allow("get_message", "MSG-41")
    assert budget.allow("get_message", "MSG-42")
    assert not budget.allow("get_message", "MSG-42")
    assert not ReadBudget(permission("No new lookups. Only check MSG-42.")).allow("get_message", "MSG-42")


def test_unknown_or_conflicting_scope_cannot_broaden(tmp_path):
    with TestClient(create_app(tmp_path/"db", Investigator, scenario="B")) as client:
        initial = child(client, ask(client, QUESTION))
        for prompt in ("Read REG-999 only.", "Only open MSG-42 and the registry.",
                       "Use saved evidence only. How many distinct printers were accepted on REG-999 by Feb 11?",
                       "Look up MSG-42 only. Do not use any tools."):
            check = ask(client, prompt, initial["run_id"])
            assert not tools(check)
            assert not check["completion"]["verified"]
def test_linked_testimony_can_open_a_second_issue_without_proving_acceptance(tmp_path):
    with TestClient(create_app(tmp_path/"db", Investigator, scenario="C")) as client:
        first = ask(client, IDENTITY)
        follow = child(client, first, "The owner says they registered right away. What proof is needed?")
        assert set(follow["open_issues"]) == {"registration", "identity"}
        assert not follow["open_issues"]["registration"].get("acceptances")
        assert client.post(f"/api/runs/{first['run_id']}/resolve-identity", json=REVIEW).status_code == 200
        assert ask(client, "C105")["status"] == "needs_review"


def test_insufficient_source_cannot_be_marked_complete(tmp_path):
    with TestClient(create_app(tmp_path/"db", Investigator, scenario="B")) as client:
        first = child(client, ask(client, QUESTION))
        run = ask(client, "Read only MSG-42. How many distinct printers were accepted?", first["run_id"])
        assert tools(run) == ["get_message"]
        assert not run["completion"]["verified"]
        assert "count" in run["message"]
