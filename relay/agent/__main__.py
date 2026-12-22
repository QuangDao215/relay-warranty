"""Minimal live client. Emit public plan, tool events and verified fields."""

import argparse
import asyncio
import json
import sys

from relay.review.workflow import Reviews
from relay.store import DB_PATH, Store
from .model import AppleModel, ModelError
from .run import investigate


def show(event: dict) -> None:
    kind = event["kind"]
    if kind == "plan":
        print("Plan:", event["text"], flush=True)
    elif kind == "call":
        print(f"{event['number']}. {event['tool']} {event['arguments']} — {event['purpose']}", flush=True)
    elif kind == "observation":
        print("   ", json.dumps(event["result"], ensure_ascii=False), flush=True)
    elif kind == "verification":
        print("Verification:", event["errors"] or "passed", flush=True)
    elif kind == "tool_error":
        print("Tool failed:", event["error"], flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Investigate a synthetic warranty claim.")
    parser.add_argument("question")
    parser.add_argument("--provider", choices=("openai", "apple"), default="openai")
    parser.add_argument("--json", action="store_true", help="Print the entire run as JSON")
    args = parser.parse_args()
    try:
        if args.provider == "apple":
            model = AppleModel()
        else:
            from .openai_model import configured_model
            model = configured_model()
        store = Store(DB_PATH) if DB_PATH.exists() else None
        result = asyncio.run(investigate(args.question, model, active=Reviews(store).active() if store else None,
                                         get_hold=store.open_issues if store else None,
                                         on_event=None if args.json else show))
    except ModelError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("\n" + result["message"])
        if result["answer"]:
            print("Sources:", ", ".join(result["answer"]["citations"]))
        print(f"{result['model']} | {result['rule_version']} | {result['status']} | {result['elapsed_ms']} ms")
    return int(result["status"] in ("timeout", "incomplete"))


if __name__ == "__main__":
    sys.exit(main())
