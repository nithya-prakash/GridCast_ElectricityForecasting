# What drives the price

A short look at the data before modelling. It uses data **up to 30 November 2025 only**: the last twelve complete months are the final test period and must not influence any modelling choice. Redraw it with `make analysis`.

## 1. Residual load matters more than demand

Residual load is demand minus wind and solar: what other power plants still have to supply.

![Mean price by residual load](img/price_by_residual_load.png)

| Year | Mean price (EUR/MWh) | Negative hours | Wind + solar, % of demand | r: residual load | r: demand | r: same hour yesterday | r: same hour last week |
|---|---|---|---|---|---|---|---|
| 2019 | 37.7 | 211 | 33.1 | 0.85 | 0.51 | 0.51 | 0.45 |
| 2020 | 30.5 | 298 | 35.9 | 0.84 | 0.43 | 0.62 | 0.61 |
| 2021 | 96.8 | 139 | 31.4 | 0.55 | 0.29 | 0.82 | 0.73 |
| 2022 | 235.4 | 69 | 37.4 | 0.61 | 0.08 | 0.83 | 0.67 |
| 2023 | 95.2 | 301 | 42.9 | 0.87 | 0.38 | 0.64 | 0.48 |
| 2024 | 78.5 | 457 | 43.0 | 0.79 | 0.27 | 0.65 | 0.46 |
| 2025, Jan-Nov | 88.9 | 576 | 44.4 | 0.88 | 0.34 | 0.70 | 0.56 |

*r = correlation with the price, over all hours of the year. It measures straight-line relationships and does not prove a cause.*

- In every year, residual load is more closely related to the price than demand is.
- The same residual load had very different prices in different years: at 60-65 GW, 60 EUR/MWh in 2019 and 406 in 2022. Residual load alone cannot explain the price level; the price of gas, which is not in this data, is a likely reason.

## 2. The daily pattern has changed

![Average summer day in 2019 and 2025](img/summer_day.png)

In summer 2019 the hourly averages lay between 29 and 50 EUR/MWh. In summer 2025 they ranged from 13 at 14:00 to 142 at 20:00. A model that learned mostly from 2019 would expect the wrong shape.

## 3. Negative prices follow wind and solar

![Share of negative prices by wind and solar share](img/negative_prices.png)

Below 60% wind and solar, negative prices are almost absent. Above 90% they are the normal case.

## What this means for the model

- **The main model has a real handicap.** The delivery day's residual load is closely related to the price, but at the cutoff only measurements up to two days before are used. The "what if" model with wind and solar forecasts will show how much that costs.
- **Yesterday beats last week** as a simple guess, judging by the correlations.
- **How much history to train on is an open question.** The daily pattern and the price level both changed, so phase 4 compares all history, the last 3 years and the last year.
