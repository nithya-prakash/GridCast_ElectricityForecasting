"""Baselines and models, and the walk-forward replay that produces honest predictions.

For every month: train on the days before it, then predict each of its days. The features of a day only
hold what was known at 11:00 the day before, so each day is a real next-day forecast.
"""

from dataclasses import dataclass, field

import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from gridcast.features.sets import FEATURE_SETS

BASELINES = {"same hour yesterday": "price_lag_1d", "same hour last week": "price_lag_7d"}
WINDOW_YEARS = {"all": None, "3y": 3, "1y": 1}
CATEGORIES = ["hour", "weekday", "month"]


@dataclass(frozen=True)
class Config:
    model: str  # ridge or boosting
    window: str  # how much history to train on: all, 3y or 1y
    target: str  # "price", or "vs_week": the difference from the mean price of the last 7 days
    params: dict = field(default_factory=dict, hash=False)
    features: str = "A"

    @property
    def name(self) -> str:
        params = ", ".join(f"{k}={v}" for k, v in self.params.items())
        return f"{self.model} {self.features} | {self.window} | {self.target} | {params}"


def make_model(config: Config):
    if config.model == "boosting":  # copes with missing values by itself
        return HistGradientBoostingRegressor(random_state=0, early_stopping=False, **config.params)
    if config.model == "ridge":
        numbers = [c for c in FEATURE_SETS[config.features] if c not in (*CATEGORIES, "season")]
        prepare = ColumnTransformer(
            [
                ("categories", OneHotEncoder(handle_unknown="ignore"), CATEGORIES),
                # A missing value becomes the median of the training data; a marker column records it.
                (
                    "numbers",
                    make_pipeline(SimpleImputer(strategy="median", add_indicator=True), StandardScaler()),
                    numbers,
                ),
            ]
        )
        return make_pipeline(prepare, Ridge(**config.params))
    raise ValueError(f"unknown model {config.model}")


def training_rows(data: pd.DataFrame, month_start: pd.Timestamp, window: str) -> pd.DataFrame:
    """Days before the month (prices known at the cutoff of its first day), limited to the window."""
    rows = data[(data["market_day"] < month_start) & data["price"].notna() & data["price_mean_7d"].notna()]
    if years := WINDOW_YEARS[window]:
        rows = rows[rows["market_day"] >= month_start - pd.DateOffset(years=years)]
    return rows


def fit(config: Config, train: pd.DataFrame):
    offset = train["price_mean_7d"] if config.target == "vs_week" else 0
    return make_model(config).fit(train[FEATURE_SETS[config.features]], train["price"] - offset)


def predict(config: Config, model, rows: pd.DataFrame) -> pd.Series:
    offset = rows["price_mean_7d"] if config.target == "vs_week" else 0
    return pd.Series(model.predict(rows[FEATURE_SETS[config.features]]), index=rows.index) + offset


def walk_forward(data: pd.DataFrame, config: Config, first: str, last: str) -> pd.Series:
    """Predictions for every hour from `first` to `last` (months, inclusive), with a new model each month."""
    parts = []
    for month in pd.period_range(first, last, freq="M"):
        rows = data[data["market_day"].between(month.start_time, month.end_time)]
        model = fit(config, training_rows(data, month.start_time, config.window))
        parts.append(predict(config, model, rows))
    return pd.concat(parts)
