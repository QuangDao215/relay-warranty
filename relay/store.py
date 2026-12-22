"""SQLite persistence for the local single-reviewer workspace."""

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, date, datetime
from pathlib import Path

from . import issues
from .domain.warranty import Registration, RegistryStatus
from .fixtures import get_claim, get_registration

DB_PATH = Path(__file__).resolve().parents[1] / "runtime" / "relay.sqlite3"


def timestamp():
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def run_summary(run: dict) -> dict:
    """Project recorded events for the history drawer, without returning the evidence."""
    events = run["events"]
    checks = [e for e in events if e["kind"] == "verification"]
    verification = "not_run"
    if checks:
        verification = "failed" if checks[-1]["errors"] else "passed"
    return {
        "id": run["run_id"], "created": run["created"], "claim_id": run.get("claim_id"),
        "question": run["question"], "status": run["status"], "model": run["model"],
        "rule_version": run["rule_version"], "elapsed_ms": run["elapsed_ms"],
        "calls": sum(e["kind"] == "call" for e in events),
        "tool_errors": sum(e["kind"] == "tool_error" for e in events),
        "revisions": sum(e["kind"] == "revision" for e in events),
        "type": run.get("type", "filing"), "usage": run.get("usage", {}),
        "parent": run.get("context", {}).get("parent_id"),
        "retry_of": run.get("retry_of"), "verification": verification,
    }


class Store:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS investigation_session (
                    id INTEGER PRIMARY KEY CHECK (id=1), scenario TEXT
                );
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, parent TEXT REFERENCES runs(id),
                    created TEXT NOT NULL, claim_id TEXT, question TEXT NOT NULL,
                    status TEXT NOT NULL, payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS identity_reviews (
                    run_id TEXT PRIMARY KEY REFERENCES runs(id), serial TEXT NOT NULL,
                    reason TEXT NOT NULL, reviewer TEXT NOT NULL, reviewed_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS notes (
                    run_id TEXT PRIMARY KEY REFERENCES runs(id),
                    claim_id TEXT NOT NULL, created TEXT NOT NULL,
                    author TEXT NOT NULL, rule_version TEXT NOT NULL,
                    finding TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS by_claim ON notes(claim_id);
                CREATE TABLE IF NOT EXISTS registry_corrections (
                    serial TEXT PRIMARY KEY, registered_on TEXT NOT NULL,
                    run_id TEXT UNIQUE NOT NULL REFERENCES runs(id)
                );
                CREATE TABLE IF NOT EXISTS previews (
                    id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id),
                    created TEXT NOT NULL, payload TEXT NOT NULL, invalidated INTEGER DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS rule_changes (
                    id INTEGER PRIMARY KEY, version TEXT UNIQUE NOT NULL,
                    previous TEXT UNIQUE NOT NULL, preview_id TEXT UNIQUE NOT NULL REFERENCES previews(id),
                    approved_at TEXT NOT NULL, approved_by TEXT NOT NULL, rule TEXT NOT NULL
                );
            """)
            issues.initialize(db)

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            yield db

    def scenario(self, selected: str | None) -> str | None:
        """An isolated rehearsal cannot change history when it resumes."""
        if selected is not None and selected not in ("A", "B", "C"):
            raise ValueError("Unknown investigation history")
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO investigation_session VALUES (1,?)", (selected,))
            actual = db.execute("SELECT scenario FROM investigation_session").fetchone()[0]
            if selected and actual != selected:
                raise ValueError("Start a new rehearsal to change the investigation history.")
            return actual

    def reset_demo(self) -> None:
        """Clear this workspace atomically, preserving its initial rehearsal scenario."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for table in ("rule_changes", "previews", "notes", "identity_reviews", "issue_events",
                          "registry_corrections", "runs"):
                db.execute(f"DELETE FROM {table}")

    def registration(self, serial, directory):
        """Workspace-local operational registry. Historical policy replay uses the original fixtures."""
        with self.connect() as db:
            row = db.execute("SELECT registered_on FROM registry_corrections WHERE serial=?", (serial,)).fetchone()
        if row:
            return Registration(serial, RegistryStatus.REGISTERED, date.fromisoformat(row["registered_on"]))
        return get_registration(serial, directory)

    def record(self, run: dict, parent: str | None) -> None:
        run["created"] = timestamp()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if "queue_revision" in run and self.queue_revision(db) != run["queue_revision"]:
                raise ValueError("Claims changed during review.")
            correction = run.get("correction_receipt")
            if correction:
                active = issues.current(db, run["claim_id"])
                registry = issues.registry_observation(run)
                if (run["status"] != "verified" or set(active) != {"registration"}
                        or not issues.reconciles(active["registration"], registry)
                        or registry != correction["record"] or correction["investigation_id"] != parent):
                    raise ValueError("The registry correction no longer matches the open dispute.")
            if run.get("type") != "recall":
                issues.apply(db, run)
            db.execute(
                "INSERT INTO runs VALUES (?,?,?,?,?,?,?)",
                (run["run_id"], parent, run["created"], run.get("claim_id"),
                 run["question"], run["status"], json.dumps(run)),
            )
            if correction:
                db.execute("INSERT INTO registry_corrections VALUES (?,?,?)",
                           (registry["serial"], registry["registered_on"], run["run_id"]))

    def get(self, run_id: str) -> dict:
        with self.connect() as db:
            row = db.execute("SELECT payload FROM runs WHERE id=?", (run_id,)).fetchone()
        if not row:
            raise KeyError(run_id)
        return json.loads(row["payload"])

    def history(self) -> list[dict]:
        with self.connect() as db:
            rows = db.execute("""
                SELECT payload
                FROM runs ORDER BY rowid DESC LIMIT 100
            """)
            return [run_summary(json.loads(row["payload"])) for row in rows]

    def open_issues(self, claim_id):
        with self.connect() as db:
            return issues.current(db, claim_id)

    @staticmethod
    def queue_revision(db):
        # The queue is small and single-user. Reject stale bulk writes, including
        # a new dispute, a manual save or rule activation during model inference.
        return dict(db.execute("""
            SELECT (SELECT max(rowid) FROM runs WHERE
                        (claim_id IS NOT NULL AND json_extract(payload,'$.type') IS NOT 'recall') OR
                        json_extract(payload,'$.resolutions') IS NOT NULL) AS decisions,
                   (SELECT max(rowid) FROM notes) AS notes,
                   (SELECT max(seq) FROM issue_events) AS disputes,
                   (SELECT max(id) FROM rule_changes) AS rules
        """).fetchone())

    def claim_progress(self):
        """Read the latest completed filing, current disputes and usable notes together."""
        with self.connect() as db:
            db.execute("BEGIN")
            disputes = {}
            for row in db.execute("""
                SELECT claim_id, kind FROM issue_events WHERE seq IN (
                    SELECT max(seq) FROM issue_events GROUP BY claim_id, kind
                ) AND state IS NOT NULL ORDER BY claim_id, kind
            """):
                disputes.setdefault(row["claim_id"], []).append(row["kind"])
            # A clarification, tool failure or directory lookup is not a filing decision.
            filings = {row["claim_id"]: json.loads(row["payload"]) for row in db.execute("""
                SELECT claim_id, payload FROM runs WHERE rowid IN (
                    SELECT max(rowid) FROM runs
                    WHERE claim_id IS NOT NULL AND status IN ('verified', 'needs_review')
                      AND json_extract(payload, '$.answer') IS NOT NULL
                    GROUP BY claim_id
                )
            """)}
            saved = {row["claim_id"]: json.loads(row["finding"]) for row in db.execute("""
                SELECT claim_id, run_id, finding FROM notes WHERE rowid IN (
                    SELECT max(rowid) FROM notes GROUP BY claim_id
                )
            """) if not self.superseded(db, row["run_id"])}
            # Each batch is one immutable run. A later dispute invalidates a
            # closure even after the disputed field is subsequently confirmed.
            decisions = {}
            for row in db.execute("""
                SELECT r.id, item.key, item.value FROM runs r, json_each(r.payload, '$.resolutions') item
                WHERE r.status='claims' AND NOT EXISTS (
                    SELECT 1 FROM issue_events e JOIN runs later ON later.id=e.run_id
                    WHERE e.claim_id=item.key AND later.rowid>r.rowid
                ) ORDER BY r.rowid
            """):
                decisions[row["key"]] = dict(json.loads(row["value"]), source_run=row["id"])
            # Show only advice tied to the current held filing. An interrupted retry
            # or a newer filing invalidates the previous advice in the overview.
            advice, advice_ids = {}, {}
            for row in db.execute("""
                SELECT id, claim_id, json_extract(payload,'$.context.filing_id') AS filing,
                       json_extract(payload,'$.advice') AS result FROM runs WHERE rowid IN (
                    SELECT max(rowid) FROM runs WHERE json_extract(payload,'$.type')='discrepancy'
                    GROUP BY claim_id
                )
            """):
                cid = row["claim_id"]
                if row["result"] and filings.get(cid, {}).get("run_id") == row["filing"]:
                    advice[cid] = json.loads(row["result"])
                    advice_ids[cid] = row["id"]
            reconciled = {row["claim_id"]: json.loads(row["payload"]) for row in db.execute("""
                SELECT r.claim_id, r.id, r.payload FROM registry_corrections c JOIN runs r ON r.id=c.run_id
            """) if not self.superseded(db, row["id"])}
            return dict(disputes=disputes, filings=filings, saved=saved, decisions=decisions, advice=advice,
                        reconciled=reconciled, advice_ids=advice_ids,
                        revision=self.queue_revision(db))

    def batch_for_claim(self, claim_id, snapshot_id=None):
        """Find the original batch even for queue snapshots created before drill-down existed."""
        with self.connect() as db:
            row = db.execute("""
                SELECT r.payload FROM runs r, json_each(r.payload, '$.resolutions') item
                WHERE r.status='claims' AND item.key=?
                  AND (? IS NULL OR r.rowid <= (SELECT rowid FROM runs WHERE id=?))
                ORDER BY r.rowid DESC LIMIT 1
            """, (claim_id, snapshot_id, snapshot_id)).fetchone()
        if not row:
            raise KeyError(claim_id)
        return json.loads(row["payload"])

    def registration_hold(self, claim_id: str) -> dict | None:
        return issues.hold_for(self.open_issues(claim_id))

    def confirm_fact(self, run_id, field, value, reason, directory):
        """A reviewer can corroborate one stored value, never replace it via chat."""
        run = self.get(run_id)
        fact = (run.get("answer") or {}).get("disputed_facts", {}).get(field)
        if not fact or value != fact["recorded"]:
            raise ValueError("Only confirm the recorded value if the supporting document matches.")
        cid = run["claim_id"]
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            active = issues.current(db, cid).get(field)
            if not active or active != run.get("open_issues", {}).get(field):
                raise ValueError("The dispute has changed. Check the claim again.")
            claim = get_claim(cid, directory)
            if str(getattr(claim, field)) != value or claim.serial != run["answer"]["serial"]:
                raise ValueError("The source record changed. Check the claim again.")
            review = dict(field=field, value=value, reason=reason, reviewer="Mina", reviewed_at=timestamp())
            issues.append(db, cid, run_id, field, None, review)
            return review

    def resolve_identity(self, run_id, serial, reason, identity_origin=None):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT claim_id,payload FROM runs WHERE id=?", (run_id,)).fetchone()
            issue = issues.current(db, row["claim_id"]).get("identity") if row else None
            if not issue or issue["review_run"] != run_id:
                raise ValueError("This review is out of date. Recheck the claim.")
            original = json.loads(row["payload"]).get("registration_hold", {})
            if serial != issue["registry"]["serial"]:
                raise ValueError("Only a matching serial can resolve an identity dispute.")
            if (identity_origin or original.get("kind") != "identity") and identity_origin != issue["origin"]:
                raise ValueError("Review the specific identity issue separately from registration.")
            issues.append(db, row["claim_id"], run_id, "identity", None)
            db.execute("INSERT INTO identity_reviews VALUES (?,?,?,?,?)",
                       (run_id, serial, reason, "Mina", timestamp()))
            return dict(db.execute("SELECT * FROM identity_reviews WHERE run_id=?", (run_id,)).fetchone())

    @staticmethod
    def superseded(db, run_id: str) -> bool:
        """An old verified result cannot authorize a write after conflicting evidence arrives."""
        original = db.execute("SELECT claim_id FROM runs WHERE id=?", (run_id,)).fetchone()
        if original and issues.current(db, original["claim_id"]):
            return True
        # A later batch may discover a conflict before anyone opens the individual case.
        if db.execute("""
            SELECT 1 FROM runs original JOIN runs later ON later.rowid>original.rowid
            JOIN json_each(later.payload, '$.resolutions') item ON item.key=original.claim_id
            WHERE original.id=? AND json_extract(item.value, '$.initial_reason') IS NOT NULL LIMIT 1
        """, (run_id,)).fetchone():
            return True
        return bool(db.execute("""
            SELECT 1 FROM runs original JOIN issue_events e ON e.claim_id=original.claim_id
            JOIN runs later ON later.id=e.run_id
            WHERE original.id=? AND later.rowid>original.rowid LIMIT 1
        """, (run_id,)).fetchone())

    def thread(self, run_id: str) -> list[dict]:
        with self.connect() as db:
            rows = db.execute("""
                WITH RECURSIVE chain(id, parent, payload, depth) AS (
                    SELECT id, parent, payload, 0 FROM runs WHERE id=?
                    UNION ALL
                    SELECT r.id, r.parent, r.payload, c.depth + 1
                    FROM runs r JOIN chain c ON r.id = c.parent
                )
                SELECT payload FROM chain ORDER BY depth DESC
            """, (run_id,))
            return [json.loads(row["payload"]) for row in rows]

    def notes(self, claim_id: str) -> list[dict]:
        with self.connect() as db:
            rows = db.execute("""
                SELECT * FROM notes WHERE claim_id=? ORDER BY rowid DESC
            """, (claim_id,))
            return [{**dict(r), "finding": json.loads(r["finding"])} for r in rows]

    def save_note(self, run_id: str) -> list[dict]:
        # The browser supplies only a run ID. Evidence remains attached to that immutable run.
        run = self.get(run_id)
        if run["status"] != "verified" or not run["answer"]:
            raise ValueError("Only a verified recommendation can be saved.")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if self.superseded(db, run_id):
                raise ValueError("New evidence disputes this result. Check the claim again before saving.")
            db.execute("""
                INSERT INTO notes VALUES (?,?,?,?,?,?)
                ON CONFLICT(run_id) DO NOTHING
            """, (run_id, run["claim_id"], timestamp(), "Mina", run["rule_version"],
                  json.dumps(run["answer"])))
        return self.notes(run["claim_id"])
