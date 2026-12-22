"""Compile operator limits into a capability that only the server may spend."""

import re
from dataclasses import asdict, dataclass

REFERENCE = re.compile(r"\b(REG|MSG|PO)[ -]?(\d+)\b", re.I)
SAVED = re.compile(
    r"\b(?:no (?:new |more |further |fresh |additional |other )?(?:lookups?|reads?|searches|tools?|calls?|checks?)|"
    r"(?:use|using) (?:only )?what we have|(?:saved|existing|available) (?:evidence|records) only|"
    r"(?:solely|strictly|only) (?:on|from|using|with) (?:the )?(?:saved|existing|what|evidence|records)|"
    r"without (?:making |running |doing )?(?:any |another |a )?(?:new |more |further )?(?:lookups?|reads?|tools?|calls?)|"
    r"(?:do not|don['’]t|never) (?:run|use|call|fetch|open|pull|read|retrieve|search|look up|investigate)"
    r"(?: (?:any|more|new|anything|additional|another|tools?|records?|further)|[.!?]|$))", re.I)
BUDGET = re.compile(r"\b(zero|one|two|three|\d+|a single|a)\s+(?:new |fresh |more |additional )?"
                    r"(?:lookups?|reads?|tool calls?|queries|query|calls?)\b", re.I)
LIMIT = re.compile(r"\b(?:only|just|solely|exclusively|nothing else|no other sources?|stop there|"
                   r"then stop|and stop|alone|limit (?:this|yourself) to|restrict\w* to)\b", re.I)
SOURCES = {"registry": "get_registration", "order": "get_purchase_order", "message": "get_message"}
INVESTIGATION = ("get_case_history", "get_purchase_order", "get_registration_submissions", "search_policies")


def references(text):
    return list(dict.fromkeys(f"{k.upper()}-{n}" for k, n in REFERENCE.findall(text or "")))


@dataclass(frozen=True)
class Permission:
    scope: str
    max_reads: int
    tools: tuple[str, ...] = ()
    message_id: str | None = None

    def public(self):
        return {**asdict(self), "tools": list(self.tools)}


class ReadBudget:
    def __init__(self, permission):
        self.permission = permission
        self.used = 0

    def allow(self, tool, message_id=None):
        rule = self.permission
        if self.used >= rule.max_reads or tool not in rule.tools or message_id != rule.message_id:
            return False
        self.used += 1  # A failed lookup still spends its permission.
        return True


def permission(text):
    """Zero reads take precedence. Ambiguous limited requests never fall through to full planning."""
    text = " ".join((text or "").split())
    budgets = [int(n) if n.isdigit() else {"zero": 0, "two": 2, "three": 3}.get(n, 1)
               for n in BUDGET.findall(text.lower())]
    if (SAVED.search(text) or 0 in budgets or
            re.search(r"\b(?:read back|what (?:did you|have you|you actually) check(?:ed)?)\b", text, re.I)):
        return Permission("saved", 0)
    refs = references(text)
    messages = [ref for ref in refs if ref.startswith("MSG-")]
    registry = re.search(r"\b(?:registry|sổ đăng ký)\b", text, re.I)
    order = re.search(r"\b(?:purchase order|actual order)\b", text, re.I)
    explicit = re.search(r"\b(?:chỉ .{0,25}sổ đăng ký|registry.{0,35}no dealer files)\b", text, re.I)
    restricted = re.search(r"\b(?:don['’]t|do not|never) (?:open|read|search|look up|check|fetch)\b", text, re.I)
    if restricted:
        return Permission("restricted", 0)
    scoped = LIMIT.search(re.sub(r"\bonly if\b", "", text, flags=re.I))
    if not (budgets or explicit or scoped):
        return None
    choices = [kind for kind, named in (("message", messages), ("order", order),
                                        ("registry", registry)) if named]
    if len(choices) == 1 and len(messages) <= 1:
        kind = choices[0]
        return Permission(kind, 1, (SOURCES[kind],), messages[0] if messages else None)
    if (choices or budgets or re.search(
            r"\b(?:read|check|open|inspect|look at|search|fetch|pull|consult|review|use)\s+"
            r"(?:only|just|solely|exclusively)\b|\b(?:attachment|file|history|upload|(?:REG|PO)-\d+) only\b|"
            r"\b(?:no other sources?|nothing else|stop there|only (?:the )?(?:attachment|file|history|upload|REG-|PO-))",
            text, re.I)):
        return Permission("restricted", 0)
    return None
