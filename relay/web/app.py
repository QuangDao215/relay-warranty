"""Single-user workspace with streaming, read-only investigations."""

import asyncio
import json
import sqlite3
from contextlib import suppress
from pathlib import Path
from time import monotonic
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from relay.agent.disputes import identity_report, registration_report
from relay.agent.facts import explicit_reports
from relay.agent.intent import (CLAIM, boundary, followup, keep_context, prior_case,
                                resolve_question, serials, status_subject, targets)
from relay.agent.queue_plan import plan_queue
from relay.agent.knowledge import READS, knowledge_run
from relay.agent.model import ModelError
from relay.agent.openai_model import configured_model
from relay.agent.run import investigate
from relay.agent.reconcile import reconcile
from relay.agent.verify import explain
from relay.fixtures import DATA, load_policies
from relay.review.replay import ANSWER_KEY
from relay.review.workflow import Reviews
from relay.store import DB_PATH, Store
from relay.issues import registry_observation
from .review import review_routes
from .checks import check
from .claims import closure, queue_run, overview, recall_status, rule_decisions
from relay.investigation.constraints import permission
from relay.investigation.run import investigate_discrepancy
from relay.investigation.operations import eligible
from .discrepancy import Investigations, Lead, continuation

STATIC = Path(__file__).with_name("static")


class ResetDemo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: Literal["reset"]


class CorrectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: Literal["request_and_recheck"]


class DemoWriteGuard:
    """Keep a reset exclusive until all streaming requests have finished writing."""

    def __init__(self, app):
        self.app = app
        self.writers = 0
        self.resetting = False

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS"):
            return await self.app(scope, receive, send)
        reset = scope["path"].rstrip("/") == "/api/reset"
        if self.resetting or (reset and self.writers):
            response = JSONResponse({"detail": "A review is still in progress. Wait for it to finish and try again."}, 409)
            return await response(scope, receive, send)
        self.writers += 1
        self.resetting = reset
        try:
            await self.app(scope, receive, send)
        finally:
            self.writers -= 1
            if reset:
                self.resetting = False


class IdentityReview(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    identity_origin: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    serial: str = Field(pattern=r"^LS-\d+$", max_length=40)
    reason: str = Field(min_length=10, max_length=500)


class FactReview(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    field: str = Field(pattern="^(filed_on|purchased_on|model)$")
    value: str = Field(min_length=1, max_length=40)
    reason: str = Field(min_length=10, max_length=500)


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=1500)
    parent: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    retry: bool = False


def prior_explanation(store: Store, message: Message, previous: dict | None, version: str) -> str | None:
    """Only quote a verified result from this conversation and rule version."""
    topic = followup(message.question)
    if not previous or message.retry or topic not in ("registration", "reason"):
        return None
    claim_id, source_id = prior_case(previous)
    if not source_id:
        return None
    source = previous if previous["run_id"] == source_id else store.get(source_id)
    if (source["status"] != "verified" or source["claim_id"] != claim_id
            or source["rule_version"] != version):
        return None
    with store.connect() as db:
        if store.superseded(db, source_id):
            return None
    return explain(source, topic)


def create_app(db_path: Path = DB_PATH, model_factory=configured_model, *,
               directory: Path = DATA, answer_key: Path = ANSWER_KEY,
               demo_session: str | None = None, scenario: str | None = None) -> FastAPI:
    store = Store(db_path)
    history_id = store.scenario(scenario)
    reviews = Reviews(store, directory, answer_key, seeded=bool(history_id))
    investigations = Investigations(reviews, history_id)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.include_router(review_routes(reviews, model_factory))
    app.add_middleware(DemoWriteGuard)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])

    @app.middleware("http")
    async def local_only(request: Request, next_handler):
        origin = request.headers.get("origin")
        if origin and origin != f"{request.url.scheme}://{request.headers['host']}":
            return JSONResponse({"detail": "Cross-origin requests are disabled."}, 403)
        response = await next_handler(request)
        if demo_session:
            response.headers["X-Relay-Demo"] = demo_session
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; "
            "object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
        )
        return response

    @app.exception_handler(sqlite3.Error)
    async def storage_error(request, exc):
        return JSONResponse({"detail": "Storage unavailable. Please retry."}, 503)

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.post("/api/reset")
    def reset_demo(confirmation: ResetDemo):
        store.reset_demo()
        return {"reset": True, "version": reviews.active()["version"]}

    @app.get("/api/policies")
    def policies():
        return load_policies(directory)

    @app.get("/api/claims")
    def claims():
        try:
            return overview(store, directory)
        except (KeyError, ValueError, TypeError, AttributeError, OSError):
            raise HTTPException(503, "The claim list is unavailable. Please retry.")

    @app.get("/api/claims/{claim_id}/resolution")
    def resolution(claim_id: str, at: str | None = None):
        try:
            return closure(store, directory, claim_id, at)
        except (KeyError, StopIteration, ValueError, TypeError, OSError):
            raise HTTPException(404, "No matching closure record. Refresh the claim list and try again.")

    @app.get("/api/runs")
    def history():
        return store.history()

    @app.get("/api/runs/{run_id}")
    def thread(run_id: str):
        turns = store.thread(run_id)
        if not turns:
            raise HTTPException(404, "Conversation not found.")
        current = turns[-1]
        historical = {t["run_id"] for t in turns if t.get("investigation") and not investigations.current(t)}
        for turn in turns:
            if turn["run_id"] in historical or turn.get("context", {}).get("filing_id") in historical:
                turn["historical"] = True
        with store.connect() as db:
            for turn in turns:
                facts = (turn.get("answer") or {}).get("disputed_facts")
                if facts:
                    turn["fact_reviews"] = [json.loads(row["review"]) for row in db.execute(
                        "SELECT review FROM issue_events WHERE run_id=? AND review IS NOT NULL",
                        (turn["run_id"],))]
                if turn.get("registration_hold") or facts:
                    active = store.open_issues(turn["claim_id"])
                    turn["open_issues"] = active
                    review = db.execute("SELECT * FROM identity_reviews WHERE run_id=?", (turn["run_id"],)).fetchone()
                    if review:
                        turn["identity_review"] = dict(review)
                    elif (turn.get("registration_hold", {}).get("kind") == "identity" and
                          active.get("identity", {}).get("review_run") != turn["run_id"]):
                        turn["historical"] = True
            if current["status"] == "verified" and store.superseded(db, run_id):
                current["superseded"] = True
        if current.get("type") in ("discrepancy", "correction_preview"):
            target = next((t for t in turns if t["run_id"] == current.get("anchor_id")), current)
            progress = store.claim_progress()
            latest = progress["filings"].get(current["claim_id"], {})
            target["can_reconcile"] = bool(eligible(target, store.open_issues(current["claim_id"]))
                                           and latest.get("run_id") == target["context"]["filing_id"])
            if current.get("type") == "correction_preview" and not target["can_reconcile"]:
                current["historical"] = True
        return {"turns": turns, "notes": store.notes(current.get("claim_id", ""))}

    @app.post("/api/runs/{run_id}/confirm-fact")
    def confirm_fact(run_id: str, review: FactReview):
        try:
            return store.confirm_fact(run_id, review.field, review.value, review.reason, directory)
        except (KeyError, OSError):
            raise HTTPException(409, "The original record is unavailable. Check the claim again.")
        except ValueError as exc:
            raise HTTPException(409, str(exc))

    @app.post("/api/runs/{run_id}/resolve-identity")
    def resolve_identity(run_id: str, review: IdentityReview):
        try:
            return store.resolve_identity(run_id, review.serial, review.reason, review.identity_origin)
        except ValueError as exc:
            raise HTTPException(409, str(exc))

    @app.post("/api/runs/{run_id}/note")
    def save_note(run_id: str):
        try:
            return store.save_note(run_id)
        except KeyError:
            raise HTTPException(404, "Investigation not found.")
        except ValueError as exc:
            raise HTTPException(409, str(exc))

    @app.post("/api/runs/{run_id}/reconcile")
    async def request_registry_correction(run_id: str, request: CorrectionRequest):
        try:
            investigation = store.get(run_id)
        except KeyError:
            raise HTTPException(404, "Investigation not found.")
        cid = investigation.get("claim_id")
        progress = store.claim_progress()
        if not eligible(investigation, store.open_issues(cid)):
            raise HTTPException(409, "A current, uncontested acceptance is required. Recheck the claim.")
        filing, data, _ = investigations.bind(run_id, None)
        if progress["filings"].get(cid, {}).get("run_id") != filing["run_id"]:
            raise HTTPException(409, "This filing has been rechecked. Open the latest investigation.")
        try:
            model = model_factory()
        except ModelError as exc:
            raise HTTPException(503, str(exc))
        attempt = uuid4().hex

        def record(result):
            if result.get("correction_receipt"):
                result["queue_revision"] = progress["revision"]
                try:
                    if not investigations.current(filing):
                        raise ValueError("Stale evidence")
                    store.record(result, run_id)
                    return
                except (ValueError, sqlite3.IntegrityError):
                    # A concurrent decision or evidence change invalidates the staged reply.
                    result.pop("correction_receipt")
                    result.pop("queue_revision")
                    result.update(answer=None, status="incomplete",
                                  message="The review changed. No correction applied by this run. Refresh Claims.")
                    result["events"][-1].update(status=result["status"], message=result["message"])
            store.record(result, run_id)

        async def execute(emit):
            return await reconcile(model, directory, investigation, filing, data, attempt, emit, record)

        return stream_run(attempt, filing["active_rule"], execute, record, kind="reconciliation")

    @app.post("/api/investigate")
    async def start(message: Message):
        try:
            previous = store.get(message.parent) if message.parent else None
        except KeyError:
            raise HTTPException(404, "Conversation not found. Start a new chat.")
        if previous and previous.get("anchor_id") and not message.retry:
            previous = store.get(previous["anchor_id"])
        grant = permission(message.question)
        active = reviews.active()
        text = message.question
        # Known evidence limits and case continuations keep their existing contracts.
        stop = boundary(text)
        # A preview against the active rule is safe. Hypothetical individual
        # facts still go to the filing guard, never to queue execution.
        infer = not (grant or (stop and stop[0] != "scenario") or followup(text)
                     or continuation(previous, text) or (message.retry and previous and previous.get("type") != "claims"))
        started = monotonic()
        subject = status_subject(text, previous) if not (stop or grant or message.retry) else None
        if message.retry and previous and previous.get("type") == "recall":
            if previous["status"] != "incomplete" or previous["question"] != text:
                raise HTTPException(409, "Retry the original status lookup or start a new question.")
            subject = previous["claim_id"]
        offer = (previous and previous.get("type") == "discrepancy" and not (message.retry or stop or grant)
                 and not targets(text) - {previous["claim_id"]} and not serials(text) - {previous["context"]["serial"]}
                 and eligible(previous, store.open_issues(previous["claim_id"])))
        plan = None if subject else await plan_queue(
            text, previous, active["version"], model_factory, allow_inference=infer, correction=offer,
            allow_explanation=bool(stop and not (grant or message.retry)),
            allow_selection=not (grant or message.retry))
        if plan and plan.action in (*READS, "library", "warranty_sources"):
            run_id = uuid4().hex

            async def read_knowledge(emit):
                return await knowledge_run(plan, previous, text, run_id, reviews,
                                           lambda v: rule_decisions(store, directory, v), started, emit, model_factory)

            return stream_run(run_id, active, read_knowledge, lambda run: store.record(run, message.parent),
                              kind="knowledge")
        if subject or (plan and plan.action == "recall_previous"):
            run_id = uuid4().hex

            async def lookup(emit):
                run = recall_status(store, directory, subject or plan.selection[0], previous, text, run_id,
                                    active, started, emit, planner=plan.planner if plan else "Workspace memory",
                                    usage=plan.usage if plan else None)
                if message.retry:
                    run["retry_of"] = message.parent
                return run

            return stream_run(run_id, active, lookup, lambda run: store.record(run, message.parent), kind="recall")
        if plan and plan.action == "open_review":
            cid = plan.selection[0]
            current = next((r for r in overview(store, directory)["rows"] if r["claim_id"] == cid), None)
            if (previous["rule_version"] != active["version"] or not current
                    or current["status"] != "needs_review"):
                raise HTTPException(409, "This handoff has changed. Ask what still needs your attention.")
            text = f"{cid}. Investigate this claim"
        elif plan:
            run_id = uuid4().hex
            if plan.action == "review_correction":
                filing, _, _ = investigations.bind(previous["run_id"], None)

                async def preview(emit):
                    note = "Review the correction before sending a request. No records have changed."
                    event = dict(kind="end", status="explanation", message=note,
                                 elapsed_ms=round((monotonic()-started)*1000))
                    emit(event)
                    return dict(run_id=run_id, type="correction_preview", status="explanation", answer=None,
                                question=text, message=note, events=[event], elapsed_ms=event["elapsed_ms"],
                                claim_id=filing["claim_id"], context_id=filing["claim_id"],
                                context_run_id=filing["run_id"], anchor_id=previous["run_id"],
                                rule_version=active["version"], model=plan.planner, usage=plan.usage)

                return stream_run(run_id, active, preview, lambda run: store.record(run, message.parent),
                                  kind="correction_preview")

            async def execute_list(emit):
                return await queue_run(store, directory, plan, text, run_id, active, emit, model_factory, started,
                                       investigations)

            return stream_run(run_id, active, execute_list,
                              lambda run: store.record(run, message.parent), kind="claims")
        if not message.retry and grant and not boundary(message.question):
            check_id = uuid4().hex
            active = reviews.active()

            async def execute_check(emit):
                if grant.scope == "order" and previous:
                    filing = store.get(previous.get("context", {}).get("filing_id", previous["run_id"]))
                    previous["bound_claim"] = next((e["result"] for e in filing["events"]
                        if e["kind"] == "observation" and "purchased_on" in e["result"]), None)
                return check(grant, message.question, previous, check_id, directory,
                             investigations.history, active, emit, registry=store.registration)

            return stream_run(check_id, active, execute_check,
                              lambda run: store.record(run, message.parent), kind="check")
        route = None if message.retry else continuation(previous, message.question)
        if route == "lead":
            return await linked(previous["run_id"], message.question, message.parent)
        if message.retry and previous and previous.get("type") == "discrepancy":
            raise HTTPException(409, "Retry from the investigation.")
        if message.retry:
            if (not previous or previous["status"] not in ("timeout", "cancelled", "incomplete", "needs_review")
                    or message.question != previous["question"]):
                raise HTTPException(409, "Retry the original question or start a new check.")
            question = previous.get("resolved_question", previous["question"])
        elif route == "registry":
            # A refresh uses the actual filing tools, even if the earlier snapshot is now stale.
            question = previous["claim_id"]
        else:
            question = resolve_question(text, previous)
        try:
            model = model_factory()
        except ModelError as exc:
            raise HTTPException(503, str(exc))

        run_id = uuid4().hex
        active = reviews.active()
        recap = prior_explanation(store, message, previous, active["version"])

        def record(run):
            if run.get("type") == "recall":
                store.record(run, message.parent)
                return
            keep_context(run, question, previous)
            run["question"] = message.question
            run["resolved_question"] = question
            if message.retry:
                run["retry_of"] = message.parent
            if run.get("answer") and (run["status"] == "verified" or run.get("automatic")):
                # Carry forward the reason for a human handoff, separate from the calculation.
                progress = store.claim_progress()
                decision = progress["decisions"].get(run["claim_id"])
                if decision and decision["reason"] and run["claim_id"] not in progress["saved"]:
                    run["handoff"] = decision.get("initial_reason", decision["reason"])
            investigations.mark_filing(run)
            if (run.get("investigation") and previous and previous.get("advice")
                    and question == run["claim_id"] == previous["claim_id"]
                    and investigations.current(store.get(previous["context"]["filing_id"]))):
                run["unchanged"] = {"run_id": previous["run_id"],
                                    "step": previous["advice"]["next_action"]["step"],
                                    "question": previous["advice"]["open_question"]}
            store.record(run, message.parent)

        def discover(run):
            # Eligibility depends on the same observations as the queue. The
            # entry point only tells us whether to resume a previously held review.
            registry = registry_observation(run)
            if not registry or registry["status"] != "not_registered":
                return None
            cid = run["claim_id"]
            progress = store.claim_progress()
            decision = progress["decisions"].get(cid, {})
            gap = investigations.discover_filing(run, previously_linked=bool(decision.get("initial_reason")))
            if not gap:
                return None
            flagged = decision.get("reason") and cid not in progress["saved"]
            review = followup(CLAIM.sub("", text).strip(" .,:-")) == "investigate"
            return {"registry": registry, "unavailable": gap.data is None,
                    "requested": route != "registry" and (flagged or review)}

        async def execute(emit):
            def recall(cid, planner):
                return recall_status(store, directory, cid, previous, text, run_id, active, started, emit,
                                     planner=planner.name, usage=getattr(planner, "usage", None))

            return await investigate(question, model, directory=directory, recap=recap,
                                     active=active, run_id=run_id, on_event=emit,
                                     on_cancel=record, get_hold=store.open_issues, discover=discover,
                                     registry=store.registration, recall=None if message.retry or route else recall,
                                     previous_task=previous.get("task") if previous else None)

        return stream_run(run_id, active, execute, record)

    @app.post("/api/runs/{run_id}/investigate-discrepancy")
    async def discrepancy(run_id: str, request: Lead | None = None):
        lead = request.question if request else None
        if lead:
            try:
                previous = store.get(run_id)
            except KeyError:
                raise HTTPException(404, "Investigation not found.")
            if boundary(lead) or permission(lead) or continuation(previous, lead) == "registry":
                return await start(Message(parent=run_id, question=lead))
        return await linked(run_id, lead)

    async def linked(run_id, lead, thread_parent=None):
        child_id, active, execute, record = prepare_linked(run_id, lead, thread_parent)
        return stream_run(child_id, active, execute, record, kind="discrepancy")

    def prepare_linked(run_id, lead, thread_parent=None, *, proactive=False):
        filing, data, context = investigations.bind(run_id, lead)
        if proactive or (filing.get("automatic") and not lead):
            context["proactive"] = True
        child_id = uuid4().hex
        try:
            model = model_factory()
        except ModelError as exc:
            raise HTTPException(503, str(exc))

        def record(run):
            if not investigations.current(filing):
                run.update(historical=True, status="incomplete", advice=None, task_result=None,
                           message="Evidence changed. Recheck the registry.")
                run["completion"]["verified"] = False
            if lead:
                run["identity_report"] = identity_report(lead)
                run["registration_report"] = registration_report(lead)
                if not boundary(lead) and (reports := explicit_reports(lead)):
                    run["fact_reports"] = reports
            run.update(context_id=filing["claim_id"], context_run_id=filing["run_id"])
            store.record(run, thread_parent or run_id)
            run["can_reconcile"] = bool(eligible(run, run.get("open_issues", {})))

        async def execute(emit):
            return await investigate_discrepancy(
                model, data, context, lead, run_id=child_id, on_event=emit, on_cancel=record,
                current=lambda: investigations.current(filing))

        return child_id, filing["active_rule"], execute, record

    def stream_run(run_id, active, execute, record, kind="filing"):
        async def stream():
            queue = asyncio.Queue()

            async def produce():
                def publish(event):
                    # Only the transaction can confirm a registry write and closure.
                    if kind != "reconciliation" or event["kind"] != "end":
                        queue.put_nowait(event)

                try:
                    run = await execute(publish)
                    record(run)
                    if kind == "reconciliation":
                        queue.put_nowait(run["events"][-1])
                    if run.get("automatic") and run.get("investigation"):
                        # Commit the hold first. Even cancellation cannot turn it into a denial.
                        child_id, _, investigate_more, save = prepare_linked(run_id, None, proactive=True)
                        queue.put_nowait({"kind": "continuation", "filing": run, "child_id": child_id})
                        run = await investigate_more(queue.put_nowait)
                        save(run)
                    queue.put_nowait({
                        "kind": "complete", "run": run,
                        "notes": store.notes(run.get("claim_id", "")),
                    })
                except Exception:
                    queue.put_nowait({"kind": "failed", "message": "Unable to finish this check. Please retry."})

            worker = asyncio.create_task(produce())
            try:
                while True:
                    event = await queue.get()
                    yield json.dumps(event) + "\n"
                    if event["kind"] in ("complete", "failed"):
                        break
            finally:
                worker.cancel()
                with suppress(asyncio.CancelledError):
                    await worker

        return StreamingResponse(stream(), media_type="application/x-ndjson", headers={
            "X-Relay-Run": run_id, "X-Relay-Rule": active["version"], "X-Relay-Type": kind,
        })

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
