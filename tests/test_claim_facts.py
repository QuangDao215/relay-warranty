"""Disputes over calculator inputs must survive a correct calculation and a restart."""

import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from relay.store import Store
from relay.web.app import create_app
from test_approval import NARROW, confirm, preview
from test_web import FixtureModel, ask


def confirm_fact(client, run, field, value):
    return client.post(f"/api/runs/{run['run_id']}/confirm-fact", json={
        "field": field, "value": value, "reason": "Matched the original document and serial."
    })


@pytest.mark.parametrize("question, field, stored", [
    ("The customer says they emailed on Nov 14 and our agent entered it on the 16th. "
     "What evidence should I request before deciding C107?", "filed_on", "2026-11-16"),
    ("C108. Support received the form before it was logged.", "filed_on", "2026-07-01"),
    ("C106. The purchase date is inaccurate.", "purchased_on", "2025-02-01"),
    ("C112. The printer model is wrong.", "model", "X100"),
    ("C203. The filing date is disputed.", "filed_on", "2026-11-02"),
])
def test_recorded_calculation_is_not_a_recommendation(tmp_path, question, field, stored):
    with TestClient(create_app(tmp_path/"db", FixtureModel)) as c:
        r = ask(c, question)
        assert r["status"] == "needs_review"
        assert set(r["open_issues"]) == {field}
        assert r["answer"]["disputed_facts"][field]["recorded"] == stored
        assert r["answer"]["recommendation"]["deadline"] is None
        assert r["answer"]["recommendation"]["decision"] == "needs_review"
        assert r["events"][-2]["kind"] == "dispute"
        assert c.post(f"/api/runs/{r['run_id']}/note").status_code == 409
        assert c.post("/api/previews", json={"run_id": r["run_id"], "text": NARROW}).status_code == 409


@pytest.mark.parametrize("text", [
    "Is the filing date wrong?", "The filing date is not incorrect.",
    "What was the purchase date?", "The customer emailed us before the deadline. Was it in time?",
    "The owner registered before we logged the registration.", "The invoice matches the recorded date.",
    "The customer submitted on June 10 and we logged it on the 10th.",
])
def test_questions_and_corroboration_do_not_open_issues(tmp_path, text):
    with TestClient(create_app(tmp_path/"db", FixtureModel)) as c:
        assert ask(c, "C101. " + text)["status"] == "verified"
        assert not Store(tmp_path/"db").open_issues("C101")


def test_model_must_cite_real_operator_statements(tmp_path):
    class Model(FixtureModel):
        ref = "s2"

        async def generate(self, instructions, prompt, fields):
            result = await super().generate(instructions, prompt, fields)
            if "disputed_purchased_on" in fields:
                data = json.loads(prompt)
                assert data["observations"]["get_claim"]["purchased_on"] == "2025-04-10"
                assert set(fields["disputed_purchased_on"]) == {"none", "s1", "s2"}
                result["disputed_purchased_on"] = self.ref
            return result

    with TestClient(create_app(tmp_path/"db", Model)) as c:
        statement = "The dealer invoice puts the sale in May."
        q = "Please check C101. " + statement
        Model.ref = "s9"
        assert ask(c, q)["status"] == "incomplete"
        assert not Store(tmp_path/"db").open_issues("C101")
        Model.ref = "s2"
        r = ask(c, q)
        assert r["fact_reports"] == {"purchased_on": statement}
        assert r["answer"]["recorded_result"]["deadline"] == "2027-04-10"


def test_claim_scope_restart_and_stale_writes(tmp_path):
    db = tmp_path/"db"
    with TestClient(create_app(db, FixtureModel)) as c:
        original = ask(c, "C101")
        draft = preview(c, original, NARROW)
        first = ask(c, "C101. The filing date is incorrect.")
        assert c.post(f"/api/runs/{original['run_id']}/note").status_code == 409
        assert confirm(c, draft).status_code == 409
        assert ask(c, "C201")["status"] == "verified"
    with TestClient(create_app(db, FixtureModel)) as c:
        assert ask(c, "C101")["status"] == "needs_review"
        latest = ask(c, "C101. The filing date is wrong and the purchase date is wrong.")
        assert set(latest["open_issues"]) == {"filed_on", "purchased_on"}
        assert confirm_fact(c, first, "filed_on", "2026-06-10").status_code == 409
        assert confirm_fact(c, latest, "filed_on", "2026-06-09").status_code == 409
        assert confirm_fact(c, latest, "filed_on", "2026-06-10").status_code == 200
        partial = ask(c, "C101")
        assert set(partial["open_issues"]) == {"purchased_on"}
        assert confirm_fact(c, partial, "purchased_on", "2025-04-10").status_code == 200
        assert confirm(c, draft).status_code == 409
        assert c.post(f"/api/runs/{original['run_id']}/note").status_code == 409
        assert ask(c, "C101")["status"] == "verified"


def test_registration_and_claim_fact_are_independent(tmp_path):
    with TestClient(create_app(tmp_path/"db", FixtureModel)) as c:
        r = ask(c, "C105. The customer registered immediately. The filing date is disputed.")
        assert set(r["open_issues"]) == {"filed_on", "registration"}
        assert r["answer"]["recorded_result"]["decision"] == "outside_term"
        assert confirm_fact(c, r, "filed_on", "2026-08-12").status_code == 200
        assert set(ask(c, "C105")["open_issues"]) == {"registration"}


def test_upgrade_preserves_resolved_and_open_history(tmp_path):
    db = tmp_path/"db"
    with TestClient(create_app(db, FixtureModel)) as c:
        r = ask(c, "C105. The customer registered right away.")
    with sqlite3.connect(db) as con:
        con.executescript("""
            ALTER TABLE issue_events RENAME TO saved;
            CREATE TABLE issue_events(seq INTEGER PRIMARY KEY, claim_id TEXT, run_id TEXT,
                kind TEXT CHECK(kind IN ('identity','registration')), state TEXT);
            INSERT INTO issue_events SELECT seq,claim_id,run_id,kind,state FROM saved;
            DROP TABLE saved;
            CREATE INDEX issues_by_claim ON issue_events(claim_id,kind,seq);
        """)
        con.execute("INSERT INTO issue_events VALUES (2,'C105',?,'identity',NULL)", (r["run_id"],))
    with TestClient(create_app(db, FixtureModel)) as c:
        assert set(ask(c, "C105. The filing date is wrong.")["open_issues"]) == {"filed_on", "registration"}
        with Store(db).connect() as con:
            assert con.execute("SELECT count(*) FROM issue_events").fetchone()[0] == 3


def test_challenge_in_context_never_crosses_customers(tmp_path):
    with TestClient(create_app(tmp_path/"db", FixtureModel)) as c:
        original = ask(c, "C110")
        other = ask(c, "Another customer has an incorrect purchase date.", original["run_id"])
        assert other["status"] == "clarify"
        assert not Store(tmp_path/"db").open_issues("C110")
        challenge = ask(c, "The purchase date is wrong.", original["run_id"])
        assert challenge["status"] == "needs_review"
        assert challenge["claim_id"] == "C110"
        assert confirm_fact(c, challenge, "purchased_on", "2026-04-18").status_code == 200
        restored = c.get(f"/api/runs/{challenge['run_id']}").json()["turns"][-1]
        assert restored["fact_reviews"][0]["value"] == "2026-04-18"
        assert not restored["open_issues"]
        assert ask(c, "C110")["status"] == "verified"


def test_dispute_in_linked_followup_blocks_later_filing(tmp_path):
    from test_investigation import Investigator, child
    from test_investigation_live import QUESTION

    with TestClient(create_app(tmp_path/"db", Investigator)) as c:
        filing = ask(c, QUESTION)
        linked = child(c, filing, "The purchase date is wrong. Check the dealer email.")
        assert set(linked["open_issues"]) == {"purchased_on", "registration"}
        refreshed = ask(c, "C105")
        assert set(refreshed["answer"]["disputed_facts"]) == {"purchased_on"}
