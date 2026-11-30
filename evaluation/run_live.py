"""Run real Groq reviews of local synthetic PRs; never touch production storage."""

import argparse
import asyncio
import json
import os
import statistics
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from metrics import aggregate, estimate_cost, score_case


async def evaluate(output, offline, resume_rate_limited=False, delay=0):
    from app.core.config import get_settings

    model = get_settings().groq_model
    manifest = json.loads(
        (ROOT / "evaluation/bug-repository/manifest.json").read_text()
    )
    pricing = json.loads((ROOT / "evaluation/pricing.json").read_text())
    report = {
        "recorded_at": datetime.now(
            timezone(timedelta(hours=5, minutes=30))
        ).isoformat(),
        "model": model,
        "provider": "Groq",
        "rows": [],
        "scope": "Local single-file synthetic PRs: real review graph, Ruff, Chroma and Groq. No GitHub acquisition, fixes, publication, or billing invoice measurement.",
        "matching": "One-to-one exact file + line + category + any expected keyword in title/description. Only bug/security findings scored. Unmatched findings are provisional FP, not human-confirmed false positives.",
        "pricing": pricing,
    }
    if resume_rate_limited:
        report = json.loads(output.read_text(encoding="utf-8"))
        if report["model"] != model:
            raise ValueError("Cannot combine results from different models")
        report["quota_recovery_pass"] = True
    if offline or not get_settings().groq_api_key:
        report["status"] = "not_run_offline" if offline else "blocked_missing_groq_key"
        output.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print("Live evaluation:", report["status"], flush=True)
        return 0 if offline else 1

    with tempfile.TemporaryDirectory(
        prefix="live-review-evaluation-", ignore_cleanup_errors=True
    ) as temp:
        os.environ["DATABASE_URL"] = (
            "sqlite:///" + (Path(temp) / "evaluation.db").as_posix()
        )
        os.environ["CHROMA_PATH"] = str(Path(temp) / "chroma")
        os.environ["FIX_WORKER_ENABLED"] = "false"
        # Benchmark only the requested primary model; do not combine provider scores.
        os.environ["GEMINI_FALLBACK_ENABLED"] = "false"
        get_settings.cache_clear()
        from app.database.db import engine, init_db
        from app.agents.review_agent import run_review
        from app.services import workflow_service as workflow
        from app.services.groq_service import ServiceError

        init_db()
        for case in manifest["cases"]:
            previous = next((r for r in report["rows"] if r["id"] == case["id"]), None)
            if resume_rate_limited and (
                previous is None
                or previous.get("http_status") != 429
                or previous["status"] != "failed"
            ):
                continue
            if delay:
                await asyncio.sleep(delay)
            run_id = workflow.create_run("github")
            context_token = workflow.current_run.set(run_id)
            start = time.monotonic()
            row = {"id": case["id"], "expected_count": len(case["expected_findings"])}
            if previous:
                row["prior_attempts"] = previous.get("prior_attempts", []) + [
                    {k: v for k, v in previous.items() if k != "prior_attempts"}
                ]
            try:
                code = (ROOT / "evaluation/bug-repository" / case["path"]).read_text(
                    encoding="utf-8"
                )
                patch = (
                    ROOT / "evaluation/bug-repository/patches" / (case["id"] + ".diff")
                ).read_text()
                result = await asyncio.wait_for(
                    run_review(
                        {
                            "run_id": run_id,
                            "code": code,
                            "language": case["language"],
                            "instructions": case["instructions"],
                            "title": case["id"] + " synthetic PR",
                            "review_type": "github",
                            "source_reference": None,
                            "repository_id": "fixture/" + case["id"],
                            "files": [
                                {
                                    "path": case["path"],
                                    "code": code,
                                    "language": case["language"],
                                    "diff": patch,
                                }
                            ],
                            "documents": [
                                {
                                    "path": "GUIDELINES.md",
                                    "content": case["instructions"],
                                }
                            ],
                            "warnings": [],
                        }
                    ),
                    timeout=get_settings().review_timeout,
                )
                row.update(
                    status="completed",
                    findings=result["findings"],
                    warnings=result["warnings"],
                )
                row["score"] = score_case(case, result["findings"])
                workflow.finish_run(run_id, "Completed")
            except Exception as error:
                row.update(status="failed", error_type=type(error).__name__)
                if isinstance(error, ServiceError):
                    row["http_status"] = error.status_code
                workflow.finish_run(
                    run_id,
                    "Failed",
                    "Evaluation request failed; no provider payload recorded.",
                )
            finally:
                row["seconds"] = round(time.monotonic() - start, 4)
                usage = (
                    workflow.snapshot(run_id)["metrics"]
                    .get("provider_tokens", {})
                    .get("Groq", {})
                )
                row["usage"] = usage
                row["estimated_usd"] = estimate_cost(usage, model, pricing)
                workflow.current_run.reset(context_token)
            if previous:
                report["rows"][report["rows"].index(previous)] = row
            else:
                report["rows"].append(row)
            completed = [r for r in report["rows"] if r["status"] == "completed"]
            report["metrics"] = aggregate(completed)
            report["completed"] = len(completed)
            report["failed"] = len(report["rows"]) - len(completed)
            report["status"] = "in_progress"
            output.write_text(json.dumps(report, indent=2), encoding="utf-8")
            print(f"{case['id']}: {row['status']}, {row['seconds']:.2f}s", flush=True)
        completed = [r for r in report["rows"] if r["status"] == "completed"]
        report["status"] = "completed" if not report["failed"] else "partial"
        report["mean_review_seconds"] = (
            statistics.mean(r["seconds"] for r in completed) if completed else None
        )
        report["median_review_seconds"] = (
            statistics.median(r["seconds"] for r in completed) if completed else None
        )
        all_attempts = report["rows"] + [
            attempt
            for row in report["rows"]
            for attempt in row.get("prior_attempts", [])
        ]
        report["rate_limited_attempts"] = sum(
            r.get("http_status") == 429 for r in all_attempts
        )
        report["mean_active_seconds_including_prior_attempts"] = (
            statistics.mean(
                r["seconds"] + sum(a["seconds"] for a in r.get("prior_attempts", []))
                for r in completed
            )
            if completed
            else None
        )
        costs = [r["estimated_usd"] for r in all_attempts]
        report["observed_cost_subtotal_usd"] = sum(c for c in costs if c is not None)
        report["attempts_without_usage_cost"] = sum(c is None for c in costs)
        report["total_estimated_usd"] = (
            sum(costs) if all(c is not None for c in costs) else None
        )
        report["mean_estimated_usd_per_completed_pr"] = (
            statistics.mean(r["estimated_usd"] for r in completed)
            if completed and all(r["estimated_usd"] is not None for r in completed)
            else None
        )
        output.write_text(json.dumps(report, indent=2), encoding="utf-8")
        engine.dispose()
    return int(report["failed"] > 0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--resume-rate-limited", action="store_true")
    parser.add_argument("--delay", type=float, default=0)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    raise SystemExit(
        asyncio.run(
            evaluate(args.output, args.offline, args.resume_rate_limited, args.delay)
        )
    )
