"""Project only observed records into case facts. No authority comes from a lead."""

import re
from datetime import date

from relay.domain.policy import BULLETIN
from .constraints import references
from .tasks import COUNT, receipt_summary

BATCH = re.compile(r"\b(batch|row|original upload|all three|rejected|receipt|order line|worksheet)\b", re.I)
DAY = re.compile(r"\bday\s*(\d{1,4})\b", re.I)
COMPARE_ALL = re.compile(
    r"\b(?:all|every|both|across|compare|conflicting|multiple|other)\b.{0,65}"
    r"\b(?:submissions?|attempts?|records?|uploads?|registrations?|dates?|batches)\b", re.I)


def matching_rows(records, claim):
    for batch in records.values():
        for row in batch.get("rows", []):
            if row["serial"] != claim["serial"]:
                continue
            item = {**row, "batch": batch["id"], "submitted_on": batch["submitted_on"]}
            if row["status"] == "accepted":
                days = (date.fromisoformat(row["accepted_on"]) - date.fromisoformat(claim["purchased_on"])).days
                item.update(days_after_purchase=days, timely=0 <= days <= BULLETIN.registration_days)
            yield item


def positions(text, noun):
    words = {"first": 1, "one": 1, "second": 2, "two": 2, "third": 3, "three": 3,
             "fourth": 4, "four": 4, "fifth": 5, "five": 5}
    number = r"(\d+|" + "|".join(words) + ")"
    matches = re.findall(rf"\b(?:{noun}\s+#?{number}|{number}\s+{noun})\b", text.lower())
    return {int(value) if value.isdigit() else words[value] for pair in matches
            for value in pair if value}


def attributed_error(records, dealer, serial, statement):
    """Bind a quoted interpretation to one rejected row and the intended order line."""
    if not dealer or not statement or statement["source"] != dealer["id"]:
        return "unresolved", None, None
    quote = statement["excerpt"]
    if not quote or quote not in dealer["text"]:
        return "unresolved", None, None
    batch = records.get(dealer["batch"], {})
    if statement["assessment"] == "contradicted":
        # Never infer a denial about this printer from another field or unrelated lines.
        if re.search(r"\b(?:post\s?code|zip|address|phone|postal|first two (?:lines|rows))\b", quote, re.I):
            return "unresolved", None, None
        return "contradicted", quote, None

    # A quoted admission cannot outlive its withdrawal.
    suffix = dealer["text"][dealer["text"].find(quote) + len(quote):]
    if re.search(r"\b(?:withdraw|retract|disregard|take (?:it|that) back)\b", suffix, re.I):
        return "unresolved", None, None
    order = records.get(batch.get("order"), {})
    candidates = []
    # Upload position and intended order line are independent. Check even text
    # omitted from the selected quotation for an incompatible destination.
    upload_rows = positions(dealer["text"], "(?:row|entry)")
    intended = positions(dealer["text"], "line")
    if (len(intended) > 1 or len(upload_rows) > 1
            or re.search(r"\b(?:not|except) (?:the )?(?:line|row)\b", dealer["text"], re.I)):
        return "unresolved", None, None
    target = next((item for item in order.get("lines", []) if item["line"] in intended), None)
    if intended and not target:
        return "unresolved", None, None
    if target and target["serial"] != serial:
        return "contradicted", dealer["text"], None
    for row in batch.get("rows", []):
        if row["status"] != "rejected" or row["serial"] == serial:
            continue
        # A statement can identify both serials or explicitly describe the order position.
        identifiers = set(re.findall(r"\bLS-\d+\b", quote.upper()))
        if identifiers - {serial, row["serial"]}:
            continue
        both = all(re.search(r"\b" + re.escape(s.split("-")[-1]) + r"\b", quote)
                   for s in (row["serial"], serial))
        if upload_rows and row["row"] not in upload_rows:
            continue
        linked = (target and positions(quote, "line") == intended
                  and row["row"] in positions(quote, "(?:row|entry)"))
        serial_detail = re.search(r"\b(?:serial|digits?|transpos\w*|printer|unit)\b", quote, re.I)
        unrelated = re.search(r"\b(?:post\s?code|zip|address|phone|invoice|email|postal)\b", quote, re.I)
        if both or (linked and serial_detail and not unrelated and not identifiers):
            candidates.append({**row, "batch": batch["id"]})
    if len(candidates) == 1:
        return "supported", quote, candidates[0]
    return "unresolved", None, None


def inspect(desk, lead, context, memory=None, scope="targeted"):
    records, claim = desk.records, desk.data["claim"]
    dealer = next((r for r in records.values() if r.get("role") == "dealer"), None)
    linked = dealer and dealer.get("attachment")
    memory = memory or context.get("memory", {})
    statement = memory.get("dealer")
    assessment, quote, rejected = attributed_error(records, dealer, claim["serial"], statement)
    rows = list(matching_rows(records, claim))
    accepted = [r for r in rows if r["status"] == "accepted"]
    pending = [r for r in rows if r["status"] == "pending"]
    refused = [r for r in rows if r["status"] == "rejected"]
    exhausted = (memory.get("owner", {}).get("status") == "exhausted"
                 or memory.get("contact", {}).get("paused", False))
    text = lead or context.get("report", "")
    requested = references(text)
    comparison = (context.get("proactive") or scope == "all_submissions" or COUNT.search(text) or (lead and BATCH.search(text)) or COMPARE_ALL.search(text)
                  or (dealer and dealer["batch"] in requested)
                  or any(r.get("role") == "service" and r["id"] in requested for r in records.values()))
    missing = []
    if not dealer:
        missing.append("Read the dealer correspondence.")
    for token, (kind, label) in desk.grants.items():
        if kind != "attachment":
            continue
        if token not in desk.checked:
            missing.append("Check the authorized attachment.")
        elif (kind, label) not in desk.receipts and label in records:
            missing.append(f"Verify the unavailable attachment separately from the indexed {label}.")
    # An attachment is not an exhaustive search of the order index.
    if comparison or not (accepted or pending) or "get_purchase_order" in desk.checked:
        if not any("lines" in r for r in records.values()):
            missing.append("Read the purchase order.")
        if not desk.index_read:
            missing.append("Compare the submissions indexed under this order.")
        elif dealer and dealer["batch"] not in records and dealer["batch"] not in desk.conflicts:
            missing.append("Locate the original upload named in the dealer reply.")
    if (context.get("proactive") or rejected and not rows) and not all(p["id"] in records for p in desk.data["policies"]):
        missing.append("Check approved policy for the registration requirements and rejected attempts.")
    disputed_receipts = [r for r in records.values() if r.get("role") == "service"
                         and r["batch"] in records and receipt_summary(r, records[r["batch"]])[0]]
    return dict(receipt_conflicts=disputed_receipts, conflicts=desk.conflicts, dealer=dealer, linked=linked, assessment=assessment, quote=quote, rejected=rejected,
                rows=rows, accepted=accepted, pending=pending, refused=refused, missing=missing,
                exhausted=exhausted, comparison=bool(comparison))


def evidence_checks(records, facts, serial, lead):
    """Bind claims to returned fields and distinguish inaccessible references from absent ones."""
    checks = []

    def add(source, status, text):
        checks.append({"source": source, "status": status, "text": text})

    dealer = facts["dealer"]
    for ref, copies in facts["conflicts"].items():
        for origin, record in copies.items():
            rows = ", ".join(f"row {r['row']} {r['serial']} {r['status']} {r.get('accepted_on', '')}".strip()
                             for r in record["rows"])
            add(ref, "conflict", f"{origin} copy submitted {record['submitted_on']} · {rows}. "
                "The copies disagree. Neither is authoritative.")
    for ref in references(lead):
        if (ref in records and "rows" in records[ref]
                and re.search(r"\b(?:wrong|different|another|unrelated) (?:purchase )?order\b", lead or "", re.I)):
            add(ref, "recorded", f"The submission lists order {records[ref]['order']}. Verify the original with the issuer if disputed.")
        if ref not in records and ref not in facts["conflicts"]:
            add(ref, "unverified", f"I couldn’t verify {ref} from the records available for this claim.")
    if dealer:
        ref = dealer["batch"]
        batch = records.get(ref)
        if batch:
            accepted = [r["serial"] for r in batch["rows"] if r["status"] == "accepted"]
            receipt = next((r for r in records.values() if r.get("role") == "service" and r["batch"] == ref), None)
            if receipt:
                disputed = re.search(r"\ball (?:three|3)\b", lead or "", re.I)
                mismatch, statement = receipt_summary(receipt, batch)
                contradicts = mismatch or (disputed and len(accepted) != 3 and len(batch["rows"]) == 3)
                add(receipt["id"], "contradicted" if contradicts else "recorded",
                    statement + (" The upload confirms only two successes."
                    if contradicts and len(accepted) == 2 else ""))
            details = [f"Row {r['row']} lists {r['serial']} ({r['status']})." for r in batch["rows"]
                       if r["status"] != "accepted"]
            row_claim = re.search(r"\brow\s+(\d+)\b(?:\s+of\s+REG-\d+)?\s+(?:was |is )?accepted\b",
                                  lead or "", re.I)
            disputed_row = next((r for r in batch["rows"] if row_claim and str(r["row"]) == row_claim[1]), None)
            status = ("recorded" if not disputed_row else
                      "corroborated" if disputed_row["status"] == "accepted" else "contradicted")
            add(ref, status, f"{len(accepted)} accepted" + (f" ({', '.join(accepted)})" if accepted else "")
                + ". " + " ".join(details))
        if facts["quote"]:
            label = "Entry error supported" if facts["assessment"] == "supported" else "Entry error disputed"
            add(dealer["id"], label, f'“{facts["quote"]}”')
        link = facts["linked"]
        if link and link not in records and link not in facts["conflicts"] and link not in references(lead):
            add(link, "unverified", "The linked submission could not be verified.")
        if link in records and not any(r["serial"] == serial for r in records[link]["rows"]):
            ids = ", ".join(r["serial"] for r in records[link]["rows"])
            add(link, "mismatch", f"The attachment lists {ids}. It does not establish registration for {serial}.")
    if dealer and not facts["quote"]:
        add(dealer["id"], "unresolved", "The dealer’s reply leaves the intended serial number unresolved.")
    reported_day = DAY.search(lead or "")
    for row in facts["rows"]:
        label = f"{row['batch']} · Row {row['row']}"
        if row["status"] == "accepted":
            timing = "within the registration window" if row["timely"] else "outside the registration window"
            disputed = reported_day and int(reported_day[1]) != row["days_after_purchase"]
            add(label, ("conflict" if disputed else "corroborated") if reported_day else "recorded", f"{serial} was accepted on {row['accepted_on']} "
                f"(day {row['days_after_purchase']}, {timing})." +
                (f" This differs from the reported day {reported_day[1]}." if disputed else ""))
        elif row["status"] == "pending":
            add(label, "pending", f"{serial} is still pending. The upload date is not proof of acceptance.")
        else:
            reason = row.get("reason") or "No rejection reason recorded"
            add(label, "rejected", f"The service rejected the submission for {serial} submitted on {row['submitted_on']}. {reason}")
    return checks
