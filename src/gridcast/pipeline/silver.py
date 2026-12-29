"""Silver: one trusted row per series and time slot, in UTC, first per 15 minutes and then per hour."""

from pyspark.sql import DataFrame, SparkSession, Window
from pyspark.sql import functions as F

from gridcast.pipeline import bronze
from gridcast.pipeline.spark import merge
from gridcast.series import QUARTER_HOUR_AUCTION_START, SERIES

SLOTS = "observations_15min"
HOURS = "observations_hourly"


def create(spark: SparkSession, schema: str) -> None:
    spark.sql(f"""
        CREATE TABLE IF NOT EXISTS {schema}.{SLOTS} (
            series STRING, kind STRING, unit STRING, slot_start TIMESTAMP, value DOUBLE,
            native_minutes INT COMMENT 'length of the original market or measurement interval',
            downloaded_at TIMESTAMP, batch_id STRING
        ) USING DELTA
    """)
    spark.sql(f"""
        CREATE TABLE IF NOT EXISTS {schema}.{HOURS} (
            series STRING, kind STRING, unit STRING, hour_start TIMESTAMP, value DOUBLE,
            slots_present INT COMMENT 'how many of the 4 quarter hours have a value',
            native_minutes INT, downloaded_at TIMESTAMP
        ) USING DELTA
    """)


def latest_slots(raw: DataFrame) -> DataFrame:
    """Keep the newest download of every slot. A missing value stays missing (NULL); nothing is filled in."""
    newest_first = Window.partitionBy("series", "slot_ms").orderBy(
        F.desc("downloaded_at"), F.desc("batch_id")
    )
    info = raw.sparkSession.createDataFrame(
        [(s.name, s.kind, s.unit) for s in SERIES], "series string, kind string, unit string"
    )
    hourly_auction = (F.col("kind") == "price") & (
        F.col("slot_start") < F.lit(QUARTER_HOUR_AUCTION_START).cast("timestamp")
    )
    return (
        raw.withColumn("rank", F.row_number().over(newest_first))
        .where("rank = 1")
        .join(F.broadcast(info), "series")
        .withColumn("slot_start", F.timestamp_millis("slot_ms"))
        .withColumn("native_minutes", F.when(hourly_auction, 60).otherwise(15))
        .select(
            "series", "kind", "unit", "slot_start", "value", "native_minutes", "downloaded_at", "batch_id"
        )
    )


def to_hours(slots: DataFrame) -> DataFrame:
    """Average prices (EUR/MWh) and add up energy (MWh). An hour needs all four quarter hours."""
    combined = F.when(F.col("kind") == "price", F.avg("value")).otherwise(F.sum("value"))
    return (
        slots.withColumn("hour_start", F.date_trunc("hour", "slot_start"))
        .groupBy("series", "kind", "unit", "hour_start")
        .agg(
            # Rounding removes floating-point noise, so an unchanged hour compares as equal.
            F.when(F.count("value") == 4, F.round(combined, 4)).alias("value"),
            F.count("value").cast("int").alias("slots_present"),
            F.max("native_minutes").alias("native_minutes"),
            F.max("downloaded_at").alias("downloaded_at"),
        )
        .select(
            "series",
            "kind",
            "unit",
            "hour_start",
            "value",
            "slots_present",
            "native_minutes",
            "downloaded_at",
        )
    )


def run(spark: SparkSession, schema: str) -> dict:
    create(spark, schema)
    newer = "s.downloaded_at > t.downloaded_at"
    slots = merge(
        spark,
        latest_slots(spark.table(f"{schema}.{bronze.TABLE}")),
        f"{schema}.{SLOTS}",
        ["series", "slot_start"],
        update_when=newer,
    )
    hours = merge(
        spark,
        to_hours(spark.table(f"{schema}.{SLOTS}")),
        f"{schema}.{HOURS}",
        ["series", "hour_start"],
        update_when=newer,
    )
    return {SLOTS: slots, HOURS: hours}
