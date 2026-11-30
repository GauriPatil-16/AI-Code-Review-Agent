"""Transparent seeded-label scoring; unmatched predictions need human review."""


def score_case(case, findings):
    predictions = [f for f in findings if f["category"] in ("bug", "security")]
    remaining = set(range(len(predictions)))
    matched = 0
    for expected in case["expected_findings"]:
        for index in sorted(remaining):
            finding = predictions[index]
            text = (finding["title"] + " " + finding["description"]).lower()
            if (
                finding.get("file") == expected["file"]
                and finding.get("line") == expected["line"]
                and finding["category"] == expected["category"]
                and any(word.lower() in text for word in expected["keywords"])
            ):
                remaining.remove(index)
                matched += 1
                break
    return {
        "true_positives": matched,
        "false_positives_proxy": len(remaining),
        "false_negatives": len(case["expected_findings"]) - matched,
        "true_negative_controls": int(
            not case["expected_findings"] and not predictions
        ),
        "unscored_style_findings": len(findings) - len(predictions),
    }


def aggregate(completed):
    keys = (
        "true_positives",
        "false_positives_proxy",
        "false_negatives",
        "true_negative_controls",
        "unscored_style_findings",
    )
    totals = {key: sum(row["score"][key] for row in completed) for key in keys}
    tp, fp, fn = (totals[k] for k in keys[:3])
    totals["precision_proxy"] = tp / (tp + fp) if tp + fp else None
    totals["recall_proxy"] = tp / (tp + fn) if tp + fn else None
    totals["false_positive_controls"] = sum(
        row["score"]["false_positives_proxy"] > 0
        for row in completed
        if row["expected_count"] == 0
    )
    return totals


def estimate_cost(usage, model, pricing):
    rates = pricing["models"].get(model)
    if not rates or not all(
        type(usage.get(k)) is int for k in ("prompt_tokens", "completion_tokens")
    ):
        return None
    return (
        usage["prompt_tokens"] * rates["input_per_million"]
        + usage["completion_tokens"] * rates["output_per_million"]
    ) / 1_000_000
