"""Claim-level issue history. A run can supply evidence for more than one open issue."""

import json

IDENTITY_REASON = "The reported printer identity needs a document check."


def current(db, claim_id):
    rows = db.execute("""
        SELECT kind, state FROM issue_events WHERE seq IN (
            SELECT max(seq) FROM issue_events WHERE claim_id=? GROUP BY kind
        ) AND state IS NOT NULL
    """, (claim_id,))
    return {row["kind"]: json.loads(row["state"]) for row in rows}


def append(db, claim_id, run_id, kind, state, review=None):
    db.execute("INSERT INTO issue_events(claim_id,run_id,kind,state,review) VALUES (?,?,?,?,?)",
               (claim_id, run_id, kind, json.dumps(state) if state else None,
                json.dumps(review) if review else None))


def hold_for(issues):
    """Compatibility projection for the filing engine and older stored runs."""
    if not ("registration" in issues or "identity" in issues):
        return None
    kind = "registration" if "registration" in issues else "identity"
    issue = issues[kind]
    hold = dict(kind=kind, registry=issue["registry"], reason=issue["reason"])
    if "identity" in issues and "registration" in issues:
        hold["identity_pending"] = True
    return hold


def registry_observation(run):
    calls = {e["number"] for e in run["events"] if e.get("tool") == "get_registration"}
    for e in run["events"]:
        if e["kind"] == "observation" and e["number"] in calls:
            return {k: e["result"].get(k) for k in ("serial", "status", "registered_on")}


def reconciles(issue, registry):
    """A registry change cannot silently contradict an observed acceptance."""
    if not registry or registry["status"] not in ("registered", "not_registered"):
        return False
    if registry["serial"] != issue["registry"]["serial"]:
        return False
    dates = issue.get("acceptances")
    if dates:
        return registry["status"] == "registered" and {registry["registered_on"]} == set(dates.values())
    return registry != issue["registry"]


def linked_acceptances(run):
    """Use actual authorized observations even if the final model proposal was rejected."""
    serial = run["context"]["serial"]
    for event in run["events"]:
        if event["kind"] != "observation" or event["result"]["status"] != "ok":
            continue
        result = event["result"]
        for batch in result["records"]:
            for row in batch.get("rows", []):
                if row["status"] == "accepted" and row["serial"] == serial:
                    label = f"{batch['id']} · {result.get('origin', 'submission')} · row {row['row']}"
                    yield label, row["accepted_on"]


def apply(db, run):
    """Called inside the same write transaction as the immutable run."""
    cid, rid = run.get("claim_id"), run["run_id"]
    if not cid or run.get("historical"):
        return
    active = current(db, cid)
    updated = dict(active)
    hold = run.get("registration_hold")
    if run.get("type") == "discrepancy" and active:
        dates = dict(linked_acceptances(run))
        if dates or run.get("registration_report"):
            old = active.get("registration")
            registry = hold_for(active)["registry"]
            reason = ("A dated acceptance disagrees with the registry." if dates else
                      "The reported registration needs verification against the registry.")
            issue = old or dict(origin=rid, registry=registry, reason=reason)
            updated["registration"] = dict(issue)
            if dates:
                updated["registration"]["acceptances"] = {**issue.get("acceptances", {}), **dates}
        if run.get("identity_report") and "identity" not in active:
            updated["identity"] = dict(origin=rid, review_run=run["context"]["filing_id"],
                                       registry=hold_for(active)["registry"], reason=IDENTITY_REASON)
    elif hold or run["status"] == "verified" or (run.get("answer") or {}).get("disputed_facts"):
        reg = active.get("registration")
        if reg and reconciles(reg, registry_observation(run)):
            updated.pop("registration")
        if hold:
            identity = hold.get("kind") == "identity" or hold["reason"] == IDENTITY_REASON
            if identity or hold.get("identity_pending"):
                updated["identity"] = dict(origin=active.get("identity", {}).get("origin", rid),
                                           registry=hold["registry"], reason=IDENTITY_REASON, review_run=rid)
            if not identity and "registration" not in updated:
                updated["registration"] = dict(origin=rid, registry=hold["registry"], reason=hold["reason"])
    for kind, report in run.get("fact_reports", {}).items():
        updated[kind] = dict(origin=rid, report=report)
    for kind in active.keys() | updated.keys():
        if active.get(kind) != updated.get(kind):
            append(db, cid, rid, kind, updated.get(kind))
    if updated and run["status"] == "verified":
        # A conflicting investigation may have committed while the model was running.
        run.update(status="incomplete", answer=None, message="Open disputes require a fresh filing check.")
    if updated:
        run["open_issues"] = updated


def initialize(db):
    """Backfill older rehearsals once without rewriting their original run payloads."""
    db.execute("BEGIN IMMEDIATE")
    existing = {r["name"] for r in db.execute("PRAGMA table_info(issue_events)")}
    if "review" in existing:
        return
    # SQLite cannot widen a CHECK constraint in place. Preserve event order
    # and prior resolutions, including those absent from the original runs.
    if existing:
        db.execute("ALTER TABLE issue_events RENAME TO old_issue_events")
    db.execute("""CREATE TABLE issue_events (
        seq INTEGER PRIMARY KEY, claim_id TEXT NOT NULL, run_id TEXT NOT NULL REFERENCES runs(id)
        DEFERRABLE INITIALLY DEFERRED, kind TEXT NOT NULL CHECK(kind IN
            ('identity','registration','filed_on','purchased_on','model')),
        state TEXT, review TEXT
    )""")
    if existing:
        db.execute("""INSERT INTO issue_events(seq,claim_id,run_id,kind,state)
                      SELECT seq,claim_id,run_id,kind,state FROM old_issue_events""")
        db.execute("DROP TABLE old_issue_events")
    db.execute("CREATE INDEX issues_by_claim ON issue_events(claim_id,kind,seq)")
    if existing:
        return
    for row in db.execute("SELECT payload FROM runs ORDER BY rowid"):
        run = json.loads(row["payload"])
        apply(db, run)
    for row in db.execute("SELECT i.run_id,r.claim_id FROM identity_reviews i JOIN runs r ON r.id=i.run_id"):
        identity = current(db, row["claim_id"]).get("identity")
        if identity and identity["review_run"] == row["run_id"]:
            append(db, row["claim_id"], row["run_id"], "identity", None)
