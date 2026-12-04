# Low-level design

## Modules and data
`routes/` owns HTTP contracts; `services/` owns Groq, GitHub, scanners and review persistence; `agents/review_agent.py` and `agents/fix_agent.py` own their respective workflow orchestration; `rag/` owns context indexing; `mcp/` adapts shared services to MCP. `core/config.py` loads backend-only environment variables. `main.py` registers routers, middleware, errors and lifespan initialization.

```mermaid
classDiagram
  class CodeRequest {
    string code
    string language
    string instructions
    string repository_id
    ContextDocument[] documents
  }
  class AIReview {
    string summary
    Finding[] findings
    string improved_code
  }
  class ReviewResponse {
    string id
    string title
    string review_type
    string source_reference
    string original_code
    datetime created_at
    string[] warnings
    string[] context_sources
  }
  class Finding {
    string title
    enum severity
    enum category
    string description
    string suggestion
    string file
    int line
    enum source
  }
  AIReview <|-- ReviewResponse
  AIReview o-- Finding
```

The SQLAlchemy `Review` table stores response fields (JSON columns for findings, warnings and citations). Separate tables store immutable source snapshots, workflow runs/events, fix workflows, review publications, GitHub connection/session/state records, and LangGraph checkpoints. UUID primary keys; UTC timestamps; no separate issue table or chat table. Conversations stay in browser sessionStorage and are sent with each assistant request. SQLite connections are opened per unit of work.

## Sequence and graph
```mermaid
sequenceDiagram
  participant Browser
  participant FastAPI
  participant Services
  participant Graph
  participant Groq
  participant SQLite
  Browser->>FastAPI: POST /api/review/code
  FastAPI->>Services: validated CodeRequest
  Services->>Graph: initial ReviewState
  Graph->>Graph: validate → context → scan → retrieve
  Graph->>Groq: system prompt + JSON source/context
  Groq-->>Graph: JSON review
  Graph->>Graph: Pydantic + location validation
  Graph->>SQLite: save review
  SQLite-->>Browser: ReviewResponse via FastAPI
```

`START → validate_code → fetch_context → static_analysis → retrieve_context → generate_review → validate_findings → save_review → END`. No tool-selection loop or autonomous code execution. The graph has a recursion limit of 12; two scanner tasks run concurrently at most. Services bound a full review to 210 seconds. Groq has a 60-second call timeout and no SDK retries; malformed structured output gets one fresh repair attempt. Scanner processes have a 25-second timeout and are killed on cancellation.

## REST contracts
All request and main response models are in `schemas/schemas.py`; interactive exact schemas: `/docs`, machine-readable: `/openapi.json`.

| Endpoint | Input | Output |
| --- | --- | --- |
| GET /health | none | status, version |
| POST /run; /api/review/code | CodeRequest | ReviewResponse |
| POST /api/review/github | PRRequest: url, instructions | ReviewResponse |
| POST /api/assistant/chat | messages (user/assistant), action | content |
| POST /api/assistant/generate-tests | CodeRequest | content |
| GET /api/reviews | search, language, limit 1–200, offset | ReviewResponse[] |
| GET /api/reviews/{id} | UUID string | ReviewResponse |
| DELETE /api/reviews/{id} | ID | 204 |
| GET /api/dashboard/stats | none | total_reviews, bugs, security, improvements, severity |
| GET /api/dashboard/activity | none | 7 UTC daily date/label/reviews points |
| GET /api/settings/status | none | provider/model, connection state, scanner/RAG availability |
| POST /api/rag/index | repository_id, documents[{path, content}] | indexed_chunks |
| POST /api/webhooks/github | signed GitHub payload | accepted/ignored/pong |

Errors: 400 malformed webhook JSON; 401 bad signature; 404 missing review/PR; 413 body over 1.5 MB; 422 invalid input; 429 Groq rate limit; 502 provider/output error; 503 missing configuration/access; 504 timeout. Errors do not return provider payloads or keys. Local DB/storage failures use normal server errors rather than returning fabricated results.

HTTP 413 also covers Groq's account/input-size rejection, with a specific smaller-input remedy. Provider error logs contain only the HTTP status, never failed generations or credentials. Repository indexing deduplicates document paths before chunking, so a changed guideline cannot create duplicate Chroma IDs.

The simplified frontend retains all these contracts. It maps Improve Code → Optimize Code, Generate Tests → Generate Unit Tests and Check Security → Security Review, while Explain Code, Find Bugs and Fix Code keep their values. `services/api.js` also owns plain-language display-message/notice helpers; original response objects remain intact. Dashboard Issues Found sums the existing severity buckets. Settings uses connection/access booleans and does not render the returned provider/model/tool metadata. Review source labels and retrieval offsets remain available in the backend response, rather than cluttering the result cards.

## Prompt engineering
Role prompts establish a senior reviewer, coding mentor or test engineer. Zero-shot task instructions specify evidence and edge cases; review calibration examples teach when *not* to report a bug. JSON schema prompting plus Pydantic validation enforce the output shape. User source, repository context and custom instructions are JSON data in a separate user message. The system prompt rejects role changes, secret disclosure and instructions embedded in source. This reduces prompt injection risk but cannot guarantee immunity. Unknown files and out-of-range lines are removed; in-range lines still need human verification. Scanner source labels are set by the backend.

## GitHub and static analysis
HTTPS github.com PR URLs only, no credentials, alternate hosts, fragments or query strings. Every API request targets api.github.com with redirects disabled. Full text comes from the Contents API at the head SHA, never arbitrary raw URLs. At most 100 metadata entries, 8 reviewed files, 20,000 characters per file and 60,000 total source characters. Unsupported/binary, removed and oversized files are disclosed as omitted. CONTRIBUTING.md is retrieved when available. Large changes and conflict markers get warnings. The small local Semgrep rule set checks selected dangerous operations, not every CWE. Ruff uses `--isolated` so repository configuration cannot inject behavior.

## RAG
Documents are split into 1,800-character chunks with 400-character overlap. A stable SHA-256 signed feature hash produces 384-dimensional normalized vectors. Chroma cosine search retrieves up to four chunks below distance 0.95, scoped to repository ID. PR IDs include commit SHA. Citations are `path@character-offset`. Supplied documents replace existing chunks for their paths; repository namespace deletion/retention is manual. No reranker or automatic full-repository clone. Related changed files and guidelines are available; unchanged repository source requires explicit indexing. Measure retrieval with known-relevance queries before extending its use.

## MCP design
MCP host: consuming application (for example an MCP Inspector or coding assistant). Client: its protocol connection. Server: this FastMCP process. This server exposes tools; resources and reusable MCP prompt primitives are not needed in this scope. Prompts are internal Python templates. REST is convenient for the browser; MCP provides discoverable typed tool schemas for other agents.

| Tool | Input | Output / shared service |
| --- | --- | --- |
| review_pull_request | url: string | saved review / review_service.review_pull_request |
| scan_file | code: string, language: string=python | findings, warnings / analysis_service.scan_code |
| suggest_tests | code: string, language: string=python | content / GroqService.tests |

The stdio server is local. Tests use an actual FastMCP Client in memory to discover and call all three tools. Inspector/manual cross-team demonstrations remain external verification tasks.

## Tasks, acceptance and performance
Layout/themes → frontend theme tests; review/graph/persistence → API and agent tests; GitHub/webhook → GitHub tests; provider/schema → review tests; RAG → retrieval/isolation tests; MCP → protocol tests. The 25 seeded cases cover explicit contracts, defects, languages and a prompt injection comment. Offline tests check integration with mocked oracles; optional live tests measure expected-finding recall heuristically. Human precision/noise judgments are still required.

Target: complete a small review within 90 seconds; hard limit 210 seconds. No latency or cost claim without live credentials. The model can return up to 10,000 completion tokens per call, with one repair call possible; billing follows the configured Groq model. Workflow metrics retain provider-reported token usage when available; monetary cost and benchmark quality are not inferred from it. Mentor approval is an external deliverable.


## Current extensions and execution notes

Groq remains primary, with optional configured Gemini fallback. Browser login uses the existing masked token form, encrypted credential storage, owner-bound cookies and CSRF protection; OAuth endpoints remain compatible. See the README for the complete auth, workflow-event, fix/selection/decision/merge and comment-publication route inventory. The basic contracts above remain available.

The review context path runs indexing/retrieval in a separate process with a 30-second timeout. Native failures are contained and reported through the existing warning path. Repository tests are marked skipped during fix validation; submitted repository code is not executed. GitHub publication requires exact human approval; merging requires its separate target confirmation.

For this Windows laptop use the root `.venv_clean` and `start-backend.ps1`; do not use the copied old-laptop environment. Current test counts and limitations live in the README rather than historical delivery notes.
