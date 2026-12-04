"""Fixed-host GitHub REST operations. Every mutation rechecks durable approval."""

import asyncio
import base64
import hashlib
import re
import time
from urllib.parse import quote

import httpx

from app.services.auth_service import github_token
from app.services.groq_service import ServiceError


def safe_path(value: str) -> str:
    parts = value.split("/")
    reserved = {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
    if (
        not value
        or len(value) > 500
        or "\\" in value
        or ":" in value
        or any(p in ("", ".", "..") or p.startswith(".") for p in parts)
        or any(ord(c) < 32 for c in value)
        or any(
            p.endswith((" ", ".")) or p.split(".")[0].upper() in reserved for p in parts
        )
    ):
        raise ServiceError("Unsafe or unsupported repository file path.", 422)
    return value


def validate_source(source: dict):
    if (
        not source
        or not re.fullmatch(
            r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", source.get("repository") or ""
        )
        or not source.get("branch")
        or not re.fullmatch(r"[a-f0-9]{40}", source.get("sha", ""))
    ):
        raise ServiceError(
            "The reviewed source branch is unavailable. Run a new GitHub review.", 409
        )
    branch = source["branch"]
    if any(p in (".", "..") for p in source["repository"].split("/")):
        raise ServiceError("Unsupported source repository.", 422)
    if (
        any(c in branch for c in "\x00\r\n?\\")
        or ".." in branch
        or branch.startswith("/")
    ):
        raise ServiceError("Unsupported source branch.", 422)


class GitHubFixClient:
    def __init__(self, source: dict):
        validate_source(source)
        self.source = source
        self.prefix = "/repos/" + source["repository"]
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if github_token():
            headers["Authorization"] = "Bearer " + github_token()
        self.client = httpx.AsyncClient(
            base_url="https://api.github.com",
            headers=headers,
            timeout=25,
            follow_redirects=False,
        )

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self.client.aclose()

    async def request(self, method, path, *, optional=False, **kwargs):
        try:
            response = await self.client.request(method, path, **kwargs)
            if optional and response.status_code == 404:
                return None
            if response.status_code == 429 or (
                response.status_code == 403
                and (
                    response.headers.get("x-ratelimit-remaining") == "0"
                    or response.headers.get("retry-after")
                )
            ):
                raise ServiceError(
                    "GitHub API rate limit reached. Wait before retrying the approved operation.",
                    429,
                )
            if response.status_code in (401, 403):
                raise ServiceError(
                    "GitHub authentication or repository permission is insufficient. Check token access.",
                    403,
                )
            if response.status_code == 404:
                raise ServiceError(
                    "The source repository, branch or file is inaccessible. No other branch will be used.",
                    409,
                )
            if response.status_code in (409, 422):
                raise ServiceError(
                    "GitHub rejected the update: the branch changed, is protected, or repository rules prevent this write. Refresh the review or explicitly choose a separate fix PR.",
                    409,
                )
            if response.status_code == 405:
                raise ServiceError(
                    "GitHub cannot merge this pull request. Resolve conflicts, required checks, reviews or repository merge rules, then retry.",
                    409,
                )
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError):
            raise ServiceError(
                "GitHub did not confirm the operation. Retry the approved operation to reconcile its existing commit or PR before taking another action.",
                502,
            ) from None

    async def current_source(self):
        ref = await self.request(
            "GET",
            self.prefix + "/git/ref/heads/" + quote(self.source["branch"], safe=""),
        )
        if ref["object"]["sha"] != self.source["sha"]:
            raise ServiceError(
                "The source branch changed after review. Run a new review and approve its new changes.",
                409,
            )
        return ref

    async def preflight(self, files: list[dict]):
        if not github_token():
            raise ServiceError(
                "Configure GITHUB_TOKEN in backend/.env with Contents and Pull requests write access, then restart.",
                503,
            )
        user = await self.request("GET", "/user")
        repo = await self.request("GET", self.prefix)
        if not repo.get("permissions", {}).get("push"):
            raise ServiceError(
                "The GitHub account cannot push to the reviewed source repository. No other repository will be used.",
                403,
            )
        await self.current_source()
        tree = await self.request(
            "GET",
            self.prefix + "/git/trees/" + self.source["sha"],
            params={"recursive": "1"},
        )
        if tree.get("truncated"):
            raise ServiceError("Repository tree is too large to verify safely.", 422)
        entries = {e["path"]: e for e in tree["tree"]}
        modes = {}
        for file in files:
            entry = entries.get(safe_path(file["path"]))
            raw = file["original"].encode("utf-8")
            blob_sha = hashlib.sha1(
                b"blob " + str(len(raw)).encode() + b"\0" + raw
            ).hexdigest()
            if (
                not entry
                or entry.get("type") != "blob"
                or entry.get("mode") not in ("100644", "100755")
                or entry["sha"] != blob_sha
            ):
                raise ServiceError(
                    "Reviewed source does not match a regular file at the approved commit. Run a new review.",
                    409,
                )
            modes[file["path"]] = entry["mode"]
        return user, modes

    async def validation_snapshot(self):
        """A bounded Python source/test snapshot at the immutable reviewed SHA."""
        tree = await self.request(
            "GET",
            self.prefix + "/git/trees/" + self.source["sha"],
            params={"recursive": "1"},
        )
        if tree.get("truncated"):
            return None, "Repository test snapshot exceeds supported limits."
        entries = [
            e
            for e in tree.get("tree", [])
            if e.get("type") == "blob"
            and (
                e["path"].endswith(".py")
                or e["path"].split("/")[-1]
                in ("pytest.ini", "pyproject.toml", "setup.cfg")
            )
        ]
        if len(entries) > 100 or sum(e.get("size", 0) for e in entries) > 500000:
            return (
                None,
                "Repository test snapshot exceeds 100 files or 500 KB; tests were not run.",
            )
        files = {}
        for entry in entries:
            try:
                name = safe_path(entry["path"])
            except ServiceError:
                return (
                    None,
                    "Repository test snapshot has unsupported paths; tests were not run.",
                )
            if entry.get("mode") not in ("100644", "100755"):
                return (
                    None,
                    "Repository tests depend on unsupported symlinks; tests were not run.",
                )
            blob = await self.request("GET", self.prefix + "/git/blobs/" + entry["sha"])
            try:
                if blob.get("encoding") != "base64":
                    return None, "Unsupported repository test source encoding."
                raw = base64.b64decode(blob["content"], validate=False)
                files[name] = raw.decode("utf-8")
                if sum(len(v.encode("utf-8")) for v in files.values()) > 500000:
                    return None, "Repository test snapshot exceeds the size limit."
            except (ValueError, UnicodeError):
                return None, "Repository test source could not be decoded."
        return files, None

    async def mutate(self, workflow_id, method, path, **kwargs):
        from app.services.fix_service import assert_approved

        await asyncio.to_thread(assert_approved, workflow_id, self.lease_owner)
        await self.current_source()
        await asyncio.to_thread(assert_approved, workflow_id, self.lease_owner)
        return await self.request(method, path, **kwargs)

    @staticmethod
    def reviewed_pr(row):
        from app.database.db import SessionLocal
        from app.database.models import Review

        with SessionLocal() as session:
            review = session.get(Review, row.review_id)
            match = (
                re.fullmatch(
                    r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/([1-9][0-9]*)",
                    review.source_reference or "",
                )
                if review
                else None
            )
            if not match or review.review_type != "github":
                raise ServiceError(
                    "Direct updates require an existing reviewed GitHub pull request.",
                    422,
                )
            return match[1], int(match[2]), review.source_reference

    async def verify_pr(self, row, expected_sha):
        repository, number, url = self.reviewed_pr(row)
        for attempt in range(4):
            pr = await self.request("GET", f"/repos/{repository}/pulls/{number}")
            head, base = pr.get("head", {}), pr.get("base", {})
            if (
                pr.get("state") != "open"
                or pr.get("merged")
                or (head.get("repo") or {}).get("full_name", "").lower()
                != self.source["repository"].lower()
                or head.get("ref") != self.source["branch"]
            ):
                raise ServiceError(
                    "The pull request source, commit or state changed. Run a new review before publishing.",
                    409,
                )
            if (base.get("repo") or {}).get("full_name", "").lower() == self.source[
                "repository"
            ].lower() and base.get("ref") == self.source["branch"]:
                raise ServiceError(
                    "Refusing to modify the pull request target branch directly. Choose a separate fix PR.",
                    409,
                )
            if head.get("sha") == expected_sha:
                return url
            # GitHub may briefly serve the original PR head after accepting PATCH.
            # Retry reads only when the branch itself already has our exact commit.
            if expected_sha != row.commit_sha or head.get("sha") != self.source["sha"]:
                raise ServiceError(
                    "The pull request source, commit or state changed. Run a new review before publishing.",
                    409,
                )
            ref = await self.request(
                "GET",
                self.prefix + "/git/ref/heads/" + quote(self.source["branch"], safe=""),
            )
            if ref.get("object", {}).get("sha") != expected_sha:
                raise ServiceError(
                    "The source branch changed while confirming the approved commit. Run a new review.",
                    409,
                )
            if attempt == 3:
                raise ServiceError(
                    "The approved commit is on the source branch, but GitHub has not yet updated the PR head. Wait briefly, then retry the approved operation.",
                    409,
                )
            await asyncio.sleep(0.5 * (attempt + 1))

    async def preflight_update(self, row, allow_committed=False):
        if self.source["branch"].lower() in ("main", "master"):
            raise ServiceError(
                "Direct updates to main or master are forbidden. Choose a separate fix PR.",
                409,
            )
        if not github_token():
            raise ServiceError(
                "Configure GITHUB_TOKEN in backend/.env with Contents write and Pull requests read access, then restart.",
                503,
            )
        repo = await self.request("GET", self.prefix)
        if self.source["branch"] == repo.get("default_branch"):
            raise ServiceError(
                "Direct updates to the repository default branch are forbidden. Choose a separate fix PR.",
                409,
            )
        if not repo.get("permissions", {}).get("push"):
            raise ServiceError(
                "The token cannot push to the source repository. Grant access or explicitly choose a separate fix PR if permitted.",
                403,
            )
        branch = await self.request(
            "GET", self.prefix + "/branches/" + quote(self.source["branch"], safe="")
        )
        ref = await self.request(
            "GET",
            self.prefix + "/git/ref/heads/" + quote(self.source["branch"], safe=""),
        )
        actual = ref["object"]["sha"]
        if allow_committed and row.commit_sha and actual == row.commit_sha:
            await self.verify_pr(row, row.commit_sha)
            return None, None  # Reconcile an accepted update without another write.
        if branch.get("protected"):
            raise ServiceError(
                "The source branch is protected. Direct updates are refused; explicitly choose a separate fix PR.",
                403,
            )
        await self.verify_pr(row, self.source["sha"])
        return await self.preflight(row.proposal["files"])

    async def publish_update(self, workflow_id):
        """One deterministic commit, then a non-forced advance of the reviewed head.

        Commit identity/date are durable before POST, so a lost response creates
        the same Git object on retry. The SHA is durable before PATCH; retries
        reconcile an accepted ref update rather than append another commit.
        """
        from app.services.fix_service import assert_approved, update_workflow
        from app.services.workflow_service import begin, end

        async def approved():
            row = await asyncio.to_thread(
                assert_approved, workflow_id, self.lease_owner
            )
            if (
                row.publish_mode not in ("update_branch", "update_and_merge")
                or row.proposal["source"] != self.source
            ):
                raise ServiceError(
                    "This approval does not authorize updating the source branch.", 409
                )
            return row

        async def stage(key, operation):
            started = await asyncio.to_thread(begin, key, row.review_id)
            try:
                result = await operation()
            except BaseException as error:
                await asyncio.shield(
                    asyncio.to_thread(
                        end,
                        key,
                        started,
                        "Failed",
                        str(error)
                        if isinstance(error, ServiceError)
                        else "GitHub update interrupted.",
                        row.review_id,
                    )
                )
                raise
            await asyncio.to_thread(end, key, started, run_id=row.review_id)
            return result

        async def write(method, path, body):
            await approved()
            await self.current_source()
            await self.verify_pr(row, self.source["sha"])
            await approved()
            return await self.request(method, path, json=body)

        row = await approved()
        user, modes = await stage(
            "verify_branch", lambda: self.preflight_update(row, allow_committed=True)
        )
        if modes is not None and not row.commit_sha:

            async def create_tree():
                commit = await self.request(
                    "GET", self.prefix + "/git/commits/" + self.source["sha"]
                )
                return await write(
                    "POST",
                    self.prefix + "/git/trees",
                    {
                        "base_tree": commit["tree"]["sha"],
                        "tree": [
                            {
                                "path": safe_path(f["path"]),
                                "mode": modes[f["path"]],
                                "type": "blob",
                                "content": f["corrected"],
                            }
                            for f in row.proposal["files"]
                        ],
                    },
                )

            tree = await stage("apply_changes", create_tree)
            identity = row.git_identity or {
                "name": user["login"],
                "email": user.get("email")
                or f"{user['id']}+{user['login']}@users.noreply.github.com",
                "date": row.approved_at,
            }
            row = await asyncio.to_thread(
                update_workflow, workflow_id, git_identity=identity
            )
            commit = await stage(
                "create_commit",
                lambda: write(
                    "POST",
                    self.prefix + "/git/commits",
                    {
                        "message": f"fix: apply approved AI code review suggestions\n\nAI review: {workflow_id}:{row.proposal_hash}",
                        "tree": tree["sha"],
                        "parents": [self.source["sha"]],
                        "author": identity,
                        "committer": identity,
                    },
                ),
            )
            if not re.fullmatch(r"[a-f0-9]{40}", commit.get("sha", "")):
                raise ServiceError("GitHub returned an invalid commit SHA.", 502)
            row = await asyncio.to_thread(
                update_workflow, workflow_id, commit_sha=commit["sha"]
            )

        async def update_and_verify():
            commit = await self.request(
                "GET", self.prefix + "/git/commits/" + row.commit_sha
            )
            if [p.get("sha") for p in commit.get("parents", [])] != [
                self.source["sha"]
            ]:
                raise ServiceError(
                    "The published commit parent could not be verified.", 502
                )
            tree = await self.request(
                "GET",
                self.prefix + "/git/trees/" + commit["tree"]["sha"],
                params={"recursive": "1"},
            )
            original = await self.request(
                "GET",
                self.prefix + "/git/trees/" + self.source["sha"],
                params={"recursive": "1"},
            )

            def entries(value):
                return {
                    e["path"]: {k: e.get(k) for k in ("mode", "type", "sha")}
                    for e in value.get("tree", [])
                    if e.get("type") != "tree"
                }

            expected = entries(original)
            if tree.get("truncated") or original.get("truncated"):
                raise ServiceError(
                    "Published files could not be verified: truncated repository tree.",
                    502,
                )
            for file in row.proposal["files"]:
                raw = file["corrected"].encode("utf-8")
                sha = hashlib.sha1(
                    b"blob " + str(len(raw)).encode() + b"\0" + raw
                ).hexdigest()
                if file["path"] not in expected:
                    raise ServiceError(
                        "Approved file is absent from the original tree.",
                        502,
                    )
                expected[file["path"]] = {**expected[file["path"]], "sha": sha}
            if entries(tree) != expected:
                raise ServiceError(
                    "Commit contents differ from the exact approved files or modify unrelated files. Refusing the branch update.",
                    409,
                )
            if modes is not None:
                await write(
                    "PATCH",
                    self.prefix
                    + "/git/refs/heads/"
                    + quote(self.source["branch"], safe=""),
                    {"sha": row.commit_sha, "force": False},
                )
            ref = await self.request(
                "GET",
                self.prefix + "/git/ref/heads/" + quote(self.source["branch"], safe=""),
            )
            if ref["object"]["sha"] != row.commit_sha:
                raise ServiceError(
                    "The branch no longer points to the approved commit. GitHub update is not verified; inspect the PR and run a new review.",
                    409,
                )
            url = await self.verify_pr(row, row.commit_sha)
            return url

        url = await stage("verify_update", update_and_verify)
        await asyncio.to_thread(
            end,
            "update_complete",
            time.time(),
            detail="The source branch and existing pull request contain the approved commit.",
            run_id=row.review_id,
        )
        return url

    async def get_merge_target(self, row):
        from app.schemas.schemas import MergeTarget

        repository, number, _ = self.reviewed_pr(row)
        pr = await self.request("GET", f"/repos/{repository}/pulls/{number}")
        base = pr.get("base", {})
        if pr.get("state") != "open" or pr.get("merged") or pr.get("draft"):
            raise ServiceError(
                "Only an open, non-draft pull request can be approved for merging.", 409
            )
        if (base.get("repo") or {}).get("full_name", "").lower() != repository.lower():
            raise ServiceError(
                "The target repository does not match the reviewed pull request.", 409
            )
        try:
            target = MergeTarget(
                repository=repository, branch=base["ref"], sha=base["sha"]
            ).model_dump()
            validate_source(target)
        except (ValueError, KeyError):
            raise ServiceError(
                "GitHub did not return a valid merge target.", 502
            ) from None
        repo = await self.request("GET", f"/repos/{repository}")
        if not repo.get("permissions", {}).get("push"):
            raise ServiceError(
                "The GitHub account cannot merge into the target repository.", 403
            )
        if repo.get("allow_merge_commit") is not True:
            raise ServiceError(
                "This repository does not allow merge commits. Merge manually using its permitted method; the app will not change repository settings.",
                409,
            )
        return target

    async def preflight_merge(self, row, recovering=False):
        if row.publish_mode != "update_and_merge" or not row.merge_target:
            raise ServiceError(
                "Merging requires explicit approval of the target branch.", 409
            )
        repository, number, _ = self.reviewed_pr(row)
        pr = await self.request("GET", f"/repos/{repository}/pulls/{number}")
        head, base, target = pr.get("head", {}), pr.get("base", {}), row.merge_target
        if (
            target.get("repository") != repository
            or base.get("ref") != target.get("branch")
            or (base.get("repo") or {}).get("full_name", "").lower()
            != repository.lower()
            or head.get("ref") != self.source["branch"]
            or (head.get("repo") or {}).get("full_name", "").lower()
            != self.source["repository"].lower()
            or head.get("sha") != (row.commit_sha or self.source["sha"])
        ):
            raise ServiceError(
                "The PR head or target changed. No merge was authorized for these changes.",
                409,
            )
        if pr.get("merged"):
            return pr  # Receipt reconciliation must not depend on a retained source branch.
        if await self.get_merge_target(row) != target:
            raise ServiceError(
                "The target branch moved after approval. Inspect the PR and use a fresh review before merging.",
                409,
            )
        if not recovering and (
            pr.get("mergeable") is not True or pr.get("mergeable_state") != "clean"
        ):
            raise ServiceError(
                "GitHub has not marked this PR clean and mergeable. Resolve conflicts, required checks/reviews, or wait for GitHub to finish checking, then explicitly retry.",
                409,
            )
        return pr

    async def merge_approved(self, workflow_id):
        from app.services.fix_service import assert_approved, update_workflow
        from app.services.workflow_service import begin, end

        row = await asyncio.to_thread(assert_approved, workflow_id, self.lease_owner)
        started = await asyncio.to_thread(begin, "merge_pr", row.review_id)
        try:
            pr = await self.preflight_merge(row)
            repository, number, url = self.reviewed_pr(row)
            if not pr.get("merged"):
                if row.merge_requested:
                    raise ServiceError(
                        "A previous merge request is unconfirmed. Status was checked without sending another merge. Inspect GitHub before retrying.",
                        502,
                    )
                await asyncio.to_thread(assert_approved, workflow_id, self.lease_owner)
                await asyncio.to_thread(
                    update_workflow, workflow_id, merge_requested=True
                )
                try:
                    await asyncio.to_thread(
                        assert_approved, workflow_id, self.lease_owner
                    )
                    result = await self.request(
                        "PUT",
                        f"/repos/{repository}/pulls/{number}/merge",
                        json={
                            "sha": row.commit_sha,
                            "merge_method": "merge",
                            "commit_title": "Merge pull request with approved AI review fixes",
                        },
                    )
                except ServiceError as error:
                    if error.status_code in (401, 403, 409, 422, 429):
                        await asyncio.to_thread(
                            update_workflow, workflow_id, merge_requested=False
                        )
                    raise
                if result.get("merged") is False:
                    await asyncio.to_thread(
                        update_workflow, workflow_id, merge_requested=False
                    )
                    raise ServiceError(
                        "GitHub did not merge the pull request. Check required reviews, checks and repository rules before retrying.",
                        409,
                    )
                if result.get("merged") is not True:
                    raise ServiceError(
                        "GitHub returned an unconfirmed merge result. Check publishing status before taking another action.",
                        502,
                    )
                sha = result.get("sha", "")
                if not re.fullmatch(r"[a-f0-9]{40}", sha):
                    raise ServiceError(
                        "GitHub returned an unverified merge receipt. Check publishing status.",
                        502,
                    )
                row = await asyncio.to_thread(
                    update_workflow, workflow_id, merge_commit_sha=sha
                )
                pr = await self.preflight_merge(
                    await asyncio.to_thread(
                        assert_approved, workflow_id, self.lease_owner
                    )
                )
            sha = pr.get("merge_commit_sha", "")
            if (
                not pr.get("merged")
                or not re.fullmatch(r"[a-f0-9]{40}", sha)
                or (row.merge_commit_sha and row.merge_commit_sha != sha)
            ):
                raise ServiceError(
                    "GitHub has not confirmed the approved merge. Inspect the PR; no success is assumed.",
                    502,
                )
            commit = await self.request("GET", f"/repos/{repository}/git/commits/{sha}")
            if [p.get("sha") for p in commit.get("parents", [])] != [
                row.merge_target["sha"],
                row.commit_sha,
            ]:
                raise ServiceError(
                    "The merge commit does not match the approved source and target commits. Inspect GitHub before proceeding.",
                    409,
                )
            await asyncio.to_thread(
                update_workflow, workflow_id, merge_commit_sha=sha, pr_url=url
            )
            await asyncio.to_thread(
                end,
                "merge_pr",
                started,
                detail="GitHub confirmed the existing PR was merged into the approved target branch.",
                run_id=row.review_id,
            )
            return url
        except BaseException as error:
            await asyncio.shield(
                asyncio.to_thread(
                    end,
                    "merge_pr",
                    started,
                    "Failed",
                    str(error)
                    if isinstance(error, ServiceError)
                    else "Merge execution was interrupted; inspect GitHub status.",
                    row.review_id,
                )
            )
            raise

    async def publish(self, workflow_id: str, stage: str = "all"):
        from app.services.fix_service import assert_approved, update_workflow

        row = await asyncio.to_thread(assert_approved, workflow_id)
        if row.publish_mode != "fix_pr":
            raise ServiceError(
                "This approval does not authorize a separate fix PR.", 409
            )
        proposal = row.proposal
        branch = row.branch or f"ai-fix/review-{row.review_id[:8]}-{row.id[:12]}"
        if (
            not branch.startswith("ai-fix/review-")
            or branch in ("main", "master")
            or branch == self.source["branch"]
        ):
            raise ServiceError(
                "Invalid fix branch; refusing to modify the source branch.", 409
            )
        await asyncio.to_thread(update_workflow, workflow_id, branch=branch)
        marker = f"<!-- ai-fix:{workflow_id}:{row.proposal_hash} -->"
        params = {
            "state": "all",
            "head": self.source["repository"].split("/")[0] + ":" + branch,
            "base": self.source["branch"],
            "per_page": 100,
        }

        async def find_pr():
            prs = await self.request("GET", self.prefix + "/pulls", params=params)
            for pr in prs:
                if (
                    marker in (pr.get("body") or "")
                    and pr.get("head", {}).get("ref") == branch
                ):
                    if (pr.get("head", {}).get("repo") or {}).get(
                        "full_name", ""
                    ).lower() == self.source["repository"].lower():
                        return pr
            return None

        existing = await find_pr()
        if existing:
            return existing["html_url"]
        user, modes = await self.preflight(proposal["files"])
        ref_path = self.prefix + "/git/ref/heads/" + quote(branch, safe="")
        ref = await self.request("GET", ref_path, optional=True)
        if ref is None:
            await self.mutate(
                workflow_id,
                "POST",
                self.prefix + "/git/refs",
                json={"ref": "refs/heads/" + branch, "sha": self.source["sha"]},
            )
        elif ref["object"]["sha"] not in (self.source["sha"], row.commit_sha):
            raise ServiceError(
                "The fix branch was modified externally. Refusing to overwrite it.", 409
            )
        if stage == "branch":
            return None
        if not row.commit_sha:
            commit = await self.request(
                "GET", self.prefix + "/git/commits/" + self.source["sha"]
            )
            tree = await self.mutate(
                workflow_id,
                "POST",
                self.prefix + "/git/trees",
                json={
                    "base_tree": commit["tree"]["sha"],
                    "tree": [
                        {
                            "path": f["path"],
                            "mode": modes[f["path"]],
                            "type": "blob",
                            "content": f["corrected"],
                        }
                        for f in proposal["files"]
                    ],
                },
            )
            identity = row.git_identity or {
                "name": user["login"],
                "email": user.get("email")
                or f"{user['id']}+{user['login']}@users.noreply.github.com",
                "date": row.approved_at,
            }
            await asyncio.to_thread(update_workflow, workflow_id, git_identity=identity)
            commit = await self.mutate(
                workflow_id,
                "POST",
                self.prefix + "/git/commits",
                json={
                    "message": f"Fix reviewed issues ({workflow_id})",
                    "tree": tree["sha"],
                    "parents": [self.source["sha"]],
                    "author": identity,
                    "committer": identity,
                },
            )
            row = await asyncio.to_thread(
                update_workflow, workflow_id, commit_sha=commit["sha"]
            )
        if ref is None or ref["object"]["sha"] != row.commit_sha:
            await self.mutate(
                workflow_id,
                "PATCH",
                self.prefix + "/git/refs/heads/" + quote(branch, safe=""),
                json={"sha": row.commit_sha, "force": False},
            )
        if stage == "commit":
            return None
        issue_titles = [i["title"] for i in proposal["addressed_issues"]]
        title = ("Fix: " + "; ".join(issue_titles))[:240]
        body = "\n".join(
            [
                marker,
                "## Reviewed fixes",
                *["- " + t for t in issue_titles],
                "",
                "## Files",
                *[f"- `{f['path']}`: {f['explanation']}" for f in proposal["files"]],
                "",
                "## Validation",
                *[
                    f"- {v['name']}: {v['status']} — {v['detail']}"
                    for v in proposal["validation"]
                ],
                "",
                "## Remaining issues",
                *["- " + i["title"] for i in proposal["remaining_issues"]],
                "",
                "Source commit: `" + self.source["sha"] + "`",
                "Human approval recorded for proposal `" + row.proposal_hash + "`.",
                "AI verification is not proof of functional correctness. This PR is not automatically merged.",
            ]
        )
        if len(body) > 60000:
            body = (
                body[:59000]
                + "\n\nAdditional details are available in the approved proposal in AI Code Review Agent."
            )
        try:
            pr = await self.mutate(
                workflow_id,
                "POST",
                self.prefix + "/pulls",
                json={
                    "title": title,
                    "body": body,
                    "head": branch,
                    "base": self.source["branch"],
                    "draft": False,
                },
            )
        except ServiceError:
            # Recover a response lost after GitHub accepted the request.
            pr = await find_pr()
            if not pr:
                raise
        url = pr["html_url"]
        if not re.fullmatch(
            r"https://github\.com/"
            + re.escape(self.source["repository"])
            + r"/pull/[1-9][0-9]*",
            url,
            re.IGNORECASE,
        ):
            raise ServiceError("GitHub returned an unexpected pull request URL.", 502)
        return url
