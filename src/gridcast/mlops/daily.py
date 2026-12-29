"""The daily forecast: the champion predicts the next day, and the result is kept in a Delta table."""

from datetime import UTC, datetime

import pandas as pd
from mlflow import MlflowClient
from pyspark.sql import SparkSession
from pyspark.sql import functions as F

from gridcast.features.build import TABLE as FEATURES
from gridcast.features.sets import FEATURES_A, MEASURED
from gridcast.mlops.promotion import RECENT_DAYS
from gridcast.mlops.registry import champion_version, load_model
from gridcast.models.metrics import outside_training_range
from gridcast.pipeline.spark import merge, version
from gridcast.quality.report import TABLE as REPORT

TABLE = "price_forecasts"
MAX_OUTSIDE = 0.10  # about 2% is normal, so 10% is clearly unusual


def load_features(spark: SparkSession, schema: str, version: int) -> pd.DataFrame:
    table = spark.sql(f"SELECT * FROM {schema}.{FEATURES} VERSION AS OF {version}")
    data = table.orderBy("hour_start").toPandas()
    data["market_day"] = pd.to_datetime(data["market_day"])
    return data


def failed_checks(spark: SparkSession, schema: str) -> int:
    """Failed critical checks in the latest quality report."""
    report = spark.table(f"{schema}.{REPORT}")
    latest = report.agg(F.max("run_at")).first()[0]
    if latest is None:
        raise ValueError("there is no quality report yet")
    return report.where((F.col("run_at") == latest) & (F.col("status") == "failed")).count()


def drift(data: pd.DataFrame, run_id: str) -> dict:
    """Inputs of the last 28 days that often lie outside the range the champion was trained on."""
    trained = MlflowClient().get_run(run_id).data.params
    train = data[data["market_day"].between(trained["train_first_day"], trained["train_last_day"])]
    recent = data[data["market_day"] > data["market_day"].max() - pd.Timedelta(days=RECENT_DAYS)]
    outside = outside_training_range(train[MEASURED], recent[MEASURED])
    return outside[outside > MAX_OUTSIDE].round(2).to_dict()


def forecast(spark: SparkSession, schema: str, name: str, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    champion = champion_version(name)
    if champion is None:
        raise ValueError(f"{name} has no champion yet; train a model first")
    data = load_features(spark, schema, version(spark, f"{schema}.{FEATURES}"))
    next_day = data["market_day"].max()
    rows = data[data["market_day"] == next_day].copy()
    if rows["price"].notna().any():
        raise ValueError(f"{next_day.date()} already has prices, so there is nothing to forecast")

    rows["predicted_price"] = load_model(name, champion.version).predict(rows[FEATURES_A])
    rows["missing_inputs"] = rows[FEATURES_A].isna().sum(axis=1).astype("int32")
    result = (
        spark.createDataFrame(
            rows[["hour_start", "market_day", "cutoff_at", "predicted_price", "missing_inputs"]],
            "hour_start timestamp, market_day date, cutoff_at timestamp, predicted_price double, "
            "missing_inputs int",
        )
        .withColumn("model_version", F.lit(int(champion.version)))
        .withColumn("created_at", F.lit(now.isoformat()).cast("timestamp"))
        .withColumn("before_cutoff", F.col("created_at") <= F.col("cutoff_at"))
    )
    target = f"{schema}.{TABLE}"
    result.limit(0).write.format("delta").mode("append").saveAsTable(target)
    # Until the cutoff a newer forecast replaces an older one. After it, a saved forecast never changes.
    changed = merge(spark, result, target, ["hour_start"], update_when="s.before_cutoff")
    print(f"\nForecast for {next_day:%A, %d %B %Y} in EUR/MWh")
    for hour, price in zip(rows["hour"], rows["predicted_price"], strict=True):
        print(f"{hour:02}:00 {price:8.2f}  {'█' * max(0, round(price / 4))}")
    return {
        "day": str(next_day.date()),
        "model version": int(champion.version),
        "before cutoff": bool(result.first()["before_cutoff"]),
        "hours with missing inputs": int((rows["missing_inputs"] > 0).sum()),
        "mean price": round(float(rows["predicted_price"].mean()), 2),
        "lowest": round(float(rows["predicted_price"].min()), 2),
        "highest": round(float(rows["predicted_price"].max()), 2),
        "drift": drift(data, champion.run_id),
        **changed,
    }
