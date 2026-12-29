"""Runs download -> bronze -> silver -> gold -> reconcile on small hand-made weeks."""

import json
from datetime import UTC, date, datetime, timedelta

import pytest
from conftest import ms

from gridcast.ingest.download import run as download
from gridcast.pipeline import bronze, gold, reconcile, silver
from gridcast.pipeline.spark import merge
from gridcast.series import SERIES

NOW = datetime(2026, 3, 20, tzinfo=UTC)
WEEK = ms(2026, 3, 15, 23)  # Monday 16 March 2026, 00:00 in Berlin


@pytest.fixture
def pipeline(spark, schema, smard, tmp_path):
    clock = iter(NOW + timedelta(hours=i) for i in range(10))

    def go():
        download(smard, tmp_path, next(clock))
        landing = str(tmp_path / "batches")
        return {
            "bronze": bronze.run(spark, schema, landing),
            "silver": silver.run(spark, schema),
            "gold": gold.run(spark, schema),
            "reconcile": reconcile.run(spark, schema, landing),
        }

    return go


def values(spark, schema, table, time, series="price"):
    rows = spark.table(f"{schema}.{table}").where(f"series = '{series}'").orderBy(time).collect()
    return [r["value"] for r in rows]


def test_prices_are_averaged_and_energy_is_summed(pipeline, spark, schema, smard):
    smard.put(4169, WEEK, [100, 50, -30, 0])
    smard.put(410, WEEK, [100, 50, 30, 0])
    pipeline()
    assert values(spark, schema, "observations_hourly", "hour_start") == [30.0]
    assert values(spark, schema, "observations_hourly", "hour_start", "load") == [180.0]


def test_running_twice_changes_nothing(pipeline, spark, schema, smard):
    smard.put(4169, WEEK, [1, 2, 3, 4])
    assert pipeline()["bronze"] == {"inserted": 4, "updated": 0}
    tables = ["smard_raw", "observations_15min", "observations_hourly"]
    second = pipeline()
    nothing = {"inserted": 0, "updated": 0}
    assert second["bronze"] == nothing
    assert second["silver"] == {"observations_15min": nothing, "observations_hourly": nothing}
    assert [spark.table(f"{schema}.{t}").count() for t in tables] == [4, 4, 1]


def test_late_and_corrected_values_replace_the_old_ones(pipeline, spark, schema, smard):
    smard.put(4169, WEEK, [10, 20, 30, None])
    pipeline()
    assert values(spark, schema, "observations_hourly", "hour_start") == [None]  # hour not complete yet

    smard.put(4169, WEEK, [10, 20, 30, 40])  # the late value arrives
    pipeline()
    assert values(spark, schema, "observations_hourly", "hour_start") == [25.0]

    smard.put(4169, WEEK, [50, 20, 30, 40])  # SMARD corrects the first value
    pipeline()
    assert values(spark, schema, "observations_15min", "slot_start") == [50, 20, 30, 40]
    assert values(spark, schema, "observations_hourly", "hour_start") == [35.0]

    smard.put(4169, WEEK, [10, 20, 30, 40])  # and takes the correction back
    pipeline()
    assert values(spark, schema, "observations_hourly", "hour_start") == [25.0]
    assert spark.table(f"{schema}.smard_raw").count() == 16  # bronze keeps all four versions


def test_price_interval_changes_on_1_october_2025(pipeline, spark, schema, smard):
    smard.put(4169, ms(2025, 9, 30, 21), [80, 80, 80, 80, 81, 82, 83, 84])
    smard.put(410, ms(2025, 9, 30, 21), [1] * 8)
    pipeline()
    rows = spark.table(f"{schema}.observations_hourly").orderBy("series", "hour_start").collect()
    assert [(r["series"], r["native_minutes"]) for r in rows] == [
        ("load", 15),
        ("load", 15),
        ("price", 60),
        ("price", 15),
    ]


@pytest.mark.parametrize(
    "start, day, hours",
    [
        (ms(2026, 3, 28, 23), date(2026, 3, 29), 23),  # clocks go forward
        (ms(2026, 6, 14, 22), date(2026, 6, 15), 24),
        (ms(2025, 10, 25, 22), date(2025, 10, 26), 25),  # clocks go back
    ],
)
def test_market_days_with_23_24_and_25_hours(pipeline, spark, schema, smard, start, day, hours):
    prices = [-5.0] * 4 + [10.0] * 4 * (hours - 1)
    smard.put(4169, start, prices + [99.0] * 4)  # plus the first hour of the next day
    for s in SERIES[1:5]:
        smard.put(s.smard_id, start, [25.0] * 4 * hours)
    pipeline()
    full, partial = spark.table(f"{schema}.market_daily").orderBy("market_day").collect()
    assert (full["market_day"], full["hours_in_day"], full["negative_price_hours"]) == (day, hours, 1)
    assert full["price_avg"] == round((-5 + 10 * (hours - 1)) / hours, 2)
    assert (full["load_mwh"], full["wind_solar_mwh"]) == (100 * hours, 300 * hours)
    assert (full["residual_load_mwh"], full["wind_solar_share"]) == (-200 * hours, 3.0)
    assert partial["price_avg"] is None  # one hour is not a day


def test_reconciliation_catches_lost_rows(pipeline, spark, schema, smard, tmp_path):
    smard.put(4169, WEEK, [1, 2, 3, 4])
    assert pipeline()["reconcile"]["result"] == "all counts match"
    path = next((tmp_path / "batches").glob("*.manifest.json"))
    manifest = json.loads(path.read_text())
    manifest["series"]["price"]["slots"] = 5
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="files have 5, bronze has 4"):
        reconcile.run(spark, schema, str(tmp_path / "batches"))


def test_merge_counts_survive_automatic_file_compaction(spark, schema):
    """Databricks may compact a table right after a MERGE, so the newest history entry is not always ours."""
    table = f"{schema}.t"
    spark.sql(f"CREATE TABLE {table} (k INT, v INT) USING DELTA")
    for k in range(4):
        spark.sql(f"INSERT INTO {table} VALUES ({k}, 0)")
    settings = {"enabled": "true", "minNumFiles": "2"}
    for name, value in settings.items():
        spark.conf.set(f"spark.databricks.delta.autoCompact.{name}", value)
    try:
        source = spark.createDataFrame([(0, 1), (9, 1)], "k INT, v INT")
        changed = merge(spark, source, table, ["k"], update_when="s.v > t.v")
    finally:
        for name in settings:
            spark.conf.unset(f"spark.databricks.delta.autoCompact.{name}")
    assert spark.sql(f"DESCRIBE HISTORY {table} LIMIT 1").first()["operation"] == "OPTIMIZE"
    assert changed == {"inserted": 1, "updated": 1}
    assert merge(spark, source, table, ["k"], update_when="s.v > t.v") == {"inserted": 0, "updated": 0}
