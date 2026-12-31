"""Read the trial inventory directly. Do not write to the workbook."""

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path

import openpyxl

from scripts.paper import require_checks


def main():
    require_checks()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workbook", type=Path, help="Paper survey workbook, read only")
    parser.add_argument("repetitions", type=Path, help="Stern repeat counts by recording")
    parser.add_argument("output", type=Path, help="New study output directory")
    args = parser.parse_args()
    book, src, root = args.workbook, args.repetitions, args.output
    root.mkdir(parents=True, exist_ok=False)
    sha = lambda: hashlib.sha256(book.read_bytes()).hexdigest()
    original = sha()
    wb = openpyxl.load_workbook(book, read_only=True, data_only=True)

    def tab(name):
        return [
            tuple(row)
            for row in wb[name].iter_rows(min_row=6, values_only=True)
            if len(row) > 1 and row[1] is not None
        ]

    year = tab("Jahresbilanz")[:8]
    bags = tab("Fahrten")[:34]
    route = tab("Routen")[:34]
    frames = tab("Frames")
    coverage = tab("Abdeckung")
    topics = tab("Topics")
    times = tab("Zeitvergleich")
    sensors = tab("Sensoren")
    d = lambda x: {i[1]: i for i in x}
    values = year[7]
    assert values[1] == "Gesamt"
    for i in [2, 3, 4, 5, 6, 7, 8, 9, 10, 11]:
        assert math.isclose(sum(row[i] or 0 for row in year[:7]), values[i], rel_tol=1e-8)
    assert len(bags) == 34 and sum(b[7] for b in bags) == 47
    assert sum(b[9] for b in bags) == 70894861
    assert sum(b[8] is not None for b in bags) == 32
    assert sum(b[15] == "Fehler" for b in bags) == 26
    assert sum(b[3] or 0 for b in route) == 1446406
    assert sum(b[5] or 0 for b in route) == 4255
    assert sum(b[5] or 0 for b in times) == 19874 and sum(b[4] or 0 for b in times) == 0
    assert sum(b[7] or 0 for b in times) == 1
    p = next(r for r in topics if r[1] == "B33" and r[2] == "/gnss_heck/nav_sat_fix")
    assert p[4] == p[5] == 19062
    lidar = [
        r
        for r in frames
        if r[1] == "B29" and r[2].startswith("/lidar_") and r[2].endswith("/points_raw")
    ]
    assert len(lidar) == 5 and all(l[5] == "resolved" for l in lidar)
    for r in coverage:
        if r[1] in ("Antrieb Ist", "Antrieb Soll", "Wind", "Bild achtern"):
            j = next(
                idx
                for idx, k in enumerate(
                    next(wb["Sensoren"].iter_rows(min_row=5, max_row=5, values_only=True))
                )
                if k == r[1]
            )
            assert r[2] == sum(bool(b[j]) for b in sensors)
    assert sum(l[4] for l in lidar) == sum(d(sensors)["B29"][8:13])
    with src.open(encoding="utf-8-sig") as f:
        gn = list(csv.DictReader(f))
    assert len(gn) == 31 and sum(int(i["identical"]) for i in gn) == 19874
    # Check directory metadata against the individual MCAP files and GNSS tracks.
    files = tab("Dateien")
    assert len(files) == 47
    from datetime import datetime

    def stamp(s):
        # Match datetime's microsecond resolution on Python 3.10 and 3.12.
        # Used only for directory durations, never for a message reference.
        text = s.removeprefix("UTC ")
        whole, dot, fraction = text.partition(".")
        if dot:
            if not fraction.isdecimal() or len(fraction) > 9:
                raise ValueError(f"Invalid UTC fraction: {s}")
            text = whole + "." + fraction[:6].ljust(6, "0")
        return datetime.fromisoformat(text)

    chosen = ["B06", "B22", "B26", "B28", "B29", "B33", "B34"]
    details = {}
    for name, bag in d(bags).items():
        traj = d(route)[name]
        parts = [q for q in files if q[1] == name]
        assert len(parts) == bag[7] and bag[3] == traj[2]
        if bag[8] is not None:
            assert math.isclose(sum(q[3] for q in parts) / 1e9, bag[8])
        if traj[11] is not None:
            assert math.isclose(traj[11] / 1000, bag[18])
        if name not in chosen:
            continue
        intervals = sorted((stamp(q[7]), stamp(q[8])) for q in parts)
        assert all(x[1] <= y[0] for x, y in zip(intervals, intervals[1:]))
        span = (intervals[-1][1] - intervals[0][0]).total_seconds() / 60
        mins = sum(q[9] for q in parts) / 60
        assert abs(bag[6] - span) < 0.02, (name, span, bag[6])
        assert abs(mins - sum((e - s).total_seconds() for s, e in intervals) / 60) < 1e-5
        details[name] = dict(
            date=bag[2].date().isoformat(),
            files=len(parts),
            elapsed_min=bag[6],
            file_spans_min=mins,
            gap_min=max(0.0, bag[6] - mins),
            gb=bag[8],
            topics=bag[10],
            track_m=traj[11],
            gb_per_elapsed_min=bag[8] / bag[6],
        )
    assert list(details) == chosen
    assert sum(t[11] is not None for t in route) == values[10] == 31
    assert math.isclose(sum(t[11] or 0 for t in route) / 1000, values[11])
    assert math.isclose(sum(t[6] for t in bags) / 60, values[4])
    assert math.isclose(sum(t[8] or 0 for t in bags), values[6])
    assert max(bags, key=lambda row: row[8] or 0)[1] == "B34"
    stats = {
        "b29_track_percent": 100 * details["B29"]["track_m"] / (values[11] * 1000),
        "b34_b29_volume_ratio": details["B34"]["gb"] / details["B29"]["gb"],
        "b34_b29_per_min_ratio": details["B34"]["gb_per_elapsed_min"]
        / details["B29"]["gb_per_elapsed_min"],
        "sum_raw_km": sum(r[10] or 0 for r in route) / 1000,
    }
    obj = {
        "trials": details,
        "comparisons": stats,
        "workbook_sha256": original,
        "annual": dict(
            zip(
                [
                    "dirs",
                    "files",
                    "hours",
                    "messages",
                    "gb",
                    "checked",
                    "duplicate_R",
                    "duplicate_H",
                    "routes",
                    "km",
                ],
                values[2:12],
            )
        ),
        "B29_lidar": {f[3]: f[4] for f in lidar},
        "scans": sum(r[4] for r in lidar),
        "B33": dict(count=p[4], span=p[14], endgap=p[16]),
        "B26": dict(zip(("raw", "one_hz", "diag"), d(route)["B26"][10:13])),
        "coverage": {
            c[1]: list(c[2:5])
            for c in coverage
            if c[1]
            in (
                "Antrieb Ist",
                "Antrieb Soll",
                "Wind",
                "Bild achtern",
                "Bild rechts",
                "LiDAR achtern",
                "LiDAR vorn",
                "Heck GNSS",
            )
        },
        "cases": {
            name: [d(bags)[name][6], d(bags)[name][9], d(route)[name][3], d(route)[name][11]]
            for name in ["B06", "B26", "B29", "B33"]
        },
    }
    wb.close()
    assert original == sha()
    (root / "inventory.json").write_text(
        json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf8"
    )
    print(details, stats)


if __name__ == "__main__":
    main()
