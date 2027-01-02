"""Export the hourly SMARD values that the merit-order study in R needs.

Reads the local silver table `observations_hourly` straight from its Delta files with pyarrow, so it
needs neither Spark nor Java. Writes one row per UTC hour to data/merit_order/smard_hourly.csv, which
stays local like all SMARD data.

Run after `make pipeline`:  python analysis/merit_order/export_smard.py
"""

import argparse
import json
from pathlib import Path
from urllib.parse import unquote

import pyarrow as pa
import pyarrow.csv as pcsv
import pyarrow.parquet as pq

TABLE = Path("data/lakehouse/warehouse/gridcast.db/observations_hourly")
OUT = Path("data/merit_order/smard_hourly.csv")
SERIES = (
    "price",
    "load_forecast",
    "wind_onshore",
    "wind_offshore",
    "solar",
    "wind_onshore_forecast",
    "wind_offshore_forecast",
    "solar_forecast",
)


def active_files(table: Path) -> list[Path]:
    """Replay the Delta log: every data file that was added and not removed since.

    Supports only plain tables (reader version 1, no partitions, no checkpoint), which is what the local
    pipeline writes. Anything else stops with an error instead of returning wrong rows.
    """
    log = table / "_delta_log"
    if (log / "_last_checkpoint").exists() or any(log.glob("*.checkpoint*.parquet")):
        raise RuntimeError(f"{table} has a Delta checkpoint; read it with Spark instead")
    commits = sorted(log.glob("[0-9]*.json"), key=lambda p: int(p.stem))
    if [int(p.stem) for p in commits] != list(range(len(commits))) or not commits:
        raise RuntimeError(f"{table}: Delta commits are missing")
    files: dict[str, None] = {}
    for commit in commits:
        for line in commit.read_text().splitlines():
            action = json.loads(line)
            if "protocol" in action and action["protocol"].get("minReaderVersion", 1) > 1:
                raise RuntimeError(f"{table} needs a newer Delta reader")
            if "metaData" in action:
                meta = action["metaData"]
                mapping = meta.get("configuration", {}).get("delta.columnMapping.mode", "none")
                if meta.get("partitionColumns") or mapping != "none":
                    raise RuntimeError(f"{table} is partitioned or renames columns")
            if "add" in action:
                if action["add"].get("deletionVector"):
                    raise RuntimeError(f"{table} uses deletion vectors")
                files[unquote(action["add"]["path"])] = None
            if "remove" in action:
                files.pop(unquote(action["remove"]["path"]), None)
    return [table / path for path in files]


def hourly_wide(table: Path) -> pa.Table:
    """One row per UTC hour and one column per series; an incomplete hour stays empty."""
    rows = pa.concat_tables(
        pq.read_table(path, columns=["series", "hour_start", "value"]) for path in active_files(table)
    ).to_pandas()
    rows = rows[rows["series"].isin(SERIES)]
    if rows.duplicated(["series", "hour_start"]).any():
        raise RuntimeError("silver has more than one value for a series and hour")
    wide = rows.pivot(index="hour_start", columns="series", values="value").reindex(columns=list(SERIES))
    wide.index = wide.index.strftime("%Y-%m-%dT%H:%M:%SZ")
    return pa.Table.from_pandas(wide.rename_axis("hour_start_utc").reset_index(), preserve_index=False)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--table", type=Path, default=TABLE)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    wide = hourly_wide(args.table)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    pcsv.write_csv(wide, args.out)
    hours = wide["hour_start_utc"]
    print(f"{wide.num_rows} hours, {hours[0]} to {hours[-1]}, written to {args.out}")


if __name__ == "__main__":
    main()
