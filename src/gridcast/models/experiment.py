"""Choose a model on the validation year, freeze the choice, and run the final test exactly once."""

import json
from pathlib import Path

import pandas as pd

from gridcast.models.forecast import BASELINES, WINDOW_YEARS, Config, walk_forward
from gridcast.models.metrics import evaluate, improvement_range, spike_threshold

VALIDATION = ("2024-12", "2025-11")
FINAL_TEST = ("2025-12", "2026-11")
VALIDATION_FILE, CHOICE_FILE, FINAL_FILE = "validation.json", "frozen_choice.json", "final_test.json"


def candidates() -> list[Config]:
    """Every combination that is tried. Written down in advance, and all of them are reported."""
    ridge = [{"alpha": a} for a in (1.0, 100.0)]
    boosting = [
        {"loss": loss, "max_leaf_nodes": leaves, "learning_rate": 0.05, "max_iter": 300}
        for loss in ("squared_error", "absolute_error")
        for leaves in (15, 31)
    ]
    return [
        Config(model, window, target, params)
        for model, grid in (("ridge", ridge), ("boosting", boosting))
        for params in grid
        for window in WINDOW_YEARS
        for target in ("price", "vs_week")
    ]


def period(data: pd.DataFrame, months: tuple[str, str]) -> pd.DataFrame:
    start, end = pd.Period(months[0]).start_time, pd.Period(months[1]).end_time
    return data[data["market_day"].between(start, end)]


def score_baselines(rows: pd.DataFrame, spike: float) -> dict:
    return {name: evaluate(rows, rows[column], spike) for name, column in BASELINES.items()}


def beats_baselines(model: dict, baselines: dict) -> dict:
    """The selection rule: a lower MAE than every baseline, overall and in most months."""
    months_won = {
        name: sum(model["mae by month"][m] < mae for m, mae in b["mae by month"].items())
        for name, b in baselines.items()
    }
    total = len(model["mae by month"])
    passed = all(
        model["overall"]["mae"] < b["overall"]["mae"] and months_won[name] > total / 2
        for name, b in baselines.items()
    )
    return {"passed": passed, "months won": months_won, "months": total}


def validate(data: pd.DataFrame, out: Path, configs: list[Config] | None = None) -> dict:
    if data["market_day"].max() > pd.Period(VALIDATION[1]).end_time:
        raise ValueError("the data contains the final test period; load it only for the final test")
    if (out / FINAL_FILE).exists():
        raise RuntimeError("the final test has been run, so the choice can no longer change")
    spike = spike_threshold(data, VALIDATION[0])
    rows = period(data, VALIDATION)
    baselines = score_baselines(rows, spike)

    results = []
    for config in configs or candidates():
        scores = evaluate(rows, walk_forward(data, config, *VALIDATION), spike)
        results.append((config, scores))
        print(f"{scores['overall']['mae']:7.2f} {scores['overall']['rmse']:7.2f}  {config.name}", flush=True)
    results.sort(key=lambda r: r[1]["overall"]["mae"])
    best, best_scores = results[0]
    rule = beats_baselines(best_scores, baselines)

    # Same settings, more information: what would the official forecasts add?
    compared = {}
    predictions = {"A": walk_forward(data, best, *VALIDATION)}
    for features in ("B", "C"):
        other = Config(best.model, best.window, best.target, best.params, features)
        predictions[features] = walk_forward(data, other, *VALIDATION)
        compared[features] = evaluate(rows, predictions[features], spike)

    report = {
        "period": VALIDATION,
        "spike threshold": spike,
        "baselines": baselines,
        "best": {"config": vars(best), "scores": best_scores, "rule": rule},
        "gain over baselines, 95% range": {
            name: improvement_range(rows, predictions["A"], rows[column])
            for name, column in BASELINES.items()
        },
        "with more information": compared,
        "all candidates": [{"config": vars(c), **s["overall"]} for c, s in results],
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / VALIDATION_FILE).write_text(json.dumps(report, indent=2) + "\n")
    choice = {
        "config": vars(best) if rule["passed"] else None,
        "spike threshold": spike,
        "final test": FINAL_TEST,
    }
    (out / CHOICE_FILE).write_text(json.dumps(choice, indent=2) + "\n")
    return report


def final_test(data: pd.DataFrame, out: Path) -> dict:
    """Runs once, with the frozen choice. There is no option to repeat it."""
    if (out / FINAL_FILE).exists():
        raise RuntimeError("the final test has already been run; it is only allowed once")
    choice = json.loads((out / CHOICE_FILE).read_text())
    spike, rows = choice["spike threshold"], period(data, FINAL_TEST)
    if rows["price"].isna().any():
        raise ValueError("the final test period has missing prices")
    report = {"period": FINAL_TEST, "baselines": score_baselines(rows, spike)}
    if choice["config"]:
        config = Config(**choice["config"])
        predicted = {
            features: walk_forward(data, Config(**{**choice["config"], "features": features}), *FINAL_TEST)
            for features in ("A", "B", "C")
        }
        scores = evaluate(rows, predicted["A"], spike)
        report["model"] = {
            "config": vars(config),
            "scores": scores,
            "rule": beats_baselines(scores, report["baselines"]),
        }
        report["gain over baselines, 95% range"] = {
            name: improvement_range(rows, predicted["A"], rows[column]) for name, column in BASELINES.items()
        }
        report["with more information"] = {f: evaluate(rows, predicted[f], spike) for f in ("B", "C")}
    (out / FINAL_FILE).write_text(json.dumps(report, indent=2) + "\n")
    return report
