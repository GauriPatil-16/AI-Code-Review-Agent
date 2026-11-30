# Implemented specification

This document describes the existing AI Code Review Agent, rather than promising every feature in a reference capstone brief. The user's implemented scope is authoritative. See the [README](../README.md) for installation, API inventory, demonstration, and current verification results.

## Problem and objectives

Reduce routine review effort with static-analysis evidence, structured AI suggestions, bounded repository context, generated test suggestions, persistent history, and explicitly approved GitHub changes. Keep source coverage, skipped checks, and validation limits visible.

## Implemented scope

| Component | Current responsibility |
| --- | --- |
| Frontend | Five React screens, both themes, Monaco comparison, history/export, assistant, settings |
| Review | Shared LangGraph pipeline for pasted code and GitHub PRs; strict schemas and immutable source snapshots |
| Providers | Groq primary; optional configured Gemini fallback on supported provider failures |
| Scanners | Ruff for Python; optional Semgrep using bundled rules |
| Context | Chroma lexical retrieval over bounded changed/supplied source and guidelines, with citations |
| Progress | Persisted workflow stages, SSE replay/reconnect, polling fallback, restart recovery |
| Fixes | Queued LangGraph proposals, bounded repair, syntax/interface/static/AI checks, file selection |
| Tests | Optional existing Python tests in restricted Docker during fix validation; generated tests remain suggestions |
| Publication | Exact human approval for review comments, branch updates or a fix PR; separate confirmed merge target |
| Authentication | Single-owner token connection, encrypted token storage, browser cookies/CSRF, optional OAuth compatibility |
| Integration | Signed PR webhook scheduling and three FastMCP tools |
| Storage | Existing SQLite review/source/workflow/publication/auth records and fix checkpoints; local Chroma |

## Behavioral boundaries

- Review generation does not publish comments or code. Selection in the comparison view is not publication approval.
- Approved changes remain bound to validated files, proposal hashes and immutable source identities. Branch protection and GitHub permissions still apply.
- Submitted code is not executed on the host. Supported repository tests may run in the optional restricted Docker runner.
- The review context worker is isolated with a 30-second timeout. Failures are disclosed and can continue without retrieval.
- Successful reviews are saved; provider failures do not create fabricated results. Background fixes have a separate lifecycle.
- External AI receives submitted source/context. Source and encrypted credentials are sensitive local data.
- This is a local, single-owner workspace, not a multi-tenant service. Legacy mode disables browser login.

## Scope limits

RAG is lexical and bounded, without full-repository tree-sitter parsing or reranking. There is no submitted-JavaScript ESLint integration, Bandit, dedicated secret/dependency audit, repository-configurable rules file, automatic thread replies, learned accepted-review conventions, GitLab/Bitbucket integration, or GitHub Actions workflow. Webhook scheduling is in-process rather than a durable delivery queue.

Precision, recall, false-positive noise, latency and cost need real labeled evaluations. Offline oracle-based fixtures and mocked integration tests do not establish these measures.

## Acceptance evidence

The existing suites exercise review/assistant APIs, graph execution, schemas, persistence/history/dashboard, authentication and redaction, PR/webhook handling, real local context retrieval, MCP protocol tools, fix selection/approval, publication/reconciliation, stale source checks, native-worker containment, and frontend behavior. The 25 optional live AI evaluations remain opt-in and billable. Current executed results and external verification gaps are listed in the README.
