"""Question intent, saved evidence and proposal wording through the real workspace."""

import json

import pytest
from fastapi.testclient import TestClient

from relay.agent.wording import Clarify, wording_fields
from relay.store import Store
from relay.web.app import create_app
from test_approval import confirm, preview
from test_web import FixtureModel, ask, client


def calls(run):
    return [e["action"] for e in run["events"] if e["kind"] == "call"]


def test_readiness_does_not_stop_at_an_empty_history(tmp_path):
    class StatusFirst(FixtureModel):
        async def generate(self, instructions, prompt, fields):
            if "get_claim_status" in fields.get("action", []):
                return {"action": "get_claim_status", "plan": "Read earlier work"}
            return await super().generate(instructions, prompt, fields)

    with TestClient(create_app(tmp_path/"db", StatusFirst)) as c:
        for text in ("Take a look at C103 for me. What happened, and can I sign off today?",
                     "Is C102 ready for a decision?", "Should we close C108 now?"):
            result = ask(c, text)
            assert result["status"] == "verified"
            assert "calculate_recommendation" in calls(result)
            assert "can save" in result["message"]
            assert not Store(tmp_path/"db").notes(result["claim_id"])
        outage = ask(c, "Can I close C203?")
        assert outage["status"] == "needs_review" and "can save" not in outage["message"]
        assert calls(ask(c, "What happened to C102 yesterday?")) == ["get_claim_status"]


def test_abbreviated_ids_are_local_to_successful_status_reads(client):
    case = ask(client, "C108")
    status = ask(client, "Was C108 closed?")
    for text in ("And 112?", "Same question for 202", "How about 104?"):
        result = ask(client, text, status["run_id"])
        assert calls(result) == ["get_claim_status"]
        assert result["claim_id"] == "C" + text.rstrip("?").split()[-1]
    for text, previous in [("And 112?", case), ("112", status), ("And 2026?", status),
                           ("And 112 days?", status), ("And 112, rerun the check", status)]:
        assert not calls(ask(client, text, previous["run_id"]))


def test_named_status_list_is_bounded_to_saved_work(tmp_path):
    db = tmp_path/"db"
    with TestClient(create_app(db, FixtureModel)) as c:
        saved = ask(c, "C108")
        assert c.post(f"/api/runs/{saved['run_id']}/note").status_code == 200
        before = Store(db).claim_progress()
        for question in ("Are C108 and C110 both closed now?",
                         "Show me C108 and C-110 side by side, including who closed each.",
                         "What's the status of C108, C110 and C999?"):
            r = ask(c, question)
            assert calls(r) == ["list_claims"] and "resolutions" not in r
            board = r["events"][-2]["result"]
            assert board["counts"]["all"] == 2 and board["counts"]["closed"] == 1
            assert set(r["selected_ids"]) == {"C108", "C110"}
            assert "Mina" in r["message"] and "v1" in r["message"] and "pending" in r["message"]
            assert board["missing"] == (["C999"] if "999" in question else [])
            assert c.get(f"/api/claims/C108/resolution?at={r['run_id']}").status_code == 200
            assert c.get(f"/api/claims/C101/resolution?at={r['run_id']}").status_code == 404
        assert Store(db).claim_progress() == before
        for text in ("Compare C108 and C110.", "Recheck C108 and C110.",
                     "Without new lookups, are C108 and C110 closed?"):
            assert not calls(ask(c, text))


def test_relevance_retry_requires_fresh_source_check(tmp_path):
    class Reviewer(FixtureModel):
        attempts = 0

        async def generate(self, instructions, prompt, fields):
            data = json.loads(prompt)
            if "queue_request" in data:
                if "unrelated" in data["queue_request"]:
                    return dict(action="outside_scope", scope="unspecified", authority="read", policy="active")
                return dict(action="ask_knowledge", scope="unspecified", authority="read", policy="active")
            if "primary" in fields:
                self.attempts += 1
                return dict(primary="B-17", second="none", third="none",
                            response="Day 30 qualifies." if self.attempts == 2 else "Invented condition.")
            assert list(data["sources"]) == ["B-17"]
            return {"support": "supported" if data["candidate"] == "Day 30 qualifies." else "unsupported"}

    with TestClient(create_app(tmp_path/"db", Reviewer)) as c:
        r = ask(c, "Is the last day included in the registration window?")
        assert [e["support"] for e in r["events"] if e["kind"] == "source_check"] == ["unsupported","supported"]
        assert r["message"] == "Day 30 qualifies." and "Invented" not in json.dumps(r)
        other = ask(c, "An unrelated request", r["run_id"])
        assert other["status"] == "unsupported" and not calls(other)


@pytest.mark.parametrize("suffix", [
    "even if it was never registered", "whether registered or not",
    "including unregistered units", "with or without registration",
])
def test_explicit_unrestricted_coverage_still_requires_replay(client, suffix):
    case = ask(client, "C103")
    text = "Give every X200 24 months of coverage from purchase, " + suffix + "."
    p = preview(client, case, text)
    assert p["report"]["matches"] == 10 and not p["report"]["eligible"]
    assert p["report"]["rule"]["registration_days"] is None
    assert confirm(client, p).status_code != 200
    assert client.get("/api/rule").json()["version"] == "v1"
    for extra in (" if the buyer has a receipt", " if registered by day 20"):
        with pytest.raises(Clarify):
            wording_fields(text.rstrip(".") + extra)
    with pytest.raises(Clarify):
        wording_fields("Give X100 printers registered within 10 days 24 months from purchase " + suffix)
