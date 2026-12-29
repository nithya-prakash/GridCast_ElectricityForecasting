"""The evaluation rules, on made-up data that needs no Spark."""

import json

import numpy as np
import pandas as pd
import pytest

from gridcast.features.sets import FEATURE_SETS
from gridcast.models import experiment
from gridcast.models.experiment import beats_baselines, candidates, final_test, validate
from gridcast.models.forecast import Config, training_rows, walk_forward
from gridcast.models.metrics import evaluate, improvement_range, outside_training_range, spike_threshold

RIDGE = Config("ridge", "1y", "vs_week", {"alpha": 1.0})
BOOSTING = Config("boosting", "1y", "price", {"max_iter": 20})


def make_data(last: str) -> pd.DataFrame:
    """Four hours a day; the price depends on the hour and on yesterday's price, plus noise."""
    rng = np.random.default_rng(1)
    days = pd.date_range("2023-10-01", last, freq="D")
    data = pd.DataFrame({"market_day": days.repeat(4), "hour": np.tile([0, 6, 12, 18], len(days))})
    for name in FEATURE_SETS["C"][1:]:
        data[name] = rng.normal(50, 10, len(data))
    data["weekday"] = data["market_day"].dt.day_of_week
    data["month"] = data["market_day"].dt.month
    data["season"] = data["month"] % 12 // 3
    data["price"] = 0.5 * data["price_lag_1d"] + 3 * data["hour"] + rng.normal(0, 2, len(data))
    data.loc[10:12, "residual_load_mean_7d"] = np.nan
    return data


@pytest.mark.parametrize("config", [RIDGE, BOOSTING], ids=lambda c: c.model)
def test_predictions_never_use_prices_from_the_predicted_month_on(config):
    data = make_data("2025-02-28")
    before = walk_forward(data, config, "2025-01", "2025-01")
    future = data["market_day"] >= "2025-01-01"
    data.loc[future, "price"] = -9999.0
    after = walk_forward(data, config, "2025-01", "2025-01")
    pd.testing.assert_series_equal(before, after)
    assert len(before) == 31 * 4 and before.notna().all()


def test_training_windows_end_the_day_before_the_month():
    data = make_data("2025-02-28")
    rows = training_rows(data, pd.Timestamp("2025-02-01"), "1y")
    assert (rows["market_day"].min(), rows["market_day"].max()) == (
        pd.Timestamp("2024-02-01"),
        pd.Timestamp("2025-01-31"),
    )
    assert training_rows(data, pd.Timestamp("2025-02-01"), "all")["market_day"].min() == pd.Timestamp(
        "2023-10-01"
    )


def test_metrics_by_hand():
    rows = pd.DataFrame(
        {
            "price": [-10.0, 50.0, 100.0, 300.0],
            "season": [0, 0, 2, 2],
            "market_day": pd.to_datetime(["2025-01-01", "2025-01-02", "2025-07-01", "2025-07-02"]),
        }
    )
    scores = evaluate(rows, pd.Series([0.0, 50.0, 90.0, 200.0]), spike=200)
    assert scores["overall"] == {"hours": 4, "mae": 30.0, "rmse": 50.5, "bias": -25.0}
    assert scores["negative prices"]["mae"] == 10 and scores["price spikes"]["mae"] == 100
    assert (scores["winter"]["mae"], scores["summer"]["mae"]) == (5, 55)
    assert scores["mae by month"] == {"2025-01": 5.0, "2025-07": 55.0}


def test_spike_threshold_ignores_everything_from_the_evaluation_on():
    data = make_data("2025-02-28")
    before = spike_threshold(data, "2025-01")
    data.loc[data["market_day"] >= "2025-01-01", "price"] = 9999.0
    assert spike_threshold(data, "2025-01") == before


def test_rule_needs_a_better_total_and_most_months():
    def scores(*months):
        return {"overall": {"mae": sum(months) / len(months)}, "mae by month": dict(enumerate(months))}

    baseline = {"b": scores(10, 10, 10, 10)}
    assert beats_baselines(scores(9, 9, 9, 11), baseline)["passed"]
    assert not beats_baselines(scores(1, 1, 11, 11), baseline)[
        "passed"
    ]  # wins on average, but in 2 of 4 months
    assert not beats_baselines(scores(9, 9, 9, 20), baseline)["passed"]  # wins most months, but not overall


def test_improvement_range_sees_a_real_gain_and_no_gain():
    data = make_data("2024-12-31")
    good, bad = data["price"] + 1, data["price"] + 5
    assert improvement_range(data, good, bad) == [4.0, 4.0]
    noise = np.random.default_rng(2).normal(0, 5, (2, len(data)))
    low, high = improvement_range(data, data["price"] + noise[0], data["price"] + noise[1])
    assert low < 0 < high


def test_validation_refuses_test_data_and_the_final_test_runs_once(tmp_path):
    everything = make_data("2026-11-30")
    with pytest.raises(ValueError, match="final test period"):
        validate(everything, tmp_path, [RIDGE])
    allowed = everything[everything["market_day"] <= "2025-11-30"]
    report = validate(allowed, tmp_path, [RIDGE, BOOSTING])
    assert report["best"]["rule"]["passed"] and len(report["all candidates"]) == 2
    frozen = json.loads((tmp_path / experiment.CHOICE_FILE).read_text())
    assert final_test(everything, tmp_path)["model"]["config"] == frozen["config"]
    with pytest.raises(RuntimeError, match="only allowed once"):
        final_test(everything, tmp_path)
    with pytest.raises(RuntimeError, match="can no longer change"):
        validate(allowed, tmp_path, [RIDGE])


def test_candidates_are_unique_and_use_the_main_features():
    names = [c.name for c in candidates()]
    assert len(names) == len(set(names)) == 36
    assert {c.features for c in candidates()} == {"A"}


def test_drift_counts_values_outside_the_training_range():
    train = pd.DataFrame({"same": range(1000), "higher": range(1000)})
    recent = pd.DataFrame({"same": [100, 500, 900, 10], "higher": [500, 2000, 3000, -50]})
    assert outside_training_range(train, recent).to_dict() == {"higher": 0.75, "same": 0.0}
