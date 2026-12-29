"""Bronze: every value exactly as SMARD sent it, plus where it came from. Rows are only ever added."""

from pyspark.sql import SparkSession
from pyspark.sql import functions as F

from gridcast.pipeline.spark import merge

TABLE = "smard_raw"

BATCH_SCHEMA = """
    batch_id string, series string, smard_id int, region string, resolution string,
    week_start_ms bigint, source_url string, downloaded_at string, body string
"""
BODY_SCHEMA = "meta_data struct<version: int, created: bigint>, series array<array<double>>"


def create(spark: SparkSession, schema: str) -> None:
    spark.sql(f"""
        CREATE TABLE IF NOT EXISTS {schema}.{TABLE} (
            series STRING, smard_id INT, region STRING, resolution STRING,
            week_start_ms BIGINT, slot_ms BIGINT, value DOUBLE,
            source_url STRING, file_created_ms BIGINT, downloaded_at TIMESTAMP,
            batch_id STRING, ingested_at TIMESTAMP
        ) USING DELTA
    """)


def run(spark: SparkSession, schema: str, landing: str) -> dict:
    create(spark, schema)
    target = f"{schema}.{TABLE}"
    loaded = spark.table(target).select("batch_id").distinct()
    rows = (
        spark.read.schema(BATCH_SCHEMA)
        .json(f"{landing}/batch_*.jsonl.gz")
        .join(F.broadcast(loaded), "batch_id", "left_anti")  # skip batches that are already in the table
        .repartition(8)
        .withColumn("file", F.from_json("body", BODY_SCHEMA))
        .withColumn("pair", F.explode("file.series"))
        .select(
            "series",
            "smard_id",
            "region",
            "resolution",
            "week_start_ms",
            F.col("pair")[0].cast("bigint").alias("slot_ms"),
            F.col("pair")[1].alias("value"),
            "source_url",
            F.col("file.meta_data.created").alias("file_created_ms"),
            F.to_timestamp("downloaded_at").alias("downloaded_at"),
            "batch_id",
            F.current_timestamp().alias("ingested_at"),
        )
    )
    # MERGE is the safety net: even a batch that is read twice cannot add a row twice.
    return merge(spark, rows, target, ["series", "slot_ms", "batch_id"], update_when=None)
