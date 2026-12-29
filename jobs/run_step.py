"""Run one pipeline step, or all of them in order. The same script runs in Docker and on Databricks."""

import argparse
import json
import time

from gridcast.features import build
from gridcast.pipeline import bronze, gold, reconcile, silver
from gridcast.pipeline.spark import get_spark
from gridcast.quality import report

# In order: gold is only built from data that is complete and passed the critical checks.
STEPS = {
    "bronze": lambda spark, a: bronze.run(spark, a.schema, a.landing),
    "silver": lambda spark, a: silver.run(spark, a.schema),
    "reconcile": lambda spark, a: reconcile.run(spark, a.schema, a.landing),
    "quality": lambda spark, a: report.run(spark, a.schema),
    "gold": lambda spark, a: gold.run(spark, a.schema),
    "features": lambda spark, a: build.run(spark, a.schema),
}

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("step", choices=[*STEPS, "all"])
    parser.add_argument("--schema", default="gridcast")
    parser.add_argument("--landing", default="data/batches")
    parser.add_argument("--lakehouse", help="local folder for Delta tables; leave out on Databricks")
    args = parser.parse_args()

    spark = get_spark(args.lakehouse)
    if args.lakehouse:
        spark.sql(f"CREATE SCHEMA IF NOT EXISTS {args.schema}")
    for name in STEPS if args.step == "all" else [args.step]:
        start = time.time()
        result = STEPS[name](spark, args)
        print(f"{name}: {json.dumps(result)} ({time.time() - start:.1f}s)", flush=True)
