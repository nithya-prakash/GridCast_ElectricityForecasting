"""How good are the predictions? All errors are in EUR/MWh; percentages break down near a price of zero."""

import numpy as np
import pandas as pd

SEASONS = {0: "winter", 1: "spring", 2: "summer", 3: "autumn"}


def spike_threshold(data: pd.DataFrame, before: str) -> float:
    """The price that 5% of the hours exceeded in the year before `before`. Fixed before any evaluation."""
    end = pd.Timestamp(before)
    year = data[(data["market_day"] < end) & (data["market_day"] >= end - pd.DateOffset(years=1))]
    return round(float(year["price"].quantile(0.95)), 2)


def errors(price: pd.Series, predicted: pd.Series) -> dict:
    miss = predicted - price
    return {
        "hours": len(miss),
        "mae": round(float(miss.abs().mean()), 2),
        "rmse": round(float(np.sqrt((miss**2).mean())), 2),
        "bias": round(float(miss.mean()), 2),  # below zero: predictions are too low on average
    }


def evaluate(rows: pd.DataFrame, predicted: pd.Series, spike: float) -> dict:
    """Overall errors, and errors for the situations that are hard to predict."""
    price = rows["price"]
    groups = {
        "overall": price.notna(),
        "negative prices": price < 0,
        "normal prices": price.between(0, spike),
        "price spikes": price > spike,
        **{name: rows["season"] == number for number, name in SEASONS.items()},
    }
    result = {name: errors(price[mask], predicted[mask]) for name, mask in groups.items() if mask.any()}
    months = rows["market_day"].dt.strftime("%Y-%m")
    result["mae by month"] = (predicted - price).abs().groupby(months).mean().round(2).to_dict()
    return result


def outside_training_range(train: pd.DataFrame, recent: pd.DataFrame) -> pd.Series:
    """Drift per input: the share of recent values beyond the 1% and 99% points of the training data.

    About 2% is normal. Trees cannot extrapolate, so a high share means the model is guessing.
    """
    low, high = train.quantile(0.01), train.quantile(0.99)
    margin = 0.01 * (high - low)  # ignore tiny shifts, such as solar at night going from 1 MWh to 0
    return ((recent < low - margin) | (recent > high + margin)).mean().sort_values(ascending=False)


def improvement_range(
    rows: pd.DataFrame, better: pd.Series, worse: pd.Series, draws: int = 2000
) -> list[float]:
    """95% range for how much lower the MAE of `better` is.

    Neighbouring hours and days have similar errors, so whole weeks are drawn at random, not single hours.
    """
    gain = (worse - rows["price"]).abs() - (better - rows["price"]).abs()
    weeks = gain.groupby(rows["market_day"].dt.to_period("W")).agg(["sum", "count"])
    picks = np.random.default_rng(0).integers(0, len(weeks), size=(draws, len(weeks)))
    means = weeks["sum"].to_numpy()[picks].sum(axis=1) / weeks["count"].to_numpy()[picks].sum(axis=1)
    return [round(float(x), 2) for x in np.percentile(means, [2.5, 97.5])]
