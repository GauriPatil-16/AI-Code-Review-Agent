# Automatic fixes and approved GitHub updates

New reviews with findings automatically queue a fix job. The existing review, history, assistant, RAG and MCP contracts remain available. Historical reviews without source snapshots must be reviewed again. Fix preparation is automatic; GitHub publication requires one explicit approval of the complete validated proposal.

When original Python cannot be parsed, validation also checks its available lexical block headers so a syntax repair cannot silently remove the original conditional branches or other known blocks. Comments and strings do not count as block headers. This conservative check supplements independent AI verification; it is not a proof of equivalent behavior. It also runs before approval and publishing to reject older proposals that removed blocks. Repair feedback includes exact scanner findings and independent-verifier explanations. Literal-comparison repairs must retain branches and their existing output strings rather than flattening the program to silence lint warnings. Missing Semgrep and Docker coverage remains partial/skipped.

## Explicit update and merge

**Update & Merge Pull Request** fetches `GET /api/fixes/{id}/merge-preview` and shows the real target repository, branch and SHA. **Confirm Update & Merge** authorizes `publish_mode: "update_and_merge"` with the exact `merge_target`. This merges the entire existing PR after committing the approved fixes to its existing source branch. No new branch or PR is created.

The backend validates the target at approval and execution, requires GitHub to report clean/mergeable, passes the corrected head SHA to the merge API, and verifies the resulting merged PR and merge commit parents. It does not bypass required checks/reviews or repository rules. Only merge-commit mode is supported. Failed merges can leave the already approved fix commit on the source branch; the app reports this explicitly. A known rejection may be retried; an uncertain request is reconciled with reads and is never blindly repeated. Update-only approvals never authorize merging. Existing database records remain in their original modes.

See [setup, permissions and race limitations](../README.md#demonstration-guide). Live merges require the concrete in-app confirmation and are not part of automated testing.

## Publishing modes

The existing approval endpoint accepts `publish_mode: "update_branch"` for **Approve & Update GitHub**, or `publish_mode: "fix_pr"` (the backward-compatible default) for a separate fix PR. Mode is stored with approval and cannot change in flight. Direct mode commits only the approved file replacements to the existing PR source branch, verifies the resulting commit tree and reads back the updated PR head. These modes do not merge. The separately confirmed `update_and_merge` mode below supports the explicitly requested PR merge. Its confirmation lists repository, branch, reviewed SHA and files. Pasted snippets cannot publish.

Direct mode refuses main/master/default/protected branches, closed or retargeted PRs, stale heads, unsafe paths, changed original blobs and insufficient permissions. A complete tree comparison before the branch update proves that the generated commit contains only approved replacements, with unrelated paths/modes preserved. The source ref advances without force. Repeated approvals and response-loss retries reuse the stored commit; they do not append duplicate commits. Success is `GitHub Updated` with the original PR URL and actual commit SHA.

After a failed direct update, retry first to reconcile a potentially accepted write. Alternatively, explicitly approve a separate fix PR; the backend verifies the source head is still unchanged before changing modes. No fallback happens automatically. Direct publishing needs Contents write and Pull requests read on the appropriate source/base repositories; PR creation or comments additionally need Pull requests write.

See [direct update setup, REST details, demonstration and concurrency limits](../README.md#api-documentation). Live direct writes were not performed during automated verification. New database migrations preserve legacy approvals as `fix_pr`.

## Architecture

```mermaid
flowchart TD
    A[Fetch immutable source] --> B[Existing static analysis and RAG]
    B --> C[Existing Groq review]
    C --> D[Save review and immutable source snapshot]
    D --> E[Queue persistent fix job]
    E --> F[Generate minimal multi-file fixes]
    F --> G[Syntax, interfaces, scanners and independent AI verification]
    G --> H[Existing tests in restricted Docker when available]
    H --> I{Validation valid?}
    I -->|Bounded repair| F
    I -->|Attempts exhausted| X[Failed: no publication]
    I -->|Yes| J[Compute actual diff and proposal hash]
    J --> K[LangGraph interrupt: awaiting approval]
    K -->|Reject| L[Resume, discard proposal and delete checkpoints]
    K -->|Approve exact hash| M[Resume persisted graph]
    M --> N[Verify permissions and unchanged source commit]
    N --> O[Create unique ai-fix branch]
    O --> P[Create deterministic commit; update fix branch]
    P --> Q[Create or recover existing PR]
    Q --> R[Return actual GitHub URL; never merge]
```

`review_agent.py` retains the existing graph and queues the continuation after saving the review. `fix_agent.py` uses LangGraph `interrupt()` and `Command(resume=...)` with the official asynchronous SQLite checkpointer. New tables in the existing SQLite database retain source snapshots, proposals, approval hashes, decisions, job leases and publication results. Existing review columns are unchanged.

The worker claims jobs atomically and renews a lease. After a crashed process, the lease expires after two minutes. Approval pauses indefinitely and survives restart. Recovery uses the exact durable approved proposal, without regenerating source. Unique deterministic branch names, fixed commit metadata and PR markers prevent duplicate reachable commits/PRs on retries. GitHub write calls recheck approval and the source branch. Merging is available only with explicit `update_and_merge` approval, using the same decision endpoint and an approved target preview. The graph reuses its publication nodes for the approved publishing mode; direct mode emits its own actual execution events.

## API

| Method | Endpoint | Behavior |
| --- | --- | --- |
| POST | `/api/reviews/{review_id}/fix` | Enqueue or return existing job; HTTP 202 |
| GET | `/api/reviews/{review_id}/fix` | Current job or `null` |
| GET | `/api/fixes/{workflow_id}` | Status, files, diffs, validation and actual PR URL |
| POST | `/api/fixes/{workflow_id}/decision` | Approve/reject an exact proposal hash |
| POST | `/api/fixes/{workflow_id}/retry` | Retry unchanged, previously approved failed publication |

Decision body:

```json
{"decision":"approve","proposal_hash":"<64-character hash returned with the proposal>"}
```

Use `"reject"` to discard. Clients cannot supply replacement files, commits, repositories, branches or arbitrary graph-resume payloads to this endpoint. All publication inputs come from persisted server state. Altered hashes, invalid validation, conflicting decisions, moved source commits and insufficient permissions block publication. Duplicate approvals return the existing workflow. Unapproved browser origins are rejected by these routes.

Direct publication additionally uses `Updating GitHub` and `GitHub Updated`. The explicit combined mode adds `Merging Pull Request` and `Pull Request Merged`. Existing statuses: `Analyzing`, `Generating Fixes`, `Validating`, `Awaiting Approval`, `Approved`, `Creating Pull Request`, `Pull Request Created`, `Rejected`, `Failed`.

## Validation and security

- Python is parsed without importing or executing it. Existing named Python functions/classes and signatures must remain present.
- Existing Ruff/Semgrep integrations scan original and corrected files. New static findings or configured scanner failures block validation. Claimed scanner fixes require reduced matching scanner evidence.
- Separate structured Groq verification must confirm claimed issue resolution, preservation of unrelated behavior and no unintended changes. Unsupported/uncertain verdicts block approval and trigger a bounded repair attempt. AI verification is not a correctness proof.
- Diffs and line counts are computed from actual source. Paths must match reviewed files and cannot traverse directories or target hidden files, configuration, dependency manifests or GitHub workflows.
- Corrected files are prepared in temporary workspaces. Local checkouts are not edited. In separate fix PR mode, the original GitHub branch is not edited; direct mode advances only the explicitly approved source branch. Publication verifies original Git blob identity and preserves regular-file modes at the reviewed commit.
- Existing tests run only in the restricted container runner. Both baseline and corrected snapshots are tested. Corrected test failures block publication. Missing prerequisites are explicitly skipped, never passed.
- Rejection discards corrected files and removes graph checkpoints. Approval records retain the decision and proposal fingerprint. Deleting a review revokes unused publication approval.
- API keys remain in backend configuration, never frontend responses or container environment. No GitHub mutation tool is exposed through MCP.

## Optional test sandbox

Docker is optional for the app and required for safe repository test execution. There is no host-execution fallback. Build the dedicated trusted image manually from the project root when Docker is installed:

```powershell
docker build -f backend/sandbox.Dockerfile -t code-review-sandbox:local backend
```

This image contains Python and pytest. For additional project dependencies, provision a trusted image in advance and configure `FIX_SANDBOX_IMAGE`. The runner never uses repository-supplied Dockerfiles/install scripts or downloads dependencies/images during validation.

The container has no network, a read-only root filesystem and source mount, non-root user, dropped capabilities, no additional privileges, process/memory/CPU/time/output limits, and temporary `/tmp`. Keys, host environment and the Docker socket are not forwarded. Use a dedicated Docker host for higher-risk repositories; container isolation is defense in depth rather than a guarantee against runtime/kernel vulnerabilities.

The bounded test snapshot supports Python repositories with at most 100 Python/config files and 500 KB. Other assets, Python versions, native dependencies, network services or credentials may be unsupported. Missing dependencies cause honest test failures. Other languages retain available syntax/static/AI checks, with repository tests marked skipped. `compose.yaml` does not expose the host Docker socket, so tests are skipped in that deployment without an independently secured runner.

Configuration defaults in backend `.env`:

```dotenv
FIX_MAX_ATTEMPTS=2
FIX_SANDBOX_IMAGE=code-review-sandbox:local
FIX_TEST_TIMEOUT=60
FIX_WORKER_ENABLED=true
```

## GitHub permissions

With browser login enabled, connect through the masked token form; the encrypted connection credential is used by approved workflows. Only legacy mode (`GITHUB_LOGIN_REQUIRED=false`) reads `GITHUB_TOKEN` from private `backend/.env`. Prefer a fine-grained token for the reviewed source repository with **Contents: read/write**, **Pull requests: read/write**, and metadata read access. The authenticated account must have push access. Organization approval/SSO and repository policies may impose additional restrictions.

For fork PRs, the token needs access to the fork containing the reviewed source branch. The fix PR is created in that repository targeting that source branch. Deleted/inaccessible branches fail clearly; the app never substitutes `main`, `master` or the upstream base branch. GitHub has no transaction spanning all these requests: concurrent external branch changes can leave an approved fix branch without a completed PR. Failures are reported, without automatic rollback or merging.

References: [Git trees and permissions](https://docs.github.com/en/rest/git/trees#create-a-tree), [PR creation](https://docs.github.com/en/rest/pulls/pulls#create-a-pull-request), [Git references](https://docs.github.com/en/rest/git/refs), [LangGraph interrupt/resume](https://docs.langchain.com/oss/python/langgraph/interrupts).

## Demonstration

1. Install updated backend requirements and start the existing app as described in README. Existing Groq configuration is reused.
2. Paste a small Python function with an explicit bug contract, such as requiring `ValueError` for a zero divisor. Complete the review; the fix job starts automatically.
3. At **Awaiting Approval**, inspect the original/corrected code, diff, addressed/remaining issues and validation details. Copy the fix. Pasted snippets have no GitHub destination, so PR approval is disabled.
4. For publication, configure a token and review a PR in a disposable repository/branch you control. Inspect every file and skipped check.
5. Choose **Reject Changes** first to demonstrate that no GitHub write is requested.
6. Run a fresh review. Choose **Approve & Create Pull Request**, then **Confirm Approval** only after reviewing the complete proposal. The backend records the exact hash and source commit before any write.
7. Wait for **Pull Request Created** and use **View Pull Request on GitHub**. Verify that the original branch was not directly changed and the PR was not merged.
8. Repeat approval to get the existing result. Separately move a source branch before approval to demonstrate the fresh-review requirement.
9. Reload/restart while awaiting approval to demonstrate persistence. An unchanged approved publication can use **Retry Approved Pull Request** after a transient failure.

## Verification and limitations

Development GitHub writes are mocked. Automated tests cover generation, invalid-fix repair, syntax/interface/static regressions, no writes before approval, rejection, exact-hash/source checks, permissions, retries, missing checkpoints, duplicate publication, unsafe paths, multi-file fixes and sandbox flags. Frontend tests cover comparison, validation, both themes, confirmation/cancellation, rejection, progress, duplicate submissions, snippets and returned PR URLs. Existing review/history tests remain enabled.

Actual verification on November 24, 2026:

| Check | Result |
| --- | --- |
| Full backend pytest suite | 118 passed; 25 opt-in live quality benchmarks skipped |
| Frontend Vitest suite | 42 passed |
| Backend isolated Ruff checks and frontend ESLint | Passed |
| Live Groq review → fix → independent verification | Validated one Python snippet in one attempt; reached Awaiting Approval in a temporary database |
| Live snippet validation | Python syntax passed; static coverage partial; existing repository tests skipped; no GitHub destination or writes |
| Browser QA with intercepted synthetic API responses | Actual Monaco comparison/highlighting, diff, light/dark themes, 390px layout, confirmation, cancellation, rejection, returned PR URL; no runtime exceptions |
| Real GitHub write operations | Not performed; write paths tested with mocks only |
| Real Docker repository test execution | Not performed; Docker unavailable on this machine |

The existing FastMCP dependency still emits an Authlib deprecation warning. No application rebuild was performed.

Live generative quality and preservation of all business behavior cannot be guaranteed. This remains a local single-user app without multi-user authentication or user-scoped approval ownership. Bind to localhost; add an authenticated gateway before sharing. Fix proposals/source are stored locally and sent to the configured Groq service. No real GitHub writes are performed during development verification.

Modified areas: existing review graph, database/models, GitHub reader, Groq service, schemas, config, application lifespan and requirements; new focused fix graph/service/validator/GitHub writer/routes; existing review UI/editor/copy control/API/styles and new `FixPanel`; backend fix tests, frontend regressions, sandbox Dockerfile and documentation. The project is extended, not replaced.

Implementation file inventory (relative to project root):

```text
backend/app/agents/review_agent.py
backend/app/agents/fix_agent.py
backend/app/core/config.py
backend/app/database/db.py
backend/app/database/models.py
backend/app/main.py
backend/app/routes/fixes.py
backend/app/routes/history.py
backend/app/schemas/schemas.py
backend/app/services/fix_service.py
backend/app/services/fix_validation.py
backend/app/services/github_fix_service.py
backend/app/services/github_service.py
backend/app/services/groq_service.py
backend/app/services/review_service.py
backend/requirements.txt
backend/.env.example
backend/sandbox.Dockerfile
backend/tests/conftest.py
backend/tests/test_fixes.py
backend/tests/test_github.py
frontend/src/components/review/ReviewResults.jsx
frontend/src/components/review/FixPanel.jsx
frontend/src/components/review/CodeEditor.jsx
frontend/src/components/common/MarkdownContent.jsx
frontend/src/services/api.js
frontend/src/styles/index.css
frontend/src/App.test.jsx
README.md
docs/AUTO_FIX.md
```
## GitHub token connection

Enable `GITHUB_LOGIN_REQUIRED=true`, restart the backend, then paste a GitHub personal access token into the frontend's masked field and click **Connect GitHub**. No OAuth App registration is required. The backend validates the account and stores the token encrypted; all existing review, approval, source-branch update and explicitly confirmed merge services reuse it. The first account owns the local workspace and existing history. **Disconnect** revokes the browser session; already-approved background jobs retain access to the encrypted connection. See the [README](../README.md#github-connection) for permissions, session security and setup. Legacy local mode (`false`) still uses backend `GITHUB_TOKEN`.
