# What 1 GW of wind or solar does to the price

A cause-and-effect study in R, separate from the forecast. [The plan](merit-order-plan.md) was written and its SHA-256 recorded before the weather was downloaded or any model ran; the study stops if the plan changes. All numbers below are in [`results/merit_order.json`](../results/merit_order.json).

## Answer

From January 2019 to November 2026, Germany's day-ahead price fell by:

- **2.77 EUR/MWh per GW more wind** (95% interval 2.53 to 3.01),
- **4.50 EUR/MWh per GW more solar** (4.21 to 4.79).

A typical swing in output, one standard deviation (10.8 GW of wind or 10.6 GW of solar), moves the price by about 30 and 48 EUR/MWh.

The effect changed a lot over time. It was about 1 EUR/MWh per GW in 2019 and 2020. In 2022, when gas was very expensive and gas plants often set the price, it reached 6.4 for wind and 7.2 for solar.

![Price change per GW by year](img/merit_order_by_year.png)

## Why a plain comparison is not enough

- **Windy and sunny hours are different hours.** Sunshine peaks around midday, when demand is also high. Wind is stronger in winter, when demand is higher too.
- **Output reacts to the price.** When prices turn negative, many wind and solar plants are cut back. Low prices then appear with lower output, which pulls a plain regression towards zero.
- **Weather does not react to the price.** So the main model uses only the part of wind and solar output that the weather explains: instrumental variables, with ERA5 wind speed and sunshine at 14 points as instruments.

## Four estimates

Each model uses the same 69,189 hours. The controls are the grid operators' load forecast and fixed effects for hour × month, hour × day type (weekday, holiday or the days around New Year), week, and 2 °C temperature bands. Standard errors are clustered by week (414 weeks).

| EUR/MWh per GW, 95% interval | Wind | Solar |
|---|---|---|
| M1: naive, no controls | −2.66 (−3.12 to −2.19) | −2.11 (−2.37 to −1.86) |
| M2: with controls | −2.58 (−2.80 to −2.36) | −3.98 (−4.23 to −3.74) |
| **M3: weather instruments (main)** | **−2.77** (−3.01 to −2.53) | **−4.50** (−4.79 to −4.21) |
| C3: grid operators' forecasts instead of output | −2.67 (−2.89 to −2.45) | −4.22 (−4.46 to −3.97) |

![The four estimates](img/merit_order_models.png)

- **Solar needs the controls most.** Without them the effect looks half as large, because sunny hours are also high-demand hours.
- **The weather model gives larger effects than the plain regression,** as expected when output is cut back at low prices. The forecasts, made before the price is known, lie in between.
- **Wind hardly changes between methods.**

## By year

Model M4: M3 fitted separately for each year.

| Year | Hours | Wind | Solar |
|---|---|---|---|
| 2019 | 8,760 | −0.97 (−1.14 to −0.81) | −1.11 (−1.39 to −0.83) |
| 2020 | 8,784 | −1.01 (−1.12 to −0.89) | −1.17 (−1.48 to −0.86) |
| 2021 | 8,760 | −2.55 (−3.21 to −1.89) | −2.31 (−2.88 to −1.73) |
| 2022 | 8,616 | **−6.41** (−7.52 to −5.30) | **−7.24** (−8.53 to −5.96) |
| 2023 | 8,711 | −2.57 (−2.87 to −2.28) | −3.17 (−3.67 to −2.67) |
| 2024 | 8,783 | −2.47 (−2.96 to −1.98) | −3.06 (−3.60 to −2.52) |
| 2025 | 8,758 | −2.63 (−2.87 to −2.39) | −3.64 (−4.15 to −3.13) |
| 2026, to 30 November | 8,015 | −3.58 (−4.12 to −3.05) | −4.57 (−5.29 to −3.85) |

The effect per GW depends on which plants the extra output pushes out of the market. When gas is expensive, the gap between the plants it replaces and the next cheaper ones is large. 2026 is higher again, in a year whose autumn prices were high; I have not tested whether that is the reason.

## Checks

| Check (from the plan) | Result | Passed |
|---|---|---|
| C1: instrument strength, first-stage F of at least 10 | 542 for wind, 292 for solar; lowest in any year 165 | yes |
| C2: placebo, weather a week later below 10% of the same-hour effect | onshore wind 8%, offshore wind 6%, **solar 12%**; joint p = 0.012 | **no** |
| C3: forecasts instead of measured output | −2.67 and −4.22, close to the main model | — |
| C4: Wu-Hausman, plain regression against weather model | they differ (p < 0.001) | — |

**The solar placebo failed, narrowly.** Sunshine a week later is linked to today's price at 12% of the same-hour effect. One explanation I could test was that sunrise and sunset move within a month, which hour × month fixed effects don't fully capture. So I ran one more version, not in the plan, with hour × week of year instead. The ratio fell only to 10.5%, and the estimates stayed the same (−2.78 and −4.53).

Other explanations remain: sunny spells can last longer than a week, and traders, storage operators and fuel markets react to forecasts for the coming days. Either way, **the solar estimate is less certain than the wind estimate,** which passed.

## Expectations written down before running

| Expectation | Result |
|---|---|
| E1: more wind and more solar lower the price | yes |
| E2: the weather model gives larger effects than the plain regression | yes: −2.77 against −2.58 for wind, −4.50 against −3.98 for solar |
| E3: the wind effect is largest in 2022 | yes |

## Data

- **SMARD:** the local silver table, 69,384 delivery hours in the window. 194 hours have no load forecast and 1 has no wind or solar value, so 69,189 are used.
- **Weather:** Copernicus ERA5 reanalysis at 14 points (5 onshore wind areas, 2 sea areas, 7 cities), turned into four hourly indices: onshore wind and offshore wind as a generic turbine's share of rated power, sunshine, and temperature. The indices are in [`analysis/merit_order/era5_weather.csv.gz`](../analysis/merit_order/era5_weather.csv.gz), and the points with their grid cells in [`era5_points.csv`](../analysis/merit_order/era5_points.csv).

## How it is tested

21 R tests (testthat) run in GitHub Actions:

- Berlin days with 23 and 25 hours, ISO weeks across New Year, Easter and the national holidays.
- The turbine curve, and the alignment of ERA5 hours with delivery hours (radiation is the mean of the preceding hour).
- **The method finds a known answer.** On made-up data where output moves with the price, the weather model recovers the true effects (−2 and −1.5) within 0.1, and the plain regression misses them by more than 0.2.
- **The placebo can fail.** On made-up data where next week's sunshine seems to matter, it does.
- The plan's hash still matches, and the committed weather covers every hour without gaps.

The export from Delta has 7 pytest tests.

## What it does not show

- **Neighbours:** Germany's market is coupled with its neighbours, and their weather is similar. The estimate is the effect of weather-driven German output on the German price, including what neighbours with similar weather add.
- **Other paths:** the method assumes weather affects the price only through wind and solar output, once temperature and demand are controlled for. The solar placebo suggests this holds only roughly for sunshine.
- **Not a forecast:** it does not change GridCast's forecasting model.

## Run it

```bash
make pipeline                          # the local lakehouse, if not built yet
Rscript analysis/merit_order/install.R # R packages, pinned to one CRAN snapshot
make merit-order                       # export the SMARD hours, run the study, redraw the charts
make r-test                            # the R tests
```

`Rscript analysis/merit_order/fetch_weather.R` downloads the weather again (about 10 minutes). It is not needed, because the indices are in the repository.

## Credits

Weather data by [Open-Meteo.com](https://open-meteo.com/), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Contains modified Copernicus Climate Change Service information (ERA5: Hersbach et al., 2023, [doi:10.24381/cds.adbb2d47](https://doi.org/10.24381/cds.adbb2d47)); changed by combining 14 points into hourly national indices. Electricity data: Bundesnetzagentur | [SMARD.de](https://www.smard.de), CC BY 4.0, not included in this repository.
