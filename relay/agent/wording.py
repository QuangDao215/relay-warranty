"""Independent text coverage check for the small extension language Relay can test."""

import re

from relay.domain.warranty import Extension


class Clarify(ValueError):
    pass


# Consume entire clauses, so even an extractor that ignores a qualifier cannot
# make that qualifier disappear. The rest must fit one of the sentence shapes.
DEFAULT = re.compile(
    r" (?:and )?(?:keep (?:12 months|one year) for (?:all )?others|"
    r"(?:all )?others keep (?:12 months|one year))$")
WINDOW = re.compile(
    r"\b(?:only )?(?:(?:if|when|that|who) )?(?:they |it )?(?:are |is )?"
    r"(?:registers?|registered|registration) "
    r"(?:(?:within (?:the first )?(?P<within>\d{1,4}) (?:calendar )?days?)|"
    r"(?P<operator>by|on or before|no later than|through|up to and including|before) "
    r"day (?P<day>\d{1,4}))"
    r"(?: (?:of|after|from) purchase)?(?: (?P<boundary>inclusive|exclusive))?\b")
TERM = re.compile(r"\b(two|three|\d{1,3}) (?:calendar )?(months?|years?)\b")
START = re.compile(r"\b(?:from|starting (?:at|on|from)) (?:the )?(purchase|registration)(?: date)?\b")
MODEL = re.compile(r"\bx[12]00\b")
NO_WINDOW = re.compile(
    r" (?:no registration (?:needed|required)|regardless of registration(?: status)?|"
    r"with or without registration|whether (?:they are |it is )?registered or not|"
    r"even (?:if|when) (?:(?:it|they|the printer) )?(?:(?:is|was|were|are) )?(?:not|never) registered|"
    r"including unregistered (?:printers|units))$")
SHAPE = re.compile(
    r"(?:(?:give|grant|extend|set|make|allow) )?(?:(?:all|any|the|every|each) )?"
    r"MODEL(?: printers?)?(?: WINDOW)?(?: warranty| coverage)?"
    r"(?: get| gets| receive| receives| to| should get| should receive)?"
    r"(?: a)?(?:(?: total)? (?:warranty|term) of)? TERM(?: of coverage| warranty| coverage)?(?: START)?(?: WINDOW)?")


def wording_fields(text: str) -> tuple[str, int, int | None, str]:
    """Read the independent constraints without consulting the model or policy."""
    words = re.sub(r"(?<=\w)[-‐‑](?=\w)", " ", text.lower())
    words = " ".join(re.sub(r"[,.;:]", " ", words).split())
    words = re.sub(r"\((inclusive|exclusive)\)", r"\1", words)
    words = DEFAULT.sub("", words)
    no_window = NO_WINDOW.search(words)
    if no_window:
        words = words[:no_window.start()]
    windows = list(WINDOW.finditer(words))
    words = WINDOW.sub("WINDOW", words)
    starts = START.findall(words)
    words = START.sub("START", words)
    terms = TERM.findall(words)
    models = MODEL.findall(words)
    shape = MODEL.sub("MODEL", TERM.sub("TERM", words))
    if len(windows) > 1 or (windows and no_window):
        raise Clarify("I found conflicting registration conditions. Which single cutoff should apply? No tests ran.")
    if not SHAPE.fullmatch(shape):
        raise Clarify("I couldn’t verify every condition. I can test a model, term, start date and "
                      "registration window. For a cutoff, try “registered by day 30” or “before day 30”. "
                      "I can’t test additional eligibility requirements. No tests ran.")
    days = None
    if windows:
        window = windows[0]
        operator, boundary = window["operator"], window["boundary"]
        if boundary == "exclusive" and operator in ("on or before", "up to and including"):
            raise Clarify("The draft both includes and excludes the last day. Should it qualify? No tests ran.")
        # “Before day N” is strict unless Mina explicitly includes the boundary.
        strict = boundary == "exclusive" or (operator == "before" and not boundary)
        days = int(window["within"] or window["day"]) - int(strict)
        if days < 0:
            raise Clarify("Purchase is day 0. Registration cannot be required before purchase. No tests ran.")
    amount, unit = terms[0]
    months = int({"two": "2", "three": "3"}.get(amount, amount))
    if unit.startswith("year"):
        months *= 12
    return models[0].upper(), months, days, starts[0] if starts else "purchase"


def check_wording(text: str, rule: Extension) -> None:
    """Enforce the same full-text check on preview and activation."""
    expected = wording_fields(text)
    if expected != (rule.model, rule.term_months, rule.registration_days, rule.start_from):
        raise Clarify("The interpretation disagrees with your wording. Specify the model, total "
                      "months, start date and registration cutoff in days. No tests ran.")
