"""Spark session, plus two small helpers shared by all steps."""

import os
from pathlib import Path

from pyspark.sql import DataFrame, SparkSession


def get_spark(lakehouse: str | None = None) -> SparkSession:
    """On Databricks: the existing session. Locally: a new one that stores Delta tables in `lakehouse`."""
    if lakehouse is None:
        spark = SparkSession.builder.getOrCreate()
    else:
        from delta import configure_spark_with_delta_pip

        root = Path(lakehouse).resolve()
        root.mkdir(parents=True, exist_ok=True)
        builder = (
            SparkSession.builder.master("local[2]")
            .appName("gridcast")
            .config("spark.driver.memory", os.environ.get("SPARK_DRIVER_MEMORY", "2g"))
            .config("spark.ui.enabled", "false")
            .config("spark.ui.showConsoleProgress", "false")
            .config("spark.sql.shuffle.partitions", "4")
            # Delta reads its own log in 50 tasks by default, far too many for one laptop.
            .config("spark.databricks.delta.snapshotPartitions", "2")
            .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension")
            .config("spark.sql.catalog.spark_catalog", "org.apache.spark.sql.delta.catalog.DeltaCatalog")
            .config("spark.sql.warehouse.dir", str(root / "warehouse"))
            .config(
                "spark.hadoop.javax.jdo.option.ConnectionURL",
                f"jdbc:derby:;databaseName={root}/metastore;create=true",
            )
            .enableHiveSupport()
        )
        spark = configure_spark_with_delta_pip(builder).getOrCreate()
        spark.sparkContext.setLogLevel("ERROR")
    # Every timestamp is read, written and shown in UTC.
    spark.conf.set("spark.sql.session.timeZone", "UTC")
    return spark


def merge(
    spark: SparkSession, source: DataFrame, target: str, keys: list[str], update_when: str | None
) -> dict:
    """Delta MERGE: insert rows whose keys are new; update existing rows only when `update_when` is true.

    Returns how many rows were inserted and updated, as recorded in Delta's own history.
    """
    source.createOrReplaceTempView("merge_source")
    on = " AND ".join(f"t.{key} = s.{key}" for key in keys)
    update = f"WHEN MATCHED AND ({update_when}) THEN UPDATE SET *" if update_when else ""
    before = version(spark, target)
    spark.sql(f"MERGE INTO {target} t USING merge_source s ON {on} {update} WHEN NOT MATCHED THEN INSERT *")
    # Databricks may add an OPTIMIZE entry right after ours, so look for the MERGE, not for the newest.
    ours = (
        spark.sql(f"DESCRIBE HISTORY {target}").where(f"version > {before} AND operation = 'MERGE'").first()
    )
    if ours is None:  # nothing changed, so Delta wrote no new version
        return {"inserted": 0, "updated": 0}
    metrics = ours["operationMetrics"]
    return {
        "inserted": int(metrics["numTargetRowsInserted"]),
        "updated": int(metrics["numTargetRowsUpdated"]),
    }


def version(spark: SparkSession, table: str) -> int:
    return spark.sql(f"DESCRIBE HISTORY {table} LIMIT 1").first()["version"]
