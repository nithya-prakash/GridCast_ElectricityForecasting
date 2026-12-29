"""Gold: one row of model inputs per delivery hour, using only what was known before the auction.

A forecast for market day D is made at 11:00 Berlin time on D-1. At that moment we know
  - prices up to the end of D-1 (they were auctioned on D-2), and
  - measured load, wind and solar, of which we use only complete days: up to the end of D-2.

Every historical feature goes through `days_ago`, which refuses data that is too fresh.
"""

from functools import reduce
from operator import and_

import holidays
from pyspark.sql import DataFrame, SparkSession, Window
from pyspark.sql import functions as F

from gridcast.features.sets import FEATURES_A, FEATURES_C
from gridcast.pipeline import silver
from gridcast.series import SERIES

TABLE = "features_hourly"
HISTORY = "interval 180 days"
BERLIN = "Europe/Berlin"
CUTOFF_HOUR = 11  # Berlin time, on the day before delivery

# The freshest day each kind of data may come from, counted back from the delivery day.
MIN_LAG = {"price": 1, "load": 2, "wind": 2, "solar": 2, "residual_load": 2}


def by_market_hour(hours: DataFrame) -> DataFrame:
    """One row per delivery hour, with its German market day and local hour."""
    local = F.from_utc_timestamp("hour_start", BERLIN)
    return (
        hours.groupBy("hour_start")
        .pivot("series", [s.name for s in SERIES])
        .agg(F.first("value"))
        .select(
            "hour_start",
            F.to_date(local).alias("market_day"),
            F.hour(local).alias("hour"),
            "price",
            "load",
            (F.col("wind_onshore") + F.col("wind_offshore")).alias("wind"),
            "solar",
            "load_forecast",
            (F.col("wind_onshore_forecast") + F.col("wind_offshore_forecast")).alias("wind_forecast"),
            "solar_forecast",
        )
        .withColumn("residual_load", F.col("load") - F.col("wind") - F.col("solar"))
        .withColumn(
            "residual_load_forecast",
            F.col("load_forecast") - F.col("wind_forecast") - F.col("solar_forecast"),
        )
    )


def daily_profile(market: DataFrame) -> DataFrame:
    """Exactly one row per market day and local hour 0-23, even when the clocks change.

    In October the hour 02:00 happens twice: take the average.
    In March it does not exist (the clock jumps from 2 to 3): let 03:00 stand in for it.
    """
    hours_in_day = F.count("*").over(Window.partitionBy("market_day"))
    skipped = (F.col("hours_in_day") == 23) & (F.col("hour") == 3)
    return (
        market.withColumn("hours_in_day", hours_in_day)
        .withColumn(
            "hour", F.explode(F.when(skipped, F.array(F.lit(2), F.lit(3))).otherwise(F.array("hour")))
        )
        .groupBy("market_day", "hour")
        .agg(*[F.avg(c).alias(c) for c in MIN_LAG])
    )


def days_ago(profile: DataFrame, columns: list[str], lags: list[int]) -> DataFrame:
    """Move past values onto the delivery day they may be used for, `lag` days later."""
    for column in columns:
        if min(lags) < MIN_LAG[column]:
            raise ValueError(f"{column} from {min(lags)} day(s) ago is not known at the cutoff")
    return (
        profile.select("market_day", "hour", *columns)
        .withColumn("lag", F.explode(F.array(*[F.lit(lag) for lag in lags])))
        .withColumn("market_day", F.date_add("market_day", F.col("lag")))
    )


def same_hour(profile: DataFrame, columns: list[str], lag: int) -> DataFrame:
    moved = days_ago(profile, columns, [lag])
    return moved.select("market_day", "hour", *[F.col(c).alias(f"{c}_lag_{lag}d") for c in columns])


def past_days(profile: DataFrame, columns: list[str], lags: list[int], figures: dict) -> DataFrame:
    """Figures over whole past days. NULL unless every hour of all these days has a value."""
    expected = 24 * len(lags)
    complete = reduce(and_, [F.count(c) == expected for c in columns])
    return (
        days_ago(profile, columns, lags)
        .groupBy("market_day")
        .agg(*[F.when(complete, figure).alias(name) for name, figure in figures.items()])
    )


def add_calendar(spark: SparkSession, market: DataFrame) -> DataFrame:
    free_days = holidays.country_holidays("DE", years=range(2018, 2041))  # nationwide holidays only
    free = spark.createDataFrame([(day, True) for day in free_days], "market_day date, holiday boolean")
    return (
        market.join(F.broadcast(free), "market_day", "left")
        .withColumn("weekday", F.weekday("market_day"))  # Monday = 0
        .withColumn("month", F.month("market_day"))
        .withColumn(
            "season", F.floor(F.col("month") % 12 / 3).cast("int")
        )  # winter 0, spring 1, summer 2, autumn 3
        .withColumn("is_weekend", (F.col("weekday") >= 5).cast("int"))
        .withColumn("is_holiday", F.coalesce("holiday", F.lit(False)).cast("int"))
        .drop("holiday")
    )


def build(spark: SparkSession, hours: DataFrame) -> DataFrame:
    market = by_market_hour(hours)
    profile = daily_profile(market)
    energy = ["load", "wind", "solar", "residual_load"]
    week = [2, 3, 4, 5, 6, 7, 8]

    # Delivery days whose previous day has prices. This includes the next day to forecast (price still NULL).
    known = (
        profile.where("price IS NOT NULL").select(F.date_add("market_day", 1).alias("market_day")).distinct()
    )

    midnight = F.date_sub("market_day", 1).cast("timestamp")
    cutoff = F.to_utc_timestamp(midnight + F.expr(f"INTERVAL {CUTOFF_HOUR} HOURS"), BERLIN)
    rows = add_calendar(spark, market).join(known, "market_day").withColumn("cutoff_at", cutoff)

    hourly = [
        same_hour(profile, ["price"], 1),
        same_hour(profile, ["price"], 2),
        same_hour(profile, ["price"], 7),
        same_hour(profile, energy, 2),
        same_hour(profile, ["load", "residual_load"], 7),
    ]
    daily = [
        past_days(profile, ["price"], [1], {"price_mean_1d": F.avg("price")}),
        past_days(
            profile,
            ["price"],
            [1, 2, 3, 4, 5, 6, 7],
            {"price_mean_7d": F.avg("price"), "price_std_7d": F.stddev("price")},
        ),
        past_days(profile, ["residual_load"], week, {"residual_load_mean_7d": F.avg("residual_load")}),
        past_days(
            profile,
            ["load", "wind", "solar"],
            [2],
            {"wind_solar_share_2d": F.sum(F.col("wind") + F.col("solar")) / F.sum("load")},
        ),
    ]
    for part in hourly:
        rows = rows.join(part, ["market_day", "hour"], "left")
    for part in daily:
        rows = rows.join(part, "market_day", "left")
    return rows.select("hour_start", "market_day", "cutoff_at", "price", *FEATURES_C)


def keep_history(spark: SparkSession, table: str) -> None:
    """Delta may delete old versions after 7 days. Repeating a training run needs them for longer."""
    wanted = {"delta.deletedFileRetentionDuration": HISTORY, "delta.logRetentionDuration": HISTORY}
    current = {r["key"]: r["value"] for r in spark.sql(f"SHOW TBLPROPERTIES {table}").collect()}
    if any(current.get(key) != value for key, value in wanted.items()):
        properties = ", ".join(f"'{key}' = '{value}'" for key, value in wanted.items())
        spark.sql(f"ALTER TABLE {table} SET TBLPROPERTIES ({properties})")


def run(spark: SparkSession, schema: str) -> dict:
    result = build(spark, spark.table(f"{schema}.{silver.HOURS}"))
    target = f"{schema}.{TABLE}"
    result.write.format("delta").mode("overwrite").option("overwriteSchema", "true").saveAsTable(target)
    keep_history(spark, target)
    saved = spark.table(target).agg(
        F.count("*").alias("rows"),
        F.countDistinct("hour_start").alias("hours"),
        F.min("market_day").alias("first_day"),
        F.max("market_day").alias("last_day"),
    )
    r = saved.first()
    if r["rows"] != r["hours"]:
        raise ValueError(f"{target} has {r['rows']} rows for {r['hours']} hours")
    return {"rows": r["rows"], "features": len(FEATURES_A), "days": f"{r['first_day']} to {r['last_day']}"}
