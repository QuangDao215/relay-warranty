"""Only for browser.cjs. Script model faults without adding a switch to the app."""

import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from relay.web.app import create_app
from test_investigation import Investigator


class RehearsalModel(Investigator):
    wait = 0.45 if os.getenv("RELAY_TEST_SCENARIO") else 0.15
    name = "browser fixture"
    timeout_pending = True
    stop_pending = True

    async def generate(self, instructions, prompt, fields):
        data = json.loads(prompt)
        if "filings" in data:
            return {cid: "routine" for cid in fields}
        if data.get("observations") and "claim_id" in data:
            if data["claim_id"] == "C106" and type(self).stop_pending:
                type(self).stop_pending = False
                await asyncio.sleep(30)  # Give the browser time to stop a partial run.
            if data["claim_id"] == "C101" and type(self).timeout_pending:
                type(self).timeout_pending = False
                raise TimeoutError
        reply = await super().generate(instructions, prompt, fields)
        if "registration_days" in fields and "Recheck the registration boundary" in instructions:
            reply["registration_days"] = "30"
        if "deadline" in fields and data["claim_id"] == "C101" and "correction" not in data:
            reply["deadline"] = "2027-04-22"  # The verifier must reject this test value.
        return reply


sandbox = TemporaryDirectory()
app = create_app(Path(sandbox.name) / "browser.sqlite3", RehearsalModel, demo_session="browser-test",
                 scenario=os.getenv("RELAY_TEST_SCENARIO"))
