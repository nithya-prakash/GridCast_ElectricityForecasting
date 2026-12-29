"""Gold: daily market figures, one row per German market day."""

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F

from gridcast.pipeline import silver
from gridcast.series import SERIES

TABLE = "market_daily"
BERLIN = "Europe/Berlin"


def daily(hours: DataFrame) -> DataFrame:
    """A figure is NULL unless every hour of that day has a value, so half a day never looks full."""
    wide = (
        hours.withColumn("market_day", F.to_date(F.from_utc_timestamp("hour_start", BERLIN)))
        .groupBy("market_day", "hour_start")
        .pivot("series", [s.name for s in SERIES])
        .agg(F.first("value"))
        .withColumn("wind_solar", F.col("wind_onshore") + F.col("wind_offshore") + F.col("solar"))
        .withColumn("residual_load", F.col("load") - F.col("wind_solar"))
    )
    midnight = F.to_utc_timestamp(F.col("market_day").cast("timestamp"), BERLIN)
    next_midnight = F.to_utc_timestamp(F.date_add("market_day", 1).cast("timestamp"), BERLIN)
    hours_in_day = ((F.unix_timestamp(next_midnight) - F.unix_timestamp(midnight)) / 3600).cast("int")

    def full_day(column: str, figure):
        return F.when(F.count(column) == F.first("hours_in_day"), figure)

    return (
        wide.withColumn("hours_in_day", hours_in_day)  # 24, or 23 and 25 when the clocks change
        .groupBy("market_day")
        .agg(
            F.first("hours_in_day").alias("hours_in_day"),
            full_day("price", F.round(F.avg("price"), 2)).alias("price_avg"),
            full_day("price", F.min("price")).alias("price_min"),
            full_day("price", F.max("price")).alias("price_max"),
            full_day("price", F.count_if(F.col("price") < 0)).alias("negative_price_hours"),
            full_day("load", F.round(F.sum("load"), 2)).alias("load_mwh"),
            full_day("wind_solar", F.round(F.sum("wind_solar"), 2)).alias("wind_solar_mwh"),
            full_day("residual_load", F.round(F.sum("residual_load"), 2)).alias("residual_load_mwh"),
            full_day("residual_load", F.round(F.sum("wind_solar") / F.sum("load"), 4)).alias(
                "wind_solar_share"
            ),
        )
        .orderBy("market_day")
    )


def run(spark: SparkSession, schema: str) -> dict:
    # Small and fully derived from silver, so it is rebuilt every time instead of merged.
    result = daily(spark.table(f"{schema}.{silver.HOURS}"))
    result.write.format("delta").mode("overwrite").option("overwriteSchema", "true").saveAsTable(
        f"{schema}.{TABLE}"
    )
    return {"days": spark.table(f"{schema}.{TABLE}").count()}
