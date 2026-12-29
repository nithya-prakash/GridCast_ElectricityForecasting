"""Prove that nothing was lost or doubled: compare the tables with the counts taken from the source files."""

import json
from pathlib import Path

from pyspark.sql import SparkSession
from pyspark.sql import functions as F

from gridcast.pipeline import bronze, silver


def run(spark: SparkSession, schema: str, landing: str) -> dict:
    problems = []
    raw = spark.table(f"{schema}.{bronze.TABLE}")
    found = {
        (r["batch_id"], r["series"]): r
        for r in raw.groupBy("batch_id", "series")
        .agg(
            F.countDistinct("week_start_ms").alias("files"),
            F.count("*").alias("slots"),
            F.count("value").alias("values"),
            F.sum("value").alias("sum"),
        )
        .collect()
    }
    expected = {}
    for path in sorted(Path(landing).glob("batch_*.manifest.json")):
        manifest = json.loads(path.read_text())
        expected |= {(manifest["batch_id"], name): counts for name, counts in manifest["series"].items()}

    if not expected:
        problems.append("no manifests found in the landing folder")
    for key in sorted(expected.keys() | found.keys()):
        want, got = expected.get(key), found.get(key)
        if want is None or got is None:
            problems.append(f"{key}: only in the {'tables' if want is None else 'files'}")
            continue
        for name in ("files", "slots", "values"):
            if want[name] != got[name]:
                problems.append(f"{key} {name}: files have {want[name]}, bronze has {got[name]}")
        if abs(want["sum"] - (got["sum"] or 0)) > 0.05:
            problems.append(f"{key} sum: files have {want['sum']}, bronze has {got['sum']}")

    slots, hours = spark.table(f"{schema}.{silver.SLOTS}"), spark.table(f"{schema}.{silver.HOURS}")
    counts = {
        "bronze_rows": raw.count(),
        "distinct_slots": raw.select("series", "slot_ms").distinct().count(),
        "silver_15min_rows": slots.count(),
        "silver_hourly_rows": hours.count(),
    }
    if counts["distinct_slots"] != counts["silver_15min_rows"]:
        problems.append("silver does not have exactly one row per series and slot")
    if counts["silver_15min_rows"] != 4 * counts["silver_hourly_rows"]:
        problems.append("silver does not have exactly four slots per hour")
    if problems:
        raise ValueError("reconciliation failed:\n" + "\n".join(problems))
    return {"batches": len({batch for batch, _ in expected}), **counts, "result": "all counts match"}
