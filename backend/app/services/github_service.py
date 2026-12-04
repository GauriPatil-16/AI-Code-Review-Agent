import ast
import asyncio
import base64
from pathlib import PurePosixPath

import httpx

from app.schemas.schemas import PRRequest
from app.services.auth_service import github_token
from app.services.groq_service import ServiceError

LANGUAGES = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".java": "java",
    ".cpp": "c++",
    ".cc": "c++",
    ".h": "c++",
}
TEXT_EXTENSIONS = set(LANGUAGES) | {
    ".md",
    ".txt",
    ".yaml",
    ".yml",
    ".json",
    ".toml",
    ".css",
    ".html",
    ".sql",
    ".sh",
    ".go",
    ".rs",
}


def source_language(filename, content):
    extension = PurePosixPath(filename).suffix.lower()
    if extension:
        return LANGUAGES.get(extension, "other")
    # Extensionless scripts are text inputs too. Parse only; never execute source.
    try:
        tree = ast.parse(content)
    except (SyntaxError, ValueError, RecursionError):
        return "other"
    if any(
        isinstance(
            node,
            (
                ast.FunctionDef,
                ast.AsyncFunctionDef,
                ast.ClassDef,
                ast.Import,
                ast.ImportFrom,
            ),
        )
        for node in tree.body
    ):
        return "python"
    return "other"


async def fetch_pull_request(url: str) -> dict:
    from app.services.workflow_service import begin, end

    request = PRRequest(url=url)
    owner, repo, _, number = request.url.split("/")[3:]
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if github_token():
        headers["Authorization"] = "Bearer " + github_token()
    async with httpx.AsyncClient(
        base_url="https://api.github.com",
        headers=headers,
        timeout=20,
        follow_redirects=False,
    ) as client:

        async def get(path, params=None):
            try:
                response = await client.get(path, params=params)
                if response.status_code == 404:
                    raise ServiceError(
                        "GitHub PR or file not found, or token lacks access.", 404
                    )
                if response.status_code in (401, 403, 429):
                    raise ServiceError(
                        "GitHub access denied or rate limit reached. Check token permissions.",
                        503,
                    )
                response.raise_for_status()
                return response.json()
            except httpx.TimeoutException:
                raise ServiceError("GitHub request timed out.", 504) from None
            except (httpx.HTTPError, ValueError):
                raise ServiceError(
                    "GitHub request failed. Check the URL and network access."
                ) from None

        prefix = f"/repos/{owner}/{repo}"
        fetching = await asyncio.to_thread(begin, "github")
        pr = await get(f"{prefix}/pulls/{number}")
        await asyncio.to_thread(end, "github", fetching)
        reading = await asyncio.to_thread(begin, "files")
        source_repo = (pr.get("head", {}).get("repo") or {}).get("full_name")
        # A PR's source commit may live in a fork. Read it from that repository,
        # never silently substitute a different branch or the base repository.
        import re

        source_prefix = prefix
        if source_repo:
            if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", source_repo):
                raise ServiceError(
                    "GitHub returned an unsupported source repository.", 422
                )
            source_prefix = "/repos/" + source_repo
        changed = await get(
            f"{prefix}/pulls/{number}/files", {"per_page": 100, "page": 1}
        )
        warnings, files, documents = [], [], []
        if pr.get("changed_files", len(changed)) > 100:
            warnings.append(
                "Only the first 100 changed-file metadata entries were fetched."
            )
        if sum(f.get("additions", 0) + f.get("deletions", 0) for f in changed) > 1000:
            warnings.append(
                "Large PR (over 1,000 changed lines). Only bounded context is reviewed."
            )
        remaining = 60000
        for item in changed:
            filename = item["filename"]
            extension = PurePosixPath(filename).suffix.lower()
            extensionless = not extension and not PurePosixPath(
                filename
            ).name.startswith(".")
            if item["status"] == "removed":
                warnings.append(
                    f"{filename}: deleted in this PR; no current source to review."
                )
                continue
            if extension not in TEXT_EXTENSIONS and not extensionless:
                warnings.append(f"{filename}: unsupported file type; not reviewed.")
                continue
            if not item.get("patch"):
                warnings.append(
                    f"{filename}: binary or missing text patch; not reviewed."
                )
                continue
            if len(files) >= 8 or remaining <= 0:
                warnings.append(
                    "Review limited to 8 text files and 60,000 source characters; remaining files omitted."
                )
                break
            if item.get("changes", 0) > 1000:
                warnings.append(
                    f"{filename}: large change; GitHub patch may be truncated."
                )
            # The API host is fixed. No raw_url from the repository is followed.
            from urllib.parse import quote

            try:
                blob = await get(
                    f"{source_prefix}/contents/{quote(filename, safe='/')}",
                    {"ref": pr["head"]["sha"]},
                )
                if (
                    not isinstance(blob, dict)
                    or blob.get("size", 0) > 200000
                    or blob.get("encoding") != "base64"
                ):
                    warnings.append(
                        f"{filename}: source too large or unsupported encoding; omitted."
                    )
                    continue
                content = base64.b64decode(blob["content"]).decode("utf-8")
            except (UnicodeError, ValueError, ServiceError):
                warnings.append(
                    f"{filename}: full source unavailable; omitted rather than scanning a diff as source."
                )
                continue
            if not content.strip() or "\x00" in content:
                warnings.append(f"{filename}: empty or binary content; not reviewed.")
                continue
            if len(content) > min(20000, remaining):
                warnings.append(f"{filename}: source exceeds context budget; omitted.")
                continue
            if any(
                marker in content
                for marker in ["<<<<<<< ", "\n=======\n", "\n>>>>>>> "]
            ):
                warnings.append(f"{filename}: possible merge conflict markers.")
            files.append(
                {
                    "path": filename,
                    "code": content,
                    "language": source_language(filename, content),
                    "diff": item["patch"][:15000],
                    "blob_sha": blob.get("sha"),
                }
            )
            remaining -= len(content)
        if not files:
            detail = "No reviewable text source found within PR limits."
            reasons = warnings[:8]
            if reasons:
                detail += " " + " ".join(reason[:300] for reason in reasons)
                if len(warnings) > len(reasons):
                    detail += f" {len(warnings) - len(reasons)} additional omission(s)."
            else:
                detail += " This PR has no changed files."
            await asyncio.to_thread(
                end,
                "files",
                reading,
                "Failed",
                detail,
                None,
                {"files_read": 0, "file_warnings": warnings},
            )
            raise ServiceError(detail, 422)
        # Best-effort repository guidelines at the reviewed commit, with the same fixed API host.
        try:
            guideline = await get(
                f"{source_prefix}/contents/CONTRIBUTING.md", {"ref": pr["head"]["sha"]}
            )
            if (
                isinstance(guideline, dict)
                and guideline.get("size", 0) <= 20000
                and guideline.get("encoding") == "base64"
            ):
                documents.append(
                    {
                        "path": "CONTRIBUTING.md",
                        "content": base64.b64decode(guideline["content"]).decode(
                            "utf-8"
                        ),
                    }
                )
        except (ServiceError, UnicodeError, ValueError):
            pass
        await asyncio.to_thread(
            end,
            "files",
            reading,
            "Completed",
            f"Read {len(files)} file(s) within review limits.",
            None,
            {"files_read": len(files)},
        )
        return {
            "title": pr["title"][:250],
            "repository_id": f"{owner}/{repo}@{pr['head']['sha']}",
            "source_reference": request.url,
            "language": files[0]["language"]
            if len({f["language"] for f in files}) == 1
            else "multiple",
            "files": files,
            "documents": documents,
            "warnings": warnings,
            "repository": f"{owner}/{repo}",
            "pull_request": {
                "repository": f"{owner}/{repo}",
                "number": int(number),
                "commit_id": pr["head"]["sha"],
                "base_sha": pr.get("base", {}).get("sha"),
            },
            "source": {
                "repository": (pr.get("head", {}).get("repo") or {}).get("full_name"),
                "branch": pr.get("head", {}).get("ref"),
                "sha": pr["head"]["sha"],
            },
            "changed_files": pr.get("changed_files", len(changed)),
            "reviewed_files": len(files),
        }


class GitHubReviewClient:
    """Fixed-host review API. No generic mutation or merge API is exposed."""

    def __init__(self, repository: str, number: int):
        import re

        if (
            not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository)
            or any(part in (".", "..") for part in repository.split("/"))
            or number < 1
        ):
            raise ServiceError("Invalid pull request identity.", 422)
        self.prefix = f"/repos/{repository}/pulls/{number}"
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

    async def request(self, method, path, **kwargs):
        try:
            response = await self.client.request(method, path, **kwargs)
        except httpx.TimeoutException:
            raise ServiceError("GitHub review request timed out.", 504) from None
        except httpx.HTTPError:
            raise ServiceError("GitHub review network request failed.", 502) from None
        status = response.status_code
        if status == 401:
            raise ServiceError(
                "GitHub rejected the token. Update backend GitHub credentials.", 401
            )
        if status == 429 or (
            status == 403
            and (
                response.headers.get("x-ratelimit-remaining") == "0"
                or response.headers.get("retry-after")
                or "rate limit" in response.text.lower()
            )
        ):
            raise ServiceError(
                "GitHub API rate limit reached. Wait before retrying.", 429
            )
        if status == 403:
            raise ServiceError(
                "GitHub permission denied. Pull requests write access is required on the PR repository.",
                403,
            )
        if status == 404:
            raise ServiceError(
                "GitHub pull request is missing or inaccessible to this token.", 404
            )
        if status in (409, 422):
            raise ServiceError(
                "GitHub rejected the review or diff location. Run a fresh PR review.",
                409,
            )
        if not 200 <= status < 300:
            raise ServiceError(
                "GitHub review service returned an unexpected response.", 502
            )
        try:
            return response.json()
        except ValueError:
            raise ServiceError(
                "GitHub review service returned invalid response data.", 502
            ) from None

    async def checked_files(self, proposal):
        """Check both diff endpoints: head alone does not bind a changed base."""
        pr = await self.request("GET", self.prefix)
        if (
            pr.get("head", {}).get("sha") != proposal["commit_id"]
            or pr.get("base", {}).get("sha") != proposal["base_sha"]
            or pr.get("state") != "open"
        ):
            raise ServiceError(
                "The PR head, base or state changed. Run a new PR review.", 409
            )
        files = []
        for page in range(1, 32):
            batch = await self.request(
                "GET", self.prefix + "/files", params={"per_page": 100, "page": page}
            )
            if not isinstance(batch, list):
                raise ServiceError("GitHub returned invalid diff data.", 502)
            files.extend(batch)
            if len(batch) < 100:
                break
        else:
            raise ServiceError("The PR diff exceeds supported pagination limits.", 422)
        # Read again after pagination to detect a moving comparison.
        after = await self.request("GET", self.prefix)
        if (
            any(
                after.get(key, {}).get("sha") != pr.get(key, {}).get("sha")
                for key in ("head", "base")
            )
            or after.get("state") != "open"
        ):
            raise ServiceError(
                "The PR changed while its diff was read. Run a new review.", 409
            )
        return files

    async def find_review(self, marker, commit_id):
        # Marker is a recovery key, not an authorization secret. Require the
        # token owner's review, exact commit and submitted COMMENT state too.
        user = await self.request("GET", "/user")
        if not isinstance(user.get("id"), int) or user["id"] < 1:
            raise ServiceError("GitHub could not confirm the posting account.", 502)
        for page in range(1, 101):
            batch = await self.request(
                "GET", self.prefix + "/reviews", params={"per_page": 100, "page": page}
            )
            if not isinstance(batch, list):
                raise ServiceError("GitHub returned invalid review data.", 502)
            for review in batch:
                if (
                    marker in (review.get("body") or "")
                    and review.get("commit_id") == commit_id
                    and review.get("state") == "COMMENTED"
                    and review.get("user", {}).get("id") == user.get("id")
                ):
                    return review
            if len(batch) < 100:
                return None
        raise ServiceError(
            "Cannot finish duplicate review checks within pagination limits.", 409
        )

    async def create_review(self, proposal):
        return await self.request(
            "POST",
            self.prefix + "/reviews",
            json={
                "commit_id": proposal["commit_id"],
                "event": "COMMENT",
                "body": proposal["body"],
                "comments": proposal["comments"],
            },
        )
