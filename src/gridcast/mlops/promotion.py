"""May a new model replace the champion? The rules are explained in docs/promotion-rules.md."""

import pandas as pd

RECENT_DAYS = 28
MIN_GAIN = 0.01  # the overall MAE must be at least 1% lower
MAX_LOSS = 0.05  # in difficult hours the MAE may be at most 5% higher
MIN_HOURS = 20  # fewer negative hours than this say nothing


def decide(price: pd.Series, new: pd.Series, champion: pd.Series, fair: bool, failed_checks: int) -> dict:
    """All rules must hold. Returns every rule with its numbers, so a refusal can be understood later."""

    def mae(predicted: pd.Series, hours: pd.Series) -> float:
        return float((predicted - price).abs()[hours].mean())

    rules = {
        "fair comparison": {"passed": fair},
        "clean data": {"passed": failed_checks == 0, "failed checks": failed_checks},
    }
    groups = {
        "overall": (price.notna(), 1 - MIN_GAIN),
        "negative prices": (price < 0, 1 + MAX_LOSS),
        "high prices": (price >= price.quantile(0.95), 1 + MAX_LOSS),
    }
    for name, (hours, limit) in groups.items():
        if name == "negative prices" and hours.sum() < MIN_HOURS:
            rules[name] = {"passed": True, "note": f"only {hours.sum()} hours, not checked"}
            continue
        new_mae, champion_mae = mae(new, hours), mae(champion, hours)
        rules[name] = {
            "passed": new_mae <= limit * champion_mae,
            "new": round(new_mae, 2),
            "champion": round(champion_mae, 2),
        }
    return {"promote": all(r["passed"] for r in rules.values()), "rules": rules}
