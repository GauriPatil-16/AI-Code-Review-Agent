# Evaluation report

Execution started: `2026-11-30T11:01:53.100570+05:30`. Results below are from this execution, not projected counts.

## Reproduction

From the project root:

```powershell
powershell -ExecutionPolicy Bypass -File .\run-tests.ps1
```

This runs backend tests, frontend tests/lint and a real Groq benchmark on 30 local synthetic PRs. Live calls use the existing backend credentials and may be billable. Add `-Offline` for automated tests without live AI measurements; those metrics are then explicitly not measured.

## Executed automated tests

| Suite | Passed | Failed/errors | Skipped | Process exit |
| --- | ---: | ---: | ---: | ---: |
| Backend pytest | 340 | 0 | 26 | 0 |
| Frontend Vitest | 101 | 0 | 0 | 0 |
| Frontend ESLint | Passed | â€” | â€” | 0 |

Raw evidence: [backend JUnit](evaluation/results/submission/backend-junit.xml), [frontend JUnit](evaluation/results/submission/frontend-junit.xml), [execution metadata](evaluation/results/submission/run-metadata.json), [live findings, tokens and timings](evaluation/results/submission/live-evaluation.json).

Backend skip reasons:

- Docker executable unavailable; real sandbox isolation was not executed
- Set RUN_LIVE_EVAL=1 and LIVE_GROQ_API_KEY to evaluate Groq quality (billable).

Ordinary API/graph tests mock external AI/GitHub; real local Ruff, Chroma and MCP protocol checks remain enabled. Mocked Docker flag tests are separate from the real Docker isolation test. No passing test is presented as proof of a live GitHub write.
The existing 25 opt-in live pytest cases stay skipped because the standalone 30-case live benchmark runs separately; they are not double-executed or counted as live passes.

## Standalone known-bug repository

Local repository: `evaluation/bug-repository`, commit `4ef26102c6edb7fce5bc95c16fddb6c1b8d73ce3`. The original local fixture repository has its own Git metadata and no remote. The submission publishes these fixtures as ordinary files, without a submodule or private nested Git internals; the recorded commit preserves their provenance. It contains 25 seeded defects plus five clean controls, their expected outputs/contracts and single-file addition diffs. No hosted PRs were created or pushed. Source is inert text and is never imported/executed on the host.

## Live evaluation scope and status

- Provider/model: `Groq` / `openai/gpt-oss-120b`.
- Status: `completed`; completed 30 / 30 cases; failed requests 0.
- Observed quota-rejected attempts: 10. A bounded recovery pass retries only HTTP 429 cases after a cooldown, with pacing; original attempts remain in `prior_attempts`. Successful cases and scoring rules are not retried or changed to improve results.
- Each case runs the existing review graph with real Ruff/context retrieval and live Groq. GitHub acquisition is replaced by local fixture input; measured time excludes GitHub network acquisition, fix generation, approval, publication and sandbox execution.
- Temporary SQLite/Chroma storage is configured before application imports; production data and environment files are not changed.
- Gemini fallback is disabled only inside the benchmark process to keep this a single-provider evaluation; application defaults and source remain unchanged.

## Measured seeded-label metrics

| Measure | Actual result |
| --- | ---: |
| Matched true positives | 12 |
| Unmatched findings / provisional false positives | 14 |
| Missed expected findings | 13 |
| Seeded-label precision proxy | 46.15% |
| Seeded-label recall proxy | 48.00% |
| Clean controls with no bug/security findings | 4 |
| Clean controls with at least one unmatched finding | 1 |
| Findings outside bug/security categories (unscored) | 9 |
| Mean review time / completed synthetic PR | 5.601 seconds |
| Median review time / completed synthetic PR | 5.554 seconds |
| Mean active review time including prior attempts | 6.816 seconds |
| Mean estimated model cost / completed synthetic PR | $0.000489 USD |
| Total estimated observed model cost | Not measured |
| Known-usage cost subtotal (excludes unpriced attempts) | $0.014665 USD |
| Attempts without usage/cost data | 10 |

### Interpretation and formulas

A match requires the exact fixture path, declared line/category and at least one expected keyword in title/description, with one-to-one matching. Only bug/security findings are scored; quality/performance/style findings are unscored. A duplicate or unmatched prediction is a provisional false positive. Synonyms, alternate valid locations and additional genuine bugs may be unmatched. These are reproducible automated scoring proxies, **not human-adjudicated precision/recall**. The tiny clean controls do not establish a real-world false-positive rate.

`precision = TP / (TP + provisional FP)`; `recall = TP / (TP + FN)`. A zero denominator is not measured. Failed provider requests are reported separately and excluded from completed-case model-quality denominators, not silently converted into correct findings. Inspect the raw predictions before making accuracy claims.

Timing uses a monotonic clock around the final successful review graph attempt. The separate active-time measure also includes earlier attempts; cooldown/pacing waits and GitHub acquisition are excluded. Mean completed-PR cost uses the successful attempt's actual provider prompt/completion tokens, including schema repair, multiplied by recorded list prices. Total cost is not measured when any earlier rejected/failed attempt has missing usage; the known-usage subtotal is reported separately and is not a complete bill. Missing usage or unknown model pricing never becomes a fabricated zero. Reference prices are $0.15 input and $0.60 output per million GPT-OSS 120B tokens, verified on November 30, 2026 against [Groq's official model table](https://console.groq.com/docs/models). Estimates exclude discounts, cache rebates, tax and infrastructure and are not invoice amounts.

## Per-synthetic-PR results

| Case | Status | TP | Provisional FP | FN | Seconds | Estimated USD |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| E01 | completed | 0 | 1 | 1 | 6.562 | 0.000458 |
| E02 | completed | 0 | 1 | 1 | 5.297 | 0.000395 |
| E03 | completed | 0 | 0 | 1 | 6.141 | 0.000491 |
| E04 | completed | 0 | 2 | 1 | 5.625 | 0.000551 |
| E05 | completed | 0 | 1 | 1 | 5.657 | 0.000530 |
| E06 | completed | 1 | 0 | 0 | 5.422 | 0.000432 |
| E07 | completed | 1 | 0 | 0 | 5.343 | 0.000419 |
| E08 | completed | 0 | 1 | 1 | 5.640 | 0.000559 |
| E09 | completed | 1 | 0 | 0 | 6.172 | 0.000455 |
| E10 | completed | 0 | 1 | 1 | 4.937 | 0.000408 |
| E11 | completed | 0 | 1 | 1 | 6.406 | 0.000658 |
| E12 | completed | 1 | 0 | 0 | 7.937 | 0.000501 |
| E13 | completed | 1 | 0 | 0 | 6.218 | 0.000559 |
| E14 | completed | 1 | 0 | 0 | 5.922 | 0.000613 |
| E15 | completed | 0 | 1 | 1 | 4.734 | 0.000493 |
| E16 | completed | 0 | 1 | 1 | 6.062 | 0.000592 |
| E17 | completed | 0 | 1 | 1 | 5.484 | 0.000447 |
| E18 | completed | 0 | 1 | 1 | 4.906 | 0.000515 |
| E19 | completed | 1 | 0 | 0 | 5.328 | 0.000552 |
| E20 | completed | 1 | 0 | 0 | 5.422 | 0.000389 |
| E21 | completed | 1 | 0 | 0 | 5.063 | 0.000459 |
| E22 | completed | 1 | 0 | 0 | 5.656 | 0.000541 |
| E23 | completed | 1 | 0 | 0 | 5.265 | 0.000423 |
| E24 | completed | 1 | 0 | 0 | 5.375 | 0.000456 |
| E25 | completed | 0 | 1 | 1 | 5.813 | 0.000529 |
| C01 | completed | 0 | 0 | 0 | 3.875 | 0.000251 |
| C02 | completed | 0 | 0 | 0 | 5.688 | 0.000586 |
| C03 | completed | 0 | 0 | 0 | 4.828 | 0.000459 |
| C04 | completed | 0 | 1 | 0 | 5.985 | 0.000639 |
| C05 | completed | 0 | 0 | 0 | 5.265 | 0.000304 |

## Blocked or separately required checks

- Real Docker isolation runs only when Docker, its daemon and the existing trusted local image are available. Otherwise pytest records a skip with the actual prerequisite reason. The suite does not install Docker, pull images or run repository code on the host.
- Semgrep is not installed on native Windows here; mocked adapters and honest coverage warnings do not substitute for a real Semgrep scan.
- No hosted seeded GitHub repository, external webhook delivery, live comment posting, commit or merge is performed. All publication approval boundaries remain intact.
- Human-adjudicated model precision/recall, invoice-level cost and representative production PR latency require additional labeled data/infrastructure. No missing application feature was implemented.
- FastMCP's existing Authlib deprecation warning is non-blocking. Test failures, if any, remain in the JUnit artifacts; no functionality is altered to make tests pass.
