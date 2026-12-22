"""Read-only simulations and the single human-controlled v1 → v2 transition."""

import json
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

from relay.agent.wording import Clarify, check_wording
from relay.domain.policy import BULLETIN, policy_issues
from relay.domain.warranty import Extension, evaluate
from relay.fixtures import DATA, load_policies
from relay.store import Store, timestamp
from .replay import ANSWER_KEY, REPLAY_IDS, replay_rows

SUGGESTION = (
    "Give X200 printers 24 months from purchase only if registered within 30 days "
    "of purchase. Keep 12 months for all others."
)


class Conflict(Exception):
    """A preview is no longer eligible for approval."""


def changed_input(stored: dict, fresh: dict) -> str | None:
    if fresh["sources"] != stored["sources"]:
        return "The approved policy changed."
    for old, new in zip(stored["rows"], fresh["rows"]):
        for field, label in (("registration", "registration"), ("claim", "claim record"),
                             ("expected", "expected result")):
            if old[field] != new[field]:
                return f"The {label} for {old['claim_id']} changed."
    if fresh != stored or not fresh["eligible"]:
        return "The test results changed."
    return None


def describe(rule: Extension) -> str:
    condition = "" if rule.registration_days is None else (
        f" registered within {rule.registration_days} days of purchase"
    )
    return (
        f"{rule.model} printers{condition} get {rule.term_months} months from {rule.start_from}. "
        "All other printers keep 12 months."
    )


def snapshot(rule: Extension, directory: Path, answer_key: Path, progress=None) -> dict:
    clauses = load_policies(directory)
    issues = list(policy_issues(rule))
    rows = []
    for claim, registry, row in replay_rows(rule, None, directory, answer_key):
        day = (registry.registered_on - claim.purchased_on).days if registry.registered_on else None
        rows.append({
            **asdict(row), "effect": row.effect, "claim": asdict(claim),
            "registration": asdict(registry), "day": day,
            "policy_deadline": evaluate(claim, registry, BULLETIN).deadline,
        })
        if progress:
            progress(len(rows))
    matches = sum(r["proposed"]["decision"] == r["expected"] for r in rows)
    eligible = (
        not issues and tuple(r["claim_id"] for r in rows) == REPLAY_IDS
        and matches == len(REPLAY_IDS)
        and all(r["effect"] != "regression" and r["proposed"]["deadline"] == r["policy_deadline"]
                for r in rows)
    )
    report = {
        "baseline": "v1", "rule": asdict(rule), "description": describe(rule),
        "sources": {key: asdict(clause) for key, clause in clauses.items()},
        "issues": issues, "rows": rows, "matches": matches, "eligible": eligible,
    }
    return json.loads(json.dumps(report, default=str))


class Reviews:
    def __init__(self, store: Store, directory=DATA, answer_key=ANSWER_KEY, *, seeded=False):
        self.seeded = seeded
        self.store, self.directory, self.answer_key = store, directory, answer_key

    def active(self) -> dict:
        with self.store.connect() as db:
            row = db.execute("""
                SELECT c.*, p.payload FROM rule_changes c
                JOIN previews p ON p.id = c.preview_id ORDER BY c.id DESC LIMIT 1
            """).fetchone()
        if not row and self.seeded:
            return {"version": "v2", "rule": asdict(BULLETIN), "seeded": True,
                    "description": describe(BULLETIN)}
        if not row:
            return {"version": "v1", "rule": None}
        preview = json.loads(row["payload"])
        report = preview["report"]
        return {
            "version": row["version"], "previous": row["previous"],
            "change_id": f"CH-{row['id']:02d}", "preview_id": row["preview_id"],
            "approved_by": row["approved_by"], "approved_at": row["approved_at"],
            "rule": json.loads(row["rule"]), "origin": preview["claim_id"],
            "draft": preview["draft"], "description": report["description"],
            "matches": report["matches"], "total": len(report["rows"]),
            "corrected": [r["claim_id"] for r in report["rows"] if r["effect"] == "corrected"],
        }

    def origin(self, run_id: str) -> str:
        run = self.store.get(run_id)
        if run["status"] != "verified":
            raise Conflict("Start a proposal from a verified investigation.")
        with self.store.connect() as db:
            if self.store.superseded(db, run_id):
                raise Conflict("New evidence disputes this result. Check the claim again.")
        if self.active()["version"] != "v1":
            raise Conflict("The extension is already active. Open the current team rule.")
        return run["claim_id"]

    def preview(self, preview_id: str, run_id: str) -> dict:
        with self.store.connect() as db:
            row = db.execute("SELECT payload FROM previews WHERE id=? AND run_id=?",
                             (preview_id, run_id)).fetchone()
        if not row:
            raise Conflict("This draft does not belong to the current investigation.")
        return json.loads(row["payload"])

    def record(self, run_id, text, rule, report, previous, interpreter):
        # A new comparison can show A and B together only for identical test inputs.
        claim_id = self.origin(run_id)
        reference = None
        if previous:
            earlier = self.preview(previous, run_id)
            original = earlier["report"]
            def facts(item):
                return [(r["claim"], r["registration"], r["expected"]) for r in item["rows"]]
            if facts(report) == facts(original) and report["sources"] == original["sources"]:
                reference = {"text": earlier["text"], "rows": original["rows"], "draft": earlier["draft"]}
        payload = {
            "id": uuid4().hex, "run_id": run_id, "claim_id": claim_id, "text": text,
            "draft": chr(ord(reference["draft"]) + 1) if reference and reference["draft"] < "Z" else "A",
            "prior": reference, "report": report,
            "suggestion": SUGGESTION if policy_issues(rule) else None, "interpreter": interpreter,
        }
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if self.store.superseded(db, run_id):
                raise Conflict("New evidence disputes this result. Check the claim again.")
            if db.execute("SELECT 1 FROM rule_changes").fetchone():
                raise Conflict("The baseline has changed. Check the active rule.")
            db.execute("UPDATE previews SET invalidated=1 WHERE run_id=?", (run_id,))
            db.execute("INSERT INTO previews(id,run_id,created,payload) VALUES (?,?,?,?)",
                       (payload["id"], run_id, timestamp(), json.dumps(payload)))
        return payload

    def discard(self, preview_id: str):
        with self.store.connect() as db:
            db.execute("UPDATE previews SET invalidated=1 WHERE id=?", (preview_id,))

    def activate(self, preview_id: str) -> dict:
        stale = None
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            applied = db.execute("SELECT preview_id FROM rule_changes").fetchone()
            if applied:
                if applied["preview_id"] != preview_id:
                    raise Conflict("The active team rule changed after this test.")
                # Retrying a completed request must return the original receipt.
            else:
                row = db.execute("SELECT payload FROM previews WHERE id=? AND invalidated=0",
                                 (preview_id,)).fetchone()
                if not row:
                    raise Conflict("This preview is no longer current. Run the tests again.")
                preview = json.loads(row["payload"])
                if self.store.superseded(db, preview["run_id"]):
                    raise Conflict("New evidence disputes the source claim. Check it before proposing a rule.")
                stored = preview["report"]
                rule = Extension(**stored["rule"])
                try:
                    check_wording(preview["text"], rule)
                except Clarify as exc:
                    raise Conflict("Review the original wording and retest this draft.") from exc
                if rule != BULLETIN or not stored["eligible"] or stored["baseline"] != "v1":
                    raise Conflict("The proposal has not passed all checks.")
                # These are tiny local fixtures. Recompute every row, including deadlines.
                try:
                    fresh = snapshot(rule, self.directory, self.answer_key)
                    stale = changed_input(stored, fresh)
                except (ValueError, KeyError, OSError, TypeError, OverflowError):
                    stale = "The replay inputs are incomplete."
                if stale:
                    db.execute("UPDATE previews SET invalidated=1 WHERE id=?", (preview_id,))
                else:
                    db.execute("""
                        INSERT INTO rule_changes(version,previous,preview_id,approved_at,approved_by,rule)
                        VALUES ('v2','v1',?,?,'Mina',?)
                    """, (preview_id, timestamp(), json.dumps(asdict(rule))))
        if stale:
            # The invalidation must commit even when we reject this approval.
            raise Conflict(stale + " Run the tests again before approving.")
        receipt = self.active()
        if receipt.get("preview_id") != preview_id:
            raise Conflict("Could not verify the active version. Check team history.")
        return receipt
