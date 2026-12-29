"""The data quality rules.

Each check is a function that returns the rows breaking its rule: (series, slot_start, value).
No rows means the check passed. Critical checks find broken data; warnings find data worth a look.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from pyspark.sql import Column, DataFrame, Window
from pyspark.sql import functions as F

from gridcast.pipeline.silver import to_hours
from gridcast.series import SERIES

# Possible MWh per 15 minutes. The limits lie between the real extremes (October 2018 to December 2026)
# and four times those extremes, so real records pass and a mix-up of MW and MWh (factor 4) is caught.
ENERGY_LIMITS = {
    "load": (4_000, 30_000),  # seen: 7,077 to 20,604
    "wind_onshore": (0, 20_000),  # seen: up to 12,197
    "wind_offshore": (0, 5_000),  # seen: up to 2,276
    "solar": (0, 25_000),  # seen: up to 14,632
}
# The auction has its own price limits, but they change: the floor went from -500 to -600 EUR/MWh in May 2026.
# These are wider on purpose, so they stop broken data and never a real price.
IMPOSSIBLE_PRICE = (-1_000, 10_000)
UNUSUAL_PRICE = (-100, 500)
NIGHT_HOURS_UTC = (21, 22, 23, 0, 1)  # dark in Germany all year
NIGHT_SOLAR_UNUSUAL = 50  # MWh per 15 minutes; small night values are normal in SMARD's data
NIGHT_SOLAR_SHIFTED = 1_000  # real daylight at night: the timestamps must be wrong
STALE_HOURS = 48


@dataclass(frozen=True)
class Data:
    slots: DataFrame
    hours: DataFrame
    now: datetime


@dataclass(frozen=True)
class Check:
    name: str
    severity: str  # critical or warning
    rule: str
    find: Callable[[Data], DataFrame]


def rows(df: DataFrame) -> DataFrame:
    return df.select("series", "slot_start", "value")


def base_series() -> Column:
    """A forecast must respect the same limits as the thing it forecasts."""
    return F.regexp_replace("series", "_forecast$", "")


def start_of_today(now: datetime) -> Column:
    berlin_now = F.from_utc_timestamp(F.lit(now), "Europe/Berlin")
    return F.to_utc_timestamp(F.date_trunc("day", berlin_now), "Europe/Berlin")


def missing_series(d: Data) -> DataFrame:
    expected = d.slots.sparkSession.createDataFrame([(s.name,) for s in SERIES], "series string")
    return expected.join(d.slots.select("series").distinct(), "series", "left_anti").select(
        "series", F.lit(None).cast("timestamp").alias("slot_start"), F.lit(None).cast("double").alias("value")
    )


def wrong_unit(d: Data) -> DataFrame:
    expected = d.slots.sparkSession.createDataFrame(
        [(s.name, s.kind, s.unit) for s in SERIES], "series string, kind string, unit string"
    )
    return rows(d.slots.join(F.broadcast(expected), ["series", "kind", "unit"], "left_anti"))


def duplicate_slots(d: Data) -> DataFrame:
    counted = d.slots.groupBy("series", "slot_start").agg(
        F.count("*").alias("n"), F.first("value").alias("value")
    )
    return rows(counted.where("n > 1"))


def misaligned_slots(d: Data) -> DataFrame:
    return rows(d.slots.where(F.unix_micros("slot_start") % (15 * 60 * 1_000_000) != 0))


def timeline_gaps(d: Data) -> DataFrame:
    """Rows whose next row is more than 15 minutes away."""
    in_order = Window.partitionBy("series").orderBy("slot_start")
    step = F.unix_timestamp(F.lead("slot_start").over(in_order)) - F.unix_timestamp("slot_start")
    return rows(d.slots.withColumn("step", step).where("step > 900"))


def impossible_energy(d: Data) -> DataFrame:
    limits = d.slots.sparkSession.createDataFrame(
        [(name, float(low), float(high)) for name, (low, high) in ENERGY_LIMITS.items()],
        "base string, low double, high double",
    )
    checked = d.slots.withColumn("base", base_series()).join(F.broadcast(limits), "base")
    return rows(checked.where("value < low OR value > high OR isnan(value)"))


def impossible_price(d: Data) -> DataFrame:
    low, high = IMPOSSIBLE_PRICE
    return rows(d.slots.where(f"series = 'price' AND (value < {low} OR value > {high} OR isnan(value))"))


def solar_night(d: Data, limit: float) -> DataFrame:
    at_night = F.hour("slot_start").isin(*NIGHT_HOURS_UTC)
    return rows(d.slots.where((base_series() == "solar") & at_night & (F.col("value") > limit)))


def broken_hourly_price(d: Data) -> DataFrame:
    """Before October 2025 the auction was hourly, so the four quarter hours must be equal."""
    hourly = d.slots.where("series = 'price' AND native_minutes = 60")
    per_hour = hourly.groupBy("series", F.date_trunc("hour", "slot_start").alias("slot_start")).agg(
        F.min("value").alias("low"), F.max("value").alias("value")
    )
    return rows(per_hour.where("low <> value"))


def hourly_mismatch(d: Data) -> DataFrame:
    """Recalculate every hour from its quarter hours and compare it with the stored one."""
    fresh = to_hours(d.slots).select(
        "series", "hour_start", F.col("value").alias("fresh"), F.lit(1).alias("a")
    )
    stored = d.hours.select("series", "hour_start", "value", F.lit(1).alias("b"))
    both = fresh.join(stored, ["series", "hour_start"], "full_outer").withColumnRenamed(
        "hour_start", "slot_start"
    )
    return rows(both.where("a IS NULL OR b IS NULL OR NOT (fresh <=> value)"))


def missing_values(d: Data, series: str) -> DataFrame:
    """Slots before today that SMARD lists but has no value for."""
    return rows(
        d.slots.where((F.col("slot_start") < start_of_today(d.now)) & F.col("value").isNull()).where(series)
    )


def unusual_price(d: Data) -> DataFrame:
    low, high = UNUSUAL_PRICE
    return rows(d.slots.where(f"series = 'price' AND (value < {low} OR value > {high})"))


def stale_series(d: Data) -> DataFrame:
    newest = (
        d.slots.where("value IS NOT NULL")
        .groupBy("series")
        .agg(F.max("slot_start").alias("slot_start"), F.max_by("value", "slot_start").alias("value"))
    )
    age_hours = (F.unix_timestamp(F.lit(d.now)) - F.unix_timestamp("slot_start")) / 3600
    return rows(newest.where(age_hours > STALE_HOURS))


CHECKS = (
    Check("missing_series", "critical", "all nine series are present", missing_series),
    Check("wrong_unit", "critical", "every series has its expected type and unit", wrong_unit),
    Check("duplicate_slots", "critical", "one row per series and slot", duplicate_slots),
    Check("misaligned_slots", "critical", "slots start at :00, :15, :30 or :45", misaligned_slots),
    Check("timeline_gaps", "critical", "no slot is left out", timeline_gaps),
    Check(
        "impossible_energy",
        "critical",
        "energy is not negative and within physical limits",
        impossible_energy,
    ),
    Check("impossible_price", "critical", f"price is within {IMPOSSIBLE_PRICE} EUR/MWh", impossible_price),
    Check(
        "shifted_clock",
        "critical",
        f"no solar above {NIGHT_SOLAR_SHIFTED} MWh at night",
        lambda d: solar_night(d, NIGHT_SOLAR_SHIFTED),
    ),
    Check(
        "broken_hourly_price",
        "critical",
        "prices before October 2025 are constant within an hour",
        broken_hourly_price,
    ),
    Check("hourly_mismatch", "critical", "the hourly table matches its quarter hours", hourly_mismatch),
    Check(
        "missing_price",
        "warning",
        "every past slot has a price",
        lambda d: missing_values(d, "series = 'price'"),
    ),
    Check(
        "missing_energy",
        "warning",
        "every past slot has an energy value",
        lambda d: missing_values(d, "series <> 'price'"),
    ),
    Check("unusual_price", "warning", f"price is within {UNUSUAL_PRICE} EUR/MWh", unusual_price),
    Check(
        "solar_at_night",
        "warning",
        f"no solar above {NIGHT_SOLAR_UNUSUAL} MWh at night",
        lambda d: solar_night(d, NIGHT_SOLAR_UNUSUAL),
    ),
    Check("stale_series", "warning", f"newest value is at most {STALE_HOURS} hours old", stale_series),
)
