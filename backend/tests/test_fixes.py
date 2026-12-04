import asyncio
import hashlib
import time
from unittest.mock import AsyncMock
from urllib.parse import unquote

import aiosqlite
import httpx
import pytest
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command

from app.agents.fix_agent import build_fix_graph
from app.core.config import get_settings
from app.database.db import SessionLocal, engine
from app.database.models import Review, ReviewSource
from app.schemas.schemas import Finding, FixPlan, FixVerification
from app.services import fix_service, fix_validation
from app.services.github_fix_service import GitHubFixClient, safe_path
from app.services.groq_service import GroqService, ServiceError

ORIGINAL = "def divide(a, b):\n    return a / b\n"
CORRECTED = 'def divide(a, b):\n    if b == 0:\n        raise ValueError("zero divisor")\n    return a / b\n'
SOURCE = {"repository": "acme/repo", "branch": "feature", "sha": "a" * 40}
ISSUE = {
    "title": "Zero divisor",
    "severity": "high",
    "category": "bug",
    "source": "groq",
    "description": "The contract requires rejecting zero divisors with ValueError.",
    "suggestion": "Validate the divisor.",
    "file": "main.py",
    "line": 2,
}


@pytest.fixture
def setup_fix(client, monkeypatch):
    monkeypatch.setattr(
        get_settings(), "github_token", "mock-token-not-a-real-credential"
    )
    plan = FixPlan(
        files=[
            {
                "path": "main.py",
                "code": CORRECTED,
                "issue_ids": [0],
                "explanation": "Reject a zero divisor before division.",
            }
        ],
        skipped_issues=[],
    )
    generate = AsyncMock(return_value=plan)
    verify = AsyncMock(
        return_value=FixVerification(
            issues=[
                {
                    "issue_id": 0,
                    "verdict": "fixed",
                    "evidence": "A zero divisor now raises ValueError before division.",
                }
            ],
            behavior_preserved=True,
            unintended_changes=[],
        )
    )
    monkeypatch.setattr(GroqService, "generate_fixes", generate)
    monkeypatch.setattr(GroqService, "verify_fixes", verify)
    monkeypatch.setattr(fix_validation, "scan_code", AsyncMock(return_value=([], [])))
    monkeypatch.setattr(
        fix_validation,
        "repository_tests",
        AsyncMock(
            return_value=[
                {
                    "name": "Existing tests",
                    "status": "skipped",
                    "detail": "No sandbox is available in this mocked test.",
                }
            ]
        ),
    )
    with SessionLocal() as session:
        review = Review(
            title="Divide contract",
            language="python",
            review_type="github",
            source_reference="https://github.com/acme/repo/pull/1",
            original_code=ORIGINAL,
            improved_code="",
            summary="Validate zero.",
            findings=[ISSUE],
            warnings=[],
            context_sources=[],
        )
        session.add(review)
        session.flush()
        session.add(
            ReviewSource(
                review_id=review.id,
                snapshot={
                    "files": [
                        {"path": "main.py", "code": ORIGINAL, "language": "python"}
                    ],
                    "source": SOURCE,
                    "context": [],
                    "documents": [],
                },
            )
        )
        session.commit()
        review_id = review.id
    return {
        "client": client,
        "review_id": review_id,
        "generate": generate,
        "verify": verify,
    }


@pytest.fixture
def github(monkeypatch):
    state = {
        "calls": [],
        "refs": {},
        "prs": [],
        "source_sha": SOURCE["sha"],
        "push": True,
        "lost_pr_response": False,
        "fail_commit_once": False,
        "protected": False,
        "default_branch": "main",
        "tree_files": [],
        "original_files": [{"path": "main.py", "mode": "100644", "content": ORIGINAL}],
        "lost_update_response": False,
        "concurrent_update": False,
        "base_sha": "f" * 40,
        "base_branch": "main",
        "merged": False,
        "mergeable": True,
        "merge_state": "clean",
        "merge_allowed": True,
        "lost_merge_response": False,
        "unknown_merge_response": False,
        "reject_merge": False,
    }

    async def request(self, method, path, *, optional=False, **kwargs):
        state["calls"].append((method, path, kwargs))
        if method == "GET" and path == "/user":
            return {"login": "reviewer", "id": 123, "email": None}
        if method == "GET" and path == self.prefix:
            return {
                "permissions": {"push": state["push"]},
                "default_branch": state["default_branch"],
                "allow_merge_commit": state["merge_allowed"],
            }
        if method == "GET" and "/branches/" in path:
            return {"protected": state["protected"]}
        if method == "GET" and path == "/repos/acme/repo/pulls/1":
            return {
                "state": "closed" if state["merged"] else "open",
                "merged": state["merged"],
                "merge_commit_sha": "9" * 40 if state["merged"] else None,
                "mergeable": state["mergeable"],
                "mergeable_state": state["merge_state"],
                "head": {
                    "repo": {"full_name": "acme/repo"},
                    "ref": "feature",
                    "sha": state["source_sha"],
                },
                "base": {
                    "repo": {"full_name": "acme/repo"},
                    "ref": state["base_branch"],
                    "sha": "9" * 40 if state["merged"] else state["base_sha"],
                },
            }
        if "/git/ref/heads/" in path and method == "GET":
            branch = unquote(path.split("/git/ref/heads/")[1])
            sha = (
                state["source_sha"]
                if branch == "feature"
                else state["refs"].get(branch)
            )
            if sha is None and optional:
                return None
            if sha is None:
                raise ServiceError("Inaccessible branch", 409)
            return {"object": {"sha": sha}}
        if method == "GET" and "/git/trees/" in path:
            contents = {f["path"]: f for f in state["original_files"]}
            if path.endswith("b" * 40):
                contents.update({f["path"]: f for f in state["tree_files"]})
            return {
                "tree": [
                    {
                        "path": f["path"],
                        "type": "blob",
                        "mode": f["mode"],
                        "sha": hashlib.sha1(
                            b"blob "
                            + str(len(f["content"].encode())).encode()
                            + b"\0"
                            + f["content"].encode()
                        ).hexdigest(),
                    }
                    for f in contents.values()
                ]
            }
        if method == "GET" and path.endswith("/pulls"):
            return list(state["prs"])
        if method == "GET" and "/git/commits/" in path:
            if path.endswith("9" * 40):
                return {
                    "parents": [
                        {"sha": state.get("merge_parent_base", state["base_sha"])},
                        {"sha": "c" * 40},
                    ]
                }
            if path.endswith("c" * 40):
                return {"tree": {"sha": "b" * 40}, "parents": [{"sha": SOURCE["sha"]}]}
            return {"tree": {"sha": "d" * 40}}
        body = kwargs.get("json", {})
        if method == "PUT" and path == "/repos/acme/repo/pulls/1/merge":
            assert body["sha"] == state["source_sha"] == "c" * 40
            assert body["merge_method"] == "merge"
            if state["reject_merge"]:
                raise ServiceError("GitHub merge blocked by repository rules", 409)
            if state["unknown_merge_response"]:
                raise ServiceError("GitHub merge outcome unknown", 502)
            state["merged"] = True
            state["merge_parent_base"] = state["base_sha"]
            if state["lost_merge_response"]:
                raise ServiceError("Lost response after merge", 502)
            return {"merged": True, "sha": "9" * 40}
        if method == "POST" and path.endswith("/git/refs"):
            state["refs"][body["ref"].removeprefix("refs/heads/")] = body["sha"]
            return {"ref": body["ref"]}
        if method == "POST" and path.endswith("/git/trees"):
            state["tree_files"] = body["tree"]
            return {"sha": "b" * 40}
        if method == "POST" and path.endswith("/git/commits"):
            if state["fail_commit_once"]:
                state["fail_commit_once"] = False
                raise ServiceError("Simulated lost commit response", 502)
            return {"sha": "c" * 40}
        if method == "PATCH" and "/git/refs/heads/" in path:
            if path.endswith("/feature"):
                if state["concurrent_update"]:
                    state["source_sha"] = "e" * 40
                    raise ServiceError(
                        "Concurrent branch update; non-fast-forward rejected", 409
                    )
                state["source_sha"] = body["sha"]
                if state["lost_update_response"]:
                    state["lost_update_response"] = False
                    raise ServiceError("Lost update response", 502)
            state["refs"][unquote(path.split("/git/refs/heads/")[1])] = body["sha"]
            return {"object": {"sha": body["sha"]}}
        if method == "POST" and path.endswith("/pulls"):
            pr = {
                "html_url": "https://github.com/acme/repo/pull/2",
                "body": body["body"],
                "head": {
                    "ref": body["head"],
                    "repo": {"full_name": self.source["repository"]},
                },
            }
            state["prs"].append(pr)
            if state["lost_pr_response"]:
                raise ServiceError(
                    "Simulated connection lost after GitHub accepted PR", 502
                )
            return pr
        raise AssertionError(f"Unmocked GitHub operation: {method} {path}")

    monkeypatch.setattr(GitHubFixClient, "request", request)
    return state


def prepare(setup):
    response = setup["client"].post(f"/api/reviews/{setup['review_id']}/fix")
    assert response.status_code == 202, response.text
    workflow_id = response.json()["id"]
    asyncio.run(fix_service.process_one())
    return setup["client"].get(f"/api/fixes/{workflow_id}").json()


def decision(setup, workflow, choice="approve", digest=None):
    return setup["client"].post(
        f"/api/fixes/{workflow['id']}/decision",
        json={"decision": choice, "proposal_hash": digest or workflow["proposal_hash"]},
    )


def writes(github):
    return [c for c in github["calls"] if c[0] != "GET"]


def test_generate_validate_diff_interrupt_and_preserve_source(setup_fix, github):
    workflow = prepare(setup_fix)
    assert workflow["status"] == "Awaiting Approval", workflow
    assert workflow["proposal"]["valid"]
    file = workflow["proposal"]["files"][0]
    assert file["original"] == ORIGINAL and file["corrected"] == CORRECTED
    assert "@@" in file["diff"] and "+    if b == 0:" in file["diff"]
    assert file["added"] == 2
    assert not writes(github)
    with SessionLocal() as session:
        assert (
            session.get(ReviewSource, setup_fix["review_id"]).snapshot["files"][0][
                "code"
            ]
            == ORIGINAL
        )
    assert any(
        v["name"] == "Existing tests" and v["status"] == "skipped"
        for v in workflow["proposal"]["validation"]
    )


def test_approved_workflow_resumes_and_creates_one_branch_commit_pr(setup_fix, github):
    workflow = prepare(setup_fix)
    assert decision(setup_fix, workflow).status_code == 200
    assert not writes(github)
    asyncio.run(fix_service.process_one())
    done = setup_fix["client"].get(f"/api/fixes/{workflow['id']}").json()
    assert done["status"] == "Pull Request Created", done
    assert done["pr_url"] == "https://github.com/acme/repo/pull/2"
    assert done["branch"].startswith("ai-fix/review-")
    assert (
        "feature" not in github["refs"]
        and "main" not in github["refs"]
        and "master" not in github["refs"]
    )
    pr_write = next(c for c in writes(github) if c[1].endswith("/pulls"))
    assert pr_write[2]["json"]["base"] == "feature"
    assert "skipped" in pr_write[2]["json"]["body"]
    assert decision(setup_fix, workflow).status_code == 200
    assert asyncio.run(fix_service.process_one()) is False
    assert sum(c[1].endswith("/git/commits") for c in writes(github)) == 1
    assert sum(c[1].endswith("/pulls") for c in writes(github)) == 1


def test_rejection_discards_and_never_writes(setup_fix, github):
    workflow = prepare(setup_fix)
    assert decision(setup_fix, workflow, "reject").status_code == 200
    asyncio.run(fix_service.process_one())
    row = fix_service.get_workflow(workflow["id"])
    assert (
        row.status == "Rejected"
        and row.finished
        and row.proposal == {"discarded": True}
    )
    assert not writes(github)

    async def checkpoint():
        async with AsyncSqliteSaver.from_conn_string(engine.url.database) as saver:
            return await saver.aget_tuple(
                {"configurable": {"thread_id": "fix-" + workflow["id"]}}
            )

    assert asyncio.run(checkpoint()) is None


def test_no_approval_no_github_writes_even_with_direct_resume(setup_fix, github):
    workflow = prepare(setup_fix)

    async def bypass():
        async with AsyncSqliteSaver.from_conn_string(engine.url.database) as saver:
            graph = build_fix_graph(saver)
            await graph.ainvoke(
                Command(
                    resume={
                        "decision": "approve",
                        "proposal_hash": workflow["proposal_hash"],
                    }
                ),
                {
                    "configurable": {
                        "thread_id": "fix-" + workflow["id"],
                        "lease_owner": "not-an-owner",
                    }
                },
            )

    with pytest.raises(ServiceError):
        asyncio.run(bypass())
    assert not writes(github)


def test_modified_proposal_cannot_be_approved(setup_fix, github):
    workflow = prepare(setup_fix)
    proposal = workflow["proposal"]
    proposal["files"][0]["corrected"] = "print('tampered')\n"
    fix_service.update_workflow(workflow["id"], proposal=proposal)
    assert decision(setup_fix, workflow).status_code == 409
    assert not writes(github)


def test_modification_after_approval_blocks_writes(setup_fix, github):
    workflow = prepare(setup_fix)
    assert decision(setup_fix, workflow).status_code == 200
    proposal = workflow["proposal"]
    proposal["source"]["sha"] = "f" * 40
    fix_service.update_workflow(workflow["id"], proposal=proposal)
    asyncio.run(fix_service.process_one())
    assert fix_service.get_workflow(workflow["id"]).status == "Failed"
    assert not writes(github)


def test_source_changed_requires_fresh_review(setup_fix, github):
    workflow = prepare(setup_fix)
    github["source_sha"] = "f" * 40
    response = decision(setup_fix, workflow)
    assert response.status_code == 409 and "new review" in response.json()["detail"]
    assert fix_service.get_workflow(workflow["id"]).decision is None
    assert not writes(github)


def test_source_moved_after_approval_blocks_publication(setup_fix, github):
    workflow = prepare(setup_fix)
    assert decision(setup_fix, workflow).status_code == 200
    github["source_sha"] = "f" * 40
    asyncio.run(fix_service.process_one())
    assert fix_service.get_workflow(workflow["id"]).status == "Failed"
    assert not writes(github)


def test_permission_failure_and_missing_token(setup_fix, github, monkeypatch):
    workflow = prepare(setup_fix)
    github["push"] = False
    assert decision(setup_fix, workflow).status_code == 403
    monkeypatch.setattr(get_settings(), "github_token", "")
    assert decision(setup_fix, workflow).status_code == 503
    assert not writes(github)


def test_lost_pr_response_is_recovered_without_duplicate(setup_fix, github):
    workflow = prepare(setup_fix)
    github["lost_pr_response"] = True
    assert decision(setup_fix, workflow).status_code == 200
    asyncio.run(fix_service.process_one())
    assert fix_service.get_workflow(workflow["id"]).status == "Pull Request Created"
    assert len(github["prs"]) == 1


def test_invalid_python_is_retried_with_feedback_and_blocked(setup_fix, github):
    setup_fix["generate"].return_value = FixPlan(
        files=[
            {
                "path": "main.py",
                "code": "def broken(:\n",
                "issue_ids": [0],
                "explanation": "Invalid proposal",
            }
        ],
        skipped_issues=[],
    )
    workflow = prepare(setup_fix)
    assert workflow["status"] == "Failed"
    assert setup_fix["generate"].await_count == 2
    assert setup_fix["generate"].call_args.args[0]["validation_feedback"]
    assert any(v["status"] == "failed" for v in workflow["proposal"]["validation"])
    assert setup_fix["verify"].await_count == 0 and not writes(github)


@pytest.mark.parametrize("verdict", ["uncertain", "unsupported", "remaining"])
def test_uncertain_or_unsupported_fixes_are_not_approvable(setup_fix, github, verdict):
    setup_fix["verify"].return_value = FixVerification(
        issues=[
            {
                "issue_id": 0,
                "verdict": verdict,
                "evidence": "Cannot confirm the original issue.",
            }
        ],
        behavior_preserved=True,
        unintended_changes=[],
    )
    workflow = prepare(setup_fix)
    assert workflow["status"] == "Failed" and not workflow["proposal"]["valid"]
    assert not writes(github)


def test_business_logic_regression_blocks_fix(setup_fix, github):
    setup_fix["verify"].return_value = FixVerification(
        issues=[{"issue_id": 0, "verdict": "fixed", "evidence": "Guard exists."}],
        behavior_preserved=False,
        unintended_changes=["Valid input behavior changed."],
    )
    workflow = prepare(setup_fix)
    assert workflow["status"] == "Failed"
    assert any("behavior" in e for e in workflow["proposal"]["errors"])
    assert not writes(github)


def test_new_static_finding_blocks_fix(setup_fix, github, monkeypatch):
    async def scan(code, language, path):
        if code == ORIGINAL:
            return [], []
        return [
            Finding(**{**ISSUE, "title": "F821: Undefined name", "source": "ruff"})
        ], ["Semgrep unavailable; security scan skipped."]

    monkeypatch.setattr(fix_validation, "scan_code", scan)
    workflow = prepare(setup_fix)
    assert workflow["status"] == "Failed"
    assert any("new findings" in e for e in workflow["proposal"]["errors"])
    check = next(
        c
        for c in workflow["proposal"]["validation"]
        if c["name"] == "main.py: static analysis"
    )
    assert (
        check["status"] == "failed"
        and "main.py:2: F821: Undefined name" in check["detail"]
    )
    assert "Semgrep unavailable" in check["detail"]
    feedback = setup_fix["generate"].call_args_list[1].args[0]
    assert any(
        "F821: Undefined name" in error for error in feedback["validation_feedback"]
    )
    assert any(
        "F821: Undefined name" in check["detail"] for check in feedback["failed_checks"]
    )
    assert not writes(github)


@pytest.mark.asyncio
async def test_literal_comparison_repair_passes_real_ruff_without_changing_branches(
    monkeypatch,
):
    import ast
    import shutil

    from app.services.analysis_service import scan_code

    if not shutil.which("ruff"):
        pytest.skip("Ruff unavailable on PATH")
    original = 'if 1 = 3:\n    print("three")\nelse:\n    ptint("one")\n'
    unresolved = 'condition = (1 == 3)\nif condition:\n    print("three")\nelse:\n    print("one")\n'
    corrected = 'condition = False\nif condition:\n    print("three")\nelse:\n    print("one")\n'
    snapshot = {
        "files": [{"path": "main.py", "language": "python", "code": original}],
        "source": None,
    }
    monkeypatch.setattr(fix_validation, "scan_code", scan_code)
    verify = AsyncMock(
        return_value=FixVerification(
            issues=[
                {
                    "issue_id": 0,
                    "verdict": "fixed",
                    "evidence": "Syntax and misspelled print repaired; constant false branch retained.",
                }
            ],
            behavior_preserved=True,
            unintended_changes=[],
        )
    )
    monkeypatch.setattr(GroqService, "verify_fixes", verify)

    def plan(code):
        return FixPlan(
            files=[
                {
                    "path": "main.py",
                    "code": code,
                    "issue_ids": [0],
                    "explanation": "Fix syntax and preserve the false condition.",
                }
            ],
            skipped_issues=[],
        )

    failed = await fix_validation.validate_plan(snapshot, [ISSUE], plan(unresolved))
    assert not failed["valid"] and any("PLR0133" in error for error in failed["errors"])
    verify.assert_not_awaited()
    proposal = await fix_validation.validate_plan(snapshot, [ISSUE], plan(corrected))
    assert proposal["valid"] and not proposal["errors"]
    verify.assert_awaited_once()
    tree = ast.parse(corrected)
    assert tree.body[0].value.value is False
    assert [
        node.value.args[0].value
        for node in (tree.body[1].body[0], tree.body[1].orelse[0])
    ] == ["three", "one"]
    assert any(
        check["name"] == "Existing tests" and check["status"] == "skipped"
        for check in proposal["validation"]
    )


def test_invalid_python_branch_preservation_ignores_strings_and_comments():
    original = '"""\nif documentation:\nelse:\n"""\n# if comment:\nif 1 = 3:\n    print("three")\nelse:\n    ptint("one")\n'
    corrected = original.replace(
        "if 1 = 3:", "condition = False\nif condition:"
    ).replace("ptint", "print")
    assert fix_validation.python_structure_errors(original, corrected) == []
    errors = fix_validation.python_structure_errors(original, 'print("one")\n')
    assert (
        len(errors) == 2
        and any("if block" in error for error in errors)
        and any("else block" in error for error in errors)
    )


def test_old_ai_approved_flattened_proposal_cannot_be_approved_or_published(
    setup_fix, github
):
    workflow = prepare(setup_fix)
    with SessionLocal() as session:
        row = session.get(fix_service.FixWorkflow, workflow["id"])
        proposal = dict(row.proposal)
        proposal["files"] = [
            dict(
                proposal["files"][0],
                original='if 1 = 3:\n    print("three")\nelse:\n    ptint("one")\n',
                corrected='print("one")\n',
            )
        ]
        row.proposal = proposal
        row.proposal_hash = fix_service.proposal_hash(proposal)
        digest = row.proposal_hash
        session.commit()
    response = setup_fix["client"].post(
        f"/api/fixes/{workflow['id']}/decision",
        json={
            "decision": "approve",
            "proposal_hash": digest,
            "publish_mode": "update_branch",
        },
    )
    assert (
        response.status_code == 409
        and "block(s) were removed" in response.json()["detail"]
    )
    with SessionLocal() as session:
        row = session.get(fix_service.FixWorkflow, workflow["id"])
        row.decision, row.status, row.approved_hash = "approve", "Approved", digest
        session.commit()
    with pytest.raises(ServiceError, match="block\\(s\\) were removed"):
        fix_service.assert_approved(workflow["id"])
    assert not writes(github)


@pytest.mark.parametrize(
    "path",
    [
        "../outside.py",
        "/tmp/outside.py",
        "C:/outside.py",
        "a/../../outside.py",
        "a\\outside.py",
        ".github/workflows/build.yml",
        ".env",
        "a//bad.py",
    ],
)
def test_unsafe_paths_rejected(path):
    with pytest.raises(ServiceError):
        safe_path(path)


def test_path_traversal_from_llm_never_reaches_github(setup_fix, github):
    setup_fix["generate"].return_value = FixPlan(
        files=[
            {
                "path": "../outside.py",
                "code": CORRECTED,
                "issue_ids": [0],
                "explanation": "Bad path",
            }
        ],
        skipped_issues=[],
    )
    workflow = prepare(setup_fix)
    assert workflow["status"] == "Failed" and not writes(github)


def test_duplicate_start_is_one_durable_job(setup_fix):
    a = setup_fix["client"].post(f"/api/reviews/{setup_fix['review_id']}/fix").json()
    b = setup_fix["client"].post(f"/api/reviews/{setup_fix['review_id']}/fix").json()
    assert a["id"] == b["id"]
    claim = fix_service.claim_job()
    assert claim and fix_service.claim_job() is None


def test_cross_origin_approval_is_denied(setup_fix, github):
    workflow = prepare(setup_fix)
    response = setup_fix["client"].post(
        f"/api/fixes/{workflow['id']}/decision",
        headers={"Origin": "https://untrusted.example"},
        json={"decision": "approve", "proposal_hash": workflow["proposal_hash"]},
    )
    assert response.status_code == 403 and not writes(github)


def test_pasted_code_can_be_fixed_but_cannot_create_a_pr(setup_fix, github):
    with SessionLocal() as session:
        row = session.get(ReviewSource, setup_fix["review_id"])
        row.snapshot = {**row.snapshot, "source": None}
        session.commit()
    workflow = prepare(setup_fix)
    assert workflow["status"] == "Awaiting Approval"
    assert decision(setup_fix, workflow).status_code == 422
    assert not writes(github)


def test_multiple_files_and_issues_are_proposed_together(setup_fix):
    with SessionLocal() as session:
        source = session.get(ReviewSource, setup_fix["review_id"])
        source.snapshot = {
            **source.snapshot,
            "files": source.snapshot["files"]
            + [{"path": "other.py", "code": ORIGINAL, "language": "python"}],
        }
        review = session.get(Review, setup_fix["review_id"])
        review.findings = [ISSUE, {**ISSUE, "file": "other.py"}]
        session.commit()
    setup_fix["generate"].return_value = FixPlan(
        files=[
            {
                "path": path,
                "code": CORRECTED,
                "issue_ids": [i],
                "explanation": "Guard zero.",
            }
            for i, path in enumerate(["main.py", "other.py"])
        ],
        skipped_issues=[],
    )
    setup_fix["verify"].return_value = FixVerification(
        issues=[
            {"issue_id": i, "verdict": "fixed", "evidence": "Guard verified."}
            for i in range(2)
        ],
        behavior_preserved=True,
        unintended_changes=[],
    )
    workflow = prepare(setup_fix)
    assert workflow["status"] == "Awaiting Approval"
    assert (
        len(workflow["proposal"]["files"]) == 2
        and len(workflow["proposal"]["addressed_issues"]) == 2
    )


def test_unlocated_finding_is_not_automatically_fixed(setup_fix):
    with SessionLocal() as session:
        row = session.get(Review, setup_fix["review_id"])
        row.findings = [{**ISSUE, "line": None}]
        session.commit()
    assert prepare(setup_fix)["status"] == "Failed"


@pytest.mark.parametrize("source", [None, SOURCE])
def test_repository_tests_are_skipped_without_executing_code(monkeypatch, source):
    command = AsyncMock(side_effect=AssertionError("Repository code must not run"))
    fetch = AsyncMock(side_effect=AssertionError("No test snapshot is needed"))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", command)
    monkeypatch.setattr(GitHubFixClient, "validation_snapshot", fetch)
    checks = asyncio.run(
        fix_validation.repository_tests({"source": source}, [{"language": "python"}])
    )
    assert checks[0]["status"] == "skipped"
    if source is None:
        assert "no repository test suite" in checks[0]["detail"]
    else:
        assert "disabled" in checks[0]["detail"]
    command.assert_not_awaited()
    fetch.assert_not_awaited()


def test_expired_worker_lease_can_be_recovered(setup_fix):
    row = fix_service.enqueue_fix(setup_fix["review_id"])
    first = fix_service.claim_job()
    assert first and fix_service.claim_job() is None
    fix_service.update_workflow(row.id, lease_until=time.time() - 1)
    second = fix_service.claim_job()
    assert second and first[1] != second[1]


def test_history_and_original_review_remain_available(setup_fix):
    workflow = prepare(setup_fix)
    assert workflow["status"] == "Awaiting Approval"
    detail = setup_fix["client"].get(f"/api/reviews/{setup_fix['review_id']}")
    assert detail.status_code == 200 and detail.json()["original_code"] == ORIGINAL
    assert len(setup_fix["client"].get("/api/reviews").json()) == 1


def test_new_reviews_automatically_queue_fixes(client, mock_review):
    response = client.post(
        "/api/review/code", json={"code": ORIGINAL, "language": "python"}
    )
    assert response.status_code == 200
    workflow = client.get(f"/api/reviews/{response.json()['id']}/fix").json()
    assert workflow["status"] == "Analyzing"


def test_invalid_first_fix_is_regenerated_and_then_validated(setup_fix):
    valid = setup_fix["generate"].return_value
    invalid = FixPlan(
        files=[
            {
                "path": "main.py",
                "code": "def broken(:\n",
                "issue_ids": [0],
                "explanation": "Bad syntax",
            }
        ],
        skipped_issues=[],
    )
    setup_fix["generate"].side_effect = [invalid, valid]
    workflow = prepare(setup_fix)
    assert workflow["status"] == "Awaiting Approval"
    assert workflow["proposal"]["attempts"] == 2


def test_invalid_llm_json_has_a_bounded_schema_repair(monkeypatch):
    completion = AsyncMock(return_value="not JSON")
    monkeypatch.setattr(GroqService, "_complete", completion)
    with pytest.raises(ServiceError, match="schema repair"):
        asyncio.run(GroqService().generate_fixes({"files": []}))
    assert completion.await_count == 2


def test_failed_existing_tests_block_approval(setup_fix, monkeypatch):
    monkeypatch.setattr(
        fix_validation,
        "repository_tests",
        AsyncMock(
            return_value=[
                {
                    "name": "Baseline tests",
                    "status": "passed",
                    "detail": "Mocked baseline result",
                },
                {
                    "name": "Corrected tests",
                    "status": "failed",
                    "detail": "Mocked regression result",
                },
            ]
        ),
    )
    workflow = prepare(setup_fix)
    assert workflow["status"] == "Failed" and not workflow["proposal"]["valid"]


def test_removed_python_public_interface_blocks_fix_even_if_ai_approves(setup_fix):
    setup_fix["generate"].return_value = FixPlan(
        files=[
            {
                "path": "main.py",
                "code": "answer = 0\n",
                "issue_ids": [0],
                "explanation": "Remove division",
            }
        ],
        skipped_issues=[],
    )
    workflow = prepare(setup_fix)
    assert workflow["status"] == "Failed"
    assert any("interfaces" in e for e in workflow["proposal"]["errors"])


def test_failed_publication_resumes_same_branch_and_commit_payload(setup_fix, github):
    workflow = prepare(setup_fix)
    assert decision(setup_fix, workflow).status_code == 200
    github["fail_commit_once"] = True
    asyncio.run(fix_service.process_one())
    assert fix_service.get_workflow(workflow["id"]).status == "Failed"
    response = setup_fix["client"].post(f"/api/fixes/{workflow['id']}/retry")
    assert response.status_code == 202
    asyncio.run(fix_service.process_one())
    assert fix_service.get_workflow(workflow["id"]).status == "Pull Request Created"
    assert sum(c[1].endswith("/git/refs") for c in writes(github)) == 1
    commits = [c[2]["json"] for c in writes(github) if c[1].endswith("/git/commits")]
    assert len(commits) == 2 and commits[0] == commits[1]
    assert len(github["prs"]) == 1


def test_approval_can_recover_a_missing_checkpoint_without_regeneration(
    setup_fix, github
):
    workflow = prepare(setup_fix)

    async def remove_checkpoint():
        async with AsyncSqliteSaver.from_conn_string(engine.url.database) as saver:
            await saver.adelete_thread("fix-" + workflow["id"])

    asyncio.run(remove_checkpoint())
    assert decision(setup_fix, workflow).status_code == 200
    asyncio.run(fix_service.process_one())
    assert fix_service.get_workflow(workflow["id"]).status == "Pull Request Created"
    assert setup_fix["generate"].await_count == 1
    assert len(github["prs"]) == 1


def test_review_deletion_revokes_unused_approval(setup_fix, github):
    workflow = prepare(setup_fix)
    assert decision(setup_fix, workflow).status_code == 200
    assert (
        setup_fix["client"].delete(f"/api/reviews/{setup_fix['review_id']}").status_code
        == 204
    )
    asyncio.run(fix_service.process_one())
    assert not writes(github)


@pytest.mark.parametrize("status", [401, 403, 404, 409, 422, 500])
def test_github_error_responses_are_handled_without_exposing_provider_bodies(
    monkeypatch, status
):
    async def response(self, method, path, **kwargs):
        return httpx.Response(
            status,
            json={"message": "sensitive mock provider content"},
            request=httpx.Request(method, "https://api.github.com" + path),
        )

    monkeypatch.setattr(httpx.AsyncClient, "request", response)

    async def check():
        async with GitHubFixClient(SOURCE) as github:
            await github.request("GET", github.prefix)

    with pytest.raises(ServiceError) as captured:
        asyncio.run(check())
    assert "sensitive mock provider content" not in str(captured.value)


def test_checkpoint_lock_does_not_block_event_loop_during_status_write(setup_fix):
    from app.agents.fix_agent import generate

    row = fix_service.enqueue_fix(setup_fix["review_id"])

    async def check():
        locked = asyncio.Event()

        async def transient_checkpoint_write():
            async with aiosqlite.connect(engine.url.database) as connection:
                await connection.execute("BEGIN IMMEDIATE")
                await connection.execute(
                    "UPDATE fix_workflows SET status=status WHERE id=?", (row.id,)
                )
                locked.set()
                await asyncio.sleep(0.15)
                await connection.commit()

        task = asyncio.create_task(transient_checkpoint_write())
        await locked.wait()
        start = time.monotonic()
        result = await generate(
            {
                "workflow_id": row.id,
                "snapshot": {"files": [], "context": []},
                "findings": [ISSUE],
                "attempt": 0,
            }
        )
        await task
        assert result["attempt"] == 1
        assert time.monotonic() - start < 5

    asyncio.run(check())


def test_selected_file_groups_are_revalidated_before_exact_approval(setup_fix, github):
    with SessionLocal() as session:
        source = session.get(ReviewSource, setup_fix["review_id"])
        source.snapshot = {
            **source.snapshot,
            "files": source.snapshot["files"]
            + [{"path": "other.py", "code": ORIGINAL, "language": "python"}],
        }
        session.get(Review, setup_fix["review_id"]).findings = [
            ISSUE,
            {**ISSUE, "file": "other.py"},
        ]
        session.commit()
    setup_fix["generate"].return_value = FixPlan(
        files=[
            {
                "path": p,
                "code": CORRECTED,
                "issue_ids": [i],
                "explanation": "Guard the divisor.",
            }
            for i, p in enumerate(("main.py", "other.py"))
        ],
        skipped_issues=[],
    )
    setup_fix["verify"].side_effect = lambda payload: FixVerification(
        issues=[
            {
                "issue_id": issue["issue_id"],
                "verdict": "fixed",
                "evidence": "Guard is present.",
            }
            for issue in payload["issues"]
        ],
        behavior_preserved=True,
        unintended_changes=[],
    )
    original = prepare(setup_fix)
    response = setup_fix["client"].post(
        f"/api/fixes/{original['id']}/selection",
        json={"proposal_hash": original["proposal_hash"], "paths": ["main.py"]},
    )
    assert response.status_code == 200, response.text
    selected = response.json()
    assert selected["proposal_hash"] != original["proposal_hash"]
    assert selected["status"] == "Awaiting Approval" and selected["decision"] is None
    assert [f["path"] for f in selected["proposal"]["files"]] == ["main.py"]
    assert len(selected["proposal"]["remaining_issues"]) == 1 and not writes(github)
    assert decision(setup_fix, original).status_code == 409
    assert decision(setup_fix, selected).status_code == 200
    asyncio.run(fix_service.process_one())
    assert fix_service.get_workflow(original["id"]).status == "Pull Request Created"
    tree = next(c[2]["json"] for c in writes(github) if c[1].endswith("/git/trees"))
    assert [f["path"] for f in tree["tree"]] == ["main.py"]


@pytest.mark.parametrize(
    "paths", [[], ["main.py", "main.py"], ["unknown.py"], ["../bad.py"]]
)
def test_invalid_fix_selection_cannot_change_proposal(setup_fix, github, paths):
    workflow = prepare(setup_fix)
    response = setup_fix["client"].post(
        f"/api/fixes/{workflow['id']}/selection",
        json={"proposal_hash": workflow["proposal_hash"], "paths": paths},
    )
    assert response.status_code == 422
    assert (
        fix_service.get_workflow(workflow["id"]).proposal_hash
        == workflow["proposal_hash"]
    )
    assert not writes(github)


def test_selection_is_blocked_after_approval_and_when_stale(setup_fix, github):
    workflow = prepare(setup_fix)
    url = f"/api/fixes/{workflow['id']}/selection"
    assert (
        setup_fix["client"]
        .post(url, json={"proposal_hash": "f" * 64, "paths": ["main.py"]})
        .status_code
        == 409
    )
    assert decision(setup_fix, workflow).status_code == 200
    assert (
        setup_fix["client"]
        .post(
            url, json={"proposal_hash": workflow["proposal_hash"], "paths": ["main.py"]}
        )
        .status_code
        == 409
    )
    assert not writes(github)


def test_reduced_selection_validation_failure_preserves_original(
    setup_fix, monkeypatch
):
    workflow = prepare(setup_fix)
    monkeypatch.setattr(
        fix_validation,
        "validate_plan",
        AsyncMock(return_value={"valid": False, "errors": ["Regression detected"]}),
    )
    response = setup_fix["client"].post(
        f"/api/fixes/{workflow['id']}/selection",
        json={"proposal_hash": workflow["proposal_hash"], "paths": ["main.py"]},
    )
    assert response.status_code == 422 and "Regression" in response.json()["detail"]
    assert (
        fix_service.get_workflow(workflow["id"]).proposal_hash
        == workflow["proposal_hash"]
    )


def test_fix_graph_reports_generation_validation_and_approval_events(setup_fix):
    from app.database.models import WorkflowRun
    from app.services.workflow_service import snapshot

    with SessionLocal() as session:
        session.add(
            WorkflowRun(
                id=setup_fix["review_id"],
                mode="github",
                status="Completed",
                started_at=time.time(),
            )
        )
        session.commit()
    workflow = prepare(setup_fix)
    stages = {s["key"]: s for s in snapshot(setup_fix["review_id"])["stages"]}
    assert (
        stages["fixes"]["status"] == stages["fix_validation"]["status"] == "Completed"
    )
    assert stages["approval"]["status"] == "Awaiting approval"
    assert workflow["status"] == "Awaiting Approval"


def direct_decision(setup, workflow, choice="approve"):
    return setup["client"].post(
        f"/api/fixes/{workflow['id']}/decision",
        json={
            "decision": choice,
            "proposal_hash": workflow["proposal_hash"],
            "publish_mode": "update_branch",
        },
    )


def test_direct_update_commits_exact_files_to_existing_pr(setup_fix, github):
    from app.database.models import WorkflowRun
    from app.services.workflow_service import snapshot

    with SessionLocal() as session:
        session.add(
            WorkflowRun(
                id=setup_fix["review_id"],
                mode="github",
                status="Completed",
                started_at=time.time(),
            )
        )
        session.commit()
    workflow = prepare(setup_fix)
    assert direct_decision(setup_fix, workflow).status_code == 200
    asyncio.run(fix_service.process_one())
    row = fix_service.get_workflow(workflow["id"])
    assert row.status == "GitHub Updated", row.error
    assert row.publish_mode == "update_branch" and row.commit_sha == "c" * 40
    assert row.pr_url == "https://github.com/acme/repo/pull/1"
    assert github["source_sha"] == row.commit_sha
    assert github["tree_files"][0]["content"] == CORRECTED
    assert len(github["tree_files"]) == 1
    assert not any(c[1].endswith(("/pulls", "/git/refs")) for c in writes(github))
    patch = [c for c in writes(github) if c[0] == "PATCH"]
    assert len(patch) == 1 and patch[0][1].endswith("/heads/feature")
    assert patch[0][2]["json"] == {"sha": row.commit_sha, "force": False}
    commit = next(c[2]["json"] for c in writes(github) if c[1].endswith("/git/commits"))
    assert commit["parents"] == [SOURCE["sha"]]
    assert commit["message"].startswith(
        "fix: apply approved AI code review suggestions"
    )
    tree = next(c[2]["json"] for c in writes(github) if c[1].endswith("/git/trees"))
    assert tree["base_tree"] == "d" * 40  # Preserve all unmentioned files.
    count = len(writes(github))
    assert direct_decision(setup_fix, workflow).status_code == 200
    assert not asyncio.run(fix_service.process_one())
    assert len(writes(github)) == count
    stages = {s["key"]: s["status"] for s in snapshot(row.review_id)["stages"]}
    for key in (
        "verify_branch",
        "apply_changes",
        "create_commit",
        "verify_update",
        "update_complete",
    ):
        assert stages[key] == "Completed"


@pytest.mark.parametrize(
    "setting,value,status",
    [
        ("protected", True, 403),
        ("push", False, 403),
        ("default_branch", "feature", 409),
        ("source_sha", "e" * 40, 409),
    ],
)
def test_direct_update_refuses_unsafe_branch_before_approval(
    setup_fix, github, setting, value, status
):
    workflow = prepare(setup_fix)
    github[setting] = value
    response = direct_decision(setup_fix, workflow)
    assert response.status_code == status, response.text
    assert not writes(github)
    assert fix_service.get_workflow(workflow["id"]).decision is None


def test_direct_rejection_never_writes(setup_fix, github):
    workflow = prepare(setup_fix)
    assert direct_decision(setup_fix, workflow, "reject").status_code == 200
    asyncio.run(fix_service.process_one())
    assert fix_service.get_workflow(workflow["id"]).status == "Rejected"
    assert not writes(github)


@pytest.mark.parametrize("branch", ["main", "master"])
def test_direct_main_master_forbidden(setup_fix, github, branch):
    workflow = prepare(setup_fix)
    row = fix_service.get_workflow(workflow["id"])
    row.proposal["source"] = {**SOURCE, "branch": branch}
    digest = fix_service.proposal_hash(row.proposal)
    fix_service.update_workflow(row.id, proposal=row.proposal, proposal_hash=digest)
    response = direct_decision(setup_fix, {**workflow, "proposal_hash": digest})
    assert response.status_code == 409 and "forbidden" in response.text
    assert not writes(github)


def test_direct_changed_after_approval_and_concurrent_update(setup_fix, github):
    workflow = prepare(setup_fix)
    assert direct_decision(setup_fix, workflow).status_code == 200
    github["concurrent_update"] = True
    asyncio.run(fix_service.process_one())
    row = fix_service.get_workflow(workflow["id"])
    assert row.status == "Failed" and github["source_sha"] == "e" * 40
    assert not github["prs"]
    # A stale direct approval cannot be silently repurposed into a new PR.
    response = decision(setup_fix, workflow)
    assert response.status_code == 409


def test_lost_ref_response_reconciles_without_duplicate_commit(setup_fix, github):
    workflow = prepare(setup_fix)
    assert direct_decision(setup_fix, workflow).status_code == 200
    github["lost_update_response"] = True
    asyncio.run(fix_service.process_one())
    row = fix_service.get_workflow(workflow["id"])
    assert row.status == "Failed" and github["source_sha"] == row.commit_sha
    assert (
        decision(setup_fix, workflow).status_code == 409
    )  # No fallback after landed update.
    response = setup_fix["client"].post(f"/api/fixes/{row.id}/retry")
    assert response.status_code == 202, response.text
    asyncio.run(fix_service.process_one())
    assert fix_service.get_workflow(row.id).status == "GitHub Updated"
    assert len([c for c in writes(github) if c[1].endswith("/git/commits")]) == 1
    assert len([c for c in writes(github) if c[0] == "PATCH"]) == 1


def test_lost_commit_response_reuses_deterministic_commit(setup_fix, github):
    workflow = prepare(setup_fix)
    assert direct_decision(setup_fix, workflow).status_code == 200
    github["fail_commit_once"] = True
    asyncio.run(fix_service.process_one())
    row = fix_service.get_workflow(workflow["id"])
    assert row.status == "Failed" and github["source_sha"] == SOURCE["sha"]
    assert setup_fix["client"].post(f"/api/fixes/{row.id}/retry").status_code == 202
    asyncio.run(fix_service.process_one())
    assert fix_service.get_workflow(row.id).status == "GitHub Updated"
    commits = [c[2]["json"] for c in writes(github) if c[1].endswith("/git/commits")]
    assert len(commits) == 2 and commits[0] == commits[1]
    assert len([c for c in writes(github) if c[0] == "PATCH"]) == 1


def test_failed_direct_update_can_use_separately_approved_fix_pr(setup_fix, github):
    workflow = prepare(setup_fix)
    assert direct_decision(setup_fix, workflow).status_code == 200
    github["protected"] = True  # Rule changed after approval, before execution.
    asyncio.run(fix_service.process_one())
    row = fix_service.get_workflow(workflow["id"])
    assert row.status == "Failed" and not writes(github)
    assert decision(setup_fix, workflow).status_code == 200
    assert fix_service.get_workflow(row.id).publish_mode == "fix_pr"
    asyncio.run(fix_service.process_one())
    row = fix_service.get_workflow(row.id)
    assert row.status == "Pull Request Created", row.error
    assert github["source_sha"] == SOURCE["sha"]
    assert len(github["prs"]) == 1


def test_direct_manual_snippet_and_wrong_approval_mode_blocked(setup_fix, github):
    workflow = prepare(setup_fix)
    with SessionLocal() as session:
        review = session.get(Review, setup_fix["review_id"])
        review.review_type, review.source_reference = "code", None
        session.commit()
    assert direct_decision(setup_fix, workflow).status_code == 422
    assert not writes(github)


def test_direct_approval_mode_cannot_change_in_flight(setup_fix, github):
    workflow = prepare(setup_fix)
    assert direct_decision(setup_fix, workflow).status_code == 200
    assert decision(setup_fix, workflow).status_code == 409
    assert not writes(github)


def test_direct_multiple_files_preserves_unrelated_files(setup_fix, github):
    workflow = prepare(setup_fix)
    row = fix_service.get_workflow(workflow["id"])
    proposal = row.proposal
    proposal["files"].append({**proposal["files"][0], "path": "second.py"})
    github["original_files"].extend(
        [
            {"path": "second.py", "content": ORIGINAL, "mode": "100755"},
            {
                "path": "README.md",
                "content": "User documentation stays unchanged.\n",
                "mode": "100644",
            },
        ]
    )
    digest = fix_service.proposal_hash(proposal)
    fix_service.update_workflow(row.id, proposal=proposal, proposal_hash=digest)
    assert (
        direct_decision(setup_fix, {**workflow, "proposal_hash": digest}).status_code
        == 200
    )
    asyncio.run(fix_service.process_one())
    row = fix_service.get_workflow(row.id)
    assert row.status == "GitHub Updated", row.error
    assert {f["path"] for f in github["tree_files"]} == {"main.py", "second.py"}
    assert (
        next(f for f in github["tree_files"] if f["path"] == "second.py")["mode"]
        == "100755"
    )
    assert len([c for c in writes(github) if c[1].endswith("/git/commits")]) == 1


@pytest.mark.parametrize("status", [401, 403, 429])
def test_direct_api_credentials_and_rate_limit_errors(setup_fix, monkeypatch, status):
    workflow = prepare(setup_fix)

    async def response(self, method, path, **kwargs):
        return httpx.Response(
            status,
            json={"message": "secret provider details"},
            request=httpx.Request(method, "https://api.github.com" + path),
        )

    monkeypatch.setattr(httpx.AsyncClient, "request", response)
    result = direct_decision(setup_fix, workflow)
    assert result.status_code == (429 if status == 429 else 403)
    assert "secret provider details" not in result.text
    assert fix_service.get_workflow(workflow["id"]).decision is None


def test_direct_stale_sha_after_approval_does_not_write(setup_fix, github):
    workflow = prepare(setup_fix)
    assert direct_decision(setup_fix, workflow).status_code == 200
    github["source_sha"] = "f" * 40
    asyncio.run(fix_service.process_one())
    assert fix_service.get_workflow(workflow["id"]).status == "Failed"
    assert not writes(github)


def test_direct_tampered_commit_tree_is_never_attached(setup_fix, github, monkeypatch):
    workflow = prepare(setup_fix)
    assert direct_decision(setup_fix, workflow).status_code == 200
    original_request = GitHubFixClient.request

    async def altered(self, method, path, **kwargs):
        value = await original_request(self, method, path, **kwargs)
        if method == "GET" and path.endswith("/git/trees/" + "b" * 40):
            value["tree"].append(
                {
                    "path": "unapproved.py",
                    "sha": "f" * 40,
                    "type": "blob",
                    "mode": "100644",
                }
            )
        return value

    monkeypatch.setattr(GitHubFixClient, "request", altered)
    asyncio.run(fix_service.process_one())
    row = fix_service.get_workflow(workflow["id"])
    assert row.status == "Failed" and "unrelated" in row.error
    assert not any(c[0] == "PATCH" for c in github["calls"])
    assert github["source_sha"] == SOURCE["sha"]


def test_existing_fix_database_migrates_without_changing_old_approvals(
    tmp_path, monkeypatch
):
    from sqlalchemy import create_engine, text

    from app.database import db

    legacy = create_engine("sqlite:///" + (tmp_path / "legacy.db").as_posix())
    with legacy.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE fix_workflows (id VARCHAR PRIMARY KEY, decision VARCHAR, approved_hash VARCHAR)"
            )
        )
        connection.execute(
            text("INSERT INTO fix_workflows VALUES ('old', 'approve', 'saved-hash')")
        )
    monkeypatch.setattr(db, "engine", legacy)
    db.init_db()
    db.init_db()  # Safe on subsequent startups.
    with legacy.connect() as connection:
        assert connection.execute(
            text("SELECT decision, approved_hash, publish_mode FROM fix_workflows")
        ).one() == ("approve", "saved-hash", "fix_pr")
    legacy.dispose()


def merge_decision(setup, workflow, target=None):
    if target is None:
        preview = setup["client"].get(f"/api/fixes/{workflow['id']}/merge-preview")
        assert preview.status_code == 200, preview.text
        target = preview.json()["target"]
    return setup["client"].post(
        f"/api/fixes/{workflow['id']}/decision",
        json={
            "decision": "approve",
            "proposal_hash": workflow["proposal_hash"],
            "publish_mode": "update_and_merge",
            "merge_target": target,
        },
    )


def test_update_and_merge_existing_pr_only_after_joint_approval(setup_fix, github):
    workflow = prepare(setup_fix)
    preview = setup_fix["client"].get(f"/api/fixes/{workflow['id']}/merge-preview")
    assert preview.status_code == 200 and not writes(github)
    target = preview.json()["target"]
    assert target == {"repository": "acme/repo", "branch": "main", "sha": "f" * 40}
    assert merge_decision(setup_fix, workflow, target).status_code == 200
    assert not writes(github)
    asyncio.run(fix_service.process_one())
    row = fix_service.get_workflow(workflow["id"])
    assert row.status == "Pull Request Merged", row.error
    assert row.commit_sha == "c" * 40 and row.merge_commit_sha == "9" * 40
    assert row.merge_target == target and github["merged"]
    assert [c[0] for c in writes(github)] == ["POST", "POST", "PATCH", "PUT"]
    assert not any(c[1].endswith(("/pulls", "/git/refs")) for c in writes(github))
    count = len(writes(github))
    assert merge_decision(setup_fix, workflow, target).status_code == 200
    assert not asyncio.run(fix_service.process_one())
    assert len(writes(github)) == count


@pytest.mark.parametrize(
    "mode,target",
    [
        ("update_and_merge", None),
        (
            "update_branch",
            {"repository": "acme/repo", "branch": "main", "sha": "f" * 40},
        ),
    ],
)
def test_merge_authorization_requires_the_mode_and_target_together(
    setup_fix, github, mode, target
):
    workflow = prepare(setup_fix)
    response = setup_fix["client"].post(
        f"/api/fixes/{workflow['id']}/decision",
        json={
            "decision": "approve",
            "proposal_hash": workflow["proposal_hash"],
            "publish_mode": mode,
            "merge_target": target,
        },
    )
    assert response.status_code == 422
    assert not writes(github)


def test_merge_preview_target_change_requires_new_confirmation(setup_fix, github):
    workflow = prepare(setup_fix)
    target = (
        setup_fix["client"]
        .get(f"/api/fixes/{workflow['id']}/merge-preview")
        .json()["target"]
    )
    github["base_branch"] = "release"
    assert merge_decision(setup_fix, workflow, target).status_code == 409
    assert not writes(github)


@pytest.mark.parametrize(
    "setting,value", [("base_sha", "e" * 40), ("base_branch", "release")]
)
def test_merge_target_change_after_approval_blocks_all_writes(
    setup_fix, github, setting, value
):
    workflow = prepare(setup_fix)
    assert merge_decision(setup_fix, workflow).status_code == 200
    github[setting] = value
    asyncio.run(fix_service.process_one())
    assert fix_service.get_workflow(workflow["id"]).status == "Failed"
    assert not writes(github) and not github["merged"]


@pytest.mark.parametrize("merge_state", ["blocked", "dirty", "unstable", "unknown"])
def test_blocked_or_pending_merge_keeps_fix_commit_without_merging(
    setup_fix, github, merge_state
):
    workflow = prepare(setup_fix)
    assert merge_decision(setup_fix, workflow).status_code == 200
    github["merge_state"] = merge_state
    asyncio.run(fix_service.process_one())
    row = fix_service.get_workflow(workflow["id"])
    assert row.status == "Failed" and row.commit_sha == github["source_sha"]
    assert "clean and mergeable" in row.error
    assert not any(c[0] == "PUT" for c in github["calls"])
    github["merge_state"] = "clean"
    assert setup_fix["client"].post(f"/api/fixes/{row.id}/retry").status_code == 202
    asyncio.run(fix_service.process_one())
    assert fix_service.get_workflow(row.id).status == "Pull Request Merged"
    assert len([c for c in writes(github) if c[0] == "PATCH"]) == 1


def test_lost_merge_response_reconciles_without_repeating_merge(setup_fix, github):
    workflow = prepare(setup_fix)
    assert merge_decision(setup_fix, workflow).status_code == 200
    github["lost_merge_response"] = True
    asyncio.run(fix_service.process_one())
    row = fix_service.get_workflow(workflow["id"])
    assert row.status == "Failed" and row.merge_requested and github["merged"]
    assert setup_fix["client"].post(f"/api/fixes/{row.id}/retry").status_code == 202
    asyncio.run(fix_service.process_one())
    row = fix_service.get_workflow(row.id)
    assert row.status == "Pull Request Merged", row.error
    assert len([c for c in writes(github) if c[0] == "PUT"]) == 1


def test_unconfirmed_merge_is_checked_without_another_write(setup_fix, github):
    workflow = prepare(setup_fix)
    assert merge_decision(setup_fix, workflow).status_code == 200
    github["unknown_merge_response"] = True
    asyncio.run(fix_service.process_one())
    row = fix_service.get_workflow(workflow["id"])
    assert row.status == "Failed" and row.merge_requested
    assert setup_fix["client"].post(f"/api/fixes/{row.id}/retry").status_code == 202
    asyncio.run(fix_service.process_one())
    assert fix_service.get_workflow(row.id).status == "Failed"
    assert len([c for c in writes(github) if c[0] == "PUT"]) == 1


def test_known_merge_rejection_can_retry_after_rules_are_satisfied(setup_fix, github):
    workflow = prepare(setup_fix)
    assert merge_decision(setup_fix, workflow).status_code == 200
    github["reject_merge"] = True
    asyncio.run(fix_service.process_one())
    row = fix_service.get_workflow(workflow["id"])
    assert row.status == "Failed" and not row.merge_requested
    github["reject_merge"] = False
    assert setup_fix["client"].post(f"/api/fixes/{row.id}/retry").status_code == 202
    asyncio.run(fix_service.process_one())
    assert fix_service.get_workflow(row.id).status == "Pull Request Merged"


def test_update_only_approval_never_merges(setup_fix, github):
    workflow = prepare(setup_fix)
    assert direct_decision(setup_fix, workflow).status_code == 200
    asyncio.run(fix_service.process_one())
    assert not github["merged"]
    assert not any(c[0] == "PUT" for c in github["calls"])


def test_rejected_merge_proposal_has_no_github_writes(setup_fix, github):
    workflow = prepare(setup_fix)
    assert decision(setup_fix, workflow, "reject").status_code == 200
    asyncio.run(fix_service.process_one())
    assert not writes(github)


@pytest.mark.asyncio
async def test_generation_excludes_unlocated_findings_and_preserves_ids(setup_fix):
    from app.agents.fix_agent import generate

    workflow = fix_service.enqueue_fix(setup_fix["review_id"])
    findings = [{**ISSUE, "line": None}, ISSUE, {**ISSUE, "file": "other.py"}]
    generated = FixPlan(
        files=[
            {
                "path": "main.py",
                "code": CORRECTED,
                "issue_ids": [1],
                "explanation": "Validate divisor.",
            }
        ],
        skipped_issues=[],
    )
    setup_fix["generate"].return_value = generated
    output = await generate(
        {
            "workflow_id": workflow.id,
            "snapshot": {
                "files": [{"path": "main.py", "code": ORIGINAL, "language": "python"}]
            },
            "findings": findings,
            "attempt": 0,
        }
    )
    payload = setup_fix["generate"].call_args.args[0]
    assert [issue["issue_id"] for issue in payload["issues"]] == [1]
    assert output["plan"]["files"][0]["issue_ids"] == [1]
    assert {issue["issue_id"] for issue in output["plan"]["skipped_issues"]} == {0, 2}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "issue_id, finding, expected",
    [
        (4, ISSUE, "Issue 4: unknown issue ID"),
        (-1, ISSUE, "Issue -1: unknown issue ID"),
        (0, {**ISSUE, "file": "other.py"}, "belongs to 'other.py'"),
        (0, {**ISSUE, "line": None}, "Issue 0: has no valid source line"),
        (0, {**ISSUE, "line": 99}, "Issue 0: has no valid source line"),
    ],
)
async def test_invalid_issue_reference_reports_repair_feedback(
    issue_id, finding, expected
):
    plan = FixPlan(
        files=[
            {
                "path": "main.py",
                "code": CORRECTED,
                "issue_ids": [issue_id],
                "explanation": "Validate divisor.",
            }
        ],
        skipped_issues=[],
    )
    snapshot = {"files": [{"path": "main.py", "code": ORIGINAL, "language": "python"}]}
    with pytest.raises(ServiceError, match=expected):
        await fix_validation.validate_plan(snapshot, [finding], plan)


@pytest.mark.asyncio
@pytest.mark.parametrize("regression", [False, True])
async def test_verification_receives_error_contract_and_still_blocks_regressions(
    setup_fix, regression
):
    contract = {
        "path": "API.md",
        "content": "divide(a, 0) must raise ValueError; nonzero divisors retain normal division.",
    }
    snapshot = {
        "files": [{"path": "main.py", "language": "python", "code": ORIGINAL}],
        "documents": [contract],
        "instructions": "Preserve the documented invalid-input contract.",
    }
    setup_fix["verify"].return_value = FixVerification(
        issues=[
            {
                "issue_id": 0,
                "verdict": "fixed",
                "evidence": "The zero-divisor guard implements the requested ValueError contract.",
            }
        ],
        behavior_preserved=not regression,
        unintended_changes=["Valid nonzero division results changed."]
        if regression
        else [],
    )
    plan = setup_fix["generate"].return_value
    proposal = await fix_validation.validate_plan(snapshot, [ISSUE], plan)
    payload = setup_fix["verify"].call_args.args[0]
    assert payload["documents"] == [contract]
    assert payload["instructions"] == snapshot["instructions"]
    assert payload["issues"][0]["description"] == ISSUE["description"]
    assert proposal["valid"] is not regression
    assert proposal["verification"]["behavior_preserved"] is not regression
    if regression:
        assert (
            "Independent verification: Valid nonzero division results changed."
            in proposal["errors"]
        )


@pytest.mark.parametrize("stale_reads", [2, 20])
def test_merge_handles_delayed_pr_head_without_repeating_writes(
    setup_fix, github, monkeypatch, stale_reads
):
    workflow = prepare(setup_fix)
    assert merge_decision(setup_fix, workflow).status_code == 200
    original_request = GitHubFixClient.request
    observed = 0

    async def delayed(self, method, path, **kwargs):
        nonlocal observed
        response = await original_request(self, method, path, **kwargs)
        if (
            method == "GET"
            and path == "/repos/acme/repo/pulls/1"
            and github["source_sha"] == "c" * 40
            and not github["merged"]
            and observed < stale_reads
        ):
            observed += 1
            response["head"]["sha"] = SOURCE["sha"]
        return response

    monkeypatch.setattr(GitHubFixClient, "request", delayed)
    asyncio.run(fix_service.process_one())
    row = fix_service.get_workflow(workflow["id"])
    if stale_reads > 4:
        assert row.status == "Failed"
        assert "has not yet updated the PR head" in row.error
        assert not any(call[0] == "PUT" for call in writes(github))
        observed = stale_reads
        assert setup_fix["client"].post(f"/api/fixes/{row.id}/retry").status_code == 202
        asyncio.run(fix_service.process_one())
        row = fix_service.get_workflow(row.id)
    assert row.status == "Pull Request Merged", row.error
    assert len([call for call in writes(github) if call[0] == "PATCH"]) == 1
    assert len([call for call in writes(github) if call[0] == "PUT"]) == 1
    assert (
        len([call for call in writes(github) if call[1].endswith("/git/commits")]) == 1
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", ["pr_head", "branch_ref", "source_identity"])
async def test_pr_head_wait_never_accepts_unapproved_changes(
    setup_fix, github, monkeypatch, changed
):
    row = fix_service.enqueue_fix(setup_fix["review_id"])
    row = fix_service.update_workflow(row.id, commit_sha="c" * 40)
    github["source_sha"] = "c" * 40
    original_request = GitHubFixClient.request

    async def stale(self, method, path, **kwargs):
        response = await original_request(self, method, path, **kwargs)
        if path == "/repos/acme/repo/pulls/1":
            response["head"]["sha"] = (
                "e" * 40 if changed == "pr_head" else SOURCE["sha"]
            )
            if changed == "source_identity":
                response["head"]["ref"] = "another-branch"
        if changed == "branch_ref" and "/git/ref/heads/" in path:
            response["object"]["sha"] = "e" * 40
        return response

    monkeypatch.setattr(GitHubFixClient, "request", stale)
    async with GitHubFixClient(SOURCE) as client:
        with pytest.raises(ServiceError, match="changed"):
            await client.verify_pr(row, row.commit_sha)
    assert not writes(github)
