# System architecture

## Components

```mermaid
flowchart LR
    UI[React and Vite] -->|REST and SSE| API[FastAPI authentication and routes]
    Hook[Signed PR webhook] --> API
    MCP[FastMCP stdio tools] --> Services[Shared services]
    API --> Services
    Services --> GitHub[Fixed-host GitHub REST API]
    Services --> Review[LangGraph review]
    Review --> Scanners[Ruff / optional Semgrep]
    Review --> Context[Isolated context worker]
    Context --> Chroma[(Local Chroma)]
    Review --> AI[Groq / optional Gemini fallback]
    Review --> DB[(SQLite and SQLAlchemy)]
    Services --> Fix[Queued LangGraph fixes]
    Fix --> AI
    Fix --> Tests[Optional restricted Docker tests]
    Fix --> DB
    Services --> Approval[Validate human approval]
    Approval --> GitHub
```

## Responsibilities and request flow

1. The frontend gathers source, PR URLs, instructions and explicit decisions. Its centralized Axios client handles cookies/CSRF; SSE receives saved execution events with polling fallback.
2. FastAPI validates transport, session and request boundaries. Review services fetch PR metadata, diff and full source at the immutable head SHA before invoking the review graph.
3. The graph validates source, runs available scanners, retrieves lexical context, requests structured AI output, validates finding locations, and saves successful reviews/source snapshots.
4. Reviews with findings queue a separate persistent fix job. The fix graph generates and validates candidates, may run supported existing Python tests in Docker, and pauses for approval.
5. Comment publication and fix publication are separate. The backend verifies exact proposal/source identities and durable human decisions before GitHub writes. Merging has an additional target preview and confirmation.
6. Dashboard/history query the same SQLite data; no synthetic counts are inserted. MCP delegates to shared review, scan and test-generation services.

## Data and security boundaries

Tokens are entered through a masked form and encrypted in the connection record. HttpOnly cookies authenticate the browser; mutations require Origin/CSRF checks when login is enabled. The owner identity is retained across reconnection. The trusted local MCP process is separate from browser middleware.

Scanners parse temporary source without host execution. Optional repository tests run only in the restricted Docker path. Native context work runs in a child process with a 30-second timeout; failures can continue with disclosed missing context. Review execution has its existing configurable overall timeout, while automatic fixes run independently.

Reviewed source and context go to Groq, or Gemini when configured fallback is used. SQLite retains successful source/review snapshots, auth records, events and publication receipts. Chroma stores bounded text chunks and deterministic 384-dimensional lexical vectors. Storage and the encryption key must be backed up together.

This is a local single-owner application. Docker application packaging, the optional test sandbox, and public deployment are distinct concerns. See [README](../README.md), [detailed design](LLD.md), and [fix workflow](AUTO_FIX.md) for limits and approval behavior.
