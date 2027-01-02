# GridCast: full project report

The short version is the [README](../README.md).

GridCast turns public German electricity-market data into tested Delta tables on Databricks and forecasts the next day's hourly prices. It is built to answer one question honestly: **does a machine-learning model really beat a simple guess?**

**Contents:** [1 Overview](#1-project-overview-and-key-results) · [2 Architecture](#2-architecture) · [3 Technology](#3-technology-stack) · [4 Pipeline](#4-data-engineering-pipeline) · [5 Data quality](#5-data-quality-and-reliability) · [6 Leakage](#6-leakage-prevention) · [7 Features](#7-feature-engineering-and-market-analysis) · [8 Evaluation](#8-model-development-and-evaluation) · [9 Results](#9-results-and-error-analysis) · [10 MLOps](#10-mlops-and-reproducibility) · [11 Challenges](#11-engineering-challenges-and-solutions) · [12 Limitations](#12-limitations) · [13 Run it](#13-how-to-run-the-project) · [14 Future](#14-future-improvements)

## 1. Project overview and key results

Every day around noon, an auction sets Germany's electricity price for each part of the next day. Wind and sun push prices down, sometimes below zero; high demand with little wind pushes them up. GridCast collects this data from SMARD, the market-data platform of the German regulator (Bundesnetzagentur), checks it, and makes a forecast at **11:00 Berlin time on the day before delivery**, using only information available by then.

| Key result | Value |
|---|---|
| Final test, December 2025 to November 2026 | MAE **28.33 EUR/MWh** against 32.52 for "same hour yesterday": a **12.88% reduction in MAE** |
| Months won against that baseline | 11 of 12 |
| Data | 2.6 million quarter-hour values in nine series since October 2018 |
| Safe re-runs | second run on the same data: 0 rows added, 0 changed |
| Reproducibility | registered model retrained from its MLflow record: identical predictions |
| Automated tests | 83 Python and 21 R tests, all passing on GitHub Actions |

**Status:** the core project is complete: data engineering, data quality, features, models and MLOps. It is a working demonstration, not a production or trading system.

*MAE (mean absolute error) is the average size of the miss, in EUR/MWh.*

## 2. Architecture

```mermaid
flowchart TB
  subgraph LOCAL["Databricks Job: download"]
    direction LR
    S["SMARD<br/>JSON files"] --> I["Incremental<br/>ingestion"] --> U["Landing<br/>volume"]
  end

  subgraph DATA["Databricks Job: data"]
    direction LR
    B[("Bronze Delta<br/>smard_raw")] --> V[("Silver Delta<br/>15 min, hourly")]
    V --> Q{"Quality checks,<br/>reconciliation"}
    Q -->|passed| G[("Gold table<br/>market_daily")]
    Q -->|passed| F[("Features<br/>features_hourly")]
  end

  subgraph MODEL["Databricks Jobs: models"]
    direction LR
    T["ML training,<br/>monthly job"] --> M[("MLflow tracking<br/>and registry")]
    M -->|champion| N["Next-day<br/>forecast"] --> P[("price_forecasts")]
  end

  subgraph CODE["Code quality"]
    direction LR
    A["GitHub Actions<br/>on every push"] --> Y["Pytest and testthat<br/>83 + 21 tests"]
  end

  LOCAL -->|batch + manifest| DATA
  DATA -->|features_hourly| MODEL
  CODE -.->|tests the code| DATA
```

Training and the forecast both read `features_hourly`. The forecast is the last step of the data job (`gridcast-pipeline`); training runs in a separate job (`gridcast-models`).

| Layer | What it does |
|---|---|
| Ingestion | Asks SMARD which weeks exist, fetches new weeks and re-checks the last five. Only weeks whose values changed go into a batch. |
| Landing volume | The job writes each batch straight into a Databricks volume; only the first load is uploaded from a laptop. The manifest beside it holds counts and sums for later comparison. |
| Bronze | Keeps every received value with its source, download time and batch. Rows are only added. |
| Silver | Keeps the newest value per series and quarter hour, in UTC, then builds hourly values: prices averaged, energy summed. |
| Quality gate | Reconciles the tables with the source files and runs 15 checks. A critical failure stops everything after it. |
| Gold table | One row per German market day: prices, negative-price hours, load, wind and solar, residual load. |
| Features | One row per delivery hour with the model inputs. Built from the hourly silver table, not from the daily gold table. |
| Training and MLflow | Trains the selected model, records the run, registers a version and decides whether it becomes the `champion`. |
| Forecast | The champion predicts the next day. The result is stored with the model version and whether it was made before the cutoff. |

## 3. Technology stack

Every entry is used in the code. The third column shows where.

| Technology | Why it was chosen | Where |
|---|---|---|
| Python 3.12 | One language for ingestion, processing, models and tests | everywhere |
| PySpark | Window functions, joins and aggregations on the time series; the same code runs locally and on Databricks | `pipeline/`, `quality/`, `features/` |
| Delta Lake | `MERGE`, transactions and readable old table versions | all tables |
| Databricks Free Edition | A managed lakehouse with Unity Catalog and serverless compute at no cost | deployment |
| Databricks Jobs and Asset Bundles | Runs steps in order with dependencies and retries; the bundle keeps schema, volume, experiment and jobs as code | `databricks.yml` |
| scikit-learn | Ridge and `HistGradientBoostingRegressor` with one common interface | `models/` |
| pandas | Model data after Spark: about 72,000 rows fit easily in memory | `models/`, `mlops/` |
| NumPy | RMSE, resampled confidence ranges, comparison of predictions | `models/metrics.py`, `mlops/registry.py` |
| MLflow | Records runs, stores models and manages versions | `mlops/` |
| Pytest | Unit and integration tests, including planted data errors | `tests/` |
| Docker | Local Spark with Java and Delta, without installing Java on the computer | `Dockerfile` |
| GitHub Actions | Style check, image build and all tests on every push. | `.github/workflows/ci.yml` |

Smaller tools: `shap` (error analysis), `requests` (downloads), `holidays` (German public holidays), `matplotlib` (charts), `uv` (Python environment and packaging) and `ruff` (code style).

## 4. Data engineering pipeline

### Data

Nine series for the DE-LU price zone since October 2018: the day-ahead price; actual load, onshore wind, offshore wind and solar; and SMARD's forecasts of those four.

- **Prices are complete:** no missing hour from October 2018 to 25 December 2026. 2,552 hours were negative; the range is -500 to 936.87 EUR/MWh.
- **15-minute prices before October 2025 are not real 15-minute prices.** The auction was hourly, and SMARD repeats each price four times. GridCast marks them with `native_minutes = 60` and forecasts hourly averages.
- **The load forecast has holes:** 1,036 hours are missing, 842 of them in October to December 2018. They stay empty; nothing is filled in.

### Why Delta Lake and `MERGE`

SMARD keeps changing the recent past: missing values arrive late and published values are corrected. Appending every download would create duplicates; overwriting everything would lose the history. Delta Lake adds transactions, `MERGE` and table versions to data files, so a table can be updated row by row, and an interrupted write leaves no half-finished table.

For silver, the statement built by `pipeline/spark.py` looks like this:

```sql
MERGE INTO observations_15min t USING newest_values s
ON t.series = s.series AND t.slot_start = s.slot_start
WHEN MATCHED AND (s.downloaded_at > t.downloaded_at) THEN UPDATE SET *
WHEN NOT MATCHED THEN INSERT *
```

| Incoming record | What happens |
|---|---|
| **New** time slot | Inserted |
| **Downloaded again** because its week changed, for example after a correction | Bronze keeps both versions; the newer one replaces the old row in silver |
| **Unchanged** since the last run | Neither condition applies, so nothing is written |

### Idempotency: running twice changes nothing

An idempotent pipeline gives the same result however often it runs on the same input. Four rules ensure that:

1. The downloader compares a hash of the **values**, so a file that SMARD only re-dated is ignored.
2. Bronze skips batches it has already loaded, and its `MERGE` key (series, slot, batch) prevents duplicates even if a batch is read twice.
3. Silver updates a row only if the download is **newer** than the stored one.
4. The daily gold table and the features are rebuilt completely from silver.

**Measured on Databricks** (Free Edition, serverless, 24 December 2026):

| Run | Bronze | Silver, 15 min | Silver, hourly | Job time |
|---|---|---|---|---|
| Full history (2 batches) | 2,602,692 inserted | 2,600,676 inserted | 650,169 inserted | 109 s |
| Same data again | 0 | 0 | 0 | 82 s |
| 4 weekly files changed at SMARD | 2,688 inserted | 2,688 updated, 0 inserted | 672 updated, 0 inserted | 79 s |

- **The second run** added zero rows and changed zero records: a repeated run is harmless.
- **The third run** updated exactly the four affected weeks: 4 files x 672 quarter hours = 2,688 records. The whole week is refreshed, so not each of these values had to be different. No duplicate appeared.

**Why this matters:** real jobs fail halfway, get retried and receive late corrections. If a retry could duplicate rows, daily totals and model inputs would be wrong without any error message. Here, repeating a load is always safe.

After every run, a separate **reconciliation** step compares the tables with counts and sums computed from the source files in plain Python. All runs matched.

The same code loaded the full history on local Spark in 2 min 23 s on a busy laptop. The first download took 67 s (3,870 files, 64 MB); a later one that re-checks 45 files takes about 2 s.

## 5. Data quality and reliability

Every run executes 15 checks and stores the results in `quality_report`. The report is saved **before** the job fails, because it matters most when something is wrong.

- **10 critical checks** find broken data: missing series, wrong units, duplicates, misaligned times, gaps in the timeline, impossible energy or price values, shifted clocks (daylight-sized solar at night), and hourly values that do not match their quarter hours. A failure stops the job before gold and features.
- **5 warnings** find data worth a look, without stopping the job. Negative prices are normal in this market and pass.

Report for the full history (2.6 million rows, 24 December 2026; 10.5 s on Databricks):

| Result | Check | Problems | Last 14 days |
|---|---|---|---|
| ok | all 10 critical checks | 0 | 0 |
| ok | `missing_price`, `stale_series` | 0 | 0 |
| warning | `missing_energy` | 4,186 quarter hours, 4,144 of them in the load forecast | 0 |
| warning | `unusual_price` (below -100 or above 500 EUR/MWh) | 2,475 quarter hours, 1,996 of them in 2022 | 0 |
| warning | `solar_at_night` | 2 quarter hours: 91.58 and 85.74 MWh around midnight | 0 |

**How the checks are tested:** each one must catch a planted error, and only it (or a check that rightly overlaps) may react. The stop was also tested on Databricks: with one negative wind value in a small test dataset, `quality` failed, `gold` was skipped and the report was still saved.

The other tests cover the downloader and the whole pipeline, including late, corrected and withdrawn values and the days when the clocks change.

## 6. Leakage prevention

Data leakage means that a model sees information in testing that it could not have in real use. Its scores then look good, and it fails in practice. A GridCast forecast for day D is made at **11:00 Berlin time on D-1**:

| Data | Used up to | Why |
|---|---|---|
| Prices | end of D-1 | auctioned on D-2 |
| Measured load, wind, solar | end of D-2 | D-1 is not over yet at the cutoff |
| Load forecast | day D, separate model only | published by 10:00 on D-1, but may be updated later |
| Wind and solar forecasts | day D, "what if" model only | published by 18:00 on D-1, after the auction |

**Enforced in code:** all historical features pass through one function, which raises an error if the requested data is fresher than these limits.

**Proven by tests:**

- One test replaces every value that was unknown at the cutoff with nonsense. No feature of the main model may change: on a normal day, on 23- and 25-hour days, and on the days after them.
- A second test changes the newest *allowed* day and checks that the features do react. Without it, features that ignore all data would pass too.

## 7. Feature engineering and market analysis

The main model uses 20 features:

| Group | Features |
|---|---|
| Calendar (6) | hour, weekday, month, season, weekend, nationwide public holiday |
| Past prices (6) | same hour 1, 2 and 7 days ago; mean of the last day; mean and volatility of the last 7 days |
| Past load, wind and solar (8) | load 2 and 7 days ago; wind and solar 2 days ago; residual load 2 and 7 days ago and its 7-day mean; share of wind and solar 2 days ago |

`features_hourly` has 72,193 rows, from 2 October 2018 to the next day to be forecast (25 December 2026). Of the hours from 2019 on, 99.8% have all 20 features; the other 168 stay NULL because of a single missing hour in July 2025.

**What drives the price?** Residual load, which is demand minus wind and solar, is far more closely related to the price than demand itself. Its correlation with the price was 0.88 in January to November 2025, against 0.34 for demand.

![Mean price by residual load](img/price_by_residual_load.png)

- **Negative prices follow wind and solar:** they are almost absent below a 60% share of demand and the normal case above 90%.
- **The daily pattern has changed:** in summer 2025, prices averaged 13 EUR/MWh at 14:00 and 142 at 20:00. In summer 2019, the hourly averages stayed between 29 and 50.

The analysis stops at 30 November 2025, so that the final test year could not influence modelling choices. More charts: [docs/analysis.md](analysis.md).

## 8. Model development and evaluation

### Chronological, rolling-origin evaluation

A random train-test split would put neighbouring hours, whose prices are similar, on both sides and make every model look too good. GridCast never shuffles. It replays history:

1. At the start of each month, the model is trained **only on earlier days**.
2. It forecasts every day of that month. The inputs of each day contain only what was known at 11:00 on the day before.
3. The start point rolls forward one month, the model is retrained, and the steps repeat.

So the features move forward daily and the model is refitted monthly, as it could be in real use.

```text
train on earlier days ........................| forecast Dec 2024
train on earlier days ..................................| forecast Jan 2025
train on earlier days ............................................| forecast Feb 2025   ... and so on
```

| Period | Months | Purpose |
|---|---|---|
| Validation | December 2024 to November 2025 | compare candidates and choose one |
| Final test | December 2025 to November 2026 | judge the frozen choice, once |

**Why a separate final test?** The best of many candidates wins partly by luck, so its validation score is a little optimistic. Only data that played no part in the choice gives a fair result. The code enforces this: validation refuses data from the test year, the choice is saved to a file, and the test refuses a second run in the same results folder.

### Candidates

| Type | Details |
|---|---|
| Baselines | same hour yesterday; same hour last week |
| Ridge regression | linear model with regularisation, two strengths |
| `HistGradientBoosting` | decision trees that correct each other step by step; two loss functions, two tree sizes |

Each model type was combined with three training windows and two ways to express the target: the price itself, or its difference from the mean of the last seven days. That makes **36 candidates, all fixed in advance** (12 Ridge, 24 boosting).

**Metrics:** **MAE** is the average size of the miss and decides the selection. **RMSE** (root mean squared error) weighs large misses more heavily, so it shows trouble with extreme prices. Percentage errors are not used, because they break down near a price of zero.

**Selection rule:** lowest validation MAE, and a lower MAE than both baselines overall and in more than half of the months. Otherwise no model is selected.

### Does older data help?

The 2021-2023 energy crisis changed price levels, so older data might mislead a model. The best validation result per training window (MAE / RMSE in EUR/MWh):

| Training window | Ridge | HistGradientBoosting |
|---|---|---|
| All history | 24.75 / 38.65 | 24.13 / 38.84 |
| Last 3 years | 25.61 / 39.09 | **23.60 / 38.23** |
| Last year | 26.76 / 40.29 | 23.96 / 39.02 |

For boosting there is no clear winner: the 95% ranges of the differences include zero.

### Validation results

| Forecast | MAE | RMSE |
|---|---|---|
| Same hour last week | 36.76 | 60.10 |
| Same hour yesterday | 28.10 | 45.97 |
| Best Ridge | 24.75 | 38.65 |
| **Chosen: gradient boosting, last 3 years, history only** | **23.60** | **38.23** |
| *Same settings + load forecast* | 23.90 | 38.31 |
| *"What if": + load, wind and solar forecasts* | 15.12 | 27.75 |

The chosen model has a 16% lower MAE than "same hour yesterday" (95% range of the gain: 2.87 to 6.07 EUR/MWh) and beats both baselines in all 12 months.

All numbers: [results/validation.json](../results/validation.json). The frozen choice: [results/frozen_choice.json](../results/frozen_choice.json).

## 9. Results and error analysis

### Final test

December 2025 to November 2026, 8,760 hours, errors in EUR/MWh:

| Forecast | MAE | RMSE |
|---|---|---|
| Same hour last week | 43.65 | 66.59 |
| Same hour yesterday | 32.52 | 50.47 |
| **GridCast: gradient boosting, history only** | **28.33** | **42.92** |
| *Same settings + load forecast* | 28.45 | 43.15 |
| *"What if": + load, wind and solar forecasts* | 17.03 | 28.27 |

**How the improvement is calculated:**

```text
Baseline MAE (same hour yesterday) = 32.52 EUR/MWh
GridCast MAE                       = 28.33 EUR/MWh

Reduction = (32.52 - 28.33) / 32.52 x 100 = 4.19 / 32.52 x 100 = 12.88%
```

This is a **12.88% reduction in MAE against the "same hour yesterday" baseline**. It does not mean that the forecast is "12.88% more accurate" in general: the number depends on the baseline, the metric and the test period. The 95% range of the gain is 2.52 to 5.84 EUR/MWh, resampled by whole weeks because neighbouring hours have similar errors.

All numbers: [results/final_test.json](../results/final_test.json).

### Where the model fails

MAE by situation in EUR/MWh, against "same hour yesterday":

| Situation | Validation: hours | Yesterday | GridCast | "What if" | Final test: hours | Yesterday | GridCast | "What if" |
|---|---|---|---|---|---|---|---|---|
| Negative prices | 584 | **27.04** | 33.75 | 12.69 | 474 | 42.23 | 40.85 | 19.06 |
| 0 to 138.47 EUR/MWh | 7,167 | 24.33 | 19.21 | 12.41 | 5,144 | 28.54 | 23.40 | 12.89 |
| Above 138.47 EUR/MWh | 1,009 | 55.48 | 48.85 | 35.77 | 3,142 | 37.58 | 34.51 | 23.51 |

- **Negative prices:** practically no advantage in the final test, and worse than copying yesterday in validation. There, the model predicted 227 negative hours and 169 of them were right, but 584 occurred.
- **Sudden price increases:** it lost to the baseline in November 2026 (44.60 against 42.70), when the average price reached 237 EUR/MWh after 145 in September. Over the autumn it predicted 12 EUR/MWh too little on average.
- **High prices are underestimated:** by 41 EUR/MWh on average in validation. The limit of 138.47 EUR/MWh was fixed in advance to mark rare spikes. In the test year 36% of the hours were above it, so there it shows high prices in general.
- **Missing information explains much of the error.** With wind and solar forecasts, the final-test MAE falls from 28.33 to 17.03. SMARD publishes them by 18:00, after the auction, so this model is a "what if" and not a fair competitor. The load forecast alone does not help.
- **The test year was harder:** the overall errors rose for the baselines too. The average price went from 91 to 122 EUR/MWh and varied more. The market also moved to 15-minute prices in October 2025, near the end of validation, so the whole final test lies after that change.

### After the test: recent days and the first real forecast

- **28 days up to 25 December 2026:** the registered model, not trained on these days, has an MAE of 58.60 EUR/MWh, against 62.78 for "same hour yesterday". Prices reached 937 EUR/MWh in the week from 30 November. In the 5% most expensive hours the MAE is 344.
- **26 December 2026:** the first forecast saved before its cutoff had an MAE of 44.11, against 53.68 for yesterday's and 50.65 for last week's price. It was too high in all 24 hours (125.54 on average, against 81.43), and every hour lacked some inputs. One day proves little either way.

## 10. MLOps and reproducibility

- **Tracking:** MLflow stores every training run with its settings, features, training days, errors, package versions, model file and the **Delta table versions** it was trained on. The 36 validation candidates and the final test were made before MLflow was added; they were copied from `results/` and are tagged as such.
- **Registry:** each training creates a version of `price_model`. The label `champion` marks the one in use, so the forecast step needs no version number.
- **Reproduction:** a command reads only the MLflow record, loads the features table at the recorded version (`VERSION AS OF`), trains again and compares the predictions with the stored model.
- **Orchestration:** the Databricks Job runs bronze, silver, reconciliation and quality, gold and features, then the forecast. Loading steps get retries; failed checks do not, because bad data does not fix itself. The job starts by downloading new SMARD weeks. A daily schedule (10:15 Berlin time) and a monthly training schedule are defined but **paused**.
- **Drift check:** every forecast lists the inputs that left the range the champion was trained on, and the [error analysis](error-analysis.md) explains the misses with SHAP and a replay.
- **Forecast history:** until the cutoff, a newer forecast replaces an older one. After it, a saved forecast cannot change.

**Promotion rules,** written before a second version existed. A new version replaces the champion only if:

1. both forecast the same last 28 days, and neither was trained on them;
2. the latest quality report has no critical failure;
3. its MAE is at least 1% lower;
4. its MAE is at most 5% higher on negative prices and on the 5% most expensive hours.

Details: [docs/promotion-rules.md](promotion-rules.md).

**Checked on Databricks (25 December 2026):**

| Check | Result |
|---|---|
| Repeat the training of version 1 from its MLflow record | 26,304 training rows, same error, largest difference between predictions 0.0 |
| Train again on the same data | version 2 refused: not at least 1% better |
| Forecast without a champion | job fails with a clear message |
| Forecast for 26 December 2026 | 24 hours saved before the cutoff |

## 11. Engineering challenges and solutions

| Challenge | Solution |
|---|---|
| **"24 hours ago" leaks on 25-hour days.** When the clocks change in October, 24 hours before the last hour is still the delivery day. | Look up the same local hour of an earlier *market day*. |
| **Fake 15-minute prices.** Before October 2025, SMARD repeats the hourly price four times. | Label the original interval and forecast hourly averages. |
| **SMARD changes past data.** Values arrive late or are corrected. | Re-check five weeks, keep all versions in bronze, `MERGE` the newest into silver. |
| **The auction's price limits change.** The floor moved from -500 to -600 EUR/MWh in May 2026. | Keep the hard limits wide, so that a real price never blocks the job. |
| **Trees cannot predict beyond the prices they have seen.** | Predict the difference from the 7-day mean. It won in validation, by a small margin. |
| **Old data versions disappear.** Delta may delete them after 7 days, which would break reproduction. | Keep the features table's history for 180 days. |
| **Databricks repeated failed checks by default,** which used up free quota. | Retries only for steps where they can help. |
| **The job failed once although the data was saved.** Databricks compacted a table right after the `MERGE`, so the newest history entry was no longer ours and its row counts were missing. The automatic retry succeeded. | Look for our own `MERGE` entry in the history. A test reproduces the failure. |

More reasoning: [docs/decisions.md](decisions.md).

## 12. Limitations

**Scope**

- GridCast is a working demonstration and learning project, not a production or trading system.
- About 2.6 million rows is not big data. Spark and Delta are used for `MERGE`, history and the Databricks job, not because of the size.
- Both job schedules (daily forecast, monthly training) are paused; the jobs are started by hand.
- If SMARD publishes solar late, four inputs are missing. If that happened every day, the MAE would be 35.59 instead of 28.33 (see the [error analysis](error-analysis.md)).

**Data**

- Features use today's version of past values. If SMARD corrected a measurement later, the model sees the corrected value, not the one published at the time.
- The files carry no publication time per value. When historical forecasts were really published cannot be verified; the times in section 6 are SMARD's stated deadlines.
- Only the last five weeks are re-checked. Older corrections need `uv run gridcast-download --full`.
- The quality limits are judgement calls based on 2018-2026 data. A wrong but plausible value passes: these checks find broken data, not every error.

**Model**

- It is weak on negative prices and reacts slowly when the price level moves quickly, as in autumn 2026.
- Incomplete inputs can affect individual forecasts, as on 26 December 2026.
- The final test has been used. An improved model needs newer data for a fair test.
- Some yearly totals for 2026, such as the average price and the number of negative hours, were seen during the data checks before modelling. They were not used for any modelling choice.
- The registered model is trained without the last 28 days, so that it can be judged on them. In the final test the model was retrained at the start of every month, so its data was usually fresher.
- A model can only be repeated as long as its data version exists: 180 days for `features_hourly` (the default is 7).

## 13. How to run the project

### Requirements

- [Docker](https://docs.docker.com/get-started/get-docker/) with at least 3 GB of free memory for the container, `make`, and [uv](https://docs.astral.sh/uv/).
- For the Databricks part only: a workspace (the free edition is enough) and the [Databricks CLI](https://docs.databricks.com/dev-tools/cli/install.html). The CLI commands were run with version 1.33.

### A. Local: no account needed

*Verified on macOS on 26 December 2026 in a clean copy of the project, except where noted.*

```bash
make image       # Spark, Delta, scikit-learn and MLflow in one Docker image
make download    # SMARD -> data/ (3,870 files on the first run)
make pipeline    # bronze -> silver -> reconcile -> quality -> gold -> features
make test        # all 83 Python tests, about 3 to 8 minutes
make lint        # code style
```

The same steps in a terminal, recorded with real data (waiting times shortened, Java log messages hidden):

![Terminal recording: download new SMARD data, run the pipeline, forecast tomorrow's prices](img/terminal.gif)

- **Python environment:** `make image` installs the pinned versions from `requirements-spark.txt`. `uv` creates the small environment for the downloader from `uv.lock` by itself, so there is no separate install step.
- `make image`, `make download` and `make test` were verified in the original project folder on 24 and 25 December 2026, not in the clean copy.

**Train, reproduce and forecast** with a local MLflow store:

```bash
alias gridcast='docker run --rm --memory 3g -v "$PWD:/work" gridcast-spark python jobs/run_mlops.py'

gridcast train     --lakehouse data/lakehouse --mlflow data/mlflow   # register version 1
gridcast reproduce --lakehouse data/lakehouse --mlflow data/mlflow   # repeat it from its MLflow record
gridcast forecast  --lakehouse data/lakehouse --mlflow data/mlflow   # predict the next day
```

`reproduce` always repeats the current champion. The forecast covers the day after the last known prices. To make it before the 11:00 cutoff, run `make download` and `make pipeline` that morning first.

**Reproduce the validation results** (about 10 minutes). `make validate` refuses to run in this repository, because the final test result already exists. Write to a separate folder instead:

```bash
docker run --rm --memory 3g -v "$PWD:/work" gridcast-spark \
  python jobs/run_experiment.py validate --lakehouse data/lakehouse --results data/check
```

On 26 December 2026 this produced files identical to the ones in `results/`. A later download can differ slightly if SMARD has corrected past values.

### B. Databricks: needs your own configuration

*The commands were verified in one Free Edition workspace on 24 and 25 December 2026. Setting up a different workspace has not been tested.*

1. **Log in.** This opens a browser and stores the login outside the repository. No token belongs in the project.

   ```bash
   databricks auth login --host https://<your-workspace-url>
   ```

2. **Check the names.** The project uses the catalog `workspace` and the schema `gridcast`. If yours differ, change them in `databricks.yml` **and** the `VOLUME` path in the `Makefile`.

3. **Deploy, load and train:**

   ```bash
   make deploy      # schema, volume, experiment and jobs
   make upload      # first setup only: copy the batches and the download state
   make run         # loads all data; the last step, forecast, fails because there is no champion yet
   make train       # register the first champion
   ```

   The failed forecast in the first run is expected (`has no champion yet`). All steps before it finish.

4. **Use it:**

   ```bash
   make run         # the whole job, ending with the next-day forecast
   make reproduce   # repeat the champion's training and compare
   make log-results # optional: copy the evaluation results into MLflow, once
   ```

**For a new forecast,** run `make run` before 11:00 Berlin time. The job downloads new data by itself; this was verified on 26 December 2026. The result is in the table `price_forecasts`.

`databricks bundle destroy` is meant to remove the jobs, the experiment, the volume and the schema with its tables. It has not been run.

## 14. Future improvements

None of these is implemented yet:

- **Add a fallback model** for days when solar data is late.
- **Find a wind and solar forecast that is available before the auction.** The "what if" model suggests that this would help most.

## Data source

Bundesnetzagentur | [SMARD.de](https://www.smard.de), CC BY 4.0. The data files are not in this repository: SMARD's terms mention an open licensing review for wholesale prices.
