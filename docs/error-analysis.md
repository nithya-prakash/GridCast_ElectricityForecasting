# Why does the model miss?

The frozen model, retrained every month as in the final test, explained with SHAP, replayed day by day and checked for drift. Redraw everything with `make analysis`.

**This is a replay, not live monitoring.** It explains the model and is not used to tune it: the final test year is already spent.

## What the model listens to

SHAP splits each forecast into one push per input. The pushes add up exactly to the forecast. They describe the model, not the causes of market prices.

![Mean absolute SHAP value of the ten strongest inputs](img/shap_importance.png)

Price history leads: the mean of the last 7 days and yesterday's price. Solar from two days earlier and the week's residual load follow.

## The two hard situations

Final test year, mean values in EUR/MWh:

| | Negative prices | Highest 5% of prices |
|---|---|---|
| Hours | 474 | 438 |
| MAE | 40.85 | 84.43 |
| Bias | +38.79 (too high) | -83.09 (too low) |
| Push from yesterday's price | -24.96 | +44.86 |
| Push from solar two days earlier | -21.54 | +4.59 |
| Push from the 7-day mean | -11.45 | -44.89 |

- **Negative prices:** the inputs push in the right direction, but not far enough. The model sees the sun of two days earlier, not tomorrow's.
- **High prices:** two inputs cancel each other. Yesterday's price pushes up, while a high weekly mean pushes down, because the model expects prices to return to normal.

Two single hours, picked by a fixed rule (the lowest and the highest price of the test year):

![SHAP values for the lowest price](img/shap_lowest_price.png)

1 May 2026, 13:00, a public holiday. The model saw the holiday, the sun and yesterday's negative price, and forecast -32. The price was -499.

![SHAP values for the highest price](img/shap_highest_price.png)

14 September 2026, 19:00. Nothing known the day before pointed to 697. The same hour the day before had cost 230.

## Replay

![Error over the last 28 days, GridCast and same hour yesterday](img/replay.png)

From 1 December 2025 to 25 December 2026, GridCast had the lower error on 234 of 390 days. Its lead shrinks or disappears when the price level jumps, as in November 2026.

## Drift

For each input: the share of recent values beyond the 1% and 99% points of the training data. About 2% is normal, and more than 10% is reported. Trees cannot extrapolate, so outside this range the model is guessing.

| Month in 2026 | 7-day mean price | Previous day's mean price | Yesterday's price, same hour |
|---|---|---|---|
| July | 0% | 3% | 2% |
| August | 3% | 0% | 1% |
| September | 30% | 23% | 9% |
| October | 39% | 29% | 13% |
| November | **97%** | 60% | 26% |

In November, the month the model lost to the baseline, the price level was almost always outside its normal training range. The daily forecast runs the same check on the last 28 days and lists the affected inputs.

## When solar data is late

On 26 December 2026 at noon, SMARD had no solar values yet for the day before, while load and wind were complete. On 24 December solar had been less than an hour behind, so this looks like a delay, not the rule.

Four inputs need solar. If they were missing in **every** hour of the final test, the MAE would rise from 28.33 to 35.59, worse than "same hour yesterday" (32.52). The forecast table therefore stores how many inputs were missing. A fallback model without these inputs would be the next improvement; it needs newer data for a fair test.
