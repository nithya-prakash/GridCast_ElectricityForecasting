"""How demand, renewables and the price relate. Writes the charts and prints the table for docs/analysis.md.

Uses data up to 30 November 2025 only: the final test year must not influence any modelling choice.
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from pyspark.sql import functions as F

from gridcast.features.build import by_market_hour, daily_profile, same_hour
from gridcast.pipeline.spark import get_spark

END = "2025-11-30"
OUT = Path("docs/img")
INK, MUTED, GRID = "#191919", "#666666", "#e6e6e6"
BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"
SOURCE = "Data: Bundesnetzagentur | SMARD.de, own calculations"

plt.rcParams.update(
    {
        "font.family": "sans-serif",
        "font.size": 11,
        "text.color": INK,
        "axes.edgecolor": GRID,
        "axes.labelcolor": MUTED,
        "xtick.color": MUTED,
        "ytick.color": MUTED,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.spines.left": False,
        "axes.grid": True,
        "axes.grid.axis": "y",
        "grid.color": GRID,
        "grid.linewidth": 0.8,
        "axes.axisbelow": True,
    }
)


def chart(title: str, xlabel: str, ylabel: str):
    fig, ax = plt.subplots(figsize=(8, 4.6))
    fig.suptitle(title, x=0.02, ha="left", fontsize=13, fontweight="bold")
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.tick_params(length=0)
    return fig, ax


def save(fig, name: str) -> None:
    fig.text(0.02, 0.01, SOURCE, fontsize=8.5, color=MUTED)
    fig.tight_layout(rect=(0, 0.03, 1, 0.98))
    fig.savefig(OUT / name, dpi=150)
    plt.close(fig)


def lines(ax, series: dict) -> None:
    for (label, points), color in zip(series.items(), (BLUE, ORANGE, AQUA), strict=False):
        x, y = zip(*points, strict=True)
        ax.plot(x, y, color=color, linewidth=2, solid_capstyle="round", label=label)
        ax.plot(x[-1], y[-1], "o", color=color, markersize=8, markeredgecolor="white", markeredgewidth=2)
        ax.annotate(label, (x[-1], y[-1]), xytext=(9, 0), textcoords="offset points", va="center")
    ax.legend(frameon=False, loc="upper left")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    spark = get_spark("data/lakehouse")
    market = by_market_hour(spark.table("gridcast.observations_hourly")).where(
        f"market_day <= '{END}' AND price IS NOT NULL AND residual_load IS NOT NULL"
    )
    market = market.withColumn("year", F.year("market_day")).withColumn(
        "share", (F.col("wind") + F.col("solar")) / F.col("load")
    )
    profile = daily_profile(market)
    lagged = (
        market.join(same_hour(profile, ["price"], 1), ["market_day", "hour"], "left")
        .join(same_hour(profile, ["price"], 7), ["market_day", "hour"], "left")
        .cache()
    )

    table = (
        lagged.where("year >= 2019")
        .groupBy("year")
        .agg(
            F.round(F.avg("price"), 1).alias("mean price"),
            F.count_if(F.col("price") < 0).alias("negative hours"),
            F.round(100 * F.sum(F.col("wind") + F.col("solar")) / F.sum("load"), 1).alias("wind+solar %"),
            F.round(F.corr("price", "residual_load"), 2).alias("r residual load"),
            F.round(F.corr("price", "load"), 2).alias("r load"),
            F.round(F.corr("price", "price_lag_1d"), 2).alias("r yesterday"),
            F.round(F.corr("price", "price_lag_7d"), 2).alias("r last week"),
        )
        .orderBy("year")
    )
    rows = table.collect()
    print("| " + " | ".join(table.columns) + " |")
    for r in rows:
        print("| " + " | ".join(str(v) for v in r) + " |")

    # 1. Residual load against price, in steps of 5 GW with at least 100 hours each
    bins = (
        lagged.where("year IN (2019, 2022, 2025)")
        .withColumn("gw", F.floor(F.col("residual_load") / 5000) * 5 + 2.5)
        .groupBy("year", "gw")
        .agg(F.avg("price").alias("price"), F.count("*").alias("n"))
        .where("n >= 100")
        .orderBy("gw")
        .collect()
    )
    names = {2019: "2019", 2022: "2022", 2025: "2025 (Jan-Nov)"}
    fig, ax = chart(
        "More demand left for other power plants means higher prices",
        "Residual load: demand minus wind and solar (GW)",
        "Mean price (EUR/MWh)",
    )
    by_year = {names[y]: [(r["gw"], r["price"]) for r in bins if r["year"] == y] for y in names}
    lines(ax, by_year)
    ax.margins(x=0.14)
    save(fig, "price_by_residual_load.png")
    print({k: [(x, round(y, 1)) for x, y in (v[0], v[-1])] for k, v in by_year.items()})

    # 2. The average summer day
    hours = (
        lagged.where("year IN (2019, 2025) AND month(market_day) IN (6, 7, 8)")
        .groupBy("year", "hour")
        .agg(F.avg("price").alias("price"))
        .orderBy("hour")
        .collect()
    )
    fig, ax = chart(
        "In summer 2025, midday was by far the cheapest time of the day",
        "Hour of the day (Berlin time), June to August",
        "Mean price (EUR/MWh)",
    )
    summer = {str(y): [(r["hour"], r["price"]) for r in hours if r["year"] == y] for y in (2019, 2025)}
    lines(ax, summer)
    ax.set_xticks(range(0, 24, 3))
    ax.margins(x=0.08)
    ax.set_ylim(bottom=0)
    save(fig, "summer_day.png")
    print({k: (min(v, key=lambda p: p[1]), max(v, key=lambda p: p[1])) for k, v in summer.items()})

    # 3. How often the price is negative, by share of wind and solar
    shares = (
        lagged.where("year IN (2023, 2024, 2025)")
        .withColumn("bin", F.least(F.floor(F.col("share") * 10), F.lit(10)))
        .groupBy("bin")
        .agg((100 * F.avg((F.col("price") < 0).cast("int"))).alias("negative"), F.count("*").alias("n"))
        .orderBy("bin")
        .collect()
    )
    fig, ax = chart(
        "Negative prices appear when wind and solar cover most of the demand",
        "Wind and solar as a share of demand, January 2023 to November 2025",
        "Hours with a negative price (%)",
    )
    labels = [f"{10 * r['bin']}-{10 * r['bin'] + 10}%" if r["bin"] < 10 else "100%+" for r in shares]
    bars = ax.bar(labels, [r["negative"] for r in shares], width=0.55, color=BLUE)
    ax.bar_label(bars, [f"{r['negative']:.0f}%" for r in shares], padding=3, color=INK, fontsize=10)
    ax.tick_params(axis="x", labelsize=9)
    save(fig, "negative_prices.png")
    print([(label, round(r["negative"], 1), r["n"]) for label, r in zip(labels, shares, strict=True)])


if __name__ == "__main__":
    main()
