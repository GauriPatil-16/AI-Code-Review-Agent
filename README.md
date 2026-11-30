# AI Code Review Agent

**Review code. Find issues. Improve faster.**

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Backend-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-19-149ECA?logo=react&logoColor=white)
![Vite](https://img.shields.io/badge/Vite-7-646CFF?logo=vite&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-Workflows-1C3C3C)
![Groq](https://img.shields.io/badge/Groq-Primary_AI-F55036)
![SQLite](https://img.shields.io/badge/SQLite-Persistence-003B57?logo=sqlite&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-3_Tools-333333)

A local developer workspace for reviewing pasted source and GitHub pull requests. It combines static-analysis evidence, repository context, structured AI findings, persistent review history, and fixes published only with human approval.

The existing interface contains Dashboard, Code Review, AI Assistant, Review History, and Settings, with Monaco code comparison and light/dark themes. Groq is the primary AI provider; an optional configured Gemini fallback handles supported failures. No Ollama installation is required.

## Contents

[Objectives](#problem-solution-and-objectives) · [Features](#implemented-features) · [Stack](#technology-stack) · [Architecture](#system-architecture) · [Workflow](#project-workflow) · [Structure](#folder-structure-and-responsibilities) · [Installation](#installation-on-windows) · [Configuration](#environment-configuration) · [Execution](#run-the-project) · [API](#api-documentation) · [Demonstration](#demonstration-guide) · [Security](#security-and-data-handling) · [Screenshots](#application-screenshots) · [Testing](#testing-and-verification) · [Limitations](#troubleshooting-and-limitations)

## Problem, solution, and objectives

Routine reviews require developers to inspect style problems, obvious defects, security risks, and missing edge-case tests. Findings need context, and proposed changes need human review before publication.

This project brings retrieval, static checks, AI analysis, history, and approved GitHub operations into one workspace. Its objectives are to:

- Produce findings with severity, category, source, explanation, and suggested fixes.
- Review immutable PR source alongside its diff and available guidelines.
- Show execution progress, omitted files, unavailable tools, and validation evidence.
- Preserve successful reviews and source snapshots for later inspection.
- Separate analysis, local selection, comment posting, code updates, and merging through explicit approval steps.
- Reuse backend services through REST and three MCP tools.

## Implemented features

| Area | Existing implementation |
| --- | --- |
| Dashboard | Database-derived totals, severity counts, recent reviews, and activity |
| Code review | Pasted source, language selection, instructions, findings, and suggested code |
| GitHub review | PR metadata, diff, bounded full source at the reviewed SHA, available CONTRIBUTING.md |
| Static checks | Ruff for Python; small bundled Semgrep rule set when installed |
| Repository context | Chroma, deterministic local lexical embeddings, cited chunks |
| Progress | Persisted stage events, SSE reconnect/replay, polling fallback |
| Fix workspace | Monaco original/corrected comparison, line-linked issues, file selection, validation |
| Approved GitHub operations | Inline comments and summary; source-branch updates; separate fix PRs; separately confirmed merging |
| Sandbox tests | Optional bounded Python repository tests during fix validation, using restricted Docker execution |
| Assistant | Explain, find bugs, fix, optimize, refactor, generate unit tests, review security |
| History | Search, language filtering, pagination, inspection, Markdown export, confirmed deletion |
| GitHub connection | Masked token entry, encrypted backend storage, cookie sessions, optional OAuth compatibility |
| Webhooks | Signed PR events schedule an in-process review; no automatic comment publication |
| MCP | review_pull_request, scan_file, suggest_tests over stdio |

Generated tests are suggestions. Generating tests does not execute them. Skipped scans and sandbox checks are disclosed rather than treated as passes.

## Technology stack

| Layer | Technologies |
| --- | --- |
| Frontend | React 19, Vite 7, React Router, Tailwind CSS 4, Axios |
| Review interface | Monaco Editor, Recharts, Lucide, React Markdown |
| Backend | Python, FastAPI, Uvicorn, Pydantic, pydantic-settings |
| Workflows | LangGraph review/fix graphs, SQLite-backed fix checkpoints |
| AI | Groq SDK; optional Gemini REST fallback |
| GitHub | REST API through HTTPX; HMAC webhook validation |
| Storage | SQLite, SQLAlchemy, local Chroma |
| Analysis and isolation | Ruff, optional Semgrep, Python AST validation, subprocesses, optional Docker |
| Integration | FastMCP stdio server |
| Tests | pytest, pytest-asyncio, pytest-cov, Vitest, React Testing Library, ESLint |

Declarations: [backend requirements](backend/requirements.txt), [frontend package](frontend/package.json), and the retained npm lockfile. Python requirements use version ranges rather than a complete dependency lockfile.

## System architecture

```mermaid
flowchart LR
    UI[React browser interface] -->|REST and SSE| API[FastAPI routes and authentication]
    Hook[Signed GitHub webhook] --> API
    MCP[FastMCP stdio tools] --> Services[Shared Python services]
    API --> Services
    Services --> GH[GitHub REST API]
    Services --> Review[LangGraph review]
    Review --> Scan[Ruff and optional Semgrep]
    Review --> Worker[Isolated context worker]
    Worker --> Chroma[(Chroma lexical index)]
    Review --> AI[Groq primary / optional Gemini fallback]
    Review --> DB[(SQLite history and events)]
    Services --> Fix[LangGraph fixes]
    Fix --> AI
    Fix --> Docker[Optional Docker Python tests]
    Fix --> DB
    Services --> Approval[Exact human approval checks]
    Approval -->|Comments, commits, PRs, optional merge| GH
```

The frontend owns presentation and input. Routes enforce contracts; services own integration and persistence; agents sequence review/fix work. REST and MCP reuse services. Source and context go to the configured AI provider, while GitHub credentials remain in the backend.

## Project workflow

```mermaid
flowchart TD
    Start[Open app and connect GitHub when required] --> Input{Choose input}
    Input --> Code[Paste code and instructions]
    Input --> PR[Enter PR URL]
    PR --> Fetch[Fetch diff and immutable source]
    Code --> Validate[Validate and bound source]
    Fetch --> Validate
    Validate --> Scan[Run available static checks]
    Scan --> Context[Retrieve repository context]
    Context --> AI[Generate structured review]
    AI --> Findings[Validate findings and locations]
    Findings --> Save[Save review, source snapshot and events]
    Save --> Results[Display findings and warnings]
    Save --> Issues{Findings exist?}
    Issues -->|Yes| Queue[Queue automatic fix proposal]
    Queue --> Fix[Generate and validate candidate fixes]
    Fix --> Tests[Docker tests or disclosed skipped checks]
    Tests --> Select[Inspect and select files]
    Select --> Approve{Explicit publication approval?}
    Approve -->|No| Local[Keep local proposal or reject]
    Approve -->|Yes| Publish[Recheck source and publish exact changes]
    Publish --> Merge{Separate merge confirmation?}
    Merge -->|Yes| Target[Verify target and request merge]
    Results --> Preview[Optional GitHub comment preview]
    Preview --> Confirm{Approve exact comment proposal?}
    Confirm -->|Yes| Comments[Publish one COMMENT review]
    Results --> Other[History, export, assistant, generated test suggestions]
```

Review generation never authorizes comments, commits, or merging. Changed source invalidates the relevant snapshot. Context failures can continue with warnings. The context worker is limited to 30 seconds; the default complete review timeout is 210 seconds. Fix proposal processing is a separate queued workflow.

## Folder structure and responsibilities

```text
ai-code-review-agent/
|-- README.md
|-- TEST_CASES.md               # Evaluation cases and expected review outputs
|-- EVALUATION_REPORT.md        # Executed results, metrics and limitations
|-- run-tests.ps1               # Single-command automated and live evaluation
|-- evaluation/
|   |-- bug-repository/        # Independent local Git repo: 25 defects + 5 controls
|   |-- results/               # JUnit, live findings, usage and timing evidence
|   |-- metrics.py             # Explicit one-to-one seeded-label scoring
|   |-- run_live.py            # Isolated real-Groq synthetic PR benchmark
|   |-- write_report.py        # Reports generated from execution artifacts
|   |-- fixture-commit.json
|   `-- pricing.json           # Dated reference rates, not invoices
|-- start-backend.ps1          # Windows launcher with project-relative paths
|-- compose.yaml               # Optional application container packaging
|-- .gitignore
|-- backend/
|   |-- app/
|   |   |-- main.py            # App, middleware, startup and shutdown
|   |   |-- core/              # Settings and backend-root path resolution
|   |   |-- routes/            # HTTP auth, review, GitHub, fixes, history, assistant, dashboard
|   |   |-- schemas/           # Validated request/response models
|   |   |-- services/          # Integrations, persistence, validation, workflow events
|   |   |-- agents/            # Review and fix LangGraph orchestration
|   |   |-- prompts/           # Review, assistant, and test-generation instructions
|   |   |-- database/          # Models, connections, additive migrations
|   |   |-- rag/               # Lexical context service and isolated worker
|   |   `-- mcp/               # Shared-service protocol tools
|   |-- tests/                 # API, graph, integration, safety tests; 25 bug fixtures
|   |-- data/                  # PRIVATE existing database/context; Git-ignored
|   |-- .env                   # PRIVATE existing settings; Git-ignored
|   |-- .env.example
|   |-- requirements.txt
|   |-- pytest.ini
|   |-- Dockerfile
|   |-- sandbox.Dockerfile
|   `-- .dockerignore
|-- frontend/
|   |-- src/
|   |   |-- pages/             # Five application screens
|   |   |-- components/        # Common, layout, dashboard, review, assistant UI
|   |   |-- context/           # Theme state
|   |   |-- services/          # API client, local URL resolution, related tests
|   |   |-- styles/            # Existing application styling
|   |   |-- assets/            # Existing assets
|   |   |-- App.jsx            # Routes and app composition
|   |   `-- main.jsx           # Browser entry point
|   |-- public/
|   |-- package.json
|   |-- package-lock.json
|   |-- vite.config.js
|   |-- eslint.config.js
|   |-- index.html
|   |-- .env.example
|   |-- Dockerfile
|   `-- .dockerignore
`-- docs/
    |-- SPEC.md                # Implemented scope and objectives
    |-- ARCHITECTURE.md        # Components and data flow
    |-- LLD.md                 # Detailed contracts and design
    |-- AUTO_FIX.md            # Validation, approval, and publication details
    |-- TEST_CASES.md          # Scenarios and quality-evaluation procedure
    `-- screenshots/          # Existing interface captures
```

Generated virtual environments, node_modules, dist, caches, logs, and .local-runtime are local working artifacts, not application modules. Existing environments/data are preserved and generated artifacts are excluded from source submission. The application already separates responsibilities; package directories and imports have not been relocated.

## Installation on Windows

### Prerequisites

- Python 3.11+; this laptop uses Python 3.11.9.
- A Vite-7-compatible Node runtime; the project was developed for Node 22.12+/24 and is currently tested on this laptop's Node 26.
- Groq API access; GitHub access for authenticated PR operations.
- Microsoft Visual C++ x64 Redistributable for native Chroma dependencies. Runtime 14.52.37029 is installed on this laptop.
- Docker is optional, needed for sandbox tests/container execution only.

Keep existing backend/.env, frontend/.env, and all backend/data. Preserve GITHUB_SESSION_KEY with database backups: it decrypts the stored token. Never overwrite private settings with an example file. Moving project files does not transfer browser cookies.

Virtual environments contain machine-specific paths. This laptop's working environment is the root .venv_clean; the copied backend/.venv is not the recommended runtime.

### Backend dependencies

From the root, only when a working local environment is not already available:

```powershell
py -3.11 -m venv .venv_clean
.\.venv_clean\Scripts\python.exe -m pip install -r backend\requirements.txt
if (-not (Test-Path backend\.env)) {
    Copy-Item backend\.env.example backend\.env
}
```

Edit private backend settings in your editor. Do not put credentials into commands, screenshots, or Git.

### Frontend dependencies

```powershell
cd frontend
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
npm.cmd ci
```

Reuse the working installation when dependencies are already present. npm.cmd avoids the PowerShell execution-policy restriction on npm.ps1.

## Environment configuration

Backend settings load from backend/.env independently of the launch directory. OS environment variables take precedence. Relative SQLite/Chroma paths resolve under backend.

| Variable | Purpose / default |
| --- | --- |
| GROQ_API_KEY | Private primary AI credential |
| GROQ_MODEL | Configured default: openai/gpt-oss-120b |
| GEMINI_API_KEY | Optional private fallback credential |
| GEMINI_MODEL | Configured default: gemini-3.5-flash-lite; availability depends on account/provider |
| GEMINI_FALLBACK_ENABLED | true; a nonempty fallback key is also required |
| GITHUB_LOGIN_REQUIRED | Example configuration: true; class default if omitted: false |
| GITHUB_TOKEN | Credential for legacy mode only, when browser login is disabled |
| GITHUB_SESSION_KEY | Token encryption key, generated/saved if required and absent |
| GITHUB_SESSION_HOURS | Default 8; enforced range 1–24 hours |
| GITHUB_CLIENT_ID / GITHUB_CLIENT_SECRET | Optional OAuth compatibility, unnecessary for the token form |
| GITHUB_OAUTH_CALLBACK_URL | http://localhost:8000/api/auth/github/callback |
| FRONTEND_URL | http://localhost:5173 |
| GITHUB_WEBHOOK_SECRET | Optional private HMAC secret |
| DATABASE_URL | sqlite:///./data/reviews.db |
| CHROMA_PATH | ./data/chroma |
| CORS_ORIGINS | JSON list permitting localhost and 127.0.0.1 on port 5173 by default |
| PROVIDER_TIMEOUT / REVIEW_TIMEOUT / SCANNER_TIMEOUT | 60 / 210 / 25 seconds |
| FIX_MAX_ATTEMPTS | 2 |
| FIX_SANDBOX_IMAGE | code-review-sandbox:local |
| FIX_TEST_TIMEOUT | 60 seconds |
| FIX_WORKER_ENABLED | true; controls queued proposal processing |

Frontend settings are public, build-time configuration:

```dotenv
VITE_API_BASE_URL=http://localhost:8000
```

Never put secrets in VITE_* variables. Restart the relevant process after configuration changes.

### GitHub connection

Use the application's **Connect GitHub** form with a personal access token belonging to the workspace owner. For approved code updates and comments, select the required repositories and permit Contents and Pull requests read/write access. Account rights, branch protection, token restrictions, and organization approval still apply.

Identity is validated before session creation. The first connected account owns this local workspace; another account cannot take over existing history. Reconnect as that same owner on a new laptop. ChatGPT's GitHub connection is separate from this application's token form.

## Run the project

Use two terminals, each starting in the project root.

**Terminal 1 — backend**

```powershell
powershell -ExecutionPolicy Bypass -File .\start-backend.ps1
```

The existing launcher selects a working environment, adds scanner tools to PATH, changes to backend, and starts Uvicorn on port 8000 without reload so Windows retains subprocess support.

Equivalent manual command for this laptop:

```powershell
$env:PATH = (Join-Path (Get-Location) '.venv_clean\Scripts') + ';' + $env:PATH
cd backend
..\.venv_clean\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

**Terminal 2 — frontend**

```powershell
cd frontend
npm.cmd run dev
```

Open **[http://localhost:5173](http://localhost:5173)**. API health and documentation are served on backend port 8000. Reuse existing processes if both services are running; avoid duplicate launches. Stop a terminal-owned service with Ctrl+C.

### Optional Docker execution

The existing packaging starts from the root using `docker compose up --build`. Its named review-data volume is separate from this laptop's backend/data; switching to Docker does not import local history. Do not remove that volume to troubleshoot the app. Docker execution has not been verified on this laptop.

Prepare the separate optional Python sandbox image with:

```powershell
docker build -f backend/sandbox.Dockerfile -t code-review-sandbox:local backend
```

The runner requires an existing trusted image and never pulls one during review. Application containers do not automatically provide a Docker daemon inside the backend container.

## API documentation

The running backend publishes Swagger UI at http://localhost:8000/docs, ReDoc at /redoc, and the exact schema at /openapi.json. Those schemas are authoritative for fields and response models.

| Area | Method and route | Purpose |
| --- | --- | --- |
| Health | GET /health | Status and version |
| Auth | GET /api/auth/session | Browser session status, never the GitHub token |
| Auth | POST /api/auth/token; POST /api/auth/logout | Connect token / revoke browser session |
| OAuth | GET /api/auth/github/login; GET /api/auth/github/callback | Optional compatibility flow |
| Review | POST /api/review/code; POST /run | Synchronous review; /run is an alias |
| Review | POST /api/review/github | Synchronous PR review |
| Jobs | POST /api/review/code/jobs; POST /api/review/github/jobs | Start review and return workflow identity |
| Progress | GET /api/reviews/{review_id}/workflow; GET /api/reviews/{review_id}/events | Snapshot / SSE replay |
| History | GET /api/reviews; GET /api/reviews/{review_id} | Search/filter/paginate / inspect |
| Source/history | GET /api/reviews/{review_id}/files; DELETE /api/reviews/{review_id} | Source snapshot / deletion |
| Assistant | POST /api/assistant/chat; POST /api/assistant/generate-tests | Conversation / generated test suggestions |
| Dashboard | GET /api/dashboard/stats; GET /api/dashboard/activity | Saved totals / seven-day activity |
| Settings | GET /api/settings/status | Provider metadata check and tool availability |
| Context | POST /api/rag/index | Index supplied text documents |
| Webhook | POST /api/webhooks/github | Signed payload validation and scheduling |
| Comments | GET /api/reviews/{review_id}/github-review | Saved preview/publication status |
| Comments | POST /api/reviews/{review_id}/github-review/preview | Prepare exact proposal, no posting |
| Comments | POST /api/reviews/{review_id}/github-review/publish | Approve and publish saved proposal |
| Comments | POST /api/reviews/{review_id}/github-review/reconcile | Resolve uncertainty without reposting |
| Fixes | POST /api/reviews/{review_id}/fix; GET /api/reviews/{review_id}/fix | Queue / inspect workflow |
| Fixes | GET /api/fixes/{workflow_id} | Workflow detail |
| Fixes | POST /api/fixes/{workflow_id}/selection | Revalidate selected files |
| Fixes | POST /api/fixes/{workflow_id}/decision | Approve/reject exact proposal and publication mode |
| Fixes | GET /api/fixes/{workflow_id}/merge-preview | Verify target before confirmation |
| Fixes | POST /api/fixes/{workflow_id}/retry | Retry/reconcile approved publication |

When browser login is enabled, protected calls need the session cookie. Mutations additionally require the permitted frontend Origin and session X-CSRF-Token; token connection and signed webhooks have their own checks. Swagger does not automatically add mutation headers. Use the frontend for the normal approval demonstration.

Example code-review body, without credentials:

```json
{
  "code": "def divide(a, b):\n    return a / b",
  "language": "python",
  "instructions": "Require ValueError when b is zero."
}
```

### MCP

From the root:

```powershell
$env:PATH = (Join-Path (Get-Location) '.venv_clean\Scripts') + ';' + $env:PATH
cd backend
..\.venv_clean\Scripts\python.exe -m app.mcp.mcp_server
```

This starts a local stdio protocol server, not a web page. review_pull_request(url) reviews and saves; scan_file(code, language) returns static findings; suggest_tests(code, language) returns generated test text. MCP does not automatically publish GitHub changes. It is a trusted local integration, separate from browser session middleware.

## Demonstration guide

| Step | Action | Explain to the examiner |
| --- | --- | --- |
| 1 | Open app and connect the owner's GitHub token | Masked entry, backend validation, encrypted storage, session cookie |
| 2 | Inspect Dashboard and switch themes | Counts use saved data; appearance preference persists |
| 3 | Submit the sample function with the zero-divisor contract | Input validation, actual stage progress, static evidence and AI findings |
| 4 | Inspect severity, source, location and explanation | Warnings and incomplete coverage remain visible |
| 5 | Inspect original/corrected code and validation | Local acceptance/selection does not publish code |
| 6 | Review a small existing PR | Diff and full source are read at the immutable commit |
| 7 | Preview GitHub comments and cancel first | Preview and cancellation perform no GitHub write |
| 8 | Only if intended, separately confirm comments, update, or merge | Exact proposal approval, source/target checks, publication receipts |
| 9 | Ask the assistant to explain code or suggest tests | Generated text is not proof of test execution |
| 10 | Filter History, inspect, export a review | Persistence and snapshots; avoid deleting existing user data in the demo |
| 11 | Run MCP protocol tests | Three tools reuse the shared backend services |

Use a small PR in a repository you control. Simulated test fixtures demonstrate behavior, not live AI accuracy or successful GitHub publication.

## Security and data handling

- Credentials stay in private backend configuration or encrypted connection storage. Token validation errors redact submitted input.
- Browser sessions use HttpOnly/SameSite cookies, rotation, owner binding, trusted Origin checks, and CSRF validation. Use HTTPS beyond loopback development.
- GitHub source URLs are validated; integration calls use fixed hosts rather than arbitrary raw URLs.
- Bodies, source coverage, subprocess output and execution time are bounded.
- Static scanners do not execute submitted source. Optional repository tests use Docker with no network, read-only source/root filesystem, a non-root identity, resource limits and dropped capabilities.
- The review context worker has process isolation and a timeout to contain native failures.
- Comments/fixes need backend-verified approval. Altered proposals, moved source, duplicate requests and uncertain publications receive separate checks.
- Prompt separation and schema validation reduce injection/malformed-output risk; they do not guarantee model correctness.
- Reviews persist source locally. Reviewed source/context go to Groq or configured Gemini fallback. Browser assistant context uses session storage; GitHub tokens do not.

For backups, stop both services and copy backend/data together with private backend/.env, preserving the session key and file permissions. Do not copy only the main SQLite file while it is actively using WAL files. Protect backups as sensitive source and credential material.

## Application screenshots

Existing captures of the actual project interface from earlier browser QA are included below without changing the UI. They contain synthetic QA review data and demonstrate themes/layout, not live AI accuracy or GitHub publication.

<details>
<summary>Review comparison — light theme</summary>

![Existing review comparison in light theme](docs/screenshots/review-light.png)

</details>

<details>
<summary>Review comparison — dark theme</summary>

![Existing review comparison in dark theme](docs/screenshots/review-dark.png)

</details>

## Testing and verification

The expanded suite runs with `powershell -ExecutionPolicy Bypass -File .\run-tests.ps1` from the root. See [expected outputs](TEST_CASES.md) and the [latest executed evaluation report](EVALUATION_REPORT.md). It includes a billable live Groq benchmark; use `-Offline` for automated checks without live metrics. The commands below remain useful for individual components.

### Backend

From the root:

```powershell
$env:PATH = (Join-Path (Get-Location) '.venv_clean\Scripts') + ';' + $env:PATH
cd backend
..\.venv_clean\Scripts\python.exe -m pytest -q
..\.venv_clean\Scripts\python.exe -m pip check
```

Optional coverage: append --cov=app --cov-report=term-missing to pytest. Focused MCP checks: `..\.venv_clean\Scripts\python.exe -m pytest tests/test_mcp.py -v`.

Tests configure temporary SQLite/Chroma paths before application imports. Production data is not the test database. Ordinary tests mock external AI/GitHub calls and cover authentication/CSRF, safe errors, PR retrieval, graph execution, real local RAG, MCP, history, comments, approvals, stale source, recovery, and native-worker failure containment.

### Frontend

From the root:

```powershell
cd frontend
npm.cmd test
npm.cmd run lint
```

The existing `npm.cmd run build` creates a production bundle when needed. Supported test runtimes disable Node's experimental server storage so jsdom owns browser storage.

### AI quality evaluation

There are 25 seeded defects in backend/tests/evaluation_cases.json. Offline oracle-based success proves pipeline behavior, not model precision/recall. Opt-in live evaluation needs RUN_LIVE_EVAL=1 and private LIVE_GROQ_API_KEY and makes billable calls. See [test scenarios](docs/TEST_CASES.md). Human agreement, false-positive noise, latency and cost require a separate labeled evaluation.

### Submission audit — November 30, 2026

Executed on the existing Windows installation using Python 3.11.9, Node 26.13.1 and Microsoft C++ runtime 14.52.37029:

| Check | Observed result |
| --- | --- |
| Full backend suite | **292 passed, 25 skipped** in approximately 132 seconds |
| Optional live benchmark | 25 cases deliberately skipped; model quality is not inferred from test success |
| Frontend suite | **101 passed** across 7 test files |
| Frontend ESLint | Passed |
| Python dependency compatibility | pip check: no broken requirements |
| Running services | Backend health and frontend: HTTP 200 |
| API documentation | /docs, /redoc and /openapi.json: HTTP 200 |
| Live GitHub authentication | Existing encrypted credential validated; owner matched; session persistence and logout passed |
| Protected routes | HTTP 401 without session and after logout; HTTP 200 while authenticated |
| Live saved resources | History, dashboard statistics/activity, Settings, source files, workflows, fixes and publication status: HTTP 200 |
| Live GitHub reads | Repository listing plus PR diff and immutable source retrieval passed |
| Live AI/context smoke | Context-assisted code review, cited retrieval, assistant response and test suggestions: HTTP 200 |
| Frontend routes | Dashboard, review, assistant, history and settings: HTTP 200 |
| Configuration integrity | Both existing private environment files unchanged by checksum comparison |
| Production data | All 36 pre-existing reviews retained; smoke checks used a temporary SQLite backup and temporary context directory |
| Documentation | Internal file links and section anchors checked; existing screenshots inspected before inclusion |
| Application behavior | No backend/frontend source, imports, business logic, API behavior or theme/layout changes in this pass |

Comment writes, commits, PR creation and merges were verified through the existing mocked approval/publication suites, not by modifying live repositories. Browser interaction is covered by the 101 frontend tests; the embedded screenshots are earlier QA captures, not a new visual regression run. The production bundle was not rebuilt in this pass. Docker execution and real native-Windows Semgrep scanning remain unverified/unavailable here. FastMCP emits an Authlib deprecation warning; the suite passes.

Organization changes are limited to documentation/screenshots and exclusion patterns for generated virtual environments, caches and logs. Existing data, environment files, generated environments and important files were not deleted. Nothing was pushed to GitHub.

## Troubleshooting and limitations

| Symptom / boundary | Explanation and action |
| --- | --- |
| Copied virtual environment fails | Recreate locally; use the root launcher and .venv_clean on this laptop |
| GitHub disconnected after moving | Reconnect in this app as the same owner; cookies are not project files |
| Native MSVCP140.dll crash | Repair Microsoft Visual C++ x64 runtime and restart; this laptop's repaired runtime passes RAG tests |
| Immediate scanner/context failure on Windows | Start with `start-backend.ps1` without `--reload`; Uvicorn reload uses a Selector loop that cannot launch asyncio subprocesses |
| Context slow/unavailable | Worker timeout is 30 seconds; failures are disclosed and review continues without retrieved context |
| Provider/model/quota error | Check private settings and account access; Settings metadata access does not prove generation quota |
| Semgrep missing on Windows | Requirements omit Semgrep on native Windows; use a suitable Linux/container setup for real scans |
| Sandbox tests skipped | Require Docker, existing trusted image, supported Python source, and discoverable tests |
| PR coverage | First 100 metadata entries; up to 8 text files, 20,000 characters/file and 60,000 total; omissions disclosed |
| RAG coverage | Changed/supplied files and available guidelines; lexical retrieval, no full tree-sitter index or reranker |
| Webhook delivery | Requires reachable endpoint and secret; scheduling is in-process without durable delivery retries |
| Public deployment | Local single-owner tool, not multi-tenant; legacy mode disables browser authentication |
| Scope boundaries | No GitLab/Bitbucket, automatic thread replies, dependency audit, dedicated secret scanner, learned team conventions, or PR-description/changelog generation |
| Analysis scope | No submitted-JavaScript ESLint scan, Bandit, GitHub Actions workflow, or per-repository configurable rule file |
| Benchmark claims | Mocked test success is not measured model quality, cost or production security assurance |

## Technical documentation

[Implemented specification](docs/SPEC.md) · [Architecture](docs/ARCHITECTURE.md) · [Low-level design](docs/LLD.md) · [Automatic fixes and human approval](docs/AUTO_FIX.md) · [Test cases](docs/TEST_CASES.md)

## Fresh clone and submission contents

The complete proposed source snapshot is listed in [SUBMISSION_FILES.txt](SUBMISSION_FILES.txt), with checks and publication boundaries in [SUBMISSION_REVIEW.md](SUBMISSION_REVIEW.md). A Git client is needed to clone; the application itself uses GitHub REST rather than a local Git executable.

Replace the example repository URL with your repository, then follow the Windows installation steps above:

```powershell
git clone https://github.com/YOUR_ACCOUNT/YOUR_REPOSITORY.git
cd YOUR_REPOSITORY
py -3.11 -m venv .venv_clean
.\.venv_clean\Scripts\python.exe -m pip install -r backend\requirements.txt
Copy-Item backend\.env.example backend\.env
Copy-Item frontend\.env.example frontend\.env
cd frontend
npm.cmd ci
```

The two Copy-Item commands apply to a new clone only. For an existing installation, use the guarded commands above so private settings are never overwritten. Set your own Groq credentials privately in backend/.env, return to the root, start `powershell -ExecutionPolicy Bypass -File .\start-backend.ps1`, then run `npm.cmd run dev` from frontend in another terminal. Connect your own GitHub token through the application's masked form.

A fresh clone starts with empty private storage; it does not contain this laptop's databases, environment files, credentials or backups. Existing local files are excluded, not deleted. Synthetic evaluation evidence is published only from evaluation/results/submission after removing laptop paths and host identity; the original evidence stays local. Seeded fixture source is included as ordinary files, without an unavailable submodule; its original local Git internals are not published.

## Conclusion

AI Code Review Agent combines review evidence, bounded context, structured AI assistance, persistent history, and explicit human control over GitHub changes. Its submission demonstrates the implemented workflow and its limits; human judgment and real repository validation remain essential before applying generated suggestions.

<!-- evaluation-results:start -->
## Reproducible test suite and evaluation

```powershell
powershell -ExecutionPolicy Bypass -File .\run-tests.ps1
```

Runs the automated suites and a billable live Groq benchmark on 25 seeded-bug PR fixtures plus five clean controls. Add `-Offline` for automated checks without live AI metrics. No application functionality or production storage is changed.

Latest recorded execution started `2026-11-30T11:01:53.100570+05:30`: **340 backend tests passed, 0 failed, 26 skipped; 101 frontend tests passed, 0 failed**. Frontend lint exit code: `0`.

Live benchmark: **30/30 completed**, status `completed`. Seeded-label precision proxy: **46.15%**; recall proxy: **48.00%**; unmatched/provisional false positives: **14**. These are automated label matches, not human-reviewed quality scores.

Mean review time per completed synthetic PR: **5.601 s**. Mean list-price model-cost estimate: **$0.000489 USD**. Timing excludes GitHub acquisition and downstream fixes; cost uses observed provider tokens and documented rates, not invoices.

[Test cases and expected outputs](TEST_CASES.md) Â· [Actual evaluation report and limitations](EVALUATION_REPORT.md) Â· [Standalone known-bug repository](evaluation/bug-repository/README.md). Live Docker execution is skipped when prerequisites are absent; mocked flags are not a real isolation pass. Hosted PR writes and human-adjudicated accuracy remain separate checks.
<!-- evaluation-results:end -->
