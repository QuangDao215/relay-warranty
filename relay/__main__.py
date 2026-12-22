"""Read-only reference replay for reviewers."""

from dataclasses import replace

from relay.domain.policy import BULLETIN
from relay.review.replay import compare


def main() -> None:
    broad = compare(replace(BULLETIN, registration_days=None))
    revised = compare(BULLETIN)
    total = len(revised.rows)
    print("Relay | Synthetic filing-window replay")
    print(f"{'Claim':7} {'v1':14} {'Draft A':14} {'Draft B':14} {'B deadline':12} B vs v1")
    for a, b in zip(broad.rows, revised.rows, strict=True):
        print(
            f"{b.claim_id:7} {b.baseline.decision:14} {a.proposed.decision:14} "
            f"{b.proposed.decision:14} {str(b.proposed.deadline or 'Unknown'):12} {b.effect}"
        )
    print(f"\nv1       {revised.baseline_correct:2}/{total}  Standard 12 months")
    for name, report, rule in (
        ("Draft A", broad, "All X200 printers"),
        ("Draft B", revised, "X200 registered on days 0–30"),
    ):
        print(f"{name}  {report.proposed_correct:2}/{total}  {rule}")
        for effect in ("corrected", "regression", "deadline_only"):
            if ids := report.affected(effect):
                print(f"  {effect.replace('_', ' ')}: {', '.join(ids)}")
        print("  Policy: " + (" ".join(report.issues) or "Matches B-17 §3"))
    print("\nSimulation only. No rule or claim was changed.")


if __name__ == "__main__":
    main()
