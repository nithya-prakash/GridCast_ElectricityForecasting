"""Model steps: record phase 4 in MLflow, train and register, repeat a recorded run, forecast the next day."""

import argparse
import json
import time
from pathlib import Path

from gridcast.features.build import TABLE as FEATURES
from gridcast.mlops import daily, registry
from gridcast.models.experiment import CHOICE_FILE
from gridcast.pipeline.silver import HOURS
from gridcast.pipeline.spark import get_spark, version


def train(spark, a):
    tables = {name: version(spark, f"{a.schema}.{name}") for name in (FEATURES, HOURS)}
    data = daily.load_features(spark, a.schema, tables[FEATURES])
    choice = json.loads((a.results / CHOICE_FILE).read_text())
    return registry.train(data, choice, a.model, tables, daily.failed_checks(spark, a.schema))


COMMANDS = {
    "log-results": lambda spark, a: registry.log_results(a.results, a.experiment),
    "train": train,
    "reproduce": lambda spark, a: registry.reproduce(
        a.model, lambda number: daily.load_features(spark, a.schema, number)
    ),
    "forecast": lambda spark, a: daily.forecast(spark, a.schema, a.model),
}

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=COMMANDS)
    parser.add_argument("--schema", default="gridcast")
    parser.add_argument("--experiment", default="gridcast")
    parser.add_argument("--results", type=Path, default=Path("results"))
    parser.add_argument("--lakehouse", help="local folder for Delta tables; leave out on Databricks")
    parser.add_argument("--mlflow", help="local folder for MLflow; leave out on Databricks")
    args = parser.parse_args()
    args.model = f"{args.schema}.price_model"

    start = time.time()
    registry.connect(args.experiment, args.mlflow)
    result = COMMANDS[args.command](get_spark(args.lakehouse), args)
    print(f"{args.command}: {json.dumps(result)} ({time.time() - start:.1f}s)", flush=True)
