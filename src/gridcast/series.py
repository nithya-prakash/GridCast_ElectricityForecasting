"""The nine SMARD series GridCast uses, and the dates that matter for them."""

from dataclasses import dataclass
from datetime import UTC, datetime

REGION = "DE-LU"
RESOLUTION = "quarterhour"

# 1 October 2018, 00:00 in Berlin: the DE-LU price zone starts here.
HISTORY_START_MS = int(datetime(2018, 9, 30, 22, tzinfo=UTC).timestamp() * 1000)

# 1 October 2025, 00:00 in Berlin: the day-ahead auction moved from hourly to 15-minute products.
# SMARD's 15-minute prices before this moment are the hourly price repeated four times.
QUARTER_HOUR_AUCTION_START = "2025-09-30 22:00:00"


@dataclass(frozen=True)
class Series:
    name: str
    smard_id: int
    kind: str  # price, actual or forecast
    unit: str


SERIES = (
    Series("price", 4169, "price", "EUR/MWh"),
    Series("load", 410, "actual", "MWh"),
    Series("wind_onshore", 4067, "actual", "MWh"),
    Series("wind_offshore", 1225, "actual", "MWh"),
    Series("solar", 4068, "actual", "MWh"),
    Series("load_forecast", 411, "forecast", "MWh"),
    Series("wind_onshore_forecast", 123, "forecast", "MWh"),
    Series("wind_offshore_forecast", 3791, "forecast", "MWh"),
    Series("solar_forecast", 125, "forecast", "MWh"),
)
