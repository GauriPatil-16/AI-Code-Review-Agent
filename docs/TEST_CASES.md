# Test cases and evaluation

## Commands
Use the working root `.venv_clean` on this Windows laptop. From the root, add `.venv_clean/Scripts` to PATH, change to backend, then run `..\.venv_clean\Scripts\python.exe -m pytest tests -q --cov=app --cov-report=term-missing`. From frontend: `npm test` and `npm run build` (PowerShell can use `npm.cmd`). The default test run makes no live Groq or GitHub calls; Chroma and Ruff are real local integrations. Semgrep success/failure adapters are mocked on Windows.

| ID | Module | Input / action | Expected result |
| --- | --- | --- | --- |
| T01 | API/graph | code + mocked Groq review | structured saved result |
| T02 | History | list/search/filter/get/delete | correct rows, 204, then 404 |
| T03 | Dashboard | saved/deleted findings | counts follow database |
| T04 | Validation | blank, null byte, oversized code | 422 |
| T05 | Configuration | absent API key | honest 503, no saved review |
| T06 | Groq | malformed JSON then valid JSON | one repair |
| T07 | Groq | repeatedly invalid JSON | 502, no fabricated result |
| T08 | Groq | auth/rate/model/timeout errors | safe 503/429/502/504 |
| T09 | Assistant | bounded conversation | context reaches service |
| T10 | Assistant | injected system role | 422 |
| T11 | Tests | generation request | generated source, never executed |
| T12 | GitHub | seven unsafe/invalid URL forms | 422 |
| T13 | GitHub | text, binary, removed files | full source at SHA; omissions disclosed |
| T14 | GitHub | access denied | safe error |
| T15 | Webhook | valid/invalid HMAC | schedule review / 401 |
| T16 | Webhook | missing secret / ping | 503 / pong |
| T17 | PR graph | mocked GitHub and Groq | saved PR result, no combined improved code |
| T18 | Findings | out-of-range line | location removed and warning |
| T19 | RAG | known guideline query | matching cited chunk |
| T20 | RAG | different repository | no leaked cross-repository result |
| T21 | RAG | shorter document update | stale chunks removed |
| T22 | Scanners | unused Python import | real Ruff F401 finding |
| T23 | Scanners | unavailable / timeout | warning, no invented scan |
| T24 | Safety | source writes a marker if run | marker does not exist |
| T25 | MCP | discover and call all tools | protocol round trip, shared services |
| T26 | Frontend | switch/restore/system theme | theme and localStorage agree |
| T27 | Frontend | code/PR forms | correct service payloads |
| T28 | Frontend | backend error/zero counts | clear error / useful empty state |
| T29 | Frontend | assistant send/clear | persisted session, cleared context |
| T30 | Frontend | navigation | correct page content |
| T31 | RAG | same guideline also supplied as a changed file | one current document per path, unique Chroma chunk IDs |
| T32 | Groq | provider HTTP 413 input/account limit | safe 413 explaining smaller-input remedy, no payload disclosure |
| T33 | Frontend | all six quick actions | friendly labels map to existing backend enums |
| T34 | Frontend | all five pages, both themes | exactly five nav links; no provider/project branding; persisted theme |
| T35 | Dashboard | different bug/security/suggestion totals | Issues Found sums all saved severity buckets |
| T36 | Review results | omitted file vs failed request | partial coverage stays visible without implying the whole review failed |
| T37 | Frontend | history search, view, confirmed deletion | existing API methods called, refreshed list and selected review updated |
| E01–E25 | Seeded evaluation | evaluation_cases.json | expected category/location survives graph |

## AI quality evaluation
`backend/tests/evaluation_cases.json` contains **25 explicit seeded defects** with language, source, contract, expected category, line, and detection keywords. `test_seeded_case_workflow` runs all 25 through the real graph, API and SQLite with mocked AI findings. Passing these tests proves the pipeline, not the model's detection quality.

To measure live model detection, set `RUN_LIVE_EVAL=1` and `LIVE_GROQ_API_KEY` in the terminal environment and run:

```text
python -m pytest tests/test_agent.py -k live_detection_quality -v
```

These calls are billable and opt-in. They call Groq directly with each fixture and check expected-category findings containing an expected keyword. This is a heuristic recall check, not a precision or correctness guarantee. Inspect false positives, proposed patches, line grounding and missed defects manually. Tests deliberately use a separate live key variable so ordinary API tests remain isolated from real credentials.

For retrieval quality, use independent repository queries and label relevant paths. The included test proves one known-relevance result and namespace isolation; it is not a benchmark or reranking evaluation. PDF requirements for a seeded bug repository, 70% core coverage, reviewer agreement, cost/latency reporting and cross-team demos must be evaluated separately where not covered by this build.

## Verification record
Actual executed results and remaining external checks are recorded in README. Do not replace live measurements with mocked evaluation results.

After the existing-interface update, the frontend suite contains 26 passing tests; the unchanged backend suite still has 68 passing tests and 25 intentionally skipped live-quality cases. Real browser verification covered all five pages in both desktop themes, mobile layout, live code/PR review, chat, generated tests, history operations and exact dashboard/backend counter agreement. The production build passed; the existing Monaco size warning remains. Backend source and API contracts were not modified for this UI update.

## Phase delivery record
Checks below include the final integrated verification after implementation. No live-provider result is implied by a mocked test.

| Phase | Files created / responsibility | Working behavior and executed evidence | Remaining blocker |
| --- | --- | --- | --- |
| 1 | docs/SPEC.md | empty workspace inspected; reference PDF/common requirements read | external mentor signoff |
| 2 | frontend/, backend/, docs/ and Python package initializers | requested paths created; backend modules imported by tests | none |
| 3 | package.json, Vite/ESLint config, index.html, styles | dependency installation and production build passed | editor size warning |
| 4 | components/layout/, assets/logo.svg | sidebar/navbar/layout verified in Chrome; route tests passed | none |
| 5 | context/ThemeContext.jsx, ThemeToggle.jsx | system/default/restore tests; browser preference switch | none |
| 6 | all five pages and component groups | routes, forms and mobile menu checked in browser | provider-dependent actions need key |
| 7 | main.py, routes/, database/, schemas/, config.py | FastAPI startup; SQLite API/persistence/dashboard tests | none |
| 8 | services/groq_service.py, backend/.env.example | auth/rate/timeout/invalid JSON/input-limit tests passed; live review/chat/test generation verified | 25-case live benchmark not run |
| 9 | prompts/review_prompts.py, assistant_prompts.py, test_prompts.py | all seven action templates and safety boundaries tested | live prompt quality unmeasured |
| 10 | agents/review_agent.py, review_service.py | actual graph invokes mocked AI, validates and saves; 94% graph coverage | live model accuracy |
| 11 | github_service.py, analysis_service.py, routes/github.py | real public PR fetch and Ruff scan; webhook HMAC tests | real Semgrep/private access absent |
| 12 | rag/rag_service.py, mcp/mcp_server.py | real Chroma and in-memory MCP protocol tests passed | cross-team MCP / Inspector demo |
| 13 | frontend/src/services/api.js and connected pages | browser error flow checked; subsequent live review/chat/test generation and smaller PR returned HTTP 200 | larger inputs may exceed provider account limits |
| 14 | history/dashboard routes and pages | database statistics, search, filters, view/delete tested; history pagination implemented | none |
| 15 | backend/tests/, App.test.jsx, test setup, pytest.ini | 68 backend and 26 frontend tests passed; 25 live benchmark cases skipped | benchmark evaluation remains opt-in |
| 16 | README, LLD, architecture, test sheet, Docker files | build errors fixed; Chrome desktop/mobile checks; documentation completed | Docker runtime unavailable |

## Current submission verification

The README records the current audit results. Older delivery counts above are historical, not the current suite size. Current tests additionally cover masked token connection/encryption/CSRF/owner binding, local hostname alignment, genuine versus provider HTTP 401 handling, Groq/Gemini fallback, durable stage replay/recovery, comment preview/approval/reconciliation, fix selection/branch updates/merge confirmation, stale-source rejection and native-context-worker success/failure/timeout cleanup. Production data is preserved through temporary test storage. Live GitHub writes and Docker execution require their own environment and approval and are not inferred from mocked results.


## Windows subprocess execution repair

The live Uvicorn reload process on this Windows laptop selected `_WindowsSelectorEventLoop`. A direct subprocess probe reproduced `NotImplementedError`; the same probe exited successfully on `ProactorEventLoop`. The simultaneous immediate Ruff/context failures were execution-loop failures, not evidence of bad source or a missing Chroma package. Scanner failure correctly blocked fix validation and human approval; tests were skipped because source validation had not completed.

The root Windows launcher now starts Uvicorn without `--reload`, retaining subprocess support. No review/scanner/validation rules, provider integration, API contract, or approval checks were weakened. Restart the backend with the existing launcher and start a fresh review; historical failed runs remain historical evidence.

Verification: 292 backend tests passed, 25 opt-in live evaluations skipped; 101 frontend tests and frontend lint passed; pip check reported no broken requirements. A separate real HTTP Uvicorn server on port 8001, using temporary SQLite/Chroma storage and live provider access, completed a review, returned real Ruff findings and context citations, generated a valid fix with no proposal errors, and reached Awaiting Approval with no decision recorded. No GitHub writes were made. The isolated server was stopped afterward. Production health/frontend returned HTTP 200 and all 38 existing reviews were retained. Checksums showed only the intended launcher change among the recorded source/configuration files; environment files were unchanged.

Docker is not installed/available in PATH or at the standard Docker Desktop executable location. The actual sandbox prerequisite check reported skipped with `Docker is unavailable. Repository code was not executed on the host.` The live pasted-snippet demonstration also correctly skipped repository tests because no repository test suite was attached. Native Windows Semgrep is unavailable. These checks must not be presented as passing; real sandbox execution requires Docker and the existing trusted test image. FastMCP's Authlib deprecation warning remains non-blocking.
