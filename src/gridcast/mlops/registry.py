"""Train, record and register models with MLflow, and prove that a recorded run can be repeated."""

import json
from importlib.metadata import version as installed
from pathlib import Path

import mlflow
import numpy as np
import pandas as pd
from mlflow import MlflowClient
from mlflow.entities import Metric, Param
from mlflow.exceptions import MlflowException
from mlflow.models import infer_signature

from gridcast.features.sets import FEATURE_SETS
from gridcast.mlops.promotion import RECENT_DAYS, decide
from gridcast.models.forecast import Config, fit, predict, training_rows
from gridcast.models.metrics import errors

CHAMPION = "champion"
PACKAGES = ["mlflow", "scikit-learn", "pandas", "numpy"]


class PriceModel(mlflow.pyfunc.PythonModel):
    """What is stored in the registry: features in, prices in EUR/MWh out."""

    def __init__(self, config: dict, estimator):
        self.config, self.estimator = config, estimator

    def predict(self, context, model_input, params=None):
        return predict(Config(**self.config), self.estimator, model_input).to_numpy()


def connect(experiment: str, local: str | None) -> None:
    """On Databricks: its own MLflow, models in Unity Catalog. Locally: a database in the folder `local`."""
    if local:
        folder = Path(local).resolve()
        folder.mkdir(parents=True, exist_ok=True)
        mlflow.set_tracking_uri(f"sqlite:///{folder}/mlflow.db")
        mlflow.set_registry_uri(f"sqlite:///{folder}/mlflow.db")
        if mlflow.get_experiment_by_name(experiment) is None:
            mlflow.create_experiment(experiment, artifact_location=(folder / "artifacts").as_uri())
    else:
        mlflow.set_tracking_uri("databricks")
        mlflow.set_registry_uri("databricks-uc")
    mlflow.set_experiment(experiment)


def flat(config: dict) -> dict:
    return {**{k: v for k, v in config.items() if k != "params"}, **config["params"]}


def champion_version(name: str):
    try:
        return MlflowClient().get_model_version_by_alias(name, CHAMPION)
    except MlflowException as error:
        if error.error_code in ("RESOURCE_DOES_NOT_EXIST", "INVALID_PARAMETER_VALUE"):
            return None  # no model or no champion yet
        raise


def load_model(name: str, version: str):
    return mlflow.pyfunc.load_model(f"models:/{name}/{version}")


def split(data: pd.DataFrame, config: Config, first_recent_day: pd.Timestamp, last_day: pd.Timestamp):
    """Training rows, and the recent days that the model must not see."""
    recent = data[data["market_day"].between(first_recent_day, last_day)]
    return training_rows(data, first_recent_day, config.window), recent


def train(data: pd.DataFrame, choice: dict, name: str, tables: dict, failed_checks: int) -> dict:
    """Train with the frozen settings, record everything needed to repeat it, register it, apply the rules."""
    if choice["config"] is None:
        raise ValueError("no model was selected in phase 4, so there is nothing to register")
    if failed_checks:
        raise ValueError(f"the latest quality report has {failed_checks} failed critical checks")
    config = Config(**choice["config"])
    last_day = data.loc[data["price"].notna(), "market_day"].max()
    first_recent_day = last_day - pd.Timedelta(days=RECENT_DAYS - 1)
    rows, recent = split(data, config, first_recent_day, last_day)
    columns = FEATURE_SETS[config.features]

    with mlflow.start_run(run_name=f"train until {rows['market_day'].max():%Y-%m-%d}") as run:
        estimator = fit(config, rows)
        predicted = predict(config, estimator, recent)
        mlflow.log_params(
            {
                **flat(vars(config)),
                "train_first_day": f"{rows['market_day'].min():%Y-%m-%d}",
                "train_last_day": f"{rows['market_day'].max():%Y-%m-%d}",
                "train_rows": len(rows),
                "recent_first_day": f"{first_recent_day:%Y-%m-%d}",
                "recent_last_day": f"{last_day:%Y-%m-%d}",
                **{f"version_{table}": version for table, version in tables.items()},
            }
        )
        scores = errors(recent["price"], predicted)
        mlflow.log_metrics({f"recent_{k}": v for k, v in scores.items()})
        yesterday = errors(recent["price"], recent["price_lag_1d"])
        mlflow.log_metric("recent_mae_same_hour_yesterday", yesterday["mae"])
        mlflow.log_dict(vars(config), "config.json")
        mlflow.log_dict({"features": columns}, "features.json")
        info = mlflow.pyfunc.log_model(
            name="model",
            python_model=PriceModel(vars(config), estimator),
            signature=infer_signature(recent[columns], predicted.to_numpy()),
            pip_requirements=[f"{p}=={installed(p)}" for p in PACKAGES],
        )
        champion = champion_version(name)
        if champion is None:
            decision = {"promote": True, "rules": {"first version": {"passed": True}}}
        else:
            old = load_model(name, champion.version)
            trained_until = MlflowClient().get_run(champion.run_id).data.params["train_last_day"]
            decision = decide(
                recent["price"],
                predicted,
                pd.Series(old.predict(recent[columns]), index=recent.index),
                fair=pd.Timestamp(trained_until) < first_recent_day,
                failed_checks=failed_checks,
            )
        mlflow.log_dict(decision, "promotion.json")
        mlflow.set_tag("promoted", str(decision["promote"]))
        registered = mlflow.register_model(info.model_uri, name)

    if decision["promote"]:
        MlflowClient().set_registered_model_alias(name, CHAMPION, registered.version)
    return {
        "run": run.info.run_id,
        "version": int(registered.version),
        "champion": int(champion_version(name).version),
        "recent mae": scores["mae"],
        "same hour yesterday": yesterday["mae"],
        **decision,
    }


def reproduce(name: str, load_data) -> dict:
    """Train the champion again from its run record alone, and compare it with the stored model.

    `load_data(version)` returns the features table as it was at that Delta version.
    """
    champion = champion_version(name)
    run = MlflowClient().get_run(champion.run_id)
    recorded = run.data.params
    config = Config(**mlflow.artifacts.load_dict(f"runs:/{champion.run_id}/config.json"))
    data = load_data(int(recorded["version_features_hourly"]))
    days = pd.Timestamp(recorded["recent_first_day"]), pd.Timestamp(recorded["recent_last_day"])
    rows, recent = split(data, config, *days)
    if len(rows) != int(recorded["train_rows"]):
        raise ValueError(f"{len(rows)} training rows, but the run recorded {recorded['train_rows']}")
    again = predict(config, fit(config, rows), recent)
    stored = load_model(name, champion.version).predict(recent[FEATURE_SETS[config.features]])
    result = {
        "version": int(champion.version),
        "table version": int(recorded["version_features_hourly"]),
        "training rows": len(rows),
        "recorded mae": run.data.metrics["recent_mae"],
        "mae again": errors(recent["price"], again)["mae"],
        "largest difference": float(np.abs(again.to_numpy() - stored).max()),
    }
    if result["largest difference"] > 1e-6:
        raise ValueError(f"the repeated model is different: {result}")
    return result


def log_results(results: Path, experiment_name: str) -> dict:
    """Copy the phase 4 results (made before MLflow was added) into MLflow. Running it twice adds nothing."""
    client, experiment = MlflowClient(), mlflow.get_experiment_by_name(experiment_name)
    validation = json.loads((results / "validation.json").read_text())
    final = json.loads((results / "final_test.json").read_text())
    entries = [("validation", c["config"], c) for c in validation["all candidates"]]
    entries.append(("final test", final["model"]["config"], final["model"]["scores"]["overall"]))
    known = {
        r.data.tags.get("mlflow.runName")
        for r in client.search_runs(
            [experiment.experiment_id], "tags.source = 'results folder'", max_results=1000
        )
    }
    added = 0
    for stage, config, scores in entries:
        run_name = f"{stage}: {Config(**config).name}"
        if run_name in known:
            continue
        run = client.create_run(
            experiment.experiment_id,
            run_name=run_name,
            tags={"source": "results folder", "stage": stage},
        )
        now = run.info.start_time
        client.log_batch(
            run.info.run_id,
            metrics=[
                Metric(f"{stage.replace(' ', '_')}_{k}", scores[k], now, 0) for k in ("mae", "rmse", "bias")
            ],
            params=[Param(k, str(v)) for k, v in flat(config).items()],
        )
        client.set_terminated(run.info.run_id)
        added += 1
    return {"runs added": added, "already there": len(entries) - added}
