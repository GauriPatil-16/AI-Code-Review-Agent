"""PR source loading for extensionless scripts and omission diagnostics."""

import base64

import httpx
import pytest

from app.services import workflow_service
from app.services.github_service import fetch_pull_request
from app.services.groq_service import ServiceError


@pytest.fixture
def pr_source(monkeypatch):
    state = {
        "filename": "Add banking functionality",
        "content": b"balance = 5000\n\ndef deposit(amount):\n    return balance - amount\n",
        "status": "added",
        "patch": "+def deposit(amount):",
        "empty_pr": False,
        "reads": [],
    }

    async def get(self, url, **kwargs):
        request = httpx.Request("GET", "https://api.github.com" + url)
        if url.endswith("/pulls/1"):
            body = {"title": "Banking", "head": {"sha": "a" * 40}, "changed_files": 1}
        elif url.endswith("/files"):
            body = (
                []
                if state["empty_pr"]
                else [
                    {
                        "filename": state["filename"],
                        "status": state["status"],
                        "patch": state["patch"],
                        "changes": 4,
                    }
                ]
            )
        elif "/contents/" in url and not url.endswith("CONTRIBUTING.md"):
            state["reads"].append((url, kwargs.get("params")))
            body = {
                "encoding": "base64",
                "size": len(state["content"]),
                "content": base64.b64encode(state["content"]).decode(),
            }
        else:
            return httpx.Response(404, request=request)
        return httpx.Response(200, json=body, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    return state


@pytest.mark.asyncio
async def test_extensionless_python_is_read_at_exact_commit(pr_source):
    result = await fetch_pull_request("https://github.com/acme/repo/pull/1")
    file = result["files"][0]
    assert file["path"] == "Add banking functionality"
    assert file["language"] == "python"
    assert file["code"] == pr_source["content"].decode()
    assert pr_source["reads"] == [
        ("/repos/acme/repo/contents/Add%20banking%20functionality", {"ref": "a" * 40})
    ]


@pytest.mark.asyncio
async def test_extensionless_text_with_no_clear_language_is_other(pr_source):
    pr_source["content"] = b"Banking requirements:\nDeposits increase the balance.\n"
    result = await fetch_pull_request("https://github.com/acme/repo/pull/1")
    assert result["files"][0]["language"] == "other"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "content, reason",
    [
        (b"\x00binary", "empty or binary content"),
        (b"\xff\xfe", "full source unavailable"),
        (b"   \n", "empty or binary content"),
    ],
)
async def test_extensionless_nontext_is_rejected_with_reason(
    pr_source, content, reason
):
    pr_source["content"] = content
    with pytest.raises(ServiceError) as error:
        await fetch_pull_request("https://github.com/acme/repo/pull/1")
    assert pr_source["filename"] in str(error.value)
    assert reason in str(error.value)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "changes, reason",
    [
        ({"filename": ".env"}, "unsupported file type"),
        ({"filename": "logo.png"}, "unsupported file type"),
        ({"status": "removed"}, "deleted in this PR"),
        ({"patch": None}, "missing text patch"),
    ],
)
async def test_omitted_file_reason_is_visible_without_reading_source(
    pr_source, changes, reason
):
    pr_source.update(changes)
    with pytest.raises(ServiceError, match=reason):
        await fetch_pull_request("https://github.com/acme/repo/pull/1")
    assert not pr_source["reads"]


@pytest.mark.asyncio
async def test_empty_pr_has_specific_diagnostic(pr_source):
    pr_source["empty_pr"] = True
    with pytest.raises(ServiceError, match="no changed files"):
        await fetch_pull_request("https://github.com/acme/repo/pull/1")


@pytest.mark.asyncio
async def test_failed_file_stage_records_omissions(client, pr_source):
    pr_source["filename"] = "logo.png"
    run_id = workflow_service.create_run("github")
    token = workflow_service.current_run.set(run_id)
    try:
        with pytest.raises(ServiceError, match="logo.png"):
            await fetch_pull_request("https://github.com/acme/repo/pull/1")
    finally:
        workflow_service.current_run.reset(token)
    snapshot = workflow_service.snapshot(run_id)
    stage = next(stage for stage in snapshot["stages"] if stage["key"] == "files")
    assert stage["status"] == "Failed"
    assert "unsupported file type" in stage["detail"]
    assert snapshot["metrics"]["files_read"] == 0
    assert snapshot["metrics"]["file_warnings"]
