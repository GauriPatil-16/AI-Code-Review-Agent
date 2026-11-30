"""Generate submission documents only from recorded execution artifacts."""

import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "evaluation/results"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def junit(path):
    if not path.exists():
        return {
            "status": "missing",
            "passed": 0,
            "failed": 0,
            "skipped": 0,
            "skip_reasons": [],
        }
    cases = ET.parse(path).getroot().findall(".//testcase")
    failed = sum(
        c.find("failure") is not None or c.find("error") is not None for c in cases
    )
    skipped = [c.find("skipped") for c in cases if c.find("skipped") is not None]
    return {
        "status": "recorded",
        "passed": len(cases) - failed - len(skipped),
        "failed": failed,
        "skipped": len(skipped),
        "skip_reasons": sorted(
            {s.get("message", "unspecified").splitlines()[0] for s in skipped}
        ),
    }


def number(value, decimals=3):
    return "Not measured" if value is None else f"{value:.{decimals}f}"


def percentage(value):
    return "Not measured" if value is None else f"{value * 100:.2f}%"


def money(value):
    return "Not measured" if value is None else f"${value:.6f} USD"


def main():
    meta = read_json(RESULTS / "run-metadata.json")
    live = read_json(RESULTS / "live-evaluation.json")
    manifest = read_json(ROOT / "evaluation/bug-repository/manifest.json")["cases"]
    commit = read_json(ROOT / "evaluation/fixture-commit.json")["commit"]
    backend, frontend = (
        junit(RESULTS / "backend-junit.xml"),
        junit(RESULTS / "frontend-junit.xml"),
    )
    metrics = live.get("metrics", {})
    started = (
        datetime.fromisoformat(meta["started_at"])
        .astimezone(timezone(timedelta(hours=5, minutes=30)))
        .isoformat()
    )
    report = [
        "# Evaluation report",
        "",
        f"Execution started: `{started}`. Results below are from this execution, not projected counts.",
        "",
        "## Reproduction",
        "",
        "From the project root:",
        "",
        "```powershell",
        "powershell -ExecutionPolicy Bypass -File .\\run-tests.ps1",
        "```",
        "",
        "This runs backend tests, frontend tests/lint and a real Groq benchmark on 30 local synthetic PRs. Live calls use the existing backend credentials and may be billable. Add `-Offline` for automated tests without live AI measurements; those metrics are then explicitly not measured.",
        "",
        "## Executed automated tests",
        "",
        "| Suite | Passed | Failed/errors | Skipped | Process exit |",
        "| --- | ---: | ---: | ---: | ---: |",
        f"| Backend pytest | {backend['passed']} | {backend['failed']} | {backend['skipped']} | {meta['backend_exit']} |",
        f"| Frontend Vitest | {frontend['passed']} | {frontend['failed']} | {frontend['skipped']} | {meta['frontend_exit']} |",
        f"| Frontend ESLint | {'Passed' if meta['lint_exit'] == 0 else 'Failed'} | â€” | â€” | {meta['lint_exit']} |",
        "",
        "Raw evidence: [backend JUnit](evaluation/results/submission/backend-junit.xml), [frontend JUnit](evaluation/results/submission/frontend-junit.xml), [execution metadata](evaluation/results/submission/run-metadata.json), [live findings, tokens and timings](evaluation/results/submission/live-evaluation.json).",
        "",
        "Backend skip reasons:",
        "",
        *["- " + reason for reason in backend["skip_reasons"]],
        "",
        "Ordinary API/graph tests mock external AI/GitHub; real local Ruff, Chroma and MCP protocol checks remain enabled. Mocked Docker flag tests are separate from the real Docker isolation test. No passing test is presented as proof of a live GitHub write.",
        "The existing 25 opt-in live pytest cases stay skipped because the standalone 30-case live benchmark runs separately; they are not double-executed or counted as live passes.",
        "",
        "## Standalone known-bug repository",
        "",
        f"Local repository: `evaluation/bug-repository`, commit `{commit}`. The original local fixture repository has its own Git metadata and no remote. The submission publishes these fixtures as ordinary files, without a submodule or private nested Git internals; the recorded commit preserves their provenance. It contains 25 seeded defects plus five clean controls, their expected outputs/contracts and single-file addition diffs. No hosted PRs were created or pushed. Source is inert text and is never imported/executed on the host.",
        "",
        "## Live evaluation scope and status",
        "",
        f"- Provider/model: `{live['provider']}` / `{live['model']}`.",
        f"- Status: `{live['status']}`; completed {live.get('completed', 0)} / {len(manifest)} cases; failed requests {live.get('failed', 0)}.",
        f"- Observed quota-rejected attempts: {live.get('rate_limited_attempts', 'See raw rows')}. A bounded recovery pass retries only HTTP 429 cases after a cooldown, with pacing; original attempts remain in `prior_attempts`. Successful cases and scoring rules are not retried or changed to improve results.",
        "- Each case runs the existing review graph with real Ruff/context retrieval and live Groq. GitHub acquisition is replaced by local fixture input; measured time excludes GitHub network acquisition, fix generation, approval, publication and sandbox execution.",
        "- Temporary SQLite/Chroma storage is configured before application imports; production data and environment files are not changed.",
        "- Gemini fallback is disabled only inside the benchmark process to keep this a single-provider evaluation; application defaults and source remain unchanged.",
        "",
        "## Measured seeded-label metrics",
        "",
        "| Measure | Actual result |",
        "| --- | ---: |",
        f"| Matched true positives | {metrics.get('true_positives', 'Not measured')} |",
        f"| Unmatched findings / provisional false positives | {metrics.get('false_positives_proxy', 'Not measured')} |",
        f"| Missed expected findings | {metrics.get('false_negatives', 'Not measured')} |",
        f"| Seeded-label precision proxy | {percentage(metrics.get('precision_proxy'))} |",
        f"| Seeded-label recall proxy | {percentage(metrics.get('recall_proxy'))} |",
        f"| Clean controls with no bug/security findings | {metrics.get('true_negative_controls', 'Not measured')} |",
        f"| Clean controls with at least one unmatched finding | {metrics.get('false_positive_controls', 'Not measured')} |",
        f"| Findings outside bug/security categories (unscored) | {metrics.get('unscored_style_findings', 'Not measured')} |",
        f"| Mean review time / completed synthetic PR | {number(live.get('mean_review_seconds'))} seconds |",
        f"| Median review time / completed synthetic PR | {number(live.get('median_review_seconds'))} seconds |",
        f"| Mean active review time including prior attempts | {number(live.get('mean_active_seconds_including_prior_attempts'))} seconds |",
        f"| Mean estimated model cost / completed synthetic PR | {money(live.get('mean_estimated_usd_per_completed_pr'))} |",
        f"| Total estimated observed model cost | {money(live.get('total_estimated_usd'))} |",
        f"| Known-usage cost subtotal (excludes unpriced attempts) | {money(live.get('observed_cost_subtotal_usd'))} |",
        f"| Attempts without usage/cost data | {live.get('attempts_without_usage_cost', 'Not measured')} |",
        "",
        "### Interpretation and formulas",
        "",
        "A match requires the exact fixture path, declared line/category and at least one expected keyword in title/description, with one-to-one matching. Only bug/security findings are scored; quality/performance/style findings are unscored. A duplicate or unmatched prediction is a provisional false positive. Synonyms, alternate valid locations and additional genuine bugs may be unmatched. These are reproducible automated scoring proxies, **not human-adjudicated precision/recall**. The tiny clean controls do not establish a real-world false-positive rate.",
        "",
        "`precision = TP / (TP + provisional FP)`; `recall = TP / (TP + FN)`. A zero denominator is not measured. Failed provider requests are reported separately and excluded from completed-case model-quality denominators, not silently converted into correct findings. Inspect the raw predictions before making accuracy claims.",
        "",
        "Timing uses a monotonic clock around the final successful review graph attempt. The separate active-time measure also includes earlier attempts; cooldown/pacing waits and GitHub acquisition are excluded. Mean completed-PR cost uses the successful attempt's actual provider prompt/completion tokens, including schema repair, multiplied by recorded list prices. Total cost is not measured when any earlier rejected/failed attempt has missing usage; the known-usage subtotal is reported separately and is not a complete bill. Missing usage or unknown model pricing never becomes a fabricated zero. Reference prices are $0.15 input and $0.60 output per million GPT-OSS 120B tokens, verified on November 30, 2026 against [Groq's official model table](https://console.groq.com/docs/models). Estimates exclude discounts, cache rebates, tax and infrastructure and are not invoice amounts.",
        "",
        "## Per-synthetic-PR results",
        "",
        "| Case | Status | TP | Provisional FP | FN | Seconds | Estimated USD |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in live["rows"]:
        score = row.get("score", {})
        report.append(
            f"| {row['id']} | {row['status']} | {score.get('true_positives', 'â€”')} | {score.get('false_positives_proxy', 'â€”')} | {score.get('false_negatives', 'â€”')} | {number(row.get('seconds'))} | {number(row.get('estimated_usd'), 6)} |"
        )
    report += [
        "",
        "## Blocked or separately required checks",
        "",
        "- Real Docker isolation runs only when Docker, its daemon and the existing trusted local image are available. Otherwise pytest records a skip with the actual prerequisite reason. The suite does not install Docker, pull images or run repository code on the host.",
        "- Semgrep is not installed on native Windows here; mocked adapters and honest coverage warnings do not substitute for a real Semgrep scan.",
        "- No hosted seeded GitHub repository, external webhook delivery, live comment posting, commit or merge is performed. All publication approval boundaries remain intact.",
        "- Human-adjudicated model precision/recall, invoice-level cost and representative production PR latency require additional labeled data/infrastructure. No missing application feature was implemented.",
        "- FastMCP's existing Authlib deprecation warning is non-blocking. Test failures, if any, remain in the JUnit artifacts; no functionality is altered to make tests pass.",
        "",
    ]
    (ROOT / "EVALUATION_REPORT.md").write_text("\n".join(report), encoding="utf-8")

    tests = [
        "# Test cases and expected outputs",
        "",
        "Run from the project root:",
        "",
        "```powershell",
        "powershell -ExecutionPolicy Bypass -File .\\run-tests.ps1",
        "```",
        "",
        "Use `-Offline` to skip the separate billable live benchmark. Ordinary tests still execute. See [executed results](EVALUATION_REPORT.md), [detailed existing test scenarios](docs/TEST_CASES.md), and [fixture manifest](evaluation/bug-repository/manifest.json).",
        "",
        "## Requirement-to-test mapping",
        "",
        "| Requirement | Actual test implementation | Expected behavior |",
        "| --- | --- | --- |",
        "| 25+ cases / 20+ seeded defects | test_agent.py; test_evaluation_requirements.py; fixture manifest | Oracle workflow tests pass; source digests/contracts/diffs validated; live accuracy scored separately |",
        "| Diff parsing | test_review_publication.py; test_evaluation_requirements.py | Only complete added RIGHT-side locations, CRLF handled; malformed/deleted/context-only lines never guessed |",
        "| Comment formatting | Same publication/requirement modules | Severity/file/line/reason/fix labeled, secret redaction, safe code fences, unlocated findings disclosed |",
        "| Webhook API | test_github.py; test_evaluation_requirements.py | HMAC checked; opened/synchronize/reopened scheduled; closed/unsupported events ignored; invalid URL rejected |",
        "| MCP tools | test_mcp.py | Actual in-memory protocol discovers/calls review_pull_request, scan_file, suggest_tests; invalid input rejected |",
        "| Large PR / binary / conflict | test_evaluation_requirements.py; test_github.py | >1,000 lines and >100 metadata entries warn; binary-only PR rejected; conflict markers disclosed |",
        "| Sandbox flags | test_fixes.py | Baseline/corrected execution arguments isolate network/filesystem/user/resources; no credentials passed |",
        "| Real sandbox isolation | test_sandbox_isolation_live.py | Existing runner must enforce non-root, no secrets/socket, read-only mounts/root, dropped capabilities/no-new-privileges and no network; missing prerequisites skip explicitly |",
        "| Metric arithmetic | test_evaluation_metrics.py | Known TP/FP/FN and cost arithmetic, one-to-one matches, clean controls, missing-data handling |",
        "| Existing application | Full backend suite and frontend tests | Auth, review, assistant, history, context, progress, approval/publication and themes retain existing behavior |",
        "",
        "## Evaluation fixtures",
        "",
        "The 25 known defects originate in the existing project fixture set; five clean controls test over-reporting. Every case is a single-file synthetic PR, not a hosted PR. Expected review outputs follow declared input contracts; no unsafe source is executed on the host.",
        "",
        "| ID | Source | Contract | Expected review output |",
        "| --- | --- | --- | --- |",
    ]
    for case in manifest:
        expected = case["expected_review"]
        if case["expected_findings"]:
            expected += (
                " Keywords: "
                + ", ".join(case["expected_findings"][0]["keywords"])
                + "."
            )
        tests.append(
            f"| {case['id']} | [{case['path']}](evaluation/bug-repository/{case['path']}) | {case['instructions'].replace('|', '/')} | {expected.replace('|', '/')} |"
        )
    tests += [
        "",
        "## Safety and evidence",
        "",
        "The ordinary suite uses temporary databases and mocked external services. The live benchmark runs the existing graph using real configured Groq access, local Ruff and temporary Chroma, with the fix worker disabled and no publication approval. Docker checks never fall back to host execution. Original findings/tokens/timings and JUnit outcomes remain local under evaluation/results; sanitized copies are published under evaluation/results/submission. Application source, frontend, private settings and production database are not modified.",
        "",
    ]
    (ROOT / "TEST_CASES.md").write_text("\n".join(tests), encoding="utf-8")

    summary = "\n".join(
        [
            "<!-- evaluation-results:start -->",
            "## Reproducible test suite and evaluation",
            "",
            "```powershell",
            "powershell -ExecutionPolicy Bypass -File .\\run-tests.ps1",
            "```",
            "",
            "Runs the automated suites and a billable live Groq benchmark on 25 seeded-bug PR fixtures plus five clean controls. Add `-Offline` for automated checks without live AI metrics. No application functionality or production storage is changed.",
            "",
            f"Latest recorded execution started `{started}`: **{backend['passed']} backend tests passed, {backend['failed']} failed, {backend['skipped']} skipped; {frontend['passed']} frontend tests passed, {frontend['failed']} failed**. Frontend lint exit code: `{meta['lint_exit']}`.",
            "",
            f"Live benchmark: **{live.get('completed', 0)}/{len(manifest)} completed**, status `{live['status']}`. Seeded-label precision proxy: **{percentage(metrics.get('precision_proxy'))}**; recall proxy: **{percentage(metrics.get('recall_proxy'))}**; unmatched/provisional false positives: **{metrics.get('false_positives_proxy', 'Not measured')}**. These are automated label matches, not human-reviewed quality scores.",
            "",
            f"Mean review time per completed synthetic PR: **{number(live.get('mean_review_seconds'))} s**. Mean list-price model-cost estimate: **{money(live.get('mean_estimated_usd_per_completed_pr'))}**. Timing excludes GitHub acquisition and downstream fixes; cost uses observed provider tokens and documented rates, not invoices.",
            "",
            "[Test cases and expected outputs](TEST_CASES.md) Â· [Actual evaluation report and limitations](EVALUATION_REPORT.md) Â· [Standalone known-bug repository](evaluation/bug-repository/README.md). Live Docker execution is skipped when prerequisites are absent; mocked flags are not a real isolation pass. Hosted PR writes and human-adjudicated accuracy remain separate checks.",
            "<!-- evaluation-results:end -->",
            "",
        ]
    )
    readme = ROOT / "README.md"
    content = readme.read_text(encoding="utf-8-sig")
    pattern = r"<!-- evaluation-results:start -->.*?<!-- evaluation-results:end -->\n?"
    content = (
        re.sub(pattern, lambda _: summary, content, flags=re.S)
        if re.search(pattern, content, flags=re.S)
        else content.rstrip() + "\n\n" + summary
    )
    readme.write_text(content, encoding="utf-8")
    print(
        "Generated TEST_CASES.md, EVALUATION_REPORT.md and README results from execution artifacts."
    )


if __name__ == "__main__":
    main()
