"""Check adjacent stern fix headers and payload fields in recording order."""

import argparse
import csv
import json
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd
from src.core.gnss_motion import header_ns

from scripts.paper import require_checks


def count_repetitions(frame, timestamps):
    """Count all adjacent repeats before any position or motion filtering."""
    recorded = frame["bag_timestamp_ns"].to_numpy("int64")
    if not np.array_equal(recorded, timestamps) or (np.diff(recorded) <= 0).any():
        raise ValueError("Stern recording times differ from the ordered topic index")
    header, valid = header_ns(frame)
    if not valid.all():
        raise ValueError("Expected complete, nonzero GNSS header times")
    delta = np.diff(header)
    repeated = np.flatnonzero(delta == 0)
    payload = frame.drop(columns=["bag_timestamp", "bag_timestamp_ns"])
    left = payload.iloc[repeated].reset_index(drop=True)
    right = payload.iloc[repeated + 1].reset_index(drop=True)
    same = left.eq(right).fillna(False) | (left.isna() & right.isna())
    return dict(
        reports=len(frame),
        fields=len(payload.columns),
        repeated=len(repeated),
        identical=int(same.all(axis=1).sum()),
        backwards=int((delta < 0).sum()),
    )


def audit(survey, early):
    rows = json.loads((survey / "survey.json").read_text(encoding="utf-8-sig"))["Fahrten"]["rows"]
    assert [row[0] for row in rows] == [f"B{i:02}" for i in range(1, 35)]
    for label, _, bag, *_ in rows:
        if label in {"B24", "B27", "B32"}:
            continue  # no stern stream, or no complete export in the paper
        if not bag or Path(bag).name != bag:
            raise ValueError("Expected a single recording name")
        source = survey / (bag + ".parquet")
        if not source.exists():
            source = early / source.name
        with ZipFile(survey / (bag + ".index.zip")) as archive:
            data = archive.read("gnss_heck__nav_sat_fix__index.parquet")
        index = pd.read_parquet(BytesIO(data), columns=["timestamp_ns"])
        counts = count_repetitions(pd.read_parquet(source), index.timestamp_ns.to_numpy())
        assert counts["fields"] == 14 and counts["identical"] == counts["repeated"], label
        yield dict(id=label, **counts)


def main():
    require_checks()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("survey", type=Path, help="Survey, topic indices and stern fix exports")
    parser.add_argument("early", type=Path, help="Directory with the remaining stern fix exports")
    parser.add_argument("output", type=Path, help="New CSV for the inventory check")
    args = parser.parse_args()
    rows = list(audit(args.survey, args.early))
    totals = {k: sum(row[k] for row in rows) for k in ("reports", "identical", "backwards")}
    assert totals == dict(reports=1446406, identical=19874, backwards=1)
    with args.output.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(totals)


if __name__ == "__main__":
    main()
