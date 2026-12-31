"""Recompute GNSS motion for explicitly selected bags, without a network or GUI."""
from __future__ import annotations

import argparse
from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core.calculations import publish_motion
from src.core.gnss_motion import derive_motion


def cached_position(store, bag):
    """Read only the named position frame, not other sensors or bags."""
    path = json.dumps(["gps_data", "gnss_heck", "nav_sat_fix"])
    with closing(sqlite3.connect(store.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        rows = db.execute("SELECT payload FROM entries WHERE bag=? AND path=? AND kind='parquet'",
                          (bag, path)).fetchall()
    if len(rows) != 1:
        raise ValueError(f"{bag}: expected one cached gnss_heck.nav_sat_fix table")
    return pd.read_parquet(BytesIO(rows[0][0]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--store", type=Path, help="extracted_data_all.sqlite3")
    source.add_argument("--parquet-dir", type=Path, help="One <bag>.parquet file per stern NavSatFix stream")
    parser.add_argument("--bag", required=True, action="append", help="Exact bag name. Repeat to select more bags.")
    parser.add_argument("--figures", help="Bag name for the detailed 50 Hz study")
    parser.add_argument("--output", type=Path, required=True, help="New results directory")
    args = parser.parse_args()
    if args.figures and args.figures not in args.bag:
        parser.error("--figures must name a selected bag")
    if len(set(args.bag)) != len(args.bag) or any(
            not b or Path(b).name != b or b in (".", "..") or "/" in b or "\\" in b for b in args.bag):
        parser.error("Use unique bag basenames")
    out = args.output
    out.mkdir(parents=True, exist_ok=False)
    summary = []
    for bag in args.bag:
        frame = (cached_position(args.store, bag) if args.store else
                 pd.read_parquet(args.parquet_dir / (bag + ".parquet")))
        motion = derive_motion(frame)
        values, _ = publish_motion({}, SimpleNamespace(), motion)
        summary.append({"bag": bag, **values, **motion.quality})
        motion.samples.to_parquet(out / (bag + ".parquet"), index=False)
        if args.figures == bag:
            from src.plots.gnss_study import export_study
            export_study(frame, motion, out, bag)
    pd.DataFrame(summary).to_csv(out / "summary.csv", index=False)
    (out / "quality.json").write_text(json.dumps(summary, indent=2, allow_nan=False), encoding="utf-8")
    print(f"{len(summary)} GNSS series written to {out}")


if __name__ == "__main__":
    main()
