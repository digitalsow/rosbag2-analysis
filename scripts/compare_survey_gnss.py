"""Offline consistency checks for the Boris Kluge survey and optional Studio windows."""
import argparse
from collections import defaultdict
import json
from pathlib import Path

import numpy as np
import pandas as pd

from scripts.fetch_survey import select
from src.core.survey_inputs import STERN, catalog_counts
from src.core.survey_consistency import (
    TOLERANCES_MS, associate, displacement, match_index, position_pairs, timestamps,
    velocity_comparison,
)
from src.core.survey_studio import Window, channel_index, read_window, survey_fixes


def clock_summary(pairs, fix_index, twist_index):
    dest, lag = match_index(fix_index, twist_index) if twist_index is not None else (None, None)
    for group, part in pairs.groupby("group"):
        j = part.row.to_numpy()
        known = part.s0_m.notna() & part.s1_m.notna()
        row = dict(group=group, n=len(part), rec_below_10ms=int((part.r_ms < 10).sum()),
                   distance_median_m=part.d_m.median(), known_scale=int(known.sum()),
                   scale_decreased=int((part.s1_m < part.s0_m).sum()) if known.any() else None)
        if dest is not None:
            ok = (dest[j-1] >= 0) & (dest[j] > dest[j-1])
            gap = np.maximum(abs(lag[j-1]), abs(lag[j]))
            for tol in TOLERANCES_MS:
                row[f"index_{tol}ms"] = int((ok & (gap <= tol * 1e6)).sum())
        yield row


def window_tables(window, studio, manifest, fix, fix_ix, pairs, indices, tables):
    inside = window.mask(timestamps(fix_ix))
    j = pairs.row.to_numpy()
    focus = pairs.loc[inside[j-1] & inside[j]]
    for topic, index in indices.items():
        tab = None if index is None else read_window(studio, manifest, window, topic, index)
        n = None if index is None else int(window.mask(timestamps(index)).sum())
        status = "missing index" if index is None else "no local table"
        if tab is not None:
            status = "complete" if len(tab) == n else "prefix"
        state = dict(bag=window.bag, window=window.name, topic=topic, expected=n, status=status,
                     messages=None if tab is None else len(tab), pairs=len(focus))
        tables["channels"].append(state)
        if tab is None:
            continue
        matched = associate(focus, fix_ix, index, tab)
        selected = matched.loc[matched.lag_max_ms <= 2].copy()
        state["matched"] = len(selected)
        if topic != "twist":
            # Summarize levels only. Do not copy free-form messages into public exports.
            for field in ("level", "message"):
                start = tab[field].to_numpy()[selected["first"]]
                stop = tab[field].to_numpy()[selected["last"]]
                state[field + "_changes"] = int((start != stop).sum())
            continue
        compared = velocity_comparison(matched, tab)
        en = tab[["linear.y", "linear.x"]].to_numpy(float)
        state["max_speed"] = np.linalg.norm(en, axis=1).max()
        delta = np.linalg.norm(np.diff(en, axis=0), axis=1)
        if len(delta):
            gaps = np.diff(tab.bag_timestamp_ns.to_numpy())
            splits = index.split.iloc[tab.index].to_numpy()
            valid = (gaps > 0) & (gaps < 100_000_000) & (splits[1:] == splits[:-1])
            if valid.any():
                k = int(np.argmax(np.where(valid, delta, -1))) + 1
                state.update(max_change=delta[k-1], change_row=int(tab.index[k]))
                if len(focus):
                    peak = int(focus.loc[focus.vh.idxmax(), "row"])
                    if splits[k] == fix_ix.split.iat[peak]:
                        state["change_minus_peak_ms"] = (
                            int(tab.bag_timestamp_ns.iat[k]) - int(fix_ix.timestamp_ns.iat[peak])) / 1e6
        for group, part in focus.groupby("group"):
            for tol in TOLERANCES_MS:
                a = compared.loc[(compared.group == group) & (compared.lag_max_ms <= tol)]
                tables["sensitivity"].append(dict(
                    bag=window.bag, window=window.name, group=group, tolerance_ms=tol,
                    available=len(part), n=len(a), device_ge10=int((a.v_device >= 10).sum()) if len(a) else None,
                    max_device=a.v_device.max(), median_device=a.v_device.median(),
                    median_h=a.vh.median(), median_vector_difference=a.error_EN.median()))
        subset = compared.loc[compared.lag_max_ms <= 2].copy()
        tables["comparison"].extend(subset.assign(bag=window.bag, window=window.name)
                                    .drop(columns=["first", "last"]).to_dict("records"))
        alignment = match_index(fix_ix, index)
        for group, cases in subset.loc[subset.group != "keine"].groupby("group"):
            metric = "vr" if group == "R" else "vh"
            anchor = int(cases.loc[cases[metric].idxmax(), "row"])
            for steps in (1, 5, 25, 50, 100, 250):
                result = displacement(fix, fix_ix, tab, index, anchor, steps, alignment=alignment)
                row = dict(bag=window.bag, window=window.name, group=group, anchor=anchor,
                           nsteps=steps, valid=result is not None)
                if result is not None:
                    span = focus.loc[focus.row.between(result["row0"] + 1, result["row1"])]
                    row.update(result, both=int((span.group == "beide").sum()))
                tables["displacements"].append(row)


def analyse(work, archive=None, studio=None, manifest=None, windows=(), year=2026):
    bags = select(json.loads((work / "metadata.json").read_bytes()), year)
    records = {f"B{i:02d}": item for i, item in enumerate(bags.items(), 1)}
    if not records:
        raise ValueError(f"No Boris Kluge recordings in {year}")
    if len({w.name for w in windows}) != len(windows) or any(w.bag not in records for w in windows):
        raise ValueError("Duplicate window name or unknown bag")
    if windows and (studio is None or manifest is None):
        raise ValueError("Windows require --studio and --manifest")
    inventory = pd.read_csv(manifest, dtype={"window": str, "sha256": str}) if windows else None
    tables = defaultdict(list)
    for label, (name, (key, meta)) in records.items():
        counts, _ = catalog_counts(meta)
        source = work / (name + ".index.zip")
        state = dict(bag=label, name=name, reports=counts.get(STERN))
        tables["recordings"].append(state)
        if not counts.get(STERN):
            state["status"] = "no stern positions"
            continue
        if not source.exists():
            state["status"] = "missing index"
            continue
        fix = survey_fixes(work, archive, name, meta)
        if fix is None:
            state["status"] = "missing positions"
            continue
        fix_ix = channel_index(source, key, meta, STERN, counts[STERN])
        pairs = position_pairs(fix, fix_ix)
        chosen = [w for w in windows if w.bag == label]
        indices = {}
        for topic in (("twist", "filter_status", "system_status") if chosen else ("twist",)):
            path = "/gnss_heck/" + topic
            indices[topic] = channel_index(source, key, meta, path, counts[path]) if counts.get(path) else None
        state.update(status="ok", pairs=len(pairs), twist_index=indices["twist"] is not None)
        for group in clock_summary(pairs, fix_ix, indices["twist"]):
            tables["groups"].append(dict(bag=label, **group))
        peaks = pairs.loc[pairs.group != "keine"].assign(bag=label)
        tables["peaks"].extend(peaks.to_dict("records"))
        for window in chosen:
            window_tables(window, studio, inventory, fix, fix_ix, pairs, indices, tables)
    return {name: pd.DataFrame(items) for name, items in tables.items() if items}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, help="Local survey directory with metadata and topic indices")
    parser.add_argument("output", type=Path, help="New private result directory")
    parser.add_argument("--archive", type=Path, help="Optional fix archive with manifest.json")
    parser.add_argument("--year", type=int, default=2026)
    parser.add_argument("--studio", type=Path, help="Local folder with per-window Studio subdirectories")
    parser.add_argument("--manifest", type=Path, help="Ordered window,topic,bytes,sha256 CSV")
    parser.add_argument("--window", nargs=4, action="append", default=[],
                        metavar=("NAME", "BAG", "START", "STOP"), help="ISO with offset or - - for a full bag")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new output directory")
    windows = [Window.parse(*w) for w in args.window]
    results = analyse(args.work, args.archive, args.studio, args.manifest, windows, args.year)
    args.output.mkdir(parents=True, exist_ok=False)
    for name, frame in results.items():
        frame.to_csv(args.output / (name + ".csv"), index=False, float_format="%.12g")
        print(name, len(frame))


if __name__ == "__main__":
    main()
