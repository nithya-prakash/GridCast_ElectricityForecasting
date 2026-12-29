"""Hand-made days with simple numbers, so every feature can be checked in your head.

On day number d (counted from the first day) and local hour h:
price = 100 * d + h, load = 1000 * d + h, wind = 10 * d + 5 (onshore) + 5 (offshore), solar = h.
"""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from pyspark.sql import functions as F

from gridcast.features.build import build, days_ago
from gridcast.features.sets import FEATURES_A
from gridcast.series import SERIES

BERLIN = ZoneInfo("Europe/Berlin")
DAYS = 14


def market_hours(first: date) -> list[tuple]:
    """(day number, local hour, UTC hour) for every real hour, including clock changes."""
    start = datetime(first.year, first.month, first.day, tzinfo=BERLIN).astimezone(UTC)
    result, hour = [], start
    while (day := (hour.astimezone(BERLIN).date() - first).days) < DAYS:
        result.append((day, hour.astimezone(BERLIN).hour, hour.replace(tzinfo=None)))
        hour += timedelta(hours=1)
    return result


def make_rows(first: date) -> list[tuple]:
    rows = []
    for d, h, hour in market_hours(first):
        value = {"price": 100 * d + h, "load": 1000 * d + h, "wind_onshore": 10 * d + 5, "wind_offshore": 5}
        value["solar"] = h
        for s in SERIES:
            rows.append((s.name, hour, float(value[s.name.removesuffix("_forecast")]), d))
    return rows


def features(spark, rows) -> dict:
    hours = spark.createDataFrame([r[:3] for r in rows], "series string, hour_start timestamp, value double")
    return {r["hour_start"]: r.asDict() for r in build(spark, hours).collect()}


def on(result: dict, day: date) -> list[dict]:
    return [r for _, r in sorted(result.items()) if r["market_day"] == day]


# Each case: first day of the data, and the delivery day that is checked.
CASES = {
    "normal day": (date(2026, 6, 1), date(2026, 6, 12)),
    "23-hour day": (date(2026, 3, 18), date(2026, 3, 29)),
    "day after the 23-hour day": (date(2026, 3, 18), date(2026, 3, 30)),
    "25-hour day": (date(2026, 10, 14), date(2026, 10, 25)),
    "day after the 25-hour day": (date(2026, 10, 14), date(2026, 10, 26)),
}


@pytest.mark.parametrize("case", CASES)
def test_nothing_after_the_cutoff_changes_the_main_features(spark, case):
    first, delivery = CASES[case]
    d = (delivery - first).days
    rows = make_rows(first)

    def scramble(row):
        series, hour, value, day = row
        unknown = (
            series.endswith("_forecast")  # not part of the main model
            or (series == "price" and day >= d)  # auctioned after the cutoff
            or (series != "price" and day >= d - 1)  # measured after the cutoff
        )
        return (series, hour, -9999.0 * (value + 1) if unknown else value, day)

    before = on(features(spark, rows), delivery)
    after = on(features(spark, [scramble(r) for r in rows]), delivery)
    main = [[r[name] for name in FEATURES_A] for r in before]
    assert len(before) == {"23-hour day": 23, "25-hour day": 25}.get(case, 24)
    assert all(value is not None for row in main for value in row)
    assert [[r[name] for name in FEATURES_A] for r in after] == main
    assert [r["price"] for r in after] != [r["price"] for r in before]  # the target itself did change


@pytest.mark.parametrize("series, age", [("price", 1), ("load", 2), ("wind_onshore", 2), ("solar", 2)])
def test_the_newest_allowed_day_is_really_used(spark, series, age):
    """The opposite test: without it, features that ignore everything would pass too."""
    first, delivery = CASES["normal day"]
    d = (delivery - first).days
    rows = make_rows(first)
    changed = [(s, h, v + 7 if s == series and day == d - age else v, day) for s, h, v, day in rows]
    main = [[[r[n] for n in FEATURES_A] for r in on(features(spark, x), delivery)] for x in (rows, changed)]
    assert main[0] != main[1]


def test_values_on_a_normal_day(spark):
    first, delivery = CASES["normal day"]  # d = 11, a Friday
    row = on(features(spark, make_rows(first)), delivery)[15]
    expected = {
        "price": 1115.0,
        "price_lag_1d": 1015.0,
        "price_lag_2d": 915.0,
        "price_lag_7d": 415.0,
        "price_mean_1d": 1011.5,
        "price_mean_7d": 711.5,  # days 4 to 10
        "load_lag_2d": 9015.0,
        "load_lag_7d": 4015.0,
        "wind_lag_2d": 100.0,
        "solar_lag_2d": 15.0,
        "residual_load_lag_2d": 8900.0,
        "load_forecast": 11015.0,  # the delivery day itself
        "residual_load_forecast": 10880.0,
        "cutoff_at": datetime(2026, 6, 11, 9),  # 11:00 in Berlin
    }
    assert {name: row[name] for name in expected} == expected
    assert row["wind_solar_share_2d"] == pytest.approx((100 + 11.5) / 9011.5)
    calendar = [row[c] for c in ("hour", "weekday", "month", "season", "is_weekend", "is_holiday")]
    assert calendar == [15, 4, 6, 2, 0, 0]


def test_clock_changes_use_the_same_local_hour(spark):
    result = features(spark, make_rows(date(2026, 10, 14)))
    long_day = on(result, date(2026, 10, 25))  # d = 11
    assert [r["hour"] for r in long_day][:5] == [0, 1, 2, 2, 3]
    # "24 hours earlier" would give the last hour a price from the delivery day itself.
    assert long_day[-1]["price_lag_1d"] == 1023.0

    after_short_day = on(features(spark, make_rows(date(2026, 3, 18))), date(2026, 3, 30))
    assert [r["price_lag_1d"] for r in after_short_day[:4]] == [1100.0, 1101.0, 1103.0, 1103.0]


def test_next_day_can_be_forecast_and_gaps_stay_empty(spark):
    first = date(2026, 6, 1)
    rows = [
        (s, h, None if (s == "price" and d == 13) or (s == "load" and d == 3 and h.hour == 8) else v, d)
        for s, h, v, d in make_rows(first)
    ]
    result = features(spark, rows)
    tomorrow = on(result, date(2026, 6, 14))  # no price yet, but everything needed to predict it
    assert len(tomorrow) == 24 and tomorrow[0]["price"] is None
    assert all(r[name] is not None for r in tomorrow for name in FEATURES_A)
    # The week behind 9 June (days 0 to 6) contains the hour without load; the one behind 13 June does not.
    assert {r["residual_load_mean_7d"] for r in on(result, date(2026, 6, 9))} == {None}
    assert None not in {r["residual_load_mean_7d"] for r in on(result, date(2026, 6, 13))}


def test_holidays_and_too_fresh_data(spark):
    rows = on(features(spark, make_rows(date(2025, 9, 24))), date(2025, 10, 3))
    assert {(r["is_holiday"], r["is_weekend"], r["season"]) for r in rows} == {(1, 0, 3)}  # German Unity Day
    empty = spark.range(0).select(
        F.lit(date(2026, 1, 1)).alias("market_day"), F.lit(0).alias("hour"), F.lit(1.0).alias("load")
    )
    with pytest.raises(ValueError, match="load from 1 day"):
        days_ago(empty, ["load"], [1])
