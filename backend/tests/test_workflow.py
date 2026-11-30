import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.database.db import SessionLocal
from app.database.models import WorkflowEvent, WorkflowRun
from app.services import workflow_service as workflow
from app.services.groq_service import GroqService, ServiceError


def wait_run(client, review_id):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        state = client.get(f"/api/reviews/{review_id}/workflow").json()
        if state["status"] != "Running":
            return state
        time.sleep(0.02)
    raise AssertionError("Review job did not finish")


def test_job_uses_same_id_real_graph_events_and_saved_files(
    client, mock_review, monkeypatch
):
    monkeypatch.setattr(workflow.shutil, "which", lambda _: None)
    response = client.post(
        "/api/review/code/jobs",
        json={"code": "def divide(a,b):\n    return a/b", "language": "python"},
    )
    assert response.status_code == 202, response.text
    review_id = response.json()["review_id"]
    state = wait_run(client, review_id)
    assert state["status"] == "Completed"
    stages = {s["key"]: s for s in state["stages"]}
    assert stages["review"]["status"] == stages["save"]["status"] == "Completed"
    assert stages["rag"]["status"] == stages["static"]["status"] == "Skipped"
    assert "disabled" in stages["fixes"]["detail"]
    assert stages["review"]["duration_ms"] >= 0
    assert state["metrics"]["files_analyzed"] == 1
    assert state["metrics"]["issues_detected"] == 1
    assert state["metrics"]["scanners"] == {"ruff": False, "semgrep": False}
    assert "tokens" not in state["metrics"]
    review = client.get(f"/api/reviews/{review_id}").json()
    assert review["id"] == review_id
    files = client.get(f"/api/reviews/{review_id}/files").json()
    assert files == [
        {
            "path": "snippet",
            "code": "def divide(a,b):\n    return a/b",
            "language": "python",
            "diff": "",
        }
    ]
    with SessionLocal() as session:
        events = session.scalars(
            select(WorkflowEvent)
            .where(WorkflowEvent.run_id == review_id)
            .order_by(WorkflowEvent.id)
        ).all()
        statuses = [e.payload.get("stage", {}).get("status") for e in events]
        assert "Running" in statuses and "Completed" in statuses
        assert "return a/b" not in json.dumps([e.payload for e in events])


def test_generation_failure_is_real_and_unrun_stages_skipped(client, monkeypatch):
    monkeypatch.setattr(
        GroqService,
        "review",
        AsyncMock(side_effect=ServiceError("Groq unavailable", 503)),
    )
    response = client.post(
        "/api/review/code/jobs", json={"code": "x=1", "language": "other"}
    )
    state = wait_run(client, response.json()["review_id"])
    assert state["status"] == "Failed" and state["error"] == "Groq unavailable"
    stages = {s["key"]: s for s in state["stages"]}
    assert stages["review"]["status"] == "Failed"
    assert stages["save"]["status"] == stages["tests"]["status"] == "Skipped"
    assert client.get(f"/api/reviews/{state['review_id']}").status_code == 404


def test_no_findings_skips_fix_and_approval_stages(client, monkeypatch):
    from app.schemas.schemas import AIReview

    monkeypatch.setattr(
        GroqService,
        "review",
        AsyncMock(
            return_value=AIReview(
                summary="No findings in scope.", findings=[], improved_code="x=1"
            )
        ),
    )
    response = client.post(
        "/api/review/code/jobs", json={"code": "x=1", "language": "other"}
    )
    state = wait_run(client, response.json()["review_id"])
    assert all(
        s["status"] == "Skipped"
        for s in state["stages"]
        if s["key"] in ("fixes", "tests", "approval")
    )


def test_pr_job_preserves_multiple_files_and_context_metrics(
    client, mock_review, monkeypatch
):
    import app.services.review_service as reviews

    async def fetch(_):
        started = workflow.begin("github")
        workflow.end("github", started)
        started = workflow.begin("files")
        workflow.end("files", started, metrics={"files_read": 2})
        return {
            "title": "Two files",
            "language": "multiple",
            "source_reference": "https://github.com/acme/repo/pull/1",
            "repository_id": None,
            "files": [
                {"path": "a.py", "code": "x=1", "language": "python"},
                {"path": "b.js", "code": "const x=1;", "language": "javascript"},
            ],
            "warnings": [],
            "documents": [],
        }

    monkeypatch.setattr(reviews, "fetch_pull_request", fetch)
    response = client.post(
        "/api/review/github/jobs", json={"url": "https://github.com/acme/repo/pull/1"}
    )
    state = wait_run(client, response.json()["review_id"])
    assert state["status"] == "Completed" and state["metrics"]["files_analyzed"] == 2
    assert {
        f["path"] for f in client.get(f"/api/reviews/{state['review_id']}/files").json()
    } == {"a.py", "b.js"}
    assert {s["key"]: s["status"] for s in state["stages"]}["github"] == "Completed"


def test_request_validation_and_origin_guard(client):
    assert client.post("/api/review/code/jobs", json={"code": ""}).status_code == 422
    assert (
        client.post(
            "/api/review/github/jobs", json={"url": "http://evil.test"}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/review/code/jobs",
            headers={"Origin": "https://evil.test"},
            json={"code": "x=1"},
        ).status_code
        == 403
    )
    with SessionLocal() as session:
        assert not session.scalars(select(WorkflowRun)).all()


@pytest.mark.asyncio
async def test_sse_snapshot_replay_and_run_isolation(client):
    run_id = workflow.create_run("code")
    other_id = workflow.create_run("code")
    generator = workflow.events(run_id)
    initial = await anext(generator)
    assert "event: snapshot" in initial
    state = json.loads(initial.split("data: ", 1)[1])
    cursor = state["last_event_id"]
    workflow.emit(other_id, "review", "Running", "Other run")
    workflow.emit(
        run_id, "review", "Running", "Actual stage start", started_at=time.time()
    )
    event = await asyncio.wait_for(anext(generator), 2)
    assert "Actual stage start" in event and "Other run" not in event
    await generator.aclose()
    resumed = workflow.events(run_id, cursor)
    replay = await asyncio.wait_for(anext(resumed), 2)
    assert replay == event
    await resumed.aclose()


def test_sse_http_headers_and_last_event_id(client, monkeypatch):
    run_id = workflow.create_run("code")
    cursor = workflow.snapshot(run_id)["last_event_id"]
    workflow.emit(run_id, "review", "Running", "Resume this saved event")
    actual_events = workflow.events

    async def one_event(*args, **kwargs):
        stream = actual_events(*args, **kwargs)
        yield await anext(stream)
        await stream.aclose()

    monkeypatch.setattr(workflow, "events", one_event)
    response = client.get(
        f"/api/reviews/{run_id}/events", headers={"Last-Event-ID": str(cursor)}
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    assert (
        "Resume this saved event" in response.text
        and "event: snapshot" not in response.text
    )
    assert (
        client.get(
            f"/api/reviews/{run_id}/events", headers={"Last-Event-ID": "bad"}
        ).status_code
        == 422
    )


def test_restart_marks_interrupted_jobs_failed_without_replay(client):
    run_id = workflow.create_run("code")
    workflow.begin("review", run_id)
    workflow.recover()
    state = workflow.snapshot(run_id)
    assert state["status"] == "Failed" and "restarted" in state["error"]
    assert (
        next(s for s in state["stages"] if s["key"] == "review")["status"] == "Failed"
    )


def test_real_usage_only_and_secret_redaction(client, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "groq_api_key", "private-key")
    run_id = workflow.create_run("code")
    token = workflow.current_run.set(run_id)
    try:
        workflow.record_usage(
            SimpleNamespace(prompt_tokens=10, completion_tokens=4, total_tokens=14)
        )
        workflow.record_usage(
            SimpleNamespace(prompt_tokens=5, completion_tokens=3, total_tokens=8)
        )
        workflow.record_usage(
            SimpleNamespace(
                prompt_tokens="unknown", completion_tokens=None, total_tokens=None
            )
        )
        workflow.emit(
            stage="review", status="Failed", detail="Do not expose private-key"
        )
    finally:
        workflow.current_run.reset(token)
    state = workflow.snapshot(run_id)
    assert state["metrics"]["tokens"]["total_tokens"] == 22
    assert "private-key" not in json.dumps(state) and "[REDACTED]" in json.dumps(state)


def test_legacy_history_has_no_invented_execution_events(client, mock_review):
    review_id = client.post(
        "/api/review/code", json={"code": "x=1", "language": "other"}
    ).json()["id"]
    assert client.get(f"/api/reviews/{review_id}/workflow").json() is None
    assert client.get(f"/api/reviews/{review_id}/events").status_code == 404
    assert client.get("/api/reviews/nonexistent/files").status_code == 404
