"""Run all checks, save the report, and stop the job if a critical check failed."""

from datetime import UTC, datetime, timedelta
from functools import reduce

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F

from gridcast.pipeline import silver
from gridcast.quality.checks import CHECKS, Data

TABLE = "quality_report"
RECENT_DAYS = 14
COLUMNS = """
    run_at timestamp, check_name string, severity string, status string,
    problems bigint, recent_problems bigint, series string, latest_example string, rule string
"""


class QualityError(Exception):
    """Critical checks failed: the data must not be used."""


def evaluate(slots: DataFrame, hours: DataFrame, now: datetime) -> list[tuple]:
    """One result row per check. All checks go into one query, so Spark plans and runs them together."""
    data = Data(slots, hours, now)
    found = reduce(
        DataFrame.unionByName, [c.find(data).withColumn("check_name", F.lit(c.name)) for c in CHECKS]
    )
    recent = F.col("slot_start") >= F.lit(now - timedelta(days=RECENT_DAYS))
    example = F.concat_ws(
        " ", "series", F.date_format("slot_start", "yyyy-MM-dd HH:mm"), F.col("value").cast("string")
    )
    summary = {
        r["check_name"]: r
        for r in found.groupBy("check_name")
        .agg(
            F.count("*").alias("problems"),
            F.count_if(recent).alias("recent"),
            F.concat_ws(", ", F.sort_array(F.collect_set("series"))).alias("series"),
            F.coalesce(F.max_by(example, "slot_start"), F.first(example)).alias("example"),
        )
        .collect()
    }
    results = []
    for check in CHECKS:
        r = summary.get(check.name)
        status = "ok" if r is None else ("failed" if check.severity == "critical" else "warning")
        numbers = (r["problems"], r["recent"], r["series"], r["example"]) if r else (0, 0, "", "")
        results.append((now, check.name, check.severity, status, *numbers, check.rule))
    return results


def print_report(results: list[tuple]) -> None:
    print(f"{'status':8} {'check':20} {'problems':>8} {'last 14d':>8}  latest example (UTC)")
    for _, name, _, status, problems, recent, _, example, _ in results:
        print(f"{status:8} {name:20} {problems:8} {recent:8}  {example}")


def run(spark: SparkSession, schema: str, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    results = evaluate(spark.table(f"{schema}.{silver.SLOTS}"), spark.table(f"{schema}.{silver.HOURS}"), now)
    # Save first, raise second: the report matters most when something is wrong.
    report = spark.createDataFrame(results, COLUMNS)
    report.write.format("delta").mode("append").saveAsTable(f"{schema}.{TABLE}")
    print_report(results)
    failed = [r[1] for r in results if r[3] == "failed"]
    if failed:
        raise QualityError("critical checks failed: " + ", ".join(failed))
    return {"checks": len(results), "warnings": sum(r[3] == "warning" for r in results), "failed": 0}
