"""validate: compare all candidates and freeze the best. final-test: judge the frozen choice, once."""

import argparse
import json
from pathlib import Path

import pandas as pd

from gridcast.features.build import TABLE
from gridcast.models.experiment import VALIDATION, final_test, validate
from gridcast.pipeline.spark import get_spark

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["validate", "final-test"])
    parser.add_argument("--schema", default="gridcast")
    parser.add_argument("--lakehouse", help="local folder for Delta tables; leave out on Databricks")
    parser.add_argument("--results", type=Path, default=Path("results"))
    args = parser.parse_args()

    spark = get_spark(args.lakehouse)
    table = spark.table(f"{args.schema}.{TABLE}")
    if args.command == "validate":
        # The final test period is not even read from the table.
        table = table.where(f"market_day <= last_day(date '{VALIDATION[1]}-01')")
    data = table.orderBy("hour_start").toPandas()
    data["market_day"] = pd.to_datetime(data["market_day"])
    spark.stop()
    run = validate if args.command == "validate" else final_test
    print(json.dumps(run(data, args.results), indent=2))
