"""Plant one error at a time in clean data: exactly the matching check must notice it."""

from datetime import UTC, datetime, timedelta

import pytest
from conftest import ms

from gridcast.ingest.download import run as download
from gridcast.pipeline import bronze, gold, silver
from gridcast.quality import report
from gridcast.quality.checks import CHECKS
from gridcast.series import SERIES

START = datetime(2025, 9, 30, 0)  # the last day with an hourly auction (UTC, without time zone for Spark)
NOW = datetime(2025, 10, 1, 6, tzinfo=UTC)
NORMAL = {"price": 80.0, "load": 14_000.0, "wind_onshore": 2_000.0, "wind_offshore": 600.0}
SCHEMA = """series string, kind string, unit string, slot_start timestamp, value double,
            native_minutes int, downloaded_at timestamp, batch_id string"""


def clean_day() -> dict:
    """24 plausible hours of all nine series, as {(series, slot number): row}."""
    day = {}
    for s in SERIES:
        base = s.name.removesuffix("_forecast")
        for i in range(96):
            slot = START + timedelta(minutes=15 * i)
            value = (5_000.0 if 6 <= slot.hour < 17 else 0.0) if base == "solar" else NORMAL[base]
            native = 60 if s.name == "price" and slot < datetime(2025, 9, 30, 22) else 15
            day[s.name, i] = [s.name, s.kind, s.unit, slot, value, native, START, "b1"]
    return day


SLOT, VALUE, UNIT = 3, 4, 2


def set_value(series, slots, value):
    def change(day):
        for i in slots:
            day[series, i][VALUE] = value

    return change


def set_unit(day):
    day["load", 5][UNIT] = "MW"


def add_copy(day):
    day["load", "copy"] = list(day["load", 5])


def move_slot(day):
    day["load", 5][SLOT] += timedelta(minutes=3)


def drop_slot(day):
    del day["load", 5]


def drop_series(day):
    for i in range(96):
        del day["solar_forecast", i]


def multiply_load(day):
    for i in range(96):
        day["load", i][VALUE] *= 4


PLANTED = {
    "missing_series": drop_series,
    "wrong_unit": set_unit,
    "duplicate_slots": add_copy,
    "misaligned_slots": move_slot,
    "timeline_gaps": drop_slot,
    "impossible_energy": set_value("wind_onshore", [40], -1.0),
    "impossible_price": set_value("price", range(40, 44), 80_000.0),
    "shifted_clock": set_value("solar", [94], 3_000.0),
    "broken_hourly_price": set_value("price", [41], 81.0),
    "missing_price": set_value("price", range(40, 44), None),
    "missing_energy": set_value("load_forecast", [40], None),
    "unusual_price": set_value("price", range(40, 44), 600.0),
    "solar_at_night": set_value("solar", [94], 90.0),
}
# Some errors rightly trigger a second check too.
ALSO = {
    "misaligned_slots": {"timeline_gaps"},
    "impossible_price": {"unusual_price"},
    "shifted_clock": {"solar_at_night"},
}


def problems(spark, day, now=NOW, hours=None) -> set:
    slots = spark.createDataFrame([tuple(r) for r in day.values()], SCHEMA)
    hours = hours if hours is not None else silver.to_hours(slots)
    return {r[1] for r in report.evaluate(slots, hours, now) if r[3] != "ok"}


def test_clean_data_passes_every_check(spark):
    day = clean_day()
    set_value("price", range(40, 44), -20.0)(day)  # negative prices are normal
    assert problems(spark, day) == set()


@pytest.mark.parametrize("name", PLANTED)
def test_planted_error_is_caught(spark, name):
    day = clean_day()
    PLANTED[name](day)
    assert problems(spark, day) == {name} | ALSO.get(name, set())


def test_mw_instead_of_mwh_is_caught(spark):
    day = clean_day()
    multiply_load(day)
    assert problems(spark, day) == {"impossible_energy"}


def test_wrong_hourly_value_is_caught(spark):
    day = clean_day()
    slots = spark.createDataFrame([tuple(r) for r in day.values()], SCHEMA)
    hours = silver.to_hours(slots).where("NOT (series = 'load' AND hour(hour_start) = 3)")
    assert problems(spark, day, hours=hours) == {"hourly_mismatch"}


def test_old_data_is_reported_as_stale(spark):
    assert problems(spark, clean_day(), now=NOW + timedelta(days=3)) == {"stale_series"}


def test_every_check_has_a_planted_error():
    assert {c.name for c in CHECKS} == {*PLANTED, "hourly_mismatch", "stale_series"}


def test_critical_failure_saves_the_report_and_stops_until_corrected(spark, schema, smard, tmp_path):
    week = ms(2026, 3, 15, 23)
    now = datetime(2026, 3, 16, 12, tzinfo=UTC)
    good = {s.smard_id: [{"load": 14_000, "price": 80}.get(s.name.split("_")[0], 0)] * 96 for s in SERIES}
    clock = iter(now + timedelta(hours=i) for i in range(5))

    def update():
        download(smard, tmp_path, next(clock))
        bronze.run(spark, schema, str(tmp_path / "batches"))
        silver.run(spark, schema)
        return report.run(spark, schema, now)

    for smard_id, values in good.items():
        smard.put(smard_id, week, values)
    smard.put(4067, week, [-5] + [0] * 95)
    with pytest.raises(report.QualityError, match="impossible_energy"):
        update()

    smard.put(4067, week, good[4067])  # SMARD corrects the value
    assert update() == {"checks": len(CHECKS), "warnings": 0, "failed": 0}
    assert gold.run(spark, schema)["days"] == 1
    saved = spark.table(f"{schema}.{report.TABLE}")
    assert saved.count() == 2 * len(CHECKS)
    assert [r["check_name"] for r in saved.where("status = 'failed'").collect()] == ["impossible_energy"]
