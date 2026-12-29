"""Training, registering and repeating a model with a throwaway local MLflow. Needs no Spark."""

import json

import mlflow
import pytest
from test_models import make_data

from gridcast.mlops import registry
from gridcast.models.forecast import Config

NAME = "gridcast.price_model"
CHOICE = {"config": vars(Config("boosting", "1y", "vs_week", {"max_iter": 20}))}
TABLES = {"features_hourly": 7, "observations_hourly": 3}


@pytest.fixture
def tracking(tmp_path):
    registry.connect("gridcast", str(tmp_path / "mlflow"))
    yield
    mlflow.set_tracking_uri(None)
    mlflow.set_registry_uri(None)


def test_train_register_reproduce_and_refuse(tracking):
    data = make_data("2025-02-28")
    first = registry.train(data, CHOICE, NAME, TABLES, 0)
    assert (first["version"], first["champion"], first["promote"]) == (1, 1, True)
    run = mlflow.get_run(first["run"]).data
    assert run.params["version_features_hourly"] == "7"
    assert (run.params["train_last_day"], run.params["recent_first_day"]) == ("2025-01-31", "2025-02-01")

    again = registry.reproduce(NAME, lambda version: {7: data}[version])
    assert again["largest difference"] < 1e-6 and again["mae again"] == again["recorded mae"]

    # The same model on the same data is not better, so the champion stays.
    second = registry.train(data, CHOICE, NAME, TABLES, 0)
    assert (second["version"], second["champion"], second["promote"]) == (2, 1, False)

    # Different data must not pass as "reproduced".
    changed = data.assign(price=data["price"] + data["hour"])
    with pytest.raises(ValueError, match="different"):
        registry.reproduce(NAME, lambda version: changed)

    # A champion that has already seen the comparison days would have an unfair advantage.
    older = registry.train(data[data["market_day"] <= "2025-02-10"], CHOICE, NAME, TABLES, 0)
    assert not older["rules"]["fair comparison"]["passed"] and older["champion"] == 1


def test_no_training_on_bad_data_or_without_a_chosen_model(tracking):
    data = make_data("2025-02-28")
    with pytest.raises(ValueError, match="failed critical checks"):
        registry.train(data, CHOICE, NAME, TABLES, 2)
    with pytest.raises(ValueError, match="no model was selected"):
        registry.train(data, {"config": None}, NAME, TABLES, 0)
    assert registry.champion_version(NAME) is None


def test_phase_4_results_are_logged_once(tracking, tmp_path):
    config = CHOICE["config"]
    scores = {"mae": 5.0, "rmse": 7.0, "bias": 0.1}
    (tmp_path / "validation.json").write_text(json.dumps({"all candidates": [{"config": config, **scores}]}))
    (tmp_path / "final_test.json").write_text(
        json.dumps({"model": {"config": config, "scores": {"overall": scores}}})
    )
    assert registry.log_results(tmp_path, "gridcast") == {"runs added": 2, "already there": 0}
    assert registry.log_results(tmp_path, "gridcast") == {"runs added": 0, "already there": 2}
