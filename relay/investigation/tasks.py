"""Read limits are enforced before planning. Answers use validated observations only."""

import re
from datetime import date, datetime

from .constraints import references

COUNT = re.compile(r"\b(?:count (?:how|the|all|distinct|unique|accepted|printers|against)|"
                   r"(?:the|verify|check|please) count|how many|number of|total number)\b", re.I)


def cutoff_date(text, cutoff):
    text = re.sub(r"([A-Za-z]+ \d{1,2}), (\d{4})\b", r"\1 \2", text)
    match = re.search(r"\b(?:by|through|on or before)\s+([^,.?!]+)", text, re.I)
    if not match:
        if re.search(r"\b(?:before|after|since|until|between|on day|as of|on \d+)\b", text, re.I):
            return None
        return cutoff
    value = re.split(r"\s+(?:across|in|from|for)\s+", match[1], flags=re.I)[0].strip()
    if value.lower() in ("the cutoff", "the deadline", "day 30"):
        return cutoff
    for pattern in ("%Y-%m-%d", "%b %d %Y", "%B %d %Y", "%b %d", "%B %d"):
        try:
            parsed = datetime.strptime(value if "%Y" in pattern else value+" "+cutoff[:4],
                                       pattern if "%Y" in pattern else pattern+" %Y").date()
            return parsed.isoformat()
        except ValueError:
            continue


def distinct_count(records, text, cutoff, *, proof=None):
    order = next((r for r in records.values() if "lines" in r), None)
    if not order or set(references(text)) - records.keys():
        return None
    if not re.search(r"\b(?:accept\w*|enrolled|registered|success\w*)\b", text, re.I):
        return None
    if re.search(r"\b(?:not accepted|rejected|pending|failed)\b", text, re.I):
        return None
    deadline = cutoff_date(text, cutoff)
    if not deadline:
        return None
    units = {r["serial"] for r in order["lines"]}
    requested = {ref for ref in references(text) if ref.startswith("REG-")}
    batches = [r for r in records.values() if r.get("order") == order["id"] and "rows" in r
               and (not requested or r["id"] in requested)]
    if requested and {r["id"] for r in batches} != requested:
        return None
    if not batches or (len(batches) < 2 and re.search(r"\bboth\b", text, re.I)):
        return None
    accepted, excluded = set(), []
    for batch in batches:
        for row in batch["rows"]:
            if row["serial"] not in units:
                excluded.append(f"{batch['id']} row {row['row']} ({row['serial']}, {row['status']})")
            elif row["status"] == "accepted" and date.fromisoformat(row["accepted_on"]) <= date.fromisoformat(deadline):
                accepted.add(row["serial"])
    # Recheck from order lines, independent of the upload-driven accumulation.
    # Missing, extra or out-of-scope serials must never reach the rendered answer.
    selected = {batch["id"] for batch in batches}
    expected = {line["serial"] for line in order["lines"] if any(
        row["serial"] == line["serial"] and row["status"] == "accepted" and row["accepted_on"] <= deadline
        for ref in (requested or selected) for row in records[ref]["rows"])}
    if expected != accepted:
        return None
    if proof is not None:
        proof.update(order=order["id"], submissions=sorted(selected), accepted_by=deadline,
                     serials=sorted(accepted), count=len(accepted))
    names = ", ".join(sorted(accepted)) or "none"
    sources = ", ".join(sorted(b["id"] for b in batches))
    noun = "printer" if len(accepted) == 1 else "printers"
    result = f"{len(accepted)} distinct {noun} on {order['id']} accepted by {deadline} across {sources} · {names}."
    if excluded:
        result += " Outside this order and excluded from the count — " + ", ".join(excluded) + "."
    return result


def saved_count(run, text, proof):
    """Use one complete, immutable investigation snapshot, never union across versions."""
    coverage = (run.get("advice") or {}).get("coverage", {})
    if (not COUNT.search(text) or not coverage.get("index_read") or run.get("historical")
            or not re.search(r"\b(?:units?|printers?|machines?|devices?)\b", text, re.I)):
        return None
    records = {}
    for event in run["events"]:
        if event["kind"] != "observation":
            continue
        result = event["result"]
        if result["status"] != "ok":
            return None
        for r in result["records"]:
            if records.setdefault(r["id"], r) != r:
                return None
    return distinct_count(records, text, run["context"]["cutoff"], proof=proof)


def receipt_summary(receipt, batch):
    """Compare the service's stated total against the rows even if the lead is neutral."""
    text = receipt["text"]
    numbers = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
    match = re.search(r"\b(?:all )?(\d+|one|two|three|four|five)\s+(?:(?:printers?|registrations?|units?) )?"
                      r"(?:(?:were |successfully )*(?:enrolled|registered|accepted|succeeded|successful))\b", text, re.I)
    claimed = None
    if match:
        raw = match[1].lower()
        claimed = int(raw) if raw.isdigit() else numbers[raw]
    count = sum(r["status"] == "accepted" for r in batch["rows"])
    conflict = claimed is not None and claimed != count
    prefix = f"Conflict. {receipt['id']} reports {claimed} successes. " if conflict else f'{receipt["id"]} says “{text}” '
    return conflict, prefix + f"{batch['id']} shows {count} accepted out of {len(batch['rows'])} rows."


def answer_task(records, facts, lead, cutoff, proof):
    if not lead or not COUNT.search(lead) or facts["missing"] or facts["conflicts"]:
        return None
    if set(references(lead)) - records.keys():
        return None
    if re.search(r"\b(?:distinct|unique|printers?|machines?|devices?|units?)\b", lead, re.I):
        return distinct_count(records, lead, cutoff, proof=proof)
    for r in records.values():
        if r.get("role") == "service" and r["batch"] in records:
            if set(references(lead)) - {r["id"], r["batch"]}:
                continue
            proof.update(receipt=r["id"], submissions=[r["batch"]])
            return receipt_summary(r, records[r["batch"]])[1]
TYPO = re.compile(r"\b(?:typos?|transpos\w*|mistyp\w*|entry error|digits? reversed|wrong serial)\b", re.I)
AUTH = re.compile(r"\b(?:forged|authentic\w*|tamper\w*|fabricated|fake)\b", re.I)


def saved_answer(run, text, proof):
    """Reuse exactly one snapshot. A general question cannot become a numeric task."""
    advice = run.get("advice") or {}
    if COUNT.search(text):
        count = saved_count(run, text, proof)
        return (count, True) if count else (
            "I can’t verify the requested count from these records. I need the order, the requested "
            "submissions and a clear cutoff. No new records were read.", False)
    records = {r["id"]: r for e in run["events"] if e["kind"] == "observation"
               for r in e["result"].get("records", [])}
    if set(references(text)) - records.keys():
        return "The named record wasn’t in this investigation. I made no new lookup.", False
    if TYPO.search(text) and advice:
        finding = advice["hypotheses"][0]
        status = finding["assessment"]
        label = {"supported": "The dealer reports a typo. It remains unverified.",
                 "contradicted": "The dealer disputes the typo. It is not established.",
                 "unresolved": "A typo is possible, but the intended serial is unresolved."}[status]
        dealer = next((r for r in records.values() if r.get("role") == "dealer"), None)
        if dealer:
            proof.update(message=dealer["id"], assessment=status)
            return f"{label} {dealer['id']} says “{dealer['text']}”", True
    if re.search(r"\b(?:both sides|for and against|overturn|strongest reason|what conflicts)\b", text, re.I):
        basis = advice.get("basis", {})
        if basis.get("accepted_on") and basis.get("timely"):
            return (f"{basis['batch']} shows {basis['serial']} accepted on {basis['accepted_on']} within "
                    "the window. The registry had no matching entry at the filing check. "
                    "Keep the filing on hold until registration operations reconciles the records.", True)
    if advice and re.search(r"\b(?:what .*check|which (?:case|claim)|read back)\b", text, re.I):
        return f"{run['claim_id']} · I checked {', '.join(records)}. {advice['open_question']}", True
    return "The saved observations don’t establish that. I made no new lookup.", False
