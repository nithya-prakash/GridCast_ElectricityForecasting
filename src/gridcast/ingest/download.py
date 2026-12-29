"""Incremental SMARD download.

Each run asks SMARD which weeks exist and fetches only
  - weeks we have never downloaded, and
  - recent weeks, because SMARD fills in and corrects them later.
Weeks whose values changed are saved as original JSON and packed into one batch file for the lakehouse.

data/raw/<series>/<week>_<time>.json   original SMARD files, one per version
data/batches/<batch_id>.jsonl.gz       new and changed files of one run, plus where and when we got them
data/batches/<batch_id>.manifest.json  counts to check the tables against
data/state.json                        what we already have
"""

import argparse
import gzip
import hashlib
import json
import math
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from gridcast.ingest.smard import SmardClient, parse_week, week_url
from gridcast.series import HISTORY_START_MS, REGION, RESOLUTION, SERIES

WEEK_MS = 7 * 24 * 3600 * 1000
RECHECK_WEEKS = 5


def weeks_to_fetch(index: list[int], known: set[int], now_ms: int, full: bool = False) -> list[int]:
    """New weeks plus recent ones; with full=True, every week since the start of the history."""
    recent = now_ms - RECHECK_WEEKS * WEEK_MS
    return [w for w in index if w >= HISTORY_START_MS and (full or w not in known or w >= recent)]


def hash_values(series: list[list]) -> str:
    """Hash the values only: SMARD can rewrite a file with a new creation time but the same values."""
    return hashlib.sha256(json.dumps(series).encode()).hexdigest()


def coverage(series: list[list]) -> dict:
    filled = [ts for ts, value in series if value is not None]
    return {
        "slots": len(series),
        "missing": len(series) - len(filled),
        "first_value_ms": min(filled, default=None),
        "last_value_ms": max(filled, default=None),
    }


def build_manifest(batch_id: str, records: list[dict]) -> dict:
    """Per-series counts, taken straight from the files, that the tables must match later."""
    totals: dict[str, dict] = {}
    for record in records:
        t = totals.setdefault(record["series"], {"files": 0, "slots": 0, "values": 0, "sums": []})
        values = [value for _, value in parse_week(record["body"])]
        filled = [value for value in values if value is not None]
        t["files"] += 1
        t["slots"] += len(values)
        t["values"] += len(filled)
        t["sums"].extend(filled)
    for t in totals.values():
        t["sum"] = round(math.fsum(t.pop("sums")), 2)
    return {"batch_id": batch_id, "series": totals}


def write_atomic(path: Path, content: bytes) -> None:
    """Write to a temporary name first, so an interrupted run never leaves a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(content)
    os.replace(tmp, path)


def run(
    client, data_dir: Path, now: datetime | None = None, full: bool = False, batches: Path | None = None
) -> dict:
    now, batches = now or datetime.now(UTC), batches or data_dir / "batches"
    now_ms = int(now.timestamp() * 1000)
    state_path = data_dir / "state.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {}

    tasks = []
    for s in SERIES:
        known = {int(key.split("/")[1]) for key in state if key.startswith(f"{s.name}/")}
        tasks += [(s, week) for week in weeks_to_fetch(client.fetch_index(s.smard_id), known, now_ms, full)]

    def fetch(task):
        s, week = task
        try:
            body = client.fetch_week(s.smard_id, week)
            return s, week, body, parse_week(body), None
        except Exception as error:  # one bad file must not lose the rest of the run
            return s, week, None, None, f"{s.name} {week}: {error!r}"

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(fetch, tasks))

    stamp = now.strftime("%Y%m%dT%H%M%S%fZ")
    batch_id = f"batch_{stamp}"
    records, failures = [], []
    for s, week, body, series, error in results:
        if error:
            failures.append(error)
            continue
        key, digest = f"{s.name}/{week}", hash_values(series)
        if state.get(key, {}).get("sha256") == digest:
            continue
        write_atomic(data_dir / "raw" / s.name / f"{week}_{stamp}.json", body.encode("utf-8"))
        records.append(
            {
                "batch_id": batch_id,
                "series": s.name,
                "smard_id": s.smard_id,
                "region": REGION,
                "resolution": RESOLUTION,
                "week_start_ms": week,
                "source_url": week_url(s.smard_id, week),
                "downloaded_at": now.isoformat(),
                "body": body,
            }
        )
        state[key] = {"sha256": digest, "downloaded_at": now.isoformat(), **coverage(series)}

    if records:
        lines = "".join(json.dumps(r) + "\n" for r in records)
        manifest = json.dumps(build_manifest(batch_id, records), indent=2)
        write_atomic(batches / f"{batch_id}.manifest.json", manifest.encode())
        write_atomic(batches / f"{batch_id}.jsonl.gz", gzip.compress(lines.encode("utf-8")))
        # State goes last: if the run dies before this line, the next run simply fetches again.
        write_atomic(state_path, json.dumps(state, indent=1).encode())

    return {
        "batch_id": batch_id if records else None,
        "checked": len(tasks),
        "saved": len(records),
        "unchanged": len(tasks) - len(records) - len(failures),
        "failures": failures,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Download new and changed SMARD weeks")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--batches", type=Path, help="folder for batch files; default: DATA_DIR/batches")
    parser.add_argument("--full", action="store_true", help="re-check every week, not only recent ones")
    args = parser.parse_args()
    summary = run(SmardClient(), args.data_dir, full=args.full, batches=args.batches)
    print(json.dumps(summary, indent=2))
    if summary["failures"]:
        raise SystemExit("some files failed; the next run fetches them again")


if __name__ == "__main__":
    main()
