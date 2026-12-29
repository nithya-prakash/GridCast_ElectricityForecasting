"""Why does the model miss? SHAP values, a day-by-day replay and a drift check for docs/error-analysis.md.

This is a replay, not live monitoring. It explains the frozen model and must not be used to tune it.
"""

import json

import pandas as pd
import shap
from market_analysis import BLUE, ORANGE, chart, lines, plt, save

from gridcast.features.sets import FEATURES_A, MEASURED
from gridcast.models.experiment import FINAL_TEST, period
from gridcast.models.forecast import Config, fit, predict, training_rows
from gridcast.models.metrics import errors, outside_training_range
from gridcast.pipeline.spark import get_spark

# Inputs that are missing when SMARD publishes solar late, as on 26 December 2026.
NEED_SOLAR = ["solar_lag_2d", "residual_load_lag_2d", "residual_load_mean_7d", "wind_solar_share_2d"]


def replay(data: pd.DataFrame, config: Config, first: str, last: str):
    """The monthly walk-forward again, keeping the SHAP values and the drift of each month."""
    rows, drift = [], {}
    for month in pd.period_range(first, last, freq="M"):
        days = data[data["market_day"].between(month.start_time, month.end_time) & data["price"].notna()]
        train = training_rows(data, month.start_time, config.window)
        model = fit(config, train)
        explained = shap.TreeExplainer(model)(days[FEATURES_A])
        values = pd.DataFrame(explained.values, index=days.index, columns=FEATURES_A).add_prefix("shap_")
        rows.append(
            days.assign(predicted=predict(config, model, days), base=explained.base_values).join(values)
        )
        without = days.assign(**dict.fromkeys(NEED_SOLAR, float("nan")))
        rows[-1]["without_solar"] = predict(config, model, without)
        drift[str(month)] = outside_training_range(train[MEASURED], days[MEASURED])
    return pd.concat(rows), pd.DataFrame(drift).T


def main() -> None:
    with open("results/frozen_choice.json") as file:
        config = Config(**json.load(file)["config"])
    spark = get_spark("data/lakehouse")
    data = spark.table("gridcast.features_hourly").orderBy("hour_start").toPandas()
    data["market_day"] = pd.to_datetime(data["market_day"])
    last = data.loc[data["price"].notna(), "market_day"].max()
    rows, drift = replay(data, config, FINAL_TEST[0], f"{last:%Y-%m}")
    test = period(rows, FINAL_TEST)
    effects = test.filter(like="shap_").rename(columns=lambda c: c.removeprefix("shap_"))

    # SHAP values must add up to the prediction; the model predicts the difference from the weekly mean.
    offset = test["price_mean_7d"] if config.target == "vs_week" else 0
    print("largest SHAP gap", (offset + test["base"] + effects.sum(axis=1) - test["predicted"]).abs().max())
    print("final test again", errors(test["price"], test["predicted"]))
    print("if solar were always late", errors(test["price"], test["without_solar"]))

    # 1. Importance overall, and the mean push in difficult hours
    groups = {"negative": test["price"] < 0, "top 5%": test["price"] >= test["price"].quantile(0.95)}
    table = pd.DataFrame({"importance": effects.abs().mean()})
    for name, hours in groups.items():
        table[name] = effects[hours].mean()
        print(name, errors(test["price"][hours], test["predicted"][hours]), "week mean", offset[hours].mean())
    table = table.sort_values("importance", ascending=False)
    print(table.round(2).to_string())
    top = table["importance"].head(10)[::-1]
    fig, ax = chart("Which inputs move the forecast most", "Mean absolute SHAP value (EUR/MWh)", "")
    ax.grid(False)
    ax.bar_label(ax.barh(top.index, top, height=0.6, color=BLUE), fmt="%.1f", padding=3)
    save(fig, "shap_importance.png")

    # 2. Two single hours, picked by a fixed rule: the lowest and the highest price of the test year
    for name, hour in (("lowest", test["price"].idxmin()), ("highest", test["price"].idxmax())):
        row, push = test.loc[hour], effects.loc[hour]
        push = push[push.abs().sort_values().index]
        parts = pd.concat([pd.Series({"all other inputs": push[:-7].sum()}), push[-7:]])
        fig, ax = chart(
            f"The {name} price: {row['price']:.0f}, forecast {row['predicted']:.0f} EUR/MWh",
            f"Push on the forecast (EUR/MWh), starting from {row['predicted'] - push.sum():.0f}",
            "",
        )
        ax.grid(False)
        ax.bar_label(
            ax.barh(parts.index, parts, height=0.6, color=[BLUE if v > 0 else ORANGE for v in parts]),
            fmt="%+.0f",
            padding=3,
        )
        ax.margins(x=0.12)
        save(fig, f"shap_{name}_price.png")
        print(name, row["hour_start"], row[["price", "predicted", *FEATURES_A]].round(1).to_dict())

    # 3. Replay: rolling error, day by day
    daily = pd.DataFrame(
        {
            "GridCast": (rows["predicted"] - rows["price"]).abs(),
            "Yesterday": (rows["price_lag_1d"] - rows["price"]).abs(),
        }
    )
    daily = daily.groupby(rows["market_day"]).mean()
    rolling = daily.rolling(28).mean().dropna()
    fig, ax = chart("Replay: error over the last 28 days", "", "MAE (EUR/MWh)")
    lines(ax, {name: list(rolling[name].items()) for name in rolling})
    ax.margins(x=0.12)
    ax.set_ylim(bottom=0)
    save(fig, "replay.png")
    plt.close("all")
    print("days won", (daily["GridCast"] < daily["Yesterday"]).sum(), "of", len(daily), "until", last.date())
    print(rolling.iloc[[0, -1]].round(2).to_string())

    # 4. Drift: share of values outside the training range, for each month
    print((100 * drift).round(0).astype(int).to_string())


if __name__ == "__main__":
    main()
