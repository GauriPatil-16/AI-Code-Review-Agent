"""Durable fix jobs, exact-content approval, and an atomic SQLite worker lease."""

import asyncio
import hashlib
import json
import logging
import time
from contextlib import suppress
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.database.db import SessionLocal
from app.database.models import FixWorkflow, Review, ReviewSource
from app.schemas.schemas import FixWorkflowResponse
from app.services.github_fix_service import GitHubFixClient
from app.services.groq_service import ServiceError

APPROVAL_MESSAGE = "AI has generated code fixes. Please review and approve the changes to create a GitHub Pull Request."


def proposal_hash(proposal):
    return hashlib.sha256(
        json.dumps(
            proposal, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
    ).hexdigest()


def get_workflow(workflow_id):
    with SessionLocal() as session:
        row = session.get(FixWorkflow, workflow_id)
        if row is None:
            raise ServiceError("Fix workflow not found.", 404)
        return row


def serialize_workflow(row):
    return FixWorkflowResponse.model_validate(
        {field: getattr(row, field) for field in FixWorkflowResponse.model_fields}
    )


def update_workflow(workflow_id, **changes):
    with SessionLocal() as session:
        row = session.get(FixWorkflow, workflow_id)
        if row is None:
            raise ServiceError("Fix workflow not found.", 404)
        for name, value in changes.items():
            setattr(row, name, value)
        session.commit()
    if "status" in changes:
        from app.services.workflow_service import fix_status

        fix_status(row.review_id, changes["status"], changes.get("error"))
    return row


def enqueue_fix(review_id):
    with SessionLocal() as session:
        review = session.get(Review, review_id)
        if not review:
            raise ServiceError("Review not found.", 404)
        existing = session.scalar(
            select(FixWorkflow).where(FixWorkflow.review_id == review_id)
        )
        if existing:
            return existing
        if not session.get(ReviewSource, review_id):
            raise ServiceError(
                "This review predates source snapshots. Run a new review before generating fixes.",
                409,
            )
        if not review.findings:
            raise ServiceError("There are no identified issues to fix.", 422)
        row = FixWorkflow(review_id=review_id, status="Analyzing")
        session.add(row)
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            return session.scalar(
                select(FixWorkflow).where(FixWorkflow.review_id == review_id)
            )
        return row


def assert_approved(workflow_id, lease_owner=None):
    row = get_workflow(workflow_id)
    with SessionLocal() as session:
        if session.get(Review, row.review_id) is None:
            raise ServiceError(
                "The review was deleted; its GitHub approval is no longer usable.", 409
            )
    if (
        row.decision != "approve"
        or row.status
        not in (
            "Approved",
            "Creating Pull Request",
            "Updating GitHub",
            "Merging Pull Request",
        )
        or not row.approved_hash
        or row.approved_hash != row.proposal_hash
        or proposal_hash(row.proposal) != row.approved_hash
        or not row.proposal.get("valid")
        or not row.proposal.get("files")
        or not row.proposal.get("source")
        or (row.publish_mode == "update_and_merge" and not row.merge_target)
    ):
        raise ServiceError(
            "GitHub writes require approval of these exact validated files and source commit.",
            409,
        )
    if lease_owner is not None and (
        row.lease_owner != lease_owner or row.lease_until <= time.time()
    ):
        raise ServiceError(
            "Workflow ownership changed; this worker cannot write to GitHub.", 409
        )
    from app.services.fix_validation import assert_proposal_structure

    assert_proposal_structure(row.proposal)
    return row


async def decide(workflow_id, decision):
    row = await asyncio.to_thread(get_workflow, workflow_id)
    target = decision.merge_target.model_dump() if decision.merge_target else None
    if decision.decision == "approve" and (
        (decision.publish_mode == "update_and_merge") != bool(target)
    ):
        raise ServiceError(
            "Update and merge requires explicit confirmation of the previewed target branch. Other modes cannot authorize a merge.",
            422,
        )
    if (
        row.decision == "reject"
        and decision.decision == "reject"
        and row.proposal_hash == decision.proposal_hash
    ):
        return row
    if (
        decision.proposal_hash != row.proposal_hash
        or proposal_hash(row.proposal) != row.proposal_hash
    ):
        raise ServiceError(
            "The proposal changed. Refresh and review the current changes before approving.",
            409,
        )
    fallback = (
        row.status == "Failed"
        and row.decision == "approve"
        and row.publish_mode == "update_branch"
        and decision.decision == "approve"
        and decision.publish_mode == "fix_pr"
    )
    if row.decision and not fallback:
        if (
            row.decision != decision.decision
            or (row.decision == "approve" and row.publish_mode != decision.publish_mode)
            or (row.decision == "approve" and row.merge_target != target)
        ):
            raise ServiceError(
                "This workflow already has a different approval decision.", 409
            )
        return row
    if (row.status != "Awaiting Approval" and not fallback) or not row.proposal.get(
        "valid"
    ):
        raise ServiceError(
            "Only a validated workflow awaiting approval can receive a decision.", 409
        )
    if decision.decision == "approve":
        from app.services.fix_validation import assert_proposal_structure

        assert_proposal_structure(row.proposal)
        if not row.proposal.get("source"):
            raise ServiceError(
                "Pasted code has no GitHub source branch. Copy the validated fix instead.",
                422,
            )
        async with GitHubFixClient(row.proposal["source"]) as github:
            if decision.publish_mode in ("update_branch", "update_and_merge"):
                await github.preflight_update(row)
                if (
                    decision.publish_mode == "update_and_merge"
                    and await github.get_merge_target(row) != target
                ):
                    raise ServiceError(
                        "The merge target changed since preview. Preview and confirm it again.",
                        409,
                    )
            else:
                # Also prevents fallback if a previously unconfirmed update landed.
                await github.preflight(row.proposal["files"])

    def record_decision():
        # Recheck the hash/status inside the atomic update after the network preflight.
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with SessionLocal() as session:
            count = session.execute(
                update(FixWorkflow)
                .where(
                    FixWorkflow.id == workflow_id,
                    FixWorkflow.status == row.status,
                    FixWorkflow.decision == row.decision
                    if fallback
                    else FixWorkflow.decision.is_(None),
                    FixWorkflow.publish_mode == row.publish_mode,
                    FixWorkflow.lease_until < time.time() if fallback else True,
                    FixWorkflow.proposal_hash == decision.proposal_hash,
                    FixWorkflow.proposal == row.proposal,
                )
                .values(
                    decision=decision.decision,
                    publish_mode=decision.publish_mode,
                    merge_target=target,
                    **(
                        {
                            "commit_sha": None,
                            "branch": None,
                            "git_identity": {},
                            "error": None,
                        }
                        if fallback
                        else {}
                    ),
                    approved_hash=decision.proposal_hash
                    if decision.decision == "approve"
                    else None,
                    approved_at=now,
                    status="Approved" if decision.decision == "approve" else "Rejected",
                    proposal=row.proposal
                    if decision.decision == "approve"
                    else {"discarded": True},
                    finished=False,
                )
            ).rowcount
            session.commit()
        current = get_workflow(workflow_id)
        if (
            current.decision != "reject"
            and proposal_hash(current.proposal) != decision.proposal_hash
        ):
            raise ServiceError(
                "The proposal changed while approval was being recorded. Review it again.",
                409,
            )
        if not count and (
            current.decision != decision.decision
            or current.publish_mode != decision.publish_mode
            or current.merge_target != target
            or fallback
        ):
            raise ServiceError("Another decision has already been recorded.", 409)
        return current

    result = await asyncio.to_thread(record_decision)
    from app.services.workflow_service import fix_status

    await asyncio.to_thread(fix_status, result.review_id, result.status)
    return result


def claim_job():
    now, owner = time.time(), uuid4().hex
    with SessionLocal() as session:
        rows = session.scalars(
            select(FixWorkflow)
            .where(
                FixWorkflow.finished.is_(False),
                FixWorkflow.lease_until < now,
                FixWorkflow.status.in_(
                    [
                        "Analyzing",
                        "Generating Fixes",
                        "Validating",
                        "Approved",
                        "Creating Pull Request",
                        "Updating GitHub",
                        "Merging Pull Request",
                        "Rejected",
                    ]
                ),
            )
            .order_by(FixWorkflow.created_at)
            .limit(10)
        ).all()
        for row in rows:
            count = session.execute(
                update(FixWorkflow)
                .where(
                    FixWorkflow.id == row.id,
                    FixWorkflow.lease_until < now,
                    FixWorkflow.finished.is_(False),
                )
                .values(lease_owner=owner, lease_until=now + 120)
            ).rowcount
            session.commit()
            if count:
                return row.id, owner
    return None


async def heartbeat(workflow_id, owner):
    def renew():
        with SessionLocal() as session:
            session.execute(
                update(FixWorkflow)
                .where(FixWorkflow.id == workflow_id, FixWorkflow.lease_owner == owner)
                .values(lease_until=time.time() + 120)
            )
            session.commit()

    while True:
        await asyncio.sleep(15)
        await asyncio.to_thread(renew)


async def process_one():
    claim = await asyncio.to_thread(claim_job)
    if not claim:
        return False
    workflow_id, owner = claim
    from app.services.workflow_service import current_run, fix_status

    run_id = (await asyncio.to_thread(get_workflow, workflow_id)).review_id
    run_token = current_run.set(run_id)
    beat = asyncio.create_task(heartbeat(workflow_id, owner))

    def mark_failed(message):
        # A delayed worker must not overwrite a newer worker's result.
        with SessionLocal() as session:
            session.execute(
                update(FixWorkflow)
                .where(FixWorkflow.id == workflow_id, FixWorkflow.lease_owner == owner)
                .values(status="Failed", error=message, finished=True)
            )
            session.commit()

    try:
        from app.agents.fix_agent import execute_workflow

        await execute_workflow(workflow_id, owner)
    except ServiceError as error:
        await asyncio.to_thread(mark_failed, str(error))
        await asyncio.to_thread(fix_status, run_id, "Failed", str(error))
    except Exception as error:
        # Provider errors and submitted code are never printed to logs.
        logging.getLogger(__name__).warning(
            "Fix workflow failed (%s)", type(error).__name__
        )
        await asyncio.to_thread(
            mark_failed,
            "The fix workflow failed unexpectedly. No unapproved GitHub writes are permitted.",
        )
        await asyncio.to_thread(
            fix_status, run_id, "Failed", "The fix workflow failed unexpectedly."
        )
    finally:
        beat.cancel()
        with suppress(asyncio.CancelledError):
            await beat

        def release():
            with SessionLocal() as session:
                session.execute(
                    update(FixWorkflow)
                    .where(
                        FixWorkflow.id == workflow_id, FixWorkflow.lease_owner == owner
                    )
                    .values(lease_until=0, lease_owner=None)
                )
                session.commit()
                return session.get(FixWorkflow, workflow_id) is not None

        if not await asyncio.to_thread(release):
            await delete_checkpoints(workflow_id)
        current_run.reset(run_token)
    return True


async def worker():
    while True:
        try:
            if not await process_one():
                await asyncio.sleep(1)
        except asyncio.CancelledError:
            raise
        except Exception:
            await asyncio.sleep(2)


async def retry_publish(workflow_id):
    row = await asyncio.to_thread(get_workflow, workflow_id)
    if (
        row.status != "Failed"
        or row.decision != "approve"
        or row.approved_hash != proposal_hash(row.proposal)
    ):
        raise ServiceError(
            "Only an unchanged, previously approved publication can be retried. Otherwise run a new review.",
            409,
        )
    async with GitHubFixClient(row.proposal["source"]) as github:
        if row.publish_mode == "update_and_merge":
            await github.preflight_merge(row, recovering=True)
        elif row.publish_mode == "update_branch":
            await github.preflight_update(row, allow_committed=True)
        else:
            await github.preflight(row.proposal["files"])

    def record_retry():
        with SessionLocal() as session:
            session.execute(
                update(FixWorkflow)
                .where(FixWorkflow.id == workflow_id, FixWorkflow.status == "Failed")
                .values(status="Approved", finished=False, error=None)
            )
            session.commit()
        return get_workflow(workflow_id)

    return await asyncio.to_thread(record_retry)


async def merge_preview(workflow_id):
    row = await asyncio.to_thread(get_workflow, workflow_id)
    if (
        row.status != "Awaiting Approval"
        or row.decision
        or not row.proposal.get("valid")
    ):
        raise ServiceError(
            "Preview merging only for a validated proposal awaiting approval.", 409
        )
    async with GitHubFixClient(row.proposal.get("source")) as github:
        await github.preflight_update(row)
        target = await github.get_merge_target(row)
    return {
        "proposal_hash": row.proposal_hash,
        "pr_url": github.reviewed_pr(row)[2],
        "target": target,
    }


async def delete_checkpoints(workflow_id):
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    from app.database.db import engine

    async with AsyncSqliteSaver.from_conn_string(engine.url.database) as saver:
        await saver.conn.execute("PRAGMA busy_timeout=30000")
        # A review may be deleted before its queued fix has ever run.
        # adelete_thread does not initialize the checkpointer's tables.
        await saver.setup()
        await saver.adelete_thread("fix-" + workflow_id)


async def select_fixes(workflow_id, request):
    """Select whole-file fix groups, revalidate, then invalidate the old hash.

    Findings can share a single replacement file. Splitting that replacement
    into independent edits would invent unsupported partial fixes.
    """
    from app.schemas.schemas import FixPlan
    from app.services.fix_validation import validate_plan
    from app.services.workflow_service import current_run, begin, end

    row = await asyncio.to_thread(get_workflow, workflow_id)
    if (
        row.status != "Awaiting Approval"
        or row.decision
        or not row.proposal.get("valid")
        or request.proposal_hash != row.proposal_hash
        or proposal_hash(row.proposal) != row.proposal_hash
    ):
        raise ServiceError(
            "Only the current unapproved validated proposal can be selected.", 409
        )
    paths = set(request.paths)
    if len(paths) != len(request.paths) or not paths.issubset(
        {f["path"] for f in row.proposal["files"]}
    ):
        raise ServiceError("Select unique files from the existing proposal only.", 422)
    with SessionLocal() as session:
        source, review = (
            session.get(ReviewSource, row.review_id),
            session.get(Review, row.review_id),
        )
        if not source or not review:
            raise ServiceError("Review source is unavailable.", 409)
        snapshot, findings = source.snapshot, review.findings
    files = [f for f in row.proposal["files"] if f["path"] in paths]
    claimed = {i for f in files for i in f["issue_ids"]}
    plan = FixPlan(
        files=[
            {
                "path": f["path"],
                "code": f["corrected"],
                "issue_ids": f["issue_ids"],
                "explanation": f["explanation"],
            }
            for f in files
        ],
        skipped_issues=[
            {"issue_id": i, "reason": "Not selected by the user."}
            for i in range(len(findings))
            if i not in claimed
        ],
    )
    token = current_run.set(row.review_id)
    started = await asyncio.to_thread(begin, "fix_validation", row.review_id)
    try:
        proposal = await validate_plan(snapshot, findings, plan)
        await asyncio.to_thread(
            end,
            "fix_validation",
            started,
            "Completed" if proposal["valid"] else "Failed",
            "Selected file groups were revalidated.",
            row.review_id,
        )
    except BaseException:
        await asyncio.shield(
            asyncio.to_thread(
                end,
                "fix_validation",
                started,
                "Failed",
                "Selected fix validation failed or was interrupted.",
                row.review_id,
            )
        )
        raise
    finally:
        current_run.reset(token)
    if not proposal["valid"]:
        raise ServiceError(
            "Selected fixes failed validation: " + "; ".join(proposal["errors"]), 422
        )
    digest = proposal_hash(proposal)

    def save():
        with SessionLocal() as session:
            count = session.execute(
                update(FixWorkflow)
                .where(
                    FixWorkflow.id == workflow_id,
                    FixWorkflow.status == "Awaiting Approval",
                    FixWorkflow.decision.is_(None),
                    FixWorkflow.proposal_hash == request.proposal_hash,
                    FixWorkflow.proposal == row.proposal,
                )
                .values(proposal=proposal, proposal_hash=digest)
            ).rowcount
            session.commit()
            if not count:
                raise ServiceError(
                    "The proposal or approval changed during validation. Refresh before continuing.",
                    409,
                )
        return get_workflow(workflow_id)

    return await asyncio.to_thread(save)
