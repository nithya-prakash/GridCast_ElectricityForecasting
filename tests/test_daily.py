"""The daily forecast with real Delta tables and a throwaway local MLflow."""

from datetime import UTC, datetime

import mlflow
import pandas as pd
import pytest
from test_models import make_data

from gridcast.features.build import TABLE as FEATURES
from gridcast.features.build import keep_history
from gridcast.mlops import daily, registry
from gridcast.models.forecast import Config
from gridcast.pipeline.spark import version
from gridcast.quality.report import COLUMNS, TABLE

CHOICE = {"config": vars(Config("boosting", "1y", "vs_week", {"max_iter": 20}))}
BEFORE, LATER, AFTER = (datetime(2025, 2, 27, h, tzinfo=UTC) for h in (8, 9, 12))  # the cutoff is 10:00 UTC


def report(spark, schema, day, status):
    row = [(datetime(2025, 2, day), "check", "critical", status, 1, 0, None, None, "rule")]
    spark.createDataFrame(row, COLUMNS).write.format("delta").mode("append").saveAsTable(f"{schema}.{TABLE}")


@pytest.fixture
def lakehouse(spark, schema, tmp_path):
    data = make_data("2025-02-28")
    data["hour_start"] = data["market_day"] + pd.to_timedelta(data["hour"], unit="h")
    data["cutoff_at"] = data["market_day"] - pd.Timedelta(hours=14)
    data.loc[data["market_day"] == "2025-02-28", "price"] = None  # the day to forecast
    data.loc[data.index[-1], "load_lag_2d"] = None
    table = spark.createDataFrame(data).withColumn("market_day", daily.F.col("market_day").cast("date"))
    table = table.replace(float("nan"), None)
    table.write.format("delta").saveAsTable(f"{schema}.{FEATURES}")
    registry.connect("gridcast", str(tmp_path / "mlflow"))
    yield schema
    mlflow.set_tracking_uri(None)
    mlflow.set_registry_uri(None)


def test_from_training_to_a_forecast_that_cannot_be_changed_later(spark, lakehouse):
    name, table = f"{lakehouse}.price_model", f"{lakehouse}.{FEATURES}"
    with pytest.raises(ValueError, match="no champion yet"):
        daily.forecast(spark, lakehouse, name, BEFORE)

    trained_on = version(spark, table)
    data = daily.load_features(spark, lakehouse, trained_on)
    registry.train(data, CHOICE, name, {FEATURES: trained_on}, failed_checks=0)

    first = daily.forecast(spark, lakehouse, name, BEFORE)
    assert (first["day"], first["inserted"], first["updated"]) == ("2025-02-28", 4, 0)
    assert first["before cutoff"] and first["hours with missing inputs"] == 1
    assert daily.MEASURED[0] not in first["drift"]
    assert daily.forecast(spark, lakehouse, name, LATER)["updated"] == 4  # newer, and still in time

    late = daily.forecast(spark, lakehouse, name, AFTER)
    assert (late["before cutoff"], late["inserted"], late["updated"]) == (False, 0, 0)
    saved = spark.table(f"{lakehouse}.{daily.TABLE}").toPandas()
    assert len(saved) == 4 and saved["before_cutoff"].all() and saved["predicted_price"].notna().all()

    # The table changes after training. The recorded version still gives the old data back.
    spark.sql(f"UPDATE {table} SET price = price + 100")
    again = registry.reproduce(name, lambda number: daily.load_features(spark, lakehouse, number))
    assert again["table version"] == trained_on and again["largest difference"] < 1e-6

    spark.sql(f"UPDATE {table} SET price = 1")
    with pytest.raises(ValueError, match="already has prices"):
        daily.forecast(spark, lakehouse, name, BEFORE)


def test_only_the_latest_quality_report_counts(spark, schema):
    report(spark, schema, 1, "failed")
    assert daily.failed_checks(spark, schema) == 1
    report(spark, schema, 2, "passed")
    assert daily.failed_checks(spark, schema) == 0


def test_history_is_kept_and_the_setting_is_written_once(spark, schema):
    spark.sql(f"CREATE TABLE {schema}.t (a INT) USING DELTA")
    keep_history(spark, f"{schema}.t")
    first = version(spark, f"{schema}.t")
    keep_history(spark, f"{schema}.t")
    assert version(spark, f"{schema}.t") == first == 1
