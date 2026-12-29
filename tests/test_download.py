import gzip
import json
from datetime import UTC, datetime, timedelta

import pytest
from conftest import ms

from gridcast.ingest.download import run, weeks_to_fetch
from gridcast.ingest.smard import parse_week

NOW = datetime(2026, 3, 20, tzinfo=UTC)
OLD, RECENT = ms(2025, 6, 1, 22), ms(2026, 3, 15, 23)


def read_batch(data_dir, batch_id):
    return [json.loads(x) for x in gzip.open(data_dir / "batches" / f"{batch_id}.jsonl.gz", "rt")]


def test_first_run_saves_everything_and_keeps_the_original_text(smard, tmp_path):
    smard.put(4169, OLD, [1.5, -20.0, None, 4.0])
    smard.put(410, OLD, [10, 11, 12, 13])
    summary = run(smard, tmp_path, NOW)
    assert (summary["saved"], summary["failures"]) == (2, [])
    bodies = {r["series"]: r["body"] for r in read_batch(tmp_path, summary["batch_id"])}
    assert bodies["price"] == smard.files[4169][OLD]
    assert next((tmp_path / "raw" / "price").iterdir()).read_text() == smard.files[4169][OLD]
    manifest = json.loads((tmp_path / "batches" / f"{summary['batch_id']}.manifest.json").read_text())
    assert manifest["series"]["price"] == {"files": 1, "slots": 4, "values": 3, "sum": -14.5}
    state = json.loads((tmp_path / "state.json").read_text())
    assert state[f"price/{OLD}"]["missing"] == 1


def test_second_run_skips_old_weeks_and_writes_no_batch(smard, tmp_path):
    smard.put(4169, OLD, [1, 2, 3, 4])
    smard.put(4169, RECENT, [5, 6, 7, 8])
    run(smard, tmp_path, NOW)
    smard.requests.clear()
    smard.put(4169, RECENT, [5, 6, 7, 8], created=2)  # rewritten file, same values
    summary = run(smard, tmp_path, NOW + timedelta(hours=1))
    assert smard.requests == [(4169, RECENT)]
    assert summary["batch_id"] is None and summary["unchanged"] == 1
    assert len(list((tmp_path / "batches").glob("*.jsonl.gz"))) == 1


def test_a_changed_week_is_saved_as_a_new_version(smard, tmp_path):
    smard.put(4169, RECENT, [5, None, None, None])
    run(smard, tmp_path, NOW)
    smard.put(4169, RECENT, [5, 6, 7, 8])
    assert run(smard, tmp_path, NOW + timedelta(hours=1))["saved"] == 1
    assert len(list((tmp_path / "raw" / "price").iterdir())) == 2


def test_batches_can_go_to_another_folder(smard, tmp_path):
    smard.put(4169, RECENT, [1, 2, 3, 4])
    batch = run(smard, tmp_path / "source", NOW, batches=tmp_path / "landing")["batch_id"]
    assert (tmp_path / "landing" / f"{batch}.jsonl.gz").exists()
    assert (tmp_path / "source" / "state.json").exists()


def test_one_failed_file_is_reported_and_fetched_again_next_time(smard, tmp_path):
    smard.put(4169, OLD, [1, 2, 3, 4])
    smard.put(410, OLD, [1, 2, 3, 4])
    smard.broken.add((410, OLD))
    summary = run(smard, tmp_path, NOW)
    assert summary["saved"] == 1 and "load" in summary["failures"][0]
    smard.broken.clear()
    assert run(smard, tmp_path, NOW + timedelta(hours=1))["saved"] == 1


def test_weeks_before_the_history_start_are_ignored():
    before, now_ms = ms(2017, 1, 1, 23), ms(2026, 3, 20)
    assert weeks_to_fetch([before, OLD, RECENT], {OLD}, now_ms) == [RECENT]
    assert weeks_to_fetch([before, OLD, RECENT], {OLD}, now_ms, full=True) == [OLD, RECENT]


@pytest.mark.parametrize("body", ["{}", '{"series": []}', '{"series": [[1]]}', "<html>"])
def test_unusable_files_are_rejected(body):
    with pytest.raises(ValueError):
        parse_week(body)
