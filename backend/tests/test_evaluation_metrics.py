import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "evaluation_metrics", Path(__file__).resolve().parents[2] / "evaluation/metrics.py"
)
metrics = importlib.util.module_from_spec(spec)
spec.loader.exec_module(metrics)

GOLD = {
    "expected_findings": [
        {"file": "a.py", "line": 2, "category": "bug", "keywords": ["zero"]}
    ]
}
PREDICTION = {
    "file": "a.py",
    "line": 2,
    "category": "bug",
    "title": "Zero divisor",
    "description": "Validate input",
}


def test_exact_one_to_one_matching_and_duplicate_noise():
    score = metrics.score_case(GOLD, [PREDICTION, PREDICTION])
    assert score["true_positives"] == 1 and score["false_positives_proxy"] == 1
    assert score["false_negatives"] == 0


@pytest.mark.parametrize(
    "change",
    [{"line": 1}, {"file": "b.py"}, {"category": "security"}, {"title": "Other issue"}],
)
def test_mismatched_predictions_do_not_inflate_recall(change):
    score = metrics.score_case(GOLD, [{**PREDICTION, **change}])
    assert score["true_positives"] == 0 and score["false_negatives"] == 1


def test_clean_control_and_unscored_style():
    score = metrics.score_case(
        {"expected_findings": []}, [{**PREDICTION, "category": "quality"}]
    )
    assert (
        score["true_negative_controls"] == 1 and score["unscored_style_findings"] == 1
    )
    assert score["false_positives_proxy"] == 0


def test_known_counts_and_zero_denominators():
    score = metrics.score_case(GOLD, [PREDICTION, {**PREDICTION, "line": 3}])
    result = metrics.aggregate([{"score": score, "expected_count": 1}])
    assert result["precision_proxy"] == 0.5 and result["recall_proxy"] == 1
    assert metrics.aggregate([])["precision_proxy"] is None


def test_cost_uses_observed_tokens_and_never_guesses_missing_data():
    pricing = {
        "models": {"model": {"input_per_million": 0.15, "output_per_million": 0.60}}
    }
    assert metrics.estimate_cost(
        {"prompt_tokens": 1000, "completion_tokens": 1000}, "model", pricing
    ) == pytest.approx(0.00075)
    assert metrics.estimate_cost({}, "model", pricing) is None
    assert (
        metrics.estimate_cost(
            {"prompt_tokens": 1, "completion_tokens": 1}, "unknown", pricing
        )
        is None
    )
