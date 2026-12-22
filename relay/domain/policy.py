"""Hand-encoded interpretation of the approved B-17 §3 bulletin."""

from .warranty import Extension

BULLETIN = Extension(
    model="X200",
    registration_days=30,
    term_months=24,
    start_from="purchase",
    source="B-17",
)


def policy_issues(draft: Extension) -> tuple[str, ...]:
    """Check the actual condition, independently of any observed replay score."""
    issues = []
    if draft.source != BULLETIN.source:
        issues.append("The extension must cite B-17 §3.")
    if draft.model != BULLETIN.model:
        issues.append("Only X200 printers qualify.")
    if draft.registration_days != BULLETIN.registration_days:
        issues.append("Require registration on days 0 through 30 inclusive.")
    if draft.term_months != BULLETIN.term_months:
        issues.append("The extended term is 24 calendar months.")
    if draft.start_from != BULLETIN.start_from:
        issues.append("Count the term from purchase.")
    return tuple(issues)
