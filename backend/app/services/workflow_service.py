"""Persisted execution events, replayable SSE and review task lifecycle.

Only application-owned metadata is emitted; source, prompts and provider bodies
are never part of the event stream. The saved review ID is allocated before work.
"""

import asyncio
import inspect
import json
import shutil
import time
from contextvars import ContextVar
from uuid import uuid4

from sqlalchemy import select

from app.services.auth_service import github_token
from app.core.config import get_settings
from app.database.db import SessionLocal
from app.database.models import WorkflowEvent, WorkflowRun
from app.schemas.schemas import WorkflowResponse
from app.services.groq_service import ServiceError

current_run = ContextVar("review_run", default=None)
tasks = set()
LABELS = {
    "request": "Validating request",
    "github": "Fetching GitHub pull request",
    "source": "Validating source files",
    "files": "Reading changed files",
    "static": "Running static analysis tools",
    "rag": "Retrieving repository context",
    "review": "Generating AI review",
    "findings": "Validating AI findings",
    "save": "Saving review results",
    "fixes": "Generating suggested fixes",
    "fix_validation": "Validating proposed fixes",
    "tests": "Running Docker sandbox tests",
    "approval": "Awaiting human approval",
    "publish_review": "Publishing GitHub review",
    "publish_fix": "Creating approved fix pull request",
    "review_approval": "Awaiting review publication approval",
    "verify_branch": "Verifying GitHub branch",
    "apply_changes": "Applying approved changes",
    "create_commit": "Creating GitHub commit",
    "verify_update": "Updating branch and verifying GitHub update",
    "update_complete": "Completed",
    "merge_pr": "Merging approved pull request",
}


def clean(value):
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [clean(v) for v in value]
    if isinstance(value, str):
        for secret in (
            get_settings().groq_api_key,
            get_settings().gemini_api_key,
            github_token(),
        ):
            if secret:
                value = value.replace(secret, "[REDACTED]")
    return value


def emit(run_id=None, stage=None, status=None, detail="", metrics=None, **timing):
    run_id = run_id or current_run.get()
    if not run_id:
        return
    with SessionLocal() as session:
        if not session.get(WorkflowRun, run_id):
            return  # Legacy synchronous reviews have no fabricated history.
        payload = {"metrics": clean(metrics or {})}
        if stage:
            payload["stage"] = {
                "key": stage,
                "label": LABELS[stage],
                "status": status,
                "detail": clean(detail),
                **timing,
            }
        session.add(
            WorkflowEvent(run_id=run_id, timestamp=time.time(), payload=payload)
        )
        session.commit()


async def aemit(*args, **kwargs):
    await asyncio.to_thread(emit, *args, **kwargs)


def record_usage(usage, provider="Groq"):
    run_id = current_run.get()
    if not run_id or usage is None:
        return
    values = {
        key: getattr(usage, key, None)
        for key in ("prompt_tokens", "completion_tokens", "total_tokens")
    }
    values = {
        key: value for key, value in values.items() if type(value) is int and value >= 0
    }
    if not values:
        return
    emit(run_id, metrics={"token_delta": values, "usage_provider": provider})


def begin(stage, run_id=None):
    started = time.time()
    emit(
        run_id, stage, "Running", started_at=started, finished_at=None, duration_ms=None
    )
    return started


def end(stage, started, status="Completed", detail="", run_id=None, metrics=None):
    finished = time.time()
    emit(
        run_id,
        stage,
        status,
        detail,
        metrics,
        started_at=started,
        finished_at=finished,
        duration_ms=max(0, (finished - started) * 1000),
    )


def snapshot(run_id):
    with SessionLocal() as session:
        run = session.get(WorkflowRun, run_id)
        if not run:
            return None
        events = session.scalars(
            select(WorkflowEvent)
            .where(WorkflowEvent.run_id == run_id)
            .order_by(WorkflowEvent.id)
        ).all()
        stages, metrics = {}, {}
        for event in events:
            if event.payload.get("stage"):
                stage = event.payload["stage"]
                stages[stage["key"]] = {**stages.get(stage["key"], {}), **stage}
            incoming = dict(event.payload.get("metrics", {}))
            delta = incoming.pop("token_delta", None)
            provider = incoming.pop("usage_provider", "Groq")
            if delta:
                metrics["tokens"] = {
                    key: metrics.get("tokens", {}).get(key, 0) + value
                    for key, value in delta.items()
                }
                totals = metrics.setdefault("provider_tokens", {}).setdefault(
                    provider, {}
                )
                for key, value in delta.items():
                    totals[key] = totals.get(key, 0) + value
            metrics.update(incoming)
        return WorkflowResponse(
            review_id=run.id,
            mode=run.mode,
            status=run.status,
            started_at=run.started_at,
            finished_at=run.finished_at,
            updated_at=events[-1].timestamp if events else run.started_at,
            last_event_id=events[-1].id if events else 0,
            stages=list(stages.values()),
            metrics=metrics,
            error=run.error,
        ).model_dump()


def finish_run(run_id, status, error=None):
    state = snapshot(run_id)
    if status == "Failed":
        for stage in state["stages"]:
            if stage["status"] == "Running":
                end(
                    stage["key"],
                    stage["started_at"],
                    "Failed",
                    error or "Execution interrupted.",
                    run_id,
                )
            elif stage["status"] == "Pending":
                emit(
                    run_id,
                    stage["key"],
                    "Skipped",
                    "Not run because review execution stopped.",
                )
    with SessionLocal() as session:
        row = session.get(WorkflowRun, run_id)
        if row:
            row.status, row.finished_at, row.error = status, time.time(), clean(error)
            session.commit()
    emit(run_id, metrics={"review_status": status, "error": clean(error)})


def create_run(mode):
    run_id = str(uuid4())
    with SessionLocal() as session:
        session.add(
            WorkflowRun(id=run_id, mode=mode, status="Running", started_at=time.time())
        )
        session.commit()
    stages = ["request"] + (["github", "files"] if mode == "github" else [])
    stages += [
        "source",
        "static",
        "rag",
        "review",
        "findings",
        "save",
        "fixes",
        "fix_validation",
        "tests",
        "approval",
    ]
    for key in stages:
        emit(run_id, key, "Pending")
    emit(
        run_id,
        metrics={
            "scanners": {
                "ruff": bool(shutil.which("ruff")),
                "semgrep": bool(shutil.which("semgrep")),
            },
            "docker_available": bool(shutil.which("docker")),
        },
    )
    return run_id


async def execute(run_id, mode, request):
    from app.services.review_service import review_code, review_pull_request

    token = current_run.set(run_id)
    try:
        started = await asyncio.to_thread(begin, "request")
        # Revalidate inside the job; HTTP validation has already enforced schema.
        type(request).model_validate(request.model_dump())
        await asyncio.to_thread(end, "request", started)
        await (
            review_pull_request(request) if mode == "github" else review_code(request)
        )
        await asyncio.to_thread(finish_run, run_id, "Completed")
    except BaseException as error:
        message = (
            str(error)
            if isinstance(error, ServiceError)
            else "Review execution failed or was interrupted. Retry with a new review."
        )
        await asyncio.shield(asyncio.to_thread(finish_run, run_id, "Failed", message))
        if isinstance(error, asyncio.CancelledError):
            raise
    finally:
        current_run.reset(token)


async def start(mode, request):
    run_id = await asyncio.to_thread(create_run, mode)
    task = asyncio.create_task(execute(run_id, mode, request))
    tasks.add(task)
    task.add_done_callback(tasks.discard)
    return await asyncio.to_thread(snapshot, run_id)


async def shutdown():
    active = list(tasks)
    for task in active:
        task.cancel()
    await asyncio.gather(*active, return_exceptions=True)


def recover():
    with SessionLocal() as session:
        run_ids = session.scalars(
            select(WorkflowRun.id).where(WorkflowRun.status == "Running")
        ).all()
    for run_id in run_ids:
        finish_run(
            run_id,
            "Failed",
            "Backend restarted before this review finished. Start a new review; no work was silently replayed.",
        )


async def events(run_id, after=0, disconnected=None):
    """Initial snapshot plus durable event IDs; EventSource resumes with Last-Event-ID."""
    if not after:
        state = await asyncio.to_thread(snapshot, run_id)
        after = state["last_event_id"]
        yield f"id: {after}\nevent: snapshot\ndata: {json.dumps(state)}\n\n"
    last_heartbeat = time.monotonic()
    while True:
        if disconnected and await disconnected():
            return

        def read():
            with SessionLocal() as session:
                return [
                    (e.id, e.timestamp, e.payload)
                    for e in session.scalars(
                        select(WorkflowEvent)
                        .where(WorkflowEvent.run_id == run_id, WorkflowEvent.id > after)
                        .order_by(WorkflowEvent.id)
                        .limit(200)
                    )
                ]

        rows = await asyncio.to_thread(read)
        for event_id, timestamp, payload in rows:
            after = event_id
            yield f"id: {event_id}\nevent: workflow\ndata: {json.dumps({'review_id': run_id, 'timestamp': timestamp, **payload})}\n\n"
        if time.monotonic() - last_heartbeat > 15:
            yield ": heartbeat\n\n"
            last_heartbeat = time.monotonic()
        await asyncio.sleep(0.4)


def traced(stage, function):
    """Wrap the real LangGraph node, preserving its returned state and failures."""

    async def node(state):
        run_id = state.get("run_id")
        started = await asyncio.to_thread(begin, stage, run_id)
        try:
            result = (
                await function(state)
                if inspect.iscoroutinefunction(function)
                else await asyncio.to_thread(function, state)
            )
            status, detail, metrics = "Completed", "", {}
            if stage == "static":
                warnings = result.get("warnings", [])
                metrics = {
                    "files_analyzed": len(state.get("files", [])),
                    "static_findings": len(result.get("static_findings", [])),
                    "scanner_warnings": warnings,
                }
                any_tool = shutil.which("semgrep") or (
                    shutil.which("ruff")
                    and any(f["language"] == "python" for f in state.get("files", []))
                )
                if not any_tool:
                    status, detail = (
                        "Skipped",
                        "No configured static scanner is available for these files. AI review continues.",
                    )
                elif any(
                    "failed" in w.lower()
                    or "timed out" in w.lower()
                    or "parse or scan errors" in w.lower()
                    for w in warnings
                ):
                    status, detail = (
                        "Failed",
                        "Some static checks failed; see recorded coverage warnings.",
                    )
                else:
                    detail = "Available scans finished. Unavailable tools remain excluded; see coverage warnings."
            if stage == "rag":
                metrics["context_sources"] = result.get("context_sources", [])
                warnings = result.get("warnings", [])
                if any(
                    w.startswith("RAG skipped") or w.startswith("RAG unavailable")
                    for w in warnings
                ):
                    status, detail = (
                        "Skipped",
                        next(
                            w
                            for w in warnings
                            if w.startswith("RAG skipped")
                            or w.startswith("RAG unavailable")
                        ),
                    )
                elif any(w.startswith("RAG retrieval failed") for w in warnings):
                    status, detail = (
                        "Failed",
                        "Context retrieval failed; review continued without retrieved context.",
                    )
            if stage == "findings":
                metrics["issues_detected"] = len(result.get("findings", []))
            if stage == "save":
                metrics["review_saved"] = True
            if stage == "fix_validation" and not result.get("proposal", {}).get(
                "valid"
            ):
                status, detail = (
                    "Failed",
                    "; ".join(result.get("proposal", {}).get("errors", []))
                    or "The proposed fixes did not pass validation.",
                )
            if stage == "fix_validation":
                checks = [
                    c
                    for c in result.get("proposal", {}).get("validation", [])
                    if c.get("name")
                    in ("Existing tests", "Baseline tests", "Corrected tests")
                ]
                metrics["tests"] = checks
                if not checks or all(c["status"] == "skipped" for c in checks):
                    await aemit(
                        run_id,
                        "tests",
                        "Skipped",
                        "; ".join(c["detail"] for c in checks)
                        or "Fix validation did not reach test execution.",
                    )
            await asyncio.to_thread(
                end, stage, started, status, detail, run_id, metrics
            )
            return result
        except BaseException as error:
            message = (
                str(error)
                if isinstance(error, ServiceError)
                else "This execution stage failed or was interrupted."
            )
            await asyncio.shield(
                asyncio.to_thread(end, stage, started, "Failed", message, run_id)
            )
            raise

    return node


def fix_status(run_id, status, error=None):
    state = snapshot(run_id)
    if not state:
        return
    if status == "Awaiting Approval":
        emit(
            run_id,
            "approval",
            "Awaiting approval",
            "Validated proposals are ready. Publishing requires a separate explicit decision.",
        )
    elif status == "Approved":
        emit(
            run_id,
            "approval",
            "Completed",
            "Explicit approval was recorded for the exact validated proposal.",
        )
    elif status == "Rejected":
        emit(run_id, "approval", "Skipped", "The user rejected the proposed changes.")
    elif status == "Updating GitHub":
        for key in (
            "verify_branch",
            "apply_changes",
            "create_commit",
            "verify_update",
            "update_complete",
        ):
            if not any(s["key"] == key for s in state["stages"]):
                emit(run_id, key, "Pending")
    elif status == "Merging Pull Request":
        emit(
            run_id,
            "merge_pr",
            "Pending",
            "Explicit update-and-merge approval was recorded. GitHub checks and rules still apply.",
        )
    elif status == "Creating Pull Request":
        prior = next((s for s in state["stages"] if s["key"] == "publish_fix"), None)
        if not prior or prior["status"] != "Running":
            begin("publish_fix", run_id)
    elif status == "Pull Request Created":
        prior = next((s for s in state["stages"] if s["key"] == "publish_fix"), None)
        end("publish_fix", prior["started_at"] if prior else time.time(), run_id=run_id)
    elif status == "Failed":
        for stage in state["stages"]:
            if stage["key"] in (
                "fixes",
                "fix_validation",
                "tests",
                "approval",
                "publish_fix",
                "verify_branch",
                "apply_changes",
                "create_commit",
                "verify_update",
                "update_complete",
                "merge_pr",
            ):
                if stage["status"] == "Running":
                    end(
                        stage["key"],
                        stage["started_at"],
                        "Failed",
                        error or "Fix workflow failed.",
                        run_id,
                    )
                elif stage["status"] in ("Pending", "Awaiting approval"):
                    emit(
                        run_id,
                        stage["key"],
                        "Skipped",
                        "Not run because fix generation or validation failed.",
                    )
