"""Run-local evidence capabilities. Only trusted metadata can grant another read."""

import json
import re
from dataclasses import asdict
from datetime import date
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from relay.fixtures import get_claim, get_registration, load_policies


def version(value):
    return sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


class NoLinkedOrder(ValueError):
    """The source catalog has no dossier for this filing."""


def snapshot(directory: Path, claim_id: str, history: str, *, read_registry=get_registration):
    claim = get_claim(claim_id, directory)
    registry = read_registry(claim.serial, directory)
    folder = directory / "investigation"
    # A claim may have its own dossier alongside the original shared demo fixture.
    dedicated = re.fullmatch(r"C[0-9]+", claim_id) and (folder / claim_id).is_dir()
    if dedicated:
        folder = folder / claim_id
    if not folder.is_dir():
        raise NoLinkedOrder("No linked order")
    common = json.loads((folder / "order.json").read_text())
    if not dedicated and common["claim_id"] != claim_id:
        raise NoLinkedOrder("No linked order")
    if common["claim_id"] != claim_id or history not in ("A", "B", "C"):
        raise ValueError("Invalid linked order")
    variant = json.loads((folder / (history + ".json")).read_text())
    policies = [asdict(c) for c in load_policies(directory).values()]
    return json.loads(json.dumps({
        "claim": asdict(claim), "registry": asdict(registry), "policies": policies,
        "order": common["order"], "uploads": common["uploads"],
        "messages": [common["receipt"], variant["reply"]],
        "attachments": variant["attachments"], "as_of": common["as_of"],
    }, default=str))


def check_batch(batch, order_id, as_of):
    if batch["order"] != order_id or not re.fullmatch(r"REG-\d+", batch["id"]):
        raise ValueError("Unrelated submission")
    sent = date.fromisoformat(batch["submitted_on"])
    if sent > as_of or not batch["rows"]:
        raise ValueError("Invalid submission")
    seen = set()
    for row in batch["rows"]:
        if (row["status"] not in ("accepted", "rejected", "pending")
                or not re.fullmatch(r"LS-\d+", row["serial"])
                or type(row["row"]) is not int or row["row"] < 1 or row["row"] in seen):
            raise ValueError("Invalid row")
        seen.add(row["row"])
        if row["status"] == "accepted":
            if not sent <= date.fromisoformat(row["accepted_on"]) <= as_of:
                raise ValueError("Invalid acceptance date")
        elif row.get("accepted_on"):
            raise ValueError("A submission date is not an acceptance date")


class Desk:
    """Bind every lookup to this case. Display IDs never serve as credentials."""

    def __init__(self, data):
        self.data = data
        self.grants = {}
        self.records = {}
        self.checked = set()
        self.index_read = False
        self.copies = {}
        self.conflicts = {}
        self.receipts = {}

    def observe(self, kind, source, records):
        """Index only unambiguous records. Retain independent provenance for each copy."""
        self.receipts[kind, source] = {r["id"] for r in records}
        for record in records:
            key = record["id"]
            copies = self.copies.setdefault(key, {})
            copies[kind] = record
            if any(other != record for other in copies.values()):
                self.records.pop(key, None)
                self.conflicts[key] = dict(sorted(copies.items()))
            else:
                self.records[key] = record

    def menu(self):
        options = {k: {} for k in ("get_purchase_order", "get_case_history", "search_policies")
                   if k not in self.checked}
        for token, (kind, ref) in self.grants.items():
            if token not in self.checked:
                options["read_" + token] = {"tool": "get_registration_submissions",
                                             "source": ref, "kind": kind}
        return options

    def read(self, tool, ref=None, question=""):
        data = self.data
        order = data.get("order")
        grants = []

        def result(status, source=None, records=()):
            allowed = []
            if status == "ok":
                ids = [r["id"] for r in records]
                if len(ids) != len(set(ids)):
                    return result("invalid")
                origin = kind if tool == "get_registration_submissions" else tool
                self.observe(origin, source, records)
                for granted_kind, label in grants:
                    token = uuid4().hex[:16]
                    self.grants[token] = granted_kind, label
                    allowed.append({"ref": token, "source": label, "kind": granted_kind})
            return {"status": status, "source_ref": source, "as_of": data["as_of"],
                    "origin": self.grants[ref][0] if ref in self.grants else tool,
                    "records": list(records), "allowed_refs": allowed}

        try:
            now = date.fromisoformat(data["as_of"])
            if tool == "get_registration_submissions":
                if ref not in self.grants or ref in self.checked:
                    return result("denied")
                self.checked.add(ref)
                kind, source = self.grants[ref]
                rows = data["uploads"] if kind == "order" else [
                    b for b in data["attachments"] if b["id"] == source]
                if kind == "attachment" and not rows:
                    return result("unavailable", source)
                for batch in rows:
                    if batch["order"] != order["id"]:
                        return result("denied")
                    check_batch(batch, order["id"], now)
            elif tool not in self.menu() or ref is not None:
                return result("denied")
            else:
                self.checked.add(tool)
                if tool == "get_purchase_order":
                    claim = data["claim"]
                    source = order["id"]
                    lines = order["lines"]
                    if (not re.fullmatch(r"PO-\d+", source) or order["purchased_on"] != claim["purchased_on"]
                            or not any(r["serial"] == claim["serial"] and r["model"] == claim["model"]
                                       for r in lines)
                            or any(not re.fullmatch(r"LS-\d+", r["serial"]) or not r["model"]
                                   or type(r["line"]) is not int for r in lines)
                            or len({r["line"] for r in lines}) != len(lines)):
                        return result("invalid")
                    rows = [order]
                    grants.append(("order", source))
                elif tool == "get_case_history":
                    source = data["claim"]["claim_id"]
                    rows = sorted(data["messages"], key=lambda r: r["date"])
                    for msg in rows:
                        if (not re.fullmatch(r"MSG-\d+", msg["id"]) or msg["role"] not in ("service", "dealer")
                                or not re.fullmatch(r"REG-\d+", msg["batch"]) or date.fromisoformat(msg["date"]) > now
                                or not isinstance(msg["text"], str) or not msg["text"].strip()):
                            return result("invalid")
                        if "attachment" in msg:
                            if not re.fullmatch(r"REG-\d+", msg["attachment"]):
                                return result("invalid")
                            grants.append(("attachment", msg["attachment"]))
                elif tool == "search_policies":
                    if not 1 <= len(question.strip()) <= 200:
                        return result("invalid")
                    source = "approved policies"
                    terms = set(re.findall(r"\w+", question.lower()))
                    rows = sorted(data["policies"], key=lambda r: -len(
                        terms.intersection(re.findall(r"\w+", r["text"].lower()))))
                else:
                    return result("denied")
            outcome = result("ok" if rows else "empty", source, rows)
            if tool == "get_registration_submissions" and kind == "order":
                self.index_read = outcome["status"] == "ok"
            return outcome
        except (TypeError, ValueError, KeyError, AttributeError):
            return result("invalid")
        except OSError:
            return result("unavailable")
