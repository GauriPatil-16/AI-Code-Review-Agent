"""Preview, exact-content approval and single-attempt PR review publication."""

import asyncio
import re
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.services.auth_service import github_token
from app.core.config import get_settings
from app.database.db import SessionLocal
from app.database.models import FixWorkflow, Review, ReviewPublication, ReviewSource
from app.schemas.schemas import (
    GitHubReviewProposal,
    PRRequest,
    ReviewPublicationResponse,
)
from app.services.fix_service import proposal_hash
from app.services.github_service import GitHubReviewClient
from app.services.groq_service import ServiceError


def added_lines(patch: str) -> dict[int, str]:
    """Map only added RIGHT-side lines from complete, consistent unified hunks.

    Context/deletions, missing patches and truncated/malformed hunks are never
    guessed. In those cases findings remain in the summary.
    """
    result, current = {}, {}
    old_left = new_left = None
    line_number = 0
    for line in patch.splitlines():
        match = re.match(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", line)
        if match:
            if old_left is not None and (old_left or new_left):
                return {}
            result.update(current)
            current = {}
            old_left = int(match[2]) if match[2] is not None else 1
            new_left = int(match[4]) if match[4] is not None else 1
            line_number = int(match[3])
            continue
        if old_left is None:
            return {}
        if line == "\\ No newline at end of file":
            continue
        if line.startswith("+"):
            current[line_number] = line[1:]
            new_left -= 1
            line_number += 1
        elif line.startswith("-"):
            old_left -= 1
        elif line.startswith(" "):
            old_left -= 1
            new_left -= 1
            line_number += 1
        else:
            return {}
        if min(old_left, new_left) < 0:
            return {}
    if old_left is None or old_left or new_left:
        return {}
    result.update(current)
    return result


def safe_text(value):
    text = str(value or "")
    for secret in (github_token(), get_settings().groq_api_key, get_settings().gemini_api_key):
        if secret:
            text = text.replace(secret, "[REDACTED]")
    return re.sub(
        r"(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|gsk_[A-Za-z0-9]{20,})",
        "[REDACTED]",
        text,
    )


def format_finding(finding, corrected=None):
    body = (
        f"### [{finding['severity'].title()}] {safe_text(finding['title'])}\n\n"
        f"**File:** `{safe_text(finding.get('file') or 'Unlocated')}`"
        f" | **Line:** {finding.get('line') or 'Unconfirmed'}"
        f" | **Source:** {finding['source']}\n\n"
        f"**Issue description:** {safe_text(finding['title'])}\n\n"
        f"**Why this is a problem:** {safe_text(finding['description'])}\n\n"
        f"**Suggested fix:** {safe_text(finding['suggestion'])}"
    )
    if corrected is not None:
        # Full-file code is explicitly labelled; never invent a single-line
        # GitHub suggestion from a multi-line generated replacement.
        code = safe_text(corrected)
        fence = "`" * max(
            3, 1 + max((len(s) for s in re.findall(r"`+", code)), default=0)
        )
        body += f"\n\n**Corrected file from validated fix proposal (not a test result):**\n\n{fence}\n{code}\n{fence}"
    return body


def snapshot_for(review_id):
    with SessionLocal() as session:
        review = session.get(Review, review_id)
        source = session.get(ReviewSource, review_id)
        if not review:
            raise ServiceError("Review not found.", 404)
        if review.review_type != "github" or not source:
            raise ServiceError(
                "Posting requires a new GitHub PR review with a source snapshot.", 409
            )
        workflow = session.scalar(
            select(FixWorkflow).where(FixWorkflow.review_id == review_id)
        )
        return review, source.snapshot, workflow.proposal if workflow else {}


def target_for(review, snapshot):
    pr_url = PRRequest(url=review.source_reference).url
    owner, repo, _, number = pr_url.split("/")[3:]
    target = snapshot.get("pull_request") or {}
    if (
        target.get("repository") != f"{owner}/{repo}"
        or target.get("number") != int(number)
        or target.get("commit_id") != (snapshot.get("source") or {}).get("sha")
        or not re.fullmatch(r"[a-f0-9]{40}", target.get("commit_id") or "")
        or not re.fullmatch(r"[a-f0-9]{40}", target.get("base_sha") or "")
    ):
        raise ServiceError(
            "This review has no complete PR head/base snapshot. Run a fresh PR review.",
            409,
        )
    return {**target, "pr_url": pr_url}


def valid_location(path, line, snapshot, changed):
    if not isinstance(path, str) or not isinstance(line, int) or line < 1:
        return False
    # Permit normal hidden repository paths, but reject traversal and controls.
    if (
        any(p in ("", ".", "..") for p in path.split("/"))
        or "\\" in path
        or any(ord(c) < 32 for c in path)
    ):
        return False
    original = next((f for f in snapshot["files"] if f["path"] == path), None)
    diff = next(
        (
            f
            for f in changed
            if f.get("filename") == path
            and f.get("status") in ("added", "modified", "renamed")
        ),
        None,
    )
    if not original or not diff:
        return False
    lines = original["code"].splitlines()
    mapped = added_lines(diff.get("patch") or "")
    return line <= len(lines) and line in mapped and mapped[line] == lines[line - 1]


def build_proposal(review, snapshot, fix, target, changed):
    comments, fallback = [], []
    for index, finding in enumerate(review.findings):
        corrected = next(
            (
                f.get("corrected")
                for f in fix.get("files", [])
                if fix.get("valid")
                and f.get("path") == finding.get("file")
                and index in f.get("issue_ids", [])
                and len(f.get("corrected", "")) <= 12000
            ),
            None,
        )
        body = format_finding(finding, corrected)
        if len(comments) < 50 and valid_location(
            finding.get("file"), finding.get("line"), snapshot, changed
        ):
            comments.append(
                {
                    "path": finding["file"],
                    "line": finding["line"],
                    "side": "RIGHT",
                    "body": body,
                }
            )
        else:
            fallback.append(body)
    findings = review.findings
    sections = [
        "# AI Code Review Agent — PR review",
        f"Reviewed commit: `{target['commit_id']}`\nBase commit: `{target['base_sha']}`",
        f"## Issue counts\nTotal issues detected: **{len(findings)}**\n\n"
        + "\n".join(
            f"- {severity.title()}: {sum(f['severity'] == severity for f in findings)}"
            for severity in ("critical", "high", "medium", "low")
        ),
        "## Security vulnerabilities\n"
        + (
            "\n".join(
                f"- [{f['severity'].title()}] {safe_text(f['title'])} — `{safe_text(f.get('file') or 'unlocated')}`"
                for f in findings
                if f["category"] == "security"
            )
            or "No security findings reported; this is not a security guarantee."
        ),
        "## Static analysis results\n"
        + "\n".join(
            f"- {tool}: {sum(f['source'] == source for f in findings)} recorded finding(s)."
            for tool, source in (("Ruff", "ruff"), ("Semgrep", "semgrep"))
        )
        + "\nCounts do not establish scanner completion or a successful scan. See coverage warnings below.",
        "## Test execution results\nNo original-PR test execution evidence is recorded by the review workflow. Generated tests are not executed.",
    ]
    test_checks = [
        v
        for v in fix.get("validation", [])
        if v.get("name") in ("Baseline tests", "Corrected tests", "Existing tests")
    ]
    if test_checks:
        sections.append(
            "### Fix-proposal test evidence (separate from PR CI)\n"
            + "\n".join(
                f"- {safe_text(v['name'])}: **{safe_text(v['status'])}** — {safe_text(v['detail'])}"
                for v in test_checks
            )
        )
    sections += [
        "## Recommended improvements\n"
        + (
            "\n".join(
                f"- {safe_text(f['title'])}: {safe_text(f['suggestion'])}"
                for f in findings
                if f["category"] in ("quality", "performance")
            )
            or "Address actionable findings and inspect validation coverage before merging."
        ),
        "## Coverage warnings\n"
        + (
            "\n".join("- " + safe_text(w) for w in review.warnings)
            or "No coverage warnings were recorded; this does not prove complete coverage."
        ),
        f"## Inline comments\n{len(comments)} finding(s) mapped to verified added RIGHT-side lines.",
        f"## Summary-only findings\n{len(fallback)} finding(s) have no confirmed added-line location or exceed the 50-comment batch limit.\n\n"
        + "\n\n".join(fallback),
        "## AI assessment (unverified; not execution evidence)\n"
        + safe_text(review.summary),
        "## Overall conclusion\n"
        + (
            "Reported issues require human assessment. Address confirmed problems and inspect partial/skipped checks before merging."
            if findings
            else "No findings were reported within the reviewed scope. Human review and appropriate tests are still required."
        )
        + "\nThis COMMENT review neither approves nor merges the pull request.",
    ]
    body = "\n\n".join(sections)
    if len(body) > 59000 or any(len(c["body"]) > 60000 for c in comments):
        raise ServiceError(
            "The complete review exceeds GitHub comment size limits. Review a smaller PR; no findings were silently dropped.",
            422,
        )
    return GitHubReviewProposal(
        **target, body=body, comments=comments, summary_only_count=len(fallback)
    ).model_dump()


def get_publication(review_id):
    with SessionLocal() as session:
        if not session.get(Review, review_id):
            raise ServiceError("Review not found.", 404)
        return session.get(ReviewPublication, review_id)


def serialize_publication(row):
    return ReviewPublicationResponse.model_validate(
        {field: getattr(row, field) for field in ReviewPublicationResponse.model_fields}
    )


def marker_for(row):
    return f"<!-- ai-code-review:{row.review_id}:{row.proposal_hash} -->"


def digest_for(proposal):
    # The marker contains the digest; omit it while recomputing the fingerprint.
    marker = re.search(
        r"\n\n<!-- ai-code-review:[A-Za-z0-9-]+:[a-f0-9]{64} -->\Z", proposal["body"]
    )
    if not marker:
        return None
    content = {**proposal, "body": proposal["body"][: marker.start()]}
    return proposal_hash(content)


async def preview(review_id):
    existing = await asyncio.to_thread(get_publication, review_id)
    if existing:
        return existing
    review, snapshot, fix = await asyncio.to_thread(snapshot_for, review_id)
    target = target_for(review, snapshot)
    async with GitHubReviewClient(target["repository"], target["number"]) as github:
        changed = await github.checked_files(target)
    proposal = build_proposal(review, snapshot, fix, target, changed)
    digest = proposal_hash(proposal)
    proposal["body"] += f"\n\n<!-- ai-code-review:{review_id}:{digest} -->"

    def save():
        with SessionLocal() as session:
            if not session.get(Review, review_id):
                raise ServiceError("Review was deleted.", 409)
            row = ReviewPublication(
                review_id=review_id,
                proposal=proposal,
                proposal_hash=digest,
                status="Preview",
            )
            session.add(row)
            try:
                session.commit()
                return row
            except IntegrityError:
                session.rollback()
                return session.get(ReviewPublication, review_id)

    result = await asyncio.to_thread(save)
    from app.services.workflow_service import aemit

    await aemit(
        review_id,
        "review_approval",
        "Awaiting approval",
        "The saved comments and summary require explicit confirmation before publishing.",
    )
    return result


def set_status(review_id, status, error=None, **fields):
    with SessionLocal() as session:
        statement = update(ReviewPublication).where(
            ReviewPublication.review_id == review_id
        )
        # A delayed failing request must not overwrite a receipt already
        # recovered by a concurrent status check.
        if status != "Published":
            statement = statement.where(ReviewPublication.status != "Published")
        session.execute(statement.values(status=status, error=error, **fields))
        session.commit()
    result = get_publication(review_id)
    from app.services.workflow_service import snapshot, end

    state = snapshot(review_id)
    if state and result.status in ("Published", "Failed", "Uncertain"):
        prior = next((s for s in state["stages"] if s["key"] == "publish_review"), None)
        if prior and prior.get("started_at"):
            end(
                "publish_review",
                prior["started_at"],
                "Completed" if result.status == "Published" else "Failed",
                result.error or "GitHub confirmed the posted review.",
                review_id,
            )
    return result


def record_published(row, result):
    # Never trust arbitrary external links from an upstream response.
    expected = re.escape(row.proposal["pr_url"]) + r"#pullrequestreview-[1-9][0-9]*"
    if (
        not re.fullmatch(expected, result.get("html_url") or "")
        or not isinstance(result.get("id"), int)
        or result["id"] < 1
        or result.get("commit_id") != row.proposal["commit_id"]
        or result.get("state") != "COMMENTED"
        or result.get("body") != row.proposal["body"]
    ):
        raise ServiceError(
            "GitHub returned an unconfirmed publication result. Check publishing status before taking further action.",
            502,
        )
    return set_status(
        row.review_id,
        "Published",
        github_review_id=str(result["id"]),
        github_url=result["html_url"],
    )


async def reconcile(review_id):
    row = await asyncio.to_thread(get_publication, review_id)
    if not row:
        raise ServiceError("Preview the GitHub review first.", 409)
    if row.status == "Published":
        return row
    if (
        row.status not in ("Publishing", "Uncertain")
        or row.approved_hash != row.proposal_hash
        or digest_for(row.proposal) != row.approved_hash
        or not row.proposal["body"].endswith(marker_for(row))
    ):
        raise ServiceError("There is no approved uncertain publication to check.", 409)
    async with GitHubReviewClient(
        row.proposal["repository"], row.proposal["number"]
    ) as github:
        found = await github.find_review(marker_for(row), row.proposal["commit_id"])
    if found:
        return await asyncio.to_thread(record_published, row, found)
    # A missing result may mean an in-flight request or delayed visibility.
    # Never unlock this row for an automatic repeat POST.
    return row


async def publish(review_id, approval):
    row = await asyncio.to_thread(get_publication, review_id)
    if (
        not row
        or not approval.approved
        or approval.proposal_hash != row.proposal_hash
        or digest_for(row.proposal) != row.proposal_hash
        or not row.proposal["body"].endswith(marker_for(row))
    ):
        raise ServiceError(
            "Explicit approval of the exact saved preview is required.", 409
        )
    if row.status == "Published":
        return row
    if row.status in ("Publishing", "Uncertain"):
        raise ServiceError(
            "Publication is in progress or uncertain. Check publishing status; do not post it again.",
            409,
        )
    if not github_token():
        raise ServiceError(
            "Configure GITHUB_TOKEN in backend/.env with Pull requests write access, then restart.",
            503,
        )

    def claim():
        with SessionLocal() as session:
            count = session.execute(
                update(ReviewPublication)
                .where(
                    ReviewPublication.review_id == review_id,
                    ReviewPublication.status.in_(("Preview", "Failed")),
                    ReviewPublication.proposal_hash == approval.proposal_hash,
                    ReviewPublication.proposal == row.proposal,
                    select(Review.id).where(Review.id == review_id).exists(),
                )
                .values(
                    status="Publishing",
                    approved_hash=approval.proposal_hash,
                    approved_at=datetime.now(timezone.utc).isoformat(),
                    error=None,
                )
            ).rowcount
            session.commit()
            return bool(count)

    if not await asyncio.to_thread(claim):
        raise ServiceError(
            "Another publication request already claimed this review.", 409
        )

    from app.services.workflow_service import aemit, begin

    await aemit(
        review_id,
        "review_approval",
        "Completed",
        "Explicit approval of the exact comment preview was recorded.",
    )
    await asyncio.to_thread(begin, "publish_review", review_id)

    attempted = False
    try:
        async with GitHubReviewClient(
            row.proposal["repository"], row.proposal["number"]
        ) as github:
            found = await github.find_review(marker_for(row), row.proposal["commit_id"])
            if found:
                return await asyncio.to_thread(record_published, row, found)
            _, snapshot, _ = await asyncio.to_thread(snapshot_for, review_id)
            changed = await github.checked_files(row.proposal)
            if any(
                not valid_location(c["path"], c["line"], snapshot, changed)
                for c in row.proposal["comments"]
            ):
                raise ServiceError(
                    "An approved inline location is no longer valid. Run a fresh PR review.",
                    409,
                )
            current = await asyncio.to_thread(get_publication, review_id)
            if current.status != "Publishing" or current.approved_hash != digest_for(
                current.proposal
            ):
                raise ServiceError("Publication approval changed.", 409)
            attempted = True
            result = await github.create_review(row.proposal)
            return await asyncio.to_thread(record_published, row, result)
    except ServiceError as error:
        uncertain = attempted and error.status_code in (502, 504)
        await asyncio.to_thread(
            set_status, review_id, "Uncertain" if uncertain else "Failed", str(error)
        )
        raise
    except BaseException:
        # Cancellation/process failure after claiming must not permit a repeat
        # write. A hard crash leaves Publishing, which is also reconcile-only.
        await asyncio.shield(
            asyncio.to_thread(
                set_status,
                review_id,
                "Uncertain",
                "Publication was interrupted. Check publishing status; automatic reposting is blocked.",
            )
        )
        raise
