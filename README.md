# GridCast

Forecasts Germany's next-day electricity prices from public SMARD data, with a tested Delta lakehouse on Databricks and an R study of how much wind and solar lower them.

**Result:** 12.88% lower average error (MAE) than "same hour yesterday", on a year the model had never seen.

![The daily job running on Databricks, then its quality report, the hourly forecast, the model registry and the MLflow runs](docs/img/demo.gif)

*Screenshots from Databricks on 26 December 2026: one real job run, then the quality reports, forecast, model and experiments. Waiting times are shortened and account details and product banners hidden. The retry was caused by a bug that is now fixed ([report](docs/report.md#11-engineering-challenges-and-solutions)). Solar data was late that day, so this forecast had incomplete inputs.*

## Highlights

- **Data engineering:** 2.6 million quarter-hour values, loaded with Delta `MERGE`. Running it twice adds 0 rows and changes 0.
- **Data quality:** 15 checks on every run; bad data stops the job.
- **No data leakage:** forecasts use only what was known at 11:00 the day before, proven by tests.
- **Honest evaluation:** 36 candidates compared on one year, the winner tested once on the next.
- **MLOps:** MLflow tracking, model registry and promotion rules; a registered model can be retrained with identical predictions.
- **Causal study in R:** with weather as instruments, 1 GW more wind lowered the price by 2.77 EUR/MWh and 1 GW more solar by 4.50; both peaked in 2022.
- **83 Python and 21 R tests,** all passing on GitHub Actions

## Architecture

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

Download, data steps and forecast run in one job. Training is a second job; the promotion rules decide whether its model is used. Both schedules are defined but paused.

| Layer | What it does |
|---|---|
| Ingestion | Fetches new weeks and re-checks the last five; only weeks whose values changed are kept |
| Bronze | Every received value with its source and download time |
| Silver | The newest value per quarter hour, then hourly values: prices averaged, energy summed |
| Quality gate | Compares the tables with the source files and runs 15 checks |
| Gold and features | A daily market table, and one row of model inputs per delivery hour |
| Forecast | The registered `champion` model predicts the next day |

## Technology

| Tool | Why |
|---|---|
| PySpark | Joins, window functions and aggregations; the same code runs locally and on Databricks |
| Delta Lake | `MERGE`, transactions and readable old table versions |
| Databricks Free Edition | Jobs with dependencies and retries, defined as code in an Asset Bundle |
| scikit-learn, pandas, NumPy | Models and evaluation; about 72,000 rows fit easily in memory |
| MLflow | Experiment tracking and model registry |
| Pytest, Docker, GitHub Actions | Tests with local Spark in a container, on every push |
| R: fixest, data.table, ggplot2, testthat | The merit-order study: instrumental variables with many fixed effects |

## Safe updates with Delta `MERGE`

SMARD fills in and corrects recent values later. Appending every download would create duplicates, and overwriting would lose the history.

- **New** time slot: inserted.
- **Downloaded again** because its week changed: bronze keeps both versions, silver takes the newer one.
- **Unchanged:** nothing is written.

| Databricks run | Added to bronze | Silver, 15 min | Time |
|---|---|---|---|
| Full history | 2,602,692 | 2,600,676 inserted | 109 s |
| Same data again | 0 | 0 | 82 s |
| 4 changed weekly files | 2,688 | 2,688 updated | 79 s |

This matters because real jobs fail and get retried. Here, a retry can never duplicate rows.

## Data quality

- **10 critical checks** stop the job, for example on duplicates, gaps, wrong units, impossible values or shifted clocks. All passed on the full history.
- **5 warnings** only report, for example missing or unusual values. Negative prices are normal and pass.

Every check has a test with a planted error that it must catch.

## No data leakage

A forecast for day D is made at 11:00 Berlin time on the day before (D-1):

| Data | Used up to | Why |
|---|---|---|
| Prices | D-1 | already set by the auction on D-2 |
| Measured load, wind, solar | D-2 | D-1 is not over yet |
| Wind and solar forecasts | "what if" model only | published by 18:00, after the auction |

A test replaces everything unknown at the cutoff with nonsense, and none of the 20 features may change. It also passes on days with 23 and 25 hours.

## How the model was chosen

- **Rolling origin:** the model is retrained every month on earlier days only, then forecasts each day of that month. Data is never shuffled.
- **Validation,** December 2024 to November 2025: 36 candidates, fixed in advance. Ridge and `HistGradientBoosting`, each trained on all history, the last three years or the last year.
- **Final test,** December 2025 to November 2026: run once, after every choice was frozen.
- **Baselines:** same hour yesterday and same hour last week.

Best validation MAE: 23.60 for boosting on three years, 24.75 for Ridge, 28.10 for "same hour yesterday". For boosting, the length of the training history made no clear difference.

## Results

Final test, December 2025 to November 2026, 8,760 hours, in EUR/MWh:

| Forecast | MAE | RMSE |
|---|---|---|
| Same hour last week | 43.65 | 66.59 |
| Same hour yesterday | 32.52 | 50.47 |
| **GridCast** (gradient boosting, last 3 years) | **28.33** | **42.92** |
| *"What if": with load, wind and solar forecasts* | 17.03 | 28.27 |

**Reduction in MAE** against "same hour yesterday": (32.52 - 28.33) / 32.52 = **12.88%**, with a 95% range of the gain of 2.52 to 5.84 EUR/MWh. It won 11 of 12 months.

**Where it fails:**

- **Negative prices:** almost no advantage (40.85 against 42.23).
- **Sudden price increases:** it lost in November 2026 (44.60 against 42.70), when prices averaged 237 EUR/MWh after 145 in September.
- **SHAP shows why:** for the highest prices, yesterday's price pushes the forecast up by 45 EUR/MWh, but a high weekly mean pushes it down by 45.
- **Missing information explains much of this:** at 11:00 it doesn't know the next day's wind and sun. The "what if" model, which does, reaches 17.03.

Prices follow residual load (demand minus wind and solar) closely: the correlation was 0.88 in January to November 2025, against 0.34 for demand alone.

![Mean price by residual load](docs/img/price_by_residual_load.png)

## What 1 GW of wind or solar does to the price

A cause-and-effect study in R ([write-up](docs/merit-order.md)). Windy and sunny hours also differ in season, time of day and demand, and plants are cut back when prices turn negative. So the study uses only the part of wind and solar output that the weather explains (instrumental variables, with ERA5 weather at 14 points), plus fixed effects for season, hour, day type and week. [The plan](docs/merit-order-plan.md) was frozen with its hash before any model ran.

| January 2019 to November 2026, EUR/MWh per GW | Wind | Solar |
|---|---|---|
| Naive, no controls | −2.66 | −2.11 |
| With controls | −2.58 | −3.98 |
| **Weather instruments** | **−2.77** (−3.01 to −2.53) | **−4.50** (−4.79 to −4.21) |

![Price change per GW of wind and solar, by year](docs/img/merit_order_by_year.png)

- **2022 stands out:** about 1 EUR/MWh per GW in 2019 and 2020, then 6.4 for wind and 7.2 for solar, when gas was expensive.
- **One planned check failed:** sunshine a week later seems linked to today's price (12% of the same-hour effect, above the 10% limit). Wind passed, so the solar number is less certain.
- **Tested:** among 21 R tests, the method must recover a known answer from made-up data.

## MLOps

- **Tracking:** every training run stores its settings, features, errors, model file and Delta table version.
- **Reproducible:** retraining version 1 from its MLflow record gave identical predictions (difference 0.0).
- **Promotion rules:** a new model must be at least 1% better on the last 28 days and not clearly worse on negative or very high prices. Version 2, trained on the same data, was refused.
- **Honest forecasts:** a saved forecast can't be changed after the cutoff.
- **Drift check:** every forecast lists inputs that have left the range the model was trained on. In November 2026 that was the case for the weekly price level 97% of the time.

More in the [error analysis](docs/error-analysis.md): SHAP, a day-by-day replay and drift.

## Challenges solved

| Problem | Solution |
|---|---|
| "24 hours ago" leaks on the 25-hour day in October | Look up the same local hour of an earlier market day |
| 15-minute prices before October 2025 are hourly prices repeated four times | Label them and forecast hourly averages |
| Delta may delete old versions after 7 days, which breaks reproduction | Keep the features table's history for 180 days |

## Run it

Needs Docker, `make` and [uv](https://docs.astral.sh/uv/). No account is needed for the local version.

```bash
make image       # build the Spark image
make download    # get the SMARD data
make pipeline    # bronze -> silver -> checks -> gold -> features
make test        # all tests, about 8 minutes
make merit-order # the R study; needs R and the packages from analysis/merit_order/install.R
```

Training, forecasting and the Databricks setup are explained in the [full report](docs/report.md#13-how-to-run-the-project).

## Limitations

- A working demonstration, not a production or trading system.
- The daily and monthly schedules are paused; the jobs are started by hand.
- Past inputs may include corrections that SMARD made later, and past publication times can't be verified.
- Late solar data hurts: if it were always missing, the MAE would be 35.59, worse than "same hour yesterday".
- The final test is used up; an improved model needs newer data.
- The merit-order study's solar estimate is less certain, because its placebo check failed narrowly.

## More

[Full report](docs/report.md) · [Design decisions](docs/decisions.md) · [Market analysis](docs/analysis.md) · [Error analysis](docs/error-analysis.md) · [Promotion rules](docs/promotion-rules.md) · [Merit-order study](docs/merit-order.md)

Code: [MIT](LICENSE). Data: Bundesnetzagentur | [SMARD.de](https://www.smard.de), CC BY 4.0, not included in this repository. Weather data by [Open-Meteo.com](https://open-meteo.com/) (Copernicus ERA5), CC BY 4.0; the hourly indices built from it are in `analysis/merit_order/`.
