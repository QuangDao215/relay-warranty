"""Launch an isolated live rehearsal. Starting over never deletes an earlier run."""

import argparse
import re
from pathlib import Path
from uuid import uuid4

import uvicorn

from relay.store import DB_PATH
from relay.web.app import create_app


def session_path(resume: str | None, root: Path = DB_PATH.parent / "demos") -> Path:
    if resume is None:
        folder = root / uuid4().hex[:12]
        folder.mkdir(parents=True, exist_ok=False)
        return folder / "relay.sqlite3"
    if re.fullmatch(r"[0-9a-f]{12}", resume):
        path = root / resume / "relay.sqlite3"
        if path.is_file():
            return path
    raise ValueError("Unknown rehearsal. Use the session ID printed at startup.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resume", help="Reopen a previous rehearsal by ID")
    parser.add_argument("--port", type=int, default=8041)
    parser.add_argument("--investigation", choices=list("ABC"),
                        help="Start a new isolated C105 rehearsal with team rule v2 already active")
    args = parser.parse_args()
    if args.resume and args.investigation:
        parser.error("Resume keeps the rehearsal's original investigation history.")
    try:
        db = session_path(args.resume)
    except ValueError as exc:
        parser.error(str(exc))
    session = db.parent.name
    app = create_app(db, demo_session=session, scenario=args.investigation)
    print(f"Rehearsal {session} · http://127.0.0.1:{args.port}", flush=True)
    print(f"To resume, run uv run --locked python -m relay.demo --resume {session} --port {args.port}", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
