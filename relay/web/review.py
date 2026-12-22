"""Rule proposals have no write capability beyond saving a preview."""

import asyncio
import json
from dataclasses import asdict
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from relay.agent.correction import Clarify, interpret
from relay.agent.model import ModelError
from relay.domain.policy import BULLETIN, policy_issues
from relay.review.replay import REPLAY_IDS
from relay.review.workflow import Conflict, Reviews, SUGGESTION, describe, snapshot


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    run_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    text: str = Field(min_length=1, max_length=1500)
    previous: str | None = None
    use_suggestion: bool = False


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: Literal["activate"]


def review_routes(reviews: Reviews, model_factory):
    router = APIRouter(prefix="/api")

    @router.get("/rule")
    def current_rule():
        return reviews.active()

    @router.delete("/previews/{preview_id}")
    def invalidate(preview_id: str):
        reviews.discard(preview_id)
        return {"discarded": True}

    @router.post("/previews/{preview_id}/activate")
    def activate(preview_id: str, confirmation: Confirmation):
        try:
            return reviews.activate(preview_id)
        except Conflict as exc:
            raise HTTPException(409, str(exc))

    @router.post("/previews")
    async def preview(request: PreviewRequest):
        try:
            reviews.origin(request.run_id)
            if request.previous:
                prior = reviews.preview(request.previous, request.run_id)
            if request.use_suggestion and (
                not request.previous or not prior["suggestion"] or request.text != SUGGESTION
            ):
                raise Conflict("The suggestion changed. Test the edited text as a new draft.")
        except KeyError:
            raise HTTPException(404, "Investigation not found.")
        except Conflict as exc:
            raise HTTPException(409, str(exc))

        def event(kind, **data):
            return json.dumps({"kind": kind, **data}) + "\n"

        async def stream():
            try:
                yield event("interpreting", total=len(REPLAY_IDS))
                if request.use_suggestion:
                    # This exact structured suggestion was produced by policy validation.
                    rule, interpreter = BULLETIN, "B-17 §3"
                else:
                    model = model_factory()
                    corrections = []
                    rule = await interpret(model, request.text, on_retry=corrections.append)
                    interpreter = " · ".join([model.name, *corrections])
                yield event("interpreted", description=describe(rule), rule=asdict(rule),
                            issues=policy_issues(rule), interpreter=interpreter)
                loop = asyncio.get_running_loop()
                progress = asyncio.Queue()

                def notify(count):
                    loop.call_soon_threadsafe(progress.put_nowait, count)

                async def simulate():
                    try:
                        return await asyncio.to_thread(
                            snapshot, rule, reviews.directory, reviews.answer_key, notify
                        )
                    finally:
                        progress.put_nowait(None)

                worker = asyncio.create_task(simulate())
                try:
                    while (count := await progress.get()) is not None:
                        yield event("progress", checked=count)
                    report = await worker
                finally:
                    if not worker.done():
                        worker.cancel()
                result = reviews.record(request.run_id, request.text, rule, report,
                                        request.previous, interpreter)
                yield event("complete", preview=result)
            except (ModelError, Clarify, Conflict) as exc:
                yield event("failed", message=str(exc))
            except TimeoutError:
                yield event("failed", message="Interpreting this draft timed out. Try again.")
            except (ValueError, TypeError, OSError, KeyError, OverflowError):
                yield event("failed", message="The replay could not finish. Check the policy and records, then retry.")

        return StreamingResponse(stream(), media_type="application/x-ndjson")

    return router
