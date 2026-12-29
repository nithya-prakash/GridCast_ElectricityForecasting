# Design decisions and data notes

## Decisions

**Batches with a manifest.** The history is 3,870 small files. Uploading one compressed batch per run is simpler, and each line still holds the untouched SMARD response. The manifest beside it holds counts and sums computed in plain Python, so reconciliation does not depend on the Spark code it checks.

**Compare values, not files.** SMARD can rewrite a file with a new creation time and the same values. Hashing only the values avoids storing such non-changes.

**Bronze keeps every version, silver keeps the newest.** If SMARD corrects a value and later takes the correction back, silver follows, and bronze still shows all versions. The key is series + slot + batch, so reading a batch twice adds nothing.

**State is saved last.** If the downloader stops halfway, the next run fetches the same weeks again. That may store a value twice in bronze, in two batches, but never twice in silver.

**Missing stays missing.** An hour needs all four quarter hours, and a daily figure needs every hour of the day. Otherwise the value is NULL.

**Gold is rebuilt, not merged.** It has about 3,000 rows and comes entirely from silver, so rebuilding is simpler and cannot drift.

**UTC in storage, Berlin time for market days.** Days have 23 or 25 hours when the clocks change; `hours_in_day` records it.

**Critical or warning.** Critical means the data cannot be right, so gold must not be built from it. Unusual or missing values are warnings: they are real, or SMARD never published them, and they must not block the job every day.

**The report is saved before the job fails.** It matters most when something is wrong. `quality_report` gets one row per check and run, with the total and the last 14 days counted separately, so old known problems do not hide new ones.

**Limits come from the data.** Energy limits lie between the highest real values and four times those values. Real records pass, and a mix-up of MW and MWh (factor 4 for quarter hours) is caught for a normal day.

**Price limits are wide on purpose.** The auction's own limits change: the floor went from -500 to -600 EUR/MWh for delivery from 29 May 2026. Using them as a hard rule would one day block a real price.

**No automatic retry for failed checks.** Databricks retried them by default. Bad data stays bad, so that only used up quota.

**"One market day earlier", never "24 hours earlier".** On the 25-hour day in October, 24 hours before the last hour is still the delivery day itself, so a 24-hour shift would leak the target. Lags look up the same local hour of an earlier market day. In October the double 02:00 hour is averaged; in March 03:00 stands in for the missing 02:00.

**One gate for historical data.** All lags and averages go through one function that raises an error if the requested data is fresher than the cutoff allows.

**Strict averages.** A 7-day figure is NULL if any of its hours is missing. One missing hour in July 2025 therefore empties a feature for seven days. Phase 4 has to handle these rows openly.

**Season is redundant with month.** It is kept because results are also reported by season.

**The final test is protected by code.** Validation stops with an error if it is given data from the final test year, and the job does not read it from the table. The final test reads the frozen choice, runs once and refuses a second run. After it, the choice cannot be changed either. It was run on 24 December 2026. To reproduce the numbers, pass an empty folder with `--results`; this is for checking them, not for choosing a different model.

**What "frozen" means.** Model type, settings, features, training window and spike threshold are fixed. During the final test the model is still retrained every month on data available by then, as it would be in real use.

**Selection rule.** Lowest validation MAE, and it must beat both baselines overall and in more than half of the months. Otherwise no model is selected.

**Target "vs_week".** The model predicts the difference from the mean price of the last seven days. Trees cannot predict values outside what they saw in training, so this helps when the price level moves. It won, but only by a small margin.

**Missing values.** Gradient boosting handles them itself. Ridge gets the training median plus a marker column. In the seven validation days with a missing feature, the chosen model's MAE was 11.29, against 12.45 for yesterday's price.

**Ranges for differences.** Errors of neighbouring hours are similar, so the 95% ranges resample whole weeks, not single hours.

**Version numbers instead of data copies.** A training run stores the Delta version of `features_hourly`. `VERSION AS OF` reads exactly that data again, even after the table has been rebuilt.

**The registered model is the one that was judged.** It is not retrained on the last 28 days afterwards. The price is slightly older training data; the gain is that the numbers in MLflow belong to the stored model.

**A forecast is final after the cutoff.** Until 11:00 a newer forecast replaces an older one. Later runs cannot change it, so past forecasts cannot be made to look better. A forecast made too late is marked with `before_cutoff = false`.

**The model file is a small wrapper.** The trees predict the difference from the weekly mean. The wrapper adds the mean back, so the registry returns prices. It needs the `gridcast` package to load.

**Retries only where they help.** Bronze, silver and gold can run twice without changing the result. Failed checks do not fix themselves, and a second training would register another version.

**Phase 4 runs are marked.** They were made before MLflow was added and copied from `results/`, so they carry the tag `source = results folder`.

## Data notes

| Series | SMARD ID | Unit |
|---|---|---|
| Day-ahead price | 4169 | EUR/MWh |
| Load, load forecast | 410, 411 | MWh |
| Onshore wind, forecast | 4067, 123 | MWh |
| Offshore wind, forecast | 1225, 3791 | MWh |
| Solar, forecast | 4068, 125 | MWh |

- IDs and units come from SMARD's own site configuration. Region: DE-LU for all.
- The auction moved to 15-minute products for delivery from 1 October 2025.
- SMARD states that the load forecast is published by 10:00 the day before and may be updated later, and the wind and solar forecasts by 18:00 the day before. The files carry no publication time per value, so historical availability is an assumption.
- A file's `created` time shows when SMARD generated the file, not when the data was first published.
- Our hourly prices keep up to four decimals. SMARD rounds its own to two, so 15 hours that average between -0.005 and 0 count as negative here and as 0.00 there.
- SMARD's solar data is not exactly zero at night: values of a few MWh per quarter hour are common since 2025. Only values above 50 MWh are flagged.
- Solar can be late: on 26 December 2026 at noon, all values for the day before were still missing.
- Databricks Free Edition restricts internet access, but a test run on 24 December 2026 could reach SMARD.
