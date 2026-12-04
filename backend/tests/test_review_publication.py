import asyncio
import copy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.database.db import SessionLocal
from app.database.models import FixWorkflow, Review, ReviewPublication, ReviewSource
from app.schemas.schemas import ReviewPublishApproval
from app.services import review_publication_service as service
from app.services.github_service import GitHubReviewClient
from app.services.groq_service import ServiceError

HEAD = "a" * 40
BASE = "b" * 40
URL = "https://github.com/acme/base/pull/12"
CODE = "def divide(a, b):\n    return a / b\n"
PATCH = "@@ -1,2 +1,2 @@\n def divide(a, b):\n-    return 1\n+    return a / b"
FINDING = {
    "title": "Zero divisor",
    "severity": "high",
    "category": "bug",
    "description": "A zero divisor violates the required ValueError contract.",
    "suggestion": "Reject a zero divisor before division.",
    "file": "main.py",
    "line": 2,
    "source": "groq",
}


@pytest.fixture
def publishing(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "github_token", "mock-github-token")
    with SessionLocal() as session:
        review = Review(
            title="Division PR",
            language="python",
            review_type="github",
            source_reference=URL,
            summary="Handle a zero divisor.",
            original_code=CODE,
            improved_code="",
            findings=[FINDING],
            warnings=["Semgrep unavailable; security scan skipped."],
            context_sources=[],
        )
        session.add(review)
        session.flush()
        review_id = review.id
        session.add(
            ReviewSource(
                review_id=review_id,
                snapshot={
                    "files": [
                        {
                            "path": "main.py",
                            "code": CODE,
                            "language": "python",
                            "diff": PATCH,
                        }
                    ],
                    "source": {
                        "repository": "contributor/fork",
                        "branch": "feature",
                        "sha": HEAD,
                    },
                    "pull_request": {
                        "repository": "acme/base",
                        "number": 12,
                        "commit_id": HEAD,
                        "base_sha": BASE,
                    },
                },
            )
        )
        session.commit()

    state = {
        "head": HEAD,
        "base": BASE,
        "open": True,
        "patch": PATCH,
        "reviews": [],
        "calls": [],
        "errors": {},
        "lost_response": False,
        "post_gate": None,
    }

    async def request(self, method, path, **kwargs):
        state["calls"].append((method, path, kwargs))
        req = httpx.Request(method, "https://api.github.com" + path)
        failure = state["errors"].get((method, path))
        if failure:
            status, headers = failure if isinstance(failure, tuple) else (failure, {})
            return httpx.Response(
                status,
                headers=headers,
                json={"message": "private upstream payload mock-github-token"},
                request=req,
            )
        if method == "GET" and path == "/user":
            data = {"id": 7, "login": "reviewer"}
        elif method == "GET" and path == "/repos/acme/base/pulls/12":
            data = {
                "head": {"sha": state["head"]},
                "base": {"sha": state["base"]},
                "state": "open" if state["open"] else "closed",
            }
        elif method == "GET" and path.endswith("/files"):
            data = [
                {"filename": "main.py", "status": "modified", "patch": state["patch"]}
            ]
        elif method == "GET" and path.endswith("/reviews"):
            data = copy.deepcopy(state["reviews"])
        elif method == "POST" and path == "/repos/acme/base/pulls/12/reviews":
            if state["post_gate"]:
                state["post_started"].set()
                await state["post_gate"].wait()
            payload = kwargs["json"]
            assert payload["event"] == "COMMENT"
            data = {
                "id": 81,
                "html_url": URL + "#pullrequestreview-81",
                "body": payload["body"],
                "commit_id": payload["commit_id"],
                "state": "COMMENTED",
                "user": {"id": 7},
            }
            state["reviews"].append(copy.deepcopy(data))
            if state["lost_response"]:
                raise httpx.ReadTimeout("private timeout detail", request=req)
        else:
            raise AssertionError(f"Unexpected GitHub operation: {method} {path}")
        return httpx.Response(200, json=data, request=req)

    monkeypatch.setattr(httpx.AsyncClient, "request", request)
    return client, review_id, state


def endpoint(review_id, action=""):
    return f"/api/reviews/{review_id}/github-review" + ("/" + action if action else "")


def preview(publishing):
    client, review_id, _ = publishing
    response = client.post(endpoint(review_id, "preview"))
    assert response.status_code == 200, response.text
    return response.json()


def approve(publishing, proposal, **overrides):
    client, review_id, _ = publishing
    return client.post(
        endpoint(review_id, "publish"),
        json={
            "approved": True,
            "proposal_hash": proposal["proposal_hash"],
            **overrides,
        },
    )


@pytest.mark.parametrize(
    "patch,expected",
    [
        (PATCH, {2: "    return a / b"}),
        ("@@ -0,0 +1,2 @@\n+one\n+two", {1: "one", 2: "two"}),
        ("@@ -2 +2 @@\n-old\n+new\n\\ No newline at end of file", {2: "new"}),
        ("@@ -1 +1 @@\n-old\n+new\n@@ -4 +4 @@\n-a\n+b", {1: "new", 4: "b"}),
        ("@@ -1,2 +1,2 @@\n same\n-old", {}),
        ("@@ -1 +1 @@\n-old\n+new\n+extra", {}),
        ("@@ -1,0 +1,0 @@\n+extra", {}),
        ("", {}),
        ("not a diff", {}),
        ("@@ -1 +1 @@\n context", {}),
        ("@@ -1 +1,0 @@\n-old", {}),
    ],
)
def test_added_line_validation(patch, expected):
    assert service.added_lines(patch) == expected


def test_formatting_severity_reason_fix_and_corrected_code(monkeypatch):
    monkeypatch.setattr(get_settings(), "github_token", "secret-token")
    body = service.format_finding(
        {**FINDING, "suggestion": "Do not show secret-token"}, "return 0\n# ```"
    )
    assert "[High]" in body and "main.py" in body and "**Line:** 2" in body
    assert FINDING["description"] in body
    assert "Suggested fix" in body and "Corrected file" in body
    assert "secret-token" not in body and "[REDACTED]" in body
    assert "````" in body


def test_preview_has_no_writes_and_stores_exact_summary(publishing):
    client, review_id, state = publishing
    assert client.get(endpoint(review_id)).json() is None
    proposal = preview(publishing)
    assert proposal["status"] == "Preview"
    assert proposal["proposal"]["comments"][0]["line"] == 2
    body = proposal["proposal"]["body"]
    for text in (
        "Total issues detected: **1**",
        "High: 1",
        "Security vulnerabilities",
        "Static analysis results",
        "Semgrep unavailable",
        "Test execution results",
        "Recommended improvements",
        "Overall conclusion",
    ):
        assert text in body
    assert "No original-PR test execution evidence" in body
    assert all(method == "GET" for method, _, _ in state["calls"])
    assert preview(publishing) == proposal
    assert client.get(endpoint(review_id)).json() == proposal


@pytest.mark.parametrize(
    "changes",
    [
        {"line": 1},
        {"line": 999},
        {"line": None},
        {"file": "missing.py"},
        {"file": "../main.py"},
        {"file": "/main.py"},
    ],
)
def test_unmappable_findings_go_into_summary(publishing, changes):
    _, review_id, _ = publishing
    with SessionLocal() as session:
        review = session.get(Review, review_id)
        review.findings = [{**FINDING, **changes}]
        session.commit()
    proposal = preview(publishing)["proposal"]
    assert proposal["comments"] == [] and proposal["summary_only_count"] == 1
    assert FINDING["description"] in proposal["body"]


def test_missing_or_truncated_diff_falls_back(publishing):
    publishing[2]["patch"] = "@@ -1,2 +1,2 @@\n same\n-old"
    assert preview(publishing)["proposal"]["summary_only_count"] == 1


def test_snapshot_line_text_must_match(publishing):
    publishing[2]["patch"] = PATCH.replace("+    return a / b", "+    return 9")
    assert preview(publishing)["proposal"]["comments"] == []


def test_summary_security_counts_tests_and_validated_correction(publishing):
    _, review_id, _ = publishing
    with SessionLocal() as session:
        review = session.get(Review, review_id)
        review.findings = [{**FINDING, "category": "security", "severity": "critical"}]
        session.add(
            FixWorkflow(
                review_id=review_id,
                proposal={
                    "valid": True,
                    "files": [
                        {
                            "path": "main.py",
                            "corrected": "def divide(a, b):\n    return 0 if b == 0 else a / b",
                            "issue_ids": [0],
                        }
                    ],
                    "validation": [
                        {
                            "name": "Existing tests",
                            "status": "skipped",
                            "detail": "Repository test execution is disabled.",
                        }
                    ],
                },
            )
        )
        session.commit()
    result = preview(publishing)["proposal"]
    assert (
        "Critical: 1" in result["body"] and "[Critical] Zero divisor" in result["body"]
    )
    assert (
        "**skipped**" in result["body"]
        and "Repository test execution is disabled." in result["body"]
    )
    assert "Corrected file" in result["comments"][0]["body"]


def test_fifty_inline_limit_preserves_other_findings(publishing):
    _, review_id, _ = publishing
    with SessionLocal() as session:
        session.get(Review, review_id).findings = [
            {**FINDING, "title": f"Issue {i}"} for i in range(51)
        ]
        session.commit()
    result = preview(publishing)["proposal"]
    assert len(result["comments"]) == 50 and result["summary_only_count"] == 1
    assert (
        "Issue 50" in result["body"]
        and "Total issues detected: **51**" in result["body"]
    )


def test_zero_findings_can_publish_summary_only(publishing):
    _, review_id, state = publishing
    with SessionLocal() as session:
        session.get(Review, review_id).findings = []
        session.commit()
    result = preview(publishing)
    assert "No findings were reported" in result["proposal"]["body"]
    assert approve(publishing, result).status_code == 200
    assert not state["calls"][-1][2]["json"]["comments"]


def test_approval_required_hash_bound_and_no_client_payload_override(publishing):
    client, review_id, state = publishing
    assert (
        client.post(
            endpoint(review_id, "publish"),
            json={"approved": True, "proposal_hash": "a" * 64},
        ).status_code
        == 409
    )
    result = preview(publishing)
    assert approve(publishing, result, approved=False).status_code == 409
    assert approve(publishing, result, approved="true").status_code == 422
    assert approve(publishing, result, proposal_hash="b" * 64).status_code == 409
    assert approve(publishing, result, comments=[]).status_code == 422
    with SessionLocal() as session:
        row = session.get(ReviewPublication, review_id)
        row.proposal = {**row.proposal, "body": row.proposal["body"] + "tampered"}
        session.commit()
    assert approve(publishing, result).status_code == 409
    assert not any(method == "POST" for method, _, _ in state["calls"])


def test_publish_to_original_pr_once_and_preserve_fix_workflow(publishing):
    _, review_id, state = publishing
    with SessionLocal() as session:
        session.add(
            FixWorkflow(
                review_id=review_id,
                status="Awaiting Approval",
                proposal={"valid": True},
            )
        )
        session.commit()
    result = preview(publishing)
    response = approve(publishing, result)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "Published"
    assert response.json()["github_url"] == URL + "#pullrequestreview-81"
    assert approve(publishing, result).json() == response.json()
    writes = [
        (path, kwargs) for method, path, kwargs in state["calls"] if method == "POST"
    ]
    assert len(writes) == 1
    assert writes[0][0] == "/repos/acme/base/pulls/12/reviews"
    assert writes[0][1]["json"]["commit_id"] == HEAD
    with SessionLocal() as session:
        workflow = session.scalar(
            select(FixWorkflow).where(FixWorkflow.review_id == review_id)
        )
        assert workflow.status == "Awaiting Approval" and workflow.decision is None
        assert (
            session.get(ReviewPublication, review_id).approved_hash
            == result["proposal_hash"]
        )


@pytest.mark.parametrize(
    "field,value", [("head", "c" * 40), ("base", "c" * 40), ("open", False)]
)
def test_moved_head_base_or_closed_pr_blocks_publication(publishing, field, value):
    result = preview(publishing)
    publishing[2][field] = value
    assert approve(publishing, result).status_code == 409
    assert not any(method == "POST" for method, _, _ in publishing[2]["calls"])


def test_changed_line_after_preview_is_rejected(publishing):
    result = preview(publishing)
    publishing[2]["patch"] = PATCH.replace("+    return a / b", "+    return 9")
    assert approve(publishing, result).status_code == 409


@pytest.mark.parametrize(
    "status,expected",
    [(401, 401), (403, 403), (404, 404), (422, 409), (429, 429), (500, 502)],
)
def test_api_error_handling_redacts_credentials_and_provider_bodies(
    publishing, status, expected
):
    result = preview(publishing)
    publishing[2]["errors"][("POST", "/repos/acme/base/pulls/12/reviews")] = status
    response = approve(publishing, result)
    assert response.status_code == expected
    assert (
        "private upstream" not in response.text
        and "mock-github-token" not in response.text
    )
    current = publishing[0].get(endpoint(publishing[1])).json()
    assert current["status"] == ("Uncertain" if status == 500 else "Failed")


def test_secondary_rate_limit(publishing):
    result = preview(publishing)
    publishing[2]["errors"][("POST", "/repos/acme/base/pulls/12/reviews")] = (
        403,
        {"Retry-After": "60"},
    )
    assert approve(publishing, result).status_code == 429


def test_missing_token_blocks_write(publishing, monkeypatch):
    result = preview(publishing)
    monkeypatch.setattr(get_settings(), "github_token", "")
    assert approve(publishing, result).status_code == 503
    assert not any(method == "POST" for method, _, _ in publishing[2]["calls"])


def test_preflight_permission_failure_never_sends_a_write(publishing):
    result = preview(publishing)
    publishing[2]["errors"][("GET", "/user")] = 403
    assert approve(publishing, result).status_code == 403
    assert not any(method == "POST" for method, _, _ in publishing[2]["calls"])


def test_confirmed_receipt_is_not_overwritten_by_delayed_failure(publishing):
    _, review_id, _ = publishing
    result = preview(publishing)
    assert approve(publishing, result).status_code == 200
    row = service.set_status(review_id, "Uncertain", "Delayed timeout")
    assert row.status == "Published" and row.error is None


def test_crash_after_acceptance_recovers_publishing_row(publishing):
    client, review_id, state = publishing
    result = preview(publishing)
    assert approve(publishing, result).status_code == 200
    with SessionLocal() as session:
        row = session.get(ReviewPublication, review_id)
        row.status, row.github_url, row.github_review_id = "Publishing", None, None
        session.commit()
    assert client.post(endpoint(review_id, "reconcile")).json()["status"] == "Published"
    assert sum(method == "POST" for method, _, _ in state["calls"]) == 1


def test_lost_post_response_is_reconcile_only_and_recovers(publishing):
    client, review_id, state = publishing
    result = preview(publishing)
    state["lost_response"] = True
    assert approve(publishing, result).status_code == 504
    assert client.get(endpoint(review_id)).json()["status"] == "Uncertain"
    assert approve(publishing, result).status_code == 409
    assert client.post(endpoint(review_id, "reconcile")).json()["status"] == "Published"
    assert sum(method == "POST" for method, _, _ in state["calls"]) == 1


def test_unknown_outcome_never_automatically_reposts(publishing):
    client, review_id, state = publishing
    result = preview(publishing)
    state["errors"][("POST", "/repos/acme/base/pulls/12/reviews")] = 500
    assert approve(publishing, result).status_code == 502
    for _ in range(2):
        assert (
            client.post(endpoint(review_id, "reconcile")).json()["status"]
            == "Uncertain"
        )
        assert approve(publishing, result).status_code == 409
    assert client.delete(f"/api/reviews/{review_id}").status_code == 409
    assert sum(method == "POST" for method, _, _ in state["calls"]) == 1


@pytest.mark.asyncio
async def test_atomic_claim_blocks_concurrent_publication(publishing):
    _, review_id, state = publishing
    row = await service.preview(review_id)
    approval = ReviewPublishApproval(approved=True, proposal_hash=row.proposal_hash)
    state["post_gate"], state["post_started"] = asyncio.Event(), asyncio.Event()
    first = asyncio.create_task(service.publish(review_id, approval))
    await asyncio.wait_for(state["post_started"].wait(), 5)
    try:
        with pytest.raises(ServiceError):
            await service.publish(review_id, approval)
    finally:
        state["post_gate"].set()
        await first
    assert sum(method == "POST" for method, _, _ in state["calls"]) == 1


def test_cross_origin_and_non_pr_or_legacy_reviews_rejected(publishing):
    client, review_id, _ = publishing
    assert (
        client.post(
            endpoint(review_id, "preview"), headers={"Origin": "https://evil.example"}
        ).status_code
        == 403
    )
    with SessionLocal() as session:
        source = session.get(ReviewSource, review_id)
        source.snapshot = {**source.snapshot, "pull_request": None}
        session.commit()
    assert client.post(endpoint(review_id, "preview")).status_code == 409
    with SessionLocal() as session:
        session.get(Review, review_id).review_type = "code"
        session.commit()
    assert client.post(endpoint(review_id, "preview")).status_code == 409


def test_pr_target_survives_review_graph_and_snapshot_persistence(
    client, mock_review, monkeypatch
):
    target = {
        "repository": "acme/base",
        "number": 12,
        "commit_id": HEAD,
        "base_sha": BASE,
    }
    monkeypatch.setattr(
        "app.services.review_service.fetch_pull_request",
        AsyncMock(
            return_value={
                "title": "PR target persistence",
                "language": "python",
                "repository_id": None,
                "source_reference": URL,
                "repository": "acme/base",
                "pull_request": target,
                "source": {
                    "repository": "contributor/fork",
                    "branch": "feature",
                    "sha": HEAD,
                },
                "files": [
                    {
                        "path": "main.py",
                        "code": CODE,
                        "language": "python",
                        "diff": PATCH,
                    }
                ],
                "documents": [],
                "warnings": [],
            }
        ),
    )
    response = client.post("/api/review/github", json={"url": URL})
    assert response.status_code == 200, response.text
    with SessionLocal() as session:
        snapshot = session.get(ReviewSource, response.json()["id"]).snapshot
        assert snapshot["pull_request"] == target
        assert snapshot["source"]["repository"] == "contributor/fork"


def test_summary_size_limit_does_not_silently_drop_findings():
    review = SimpleNamespace(
        findings=[{**FINDING, "line": None, "description": "x" * 5000}] * 15,
        warnings=[],
        summary="Summary",
    )
    with pytest.raises(ServiceError, match="size limits"):
        service.build_proposal(
            review, {"files": []}, {}, {"commit_id": HEAD, "base_sha": BASE}, []
        )


@pytest.mark.asyncio
async def test_diff_pagination_and_head_recheck(monkeypatch):
    calls = []

    async def request(self, method, path, **kwargs):
        calls.append((path, kwargs))
        if path.endswith("/files"):
            return (
                [{"filename": str(i)} for i in range(100)]
                if kwargs["params"]["page"] == 1
                else [{"filename": "last.py"}]
            )
        return {"head": {"sha": HEAD}, "base": {"sha": BASE}, "state": "open"}

    monkeypatch.setattr(GitHubReviewClient, "request", request)
    async with GitHubReviewClient("acme/base", 12) as github:
        files = await github.checked_files({"commit_id": HEAD, "base_sha": BASE})
    assert len(files) == 101
    assert sum(path.endswith("/files") for path, _ in calls) == 2
    assert calls[-1][0] == "/repos/acme/base/pulls/12"
