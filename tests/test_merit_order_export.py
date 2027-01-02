"""The merit-order export reads the Delta log without Spark. These tests build tiny Delta tables by hand."""

import importlib.util
import json
from datetime import datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

_spec = importlib.util.spec_from_file_location(
    "export_smard", Path(__file__).parents[1] / "analysis" / "merit_order" / "export_smard.py"
)
export = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(export)

HOUR = datetime(2020, 1, 1, 5)
PROTOCOL = {"protocol": {"minReaderVersion": 1, "minWriterVersion": 2}}
META = {"metaData": {"partitionColumns": [], "configuration": {}}}


def rows(series: list[str], values: list[float]) -> pa.Table:
    hours = pa.array([HOUR] * len(series), pa.timestamp("ns"))
    return pa.table({"series": series, "hour_start": hours, "value": values})


def delta_table(root: Path, commits: list[list[dict]], files: dict[str, pa.Table]) -> Path:
    log = root / "_delta_log"
    log.mkdir(parents=True)
    for name, table in files.items():
        pq.write_table(table, root / name)
    for version, actions in enumerate(commits):
        (log / f"{version:020d}.json").write_text("\n".join(json.dumps(a) for a in actions))
    return root


def test_follows_adds_and_removes(tmp_path):
    table = delta_table(
        tmp_path,
        [
            [PROTOCOL, META, {"add": {"path": "a.parquet"}}],
            [{"remove": {"path": "a.parquet"}}, {"add": {"path": "b.parquet"}}],
        ],
        {
            "a.parquet": rows(["price"], [10.0]),
            "b.parquet": rows(["price", "solar", "load"], [12.0, 5.0, 60.0]),
        },
    )
    assert export.active_files(table) == [table / "b.parquet"]
    [hour] = export.hourly_wide(table).to_pylist()
    assert hour["hour_start_utc"] == "2020-01-01T05:00:00Z"
    assert (hour["price"], hour["solar"]) == (12.0, 5.0)
    assert hour["wind_onshore"] is None  # a series with no value stays empty
    assert "load" not in hour  # only the series the study uses


@pytest.mark.parametrize(
    "problem",
    [
        {"metaData": {"partitionColumns": ["series"], "configuration": {}}},
        {"metaData": {"partitionColumns": [], "configuration": {"delta.columnMapping.mode": "name"}}},
        {"protocol": {"minReaderVersion": 3, "minWriterVersion": 7}},
        {"add": {"path": "a.parquet", "deletionVector": {"storageType": "u"}}},
    ],
)
def test_refuses_features_it_cannot_read(tmp_path, problem):
    table = delta_table(
        tmp_path,
        [[PROTOCOL, META, {"add": {"path": "a.parquet"}}, problem]],
        {"a.parquet": rows(["price"], [1.0])},
    )
    with pytest.raises(RuntimeError):
        export.active_files(table)


def test_refuses_a_checkpoint_or_a_missing_commit(tmp_path):
    table = delta_table(
        tmp_path / "t",
        [[PROTOCOL, META, {"add": {"path": "a.parquet"}}], [{"add": {"path": "b.parquet"}}]],
        {"a.parquet": rows(["price"], [1.0]), "b.parquet": rows(["solar"], [1.0])},
    )
    (table / "_delta_log" / f"{1:020d}.json").rename(table / "_delta_log" / f"{2:020d}.json")
    with pytest.raises(RuntimeError, match="missing"):
        export.active_files(table)
    (table / "_delta_log" / "_last_checkpoint").write_text("{}")
    with pytest.raises(RuntimeError, match="checkpoint"):
        export.active_files(table)


def test_refuses_two_values_for_one_hour(tmp_path):
    table = delta_table(
        tmp_path,
        [[PROTOCOL, META, {"add": {"path": "a.parquet"}}]],
        {"a.parquet": rows(["price", "price"], [1.0, 2.0])},
    )
    with pytest.raises(RuntimeError, match="more than one"):
        export.hourly_wide(table)
