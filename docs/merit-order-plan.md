# Merit-order study: the plan

Written before the weather data was downloaded and before any model was run. `analysis/merit_order/plan.sha256` holds this file's SHA-256; the study stops if the file has changed, and `results/merit_order.json` records the hash it checked.

## Question

How much does 1 GW more wind or solar output lower Germany's day-ahead electricity price, in EUR/MWh, and how did this change from 2019 to 2026?

A plain comparison is not enough. Windy and sunny hours also differ in season, time of day and demand. And output partly depends on the price: wind and solar plants are cut back when prices are negative. Wind speed and sunshine do not depend on the price, so the main model uses only the part of wind and solar output that the weather explains (instrumental variables).

## Data

- **SMARD**, the local silver table `observations_hourly`: the day-ahead price (DE-LU), wind onshore and offshore, solar, and the grid operators' load forecast. Their day-ahead wind and solar forecasts are used in check C3 only.
- **Window:** delivery hours from 1 January 2019 to 30 November 2026, Berlin time. An hour is dropped if any value a model needs is missing; the count is reported.
- **Units:** wind, solar and load in GW (hourly energy in MWh divided by 1,000). Wind is onshore plus offshore.
- **Weather:** Copernicus ERA5 reanalysis (0.25°), hourly, from the Open-Meteo archive API, at 14 fixed points:

| Role | Points |
|---|---|
| Onshore wind (5) | Husum 54.50 N 9.05 E, Aurich 53.45 N 7.50 E, Güstrow 53.80 N 12.20 E, Uckermark 53.20 N 13.85 E, Magdeburger Börde 52.10 N 11.30 E |
| Offshore wind (2) | German Bight 54.25 N 6.50 E, Baltic Sea 54.75 N 13.50 E |
| Cities (7) | Munich 48.15 N 11.55 E, Nuremberg 49.45 N 11.10 E, Stuttgart 48.80 N 9.20 E, Cologne 50.95 N 6.95 E, Leipzig 51.35 N 12.40 E, Berlin 52.50 N 13.40 E, Hamburg 53.55 N 10.00 E |

- **Weather indices** for the delivery hour from h to h+1 (UTC):
  - **Onshore wind index:** a generic turbine's share of its rated power (0 below 3 m/s, (v³ − 3³)/(12³ − 3³) up to 12 m/s, 1 up to 25 m/s, 0 above), from the 100 m wind speed at h and at h+1, averaged over both times and the 5 onshore points.
  - **Offshore wind index:** the same for the 2 sea points.
  - **Solar index:** shortwave radiation in kW/m² for the hour ending at h+1 (ERA5 gives the mean of the preceding hour), averaged over the 12 land points.
  - **Temperature:** 2 m temperature at h and h+1, averaged over the 7 cities.
  - An index is missing if any of its points is missing.

## Models

Standard errors are clustered by calendar week (ISO week, Berlin time) in every model.

- **M1, naive:** price on wind and solar, nothing else.
- **M2, with controls:** price on wind, solar and the load forecast, with fixed effects for hour of day × month, hour of day × day type, week, and 2 °C temperature bands (clipped to −10 and 34 °C). Day type is Monday to Sunday, a national holiday, or 24 or 27–31 December. National holidays: 1 January, Good Friday, Easter Monday, 1 May, Ascension Day, Whit Monday, 3 October, 25 and 26 December. The week fixed effects absorb slowly moving gas and CO₂ prices.
- **M3, main (weather instruments):** as M2, but wind and solar are instrumented by the three weather indices, each interacted with the year, because installed capacity grows every year.
- **M4, by year:** M3 separately for 2019 to 2026 (2026 up to 30 November), with the three indices as instruments.

## Checks

- **C1, instrument strength:** first-stage Wald F statistic per instrumented variable, with the clustered standard errors. Passes if at least 10 in M3 and in every year of M4.
- **C2, placebo:** price on the three indices at the same hour and 168 hours (one week) later, with the controls of M2. Weather next week cannot change today's price, so this passes if each week-later coefficient is less than 10% of the same-hour coefficient in absolute size. The joint p-value is reported as well.
- **C3, forecasts:** M2 with the grid operators' day-ahead wind and solar forecasts instead of measured output. The forecasts are published around 18:00 the day before, after the auction, so they are close to, but not exactly, what traders expected.
- **C4, OLS against IV:** the Wu-Hausman test of M2 against M3.

## Expectations

Written down before running, and reported whatever the outcome:

- **E1:** in M3, more wind and more solar lower the price.
- **E2:** the M3 effects are larger in absolute size than those of M2, because output is cut back when prices are negative, which pulls the plain regression towards zero.
- **E3:** in M4, the wind effect per GW is largest in 2022, when gas was very expensive and gas plants often set the price.

For interpretation, each effect is also given for one standard deviation of hourly output in the window.

## What it does not show

- Germany's market is coupled with its neighbours, and German weather is similar to theirs. The estimate is the effect on the German price of weather-driven German output, including what neighbours with similar weather add.
- The method assumes weather affects the price only through wind and solar output, once temperature and demand are controlled for. This cannot be fully proven.
- It is a cause-and-effect study, not a forecast, and it does not change GridCast's forecasting model.
