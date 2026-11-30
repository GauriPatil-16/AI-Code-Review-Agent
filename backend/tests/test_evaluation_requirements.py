"""Additional acceptance tests; all unsafe fixture source stays inert text."""

import base64
import hashlib
import hmac
import json
import re
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest

from app.core.config import get_settings
from app.services.github_service import fetch_pull_request
from app.services.groq_service import ServiceError
from app.services.review_publication_service import added_lines, format_finding

REPO = Path(__file__).resolve().parents[2] / "evaluation/bug-repository"
CASES = json.loads((REPO / "manifest.json").read_text())["cases"]


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["id"])
def test_fixture_source_matches_expected_output(case):
    raw = (REPO / case["path"]).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == case["sha256"]
    assert case["instructions"] and case["expected_review"]
    patch = (REPO / "patches" / (case["id"] + ".diff")).read_text()
    # Strip the Git file headers; the application's parser accepts hunk text.
    hunks = patch[patch.index("@@") :]
    assert len(added_lines(hunks)) == len(raw.decode().splitlines())
    for finding in case["expected_findings"]:
        assert 1 <= finding["line"] <= len(raw.decode().splitlines())
        assert finding["category"] in ("bug", "security")
        assert finding["keywords"]


def test_at_least_twenty_known_bugs_and_clean_controls():
    assert sum(bool(case["expected_findings"]) for case in CASES) >= 20
    assert len(CASES) >= 25
    assert sum(not case["expected_findings"] for case in CASES) >= 5
    identity = json.loads((REPO.parent / "fixture-commit.json").read_text())
    assert re.fullmatch(r"[0-9a-f]{40}", identity["commit"])
    assert identity["path"] == "evaluation/bug-repository"
    # GitHub exports fixture source, not nested repository internals. When the
    # original local repository exists, also verify its provenance directly.
    head = REPO / ".git/HEAD"
    if head.is_file():
        reference = head.read_text().strip()
        commit = (
            (REPO / ".git" / reference.removeprefix("ref: ")).read_text().strip()
            if reference.startswith("ref: ")
            else reference
        )
        assert commit == identity["commit"]


@pytest.mark.parametrize("scenario", ["large", "binary", "conflict"])
@pytest.mark.asyncio
async def test_negative_pr_coverage_is_explicit(monkeypatch, scenario):
    code = (
        "<<<<<<< HEAD\nx = 1\n=======\nx = 2\n>>>>>>> branch\n"
        if scenario == "conflict"
        else "x = 1\n"
    )

    async def get(self, url, **kwargs):
        request = httpx.Request("GET", "https://api.github.com" + url)
        if url.endswith("/pulls/1"):
            data = {
                "title": "Negative fixture",
                "head": {"sha": "a" * 40},
                "changed_files": 101 if scenario == "large" else 1,
            }
        elif url.endswith("/files"):
            data = (
                [{"filename": "image.png", "status": "added"}]
                if scenario == "binary"
                else [
                    {
                        "filename": "main.py",
                        "status": "modified",
                        "patch": "@@ -0,0 +1 @@\n+x = 1",
                        "changes": 1101 if scenario == "large" else 1,
                        "additions": 1101 if scenario == "large" else 1,
                        "deletions": 0,
                    }
                ]
            )
        elif url.endswith("/main.py"):
            data = {
                "encoding": "base64",
                "size": len(code),
                "content": base64.b64encode(code.encode()).decode(),
            }
        else:
            return httpx.Response(404, request=request)
        return httpx.Response(200, request=request, json=data)

    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    if scenario == "binary":
        with pytest.raises(ServiceError, match="No reviewable text"):
            await fetch_pull_request("https://github.com/fixture/repo/pull/1")
    else:
        result = await fetch_pull_request("https://github.com/fixture/repo/pull/1")
        warnings = " ".join(result["warnings"])
        if scenario == "large":
            assert "1,000" in warnings and "100 changed-file" in warnings
        else:
            assert "merge conflict markers" in warnings


@pytest.mark.parametrize(
    "action,scheduled",
    [("opened", True), ("synchronize", True), ("reopened", True), ("closed", False)],
)
def test_signed_webhook_event_actions(client, monkeypatch, action, scheduled):
    from app.routes import github

    monkeypatch.setattr(get_settings(), "github_webhook_secret", "fixture-secret")
    review = AsyncMock(return_value={})
    monkeypatch.setattr(github, "review_pull_request", review)
    body = json.dumps(
        {
            "action": action,
            "pull_request": {"html_url": "https://github.com/fixture/repo/pull/1"},
        }
    ).encode()
    signature = (
        "sha256=" + hmac.new(b"fixture-secret", body, hashlib.sha256).hexdigest()
    )
    response = client.post(
        "/api/webhooks/github",
        content=body,
        headers={
            "X-Hub-Signature-256": signature,
            "X-GitHub-Event": "pull_request",
        },
    )
    assert response.status_code == 202
    assert review.await_count == int(scheduled)


def test_diff_crlf_and_no_added_lines():
    assert added_lines("@@ -1 +1 @@\r\n-old\r\n+new\r\n") == {1: "new"}
    assert added_lines("@@ -1 +0,0 @@\n-old") == {}


def test_comment_formatter_labels_missing_location_and_fences():
    body = format_finding(
        {
            "severity": "high",
            "title": "Boundary bug",
            "file": None,
            "line": None,
            "source": "groq",
            "description": "Contract violated.",
            "suggestion": "Validate input.",
        },
        "# ````\npass",
    )
    assert "Unlocated" in body and "Unconfirmed" in body
    assert "[High]" in body and "not a test result" in body and "`````" in body
