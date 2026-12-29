"""Which features each model may use."""

CALENDAR = ["hour", "weekday", "month", "season", "is_weekend", "is_holiday"]
PRICE_HISTORY = [
    "price_lag_1d",
    "price_lag_2d",
    "price_lag_7d",
    "price_mean_1d",
    "price_mean_7d",
    "price_std_7d",
]
ENERGY_HISTORY = [
    "load_lag_2d",
    "load_lag_7d",
    "wind_lag_2d",
    "solar_lag_2d",
    "residual_load_lag_2d",
    "residual_load_lag_7d",
    "residual_load_mean_7d",
    "wind_solar_share_2d",
]
MEASURED = PRICE_HISTORY + ENERGY_HISTORY
FEATURES_A = CALENDAR + PRICE_HISTORY + ENERGY_HISTORY  # the main model
FEATURES_B = FEATURES_A + ["load_forecast"]  # published by 10:00, but may have been updated later
# "What if" only: SMARD publishes these by 18:00 on D-1, after the auction.
FEATURES_C = FEATURES_B + ["wind_forecast", "solar_forecast", "residual_load_forecast"]
FEATURE_SETS = {"A": FEATURES_A, "B": FEATURES_B, "C": FEATURES_C}
