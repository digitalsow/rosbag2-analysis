"""Position-derived motion. Never mix recording and measurement clocks."""
from dataclasses import dataclass

import numpy as np
import pandas as pd

from src.core.pipeline_result import OperationError
from src.core.recording_time import recording_timestamps

STEP_NS = 20_000_000
BREAK_NS = 100_000_000
WINDOW = 151
HEADER = ("header.stamp.sec", "header.stamp.nanosec")


@dataclass
class Motion:
    steps: pd.DataFrame
    samples: pd.DataFrame
    quality: dict


def header_ns(frame):
    # Both ROS components fit exactly in a double. Combine only as integers.
    components = []
    valid = np.ones(len(frame), dtype=bool)
    for name, lower, upper in zip(HEADER, (-(2**31), 0), (2**31, 10**9)):
        if name not in frame:
            raise OperationError("missing_columns", f"Incomplete GNSS header: missing {name}")
        values = pd.to_numeric(frame[name], errors="coerce").to_numpy(float, na_value=np.nan)
        ok = np.isfinite(values) & (values >= lower) & (values < upper) & (np.floor(values) == values)
        if pd.api.types.is_bool_dtype(frame[name]):
            ok[:] = False
        valid &= ok
        components.append(np.where(ok, values, 0).astype(np.int64))
    ns = components[0] * 10**9 + components[1]
    return ns, valid & (ns != 0)


def _distances(lat, lon):
    """Use the Berlin grid within zone 33N. Avoid projecting other voyages into Berlin."""
    from pyproj import Geod, Transformer

    if np.all((lat >= 0) & (lat <= 84) & (lon >= 12) & (lon < 18)):
        transform = Transformer.from_crs(4326, 32633, always_xy=True)
        x, y = transform.transform(lon, lat)
        return np.hypot(np.diff(x), np.diff(y)), "EPSG:32633"
    _, _, distance = Geod(ellps="WGS84").inv(lon[:-1], lat[:-1], lon[1:], lat[1:])
    return np.asarray(distance), "WGS84_geodesic"


def calculate_distances(latitudes, longitudes):
    return _distances(np.asarray(latitudes), np.asarray(longitudes))[0]


def hampel(stamps, speeds):
    """Centred running MAD approximation used in the original local experiment."""
    values = pd.Series(speeds, index=pd.to_datetime(stamps, unit="ns", utc=True))
    median = values.rolling("3s", center=True, min_periods=3).median()
    residual = (values - median).abs()
    mad = residual.rolling("3s", center=True, min_periods=3).median()
    return (residual > np.maximum(3 * 1.4826 * mad, 0.05)).to_numpy()


def smooth(values, window=WINDOW):
    """Fit speed and its derivative to the SAME unsmoothed, regular samples."""
    from scipy.signal import savgol_filter

    return (savgol_filter(values, window, 2),
            savgol_filter(values, window, 2, deriv=1, delta=STEP_NS / 1e9))


def _runs(indices, breaks):
    return np.split(indices, np.flatnonzero(breaks) + 1)


def _filtered_samples(times, speed, quality):
    # Anchor to the first speed timestamp. Do not extrapolate or move the grid
    # after a gap. Integer differences avoid cancellation on Unix timestamps.
    origin = times[0]
    for part in _runs(np.arange(len(times)), np.diff(times) >= BREAK_NS):
        start, stop = times[part[0]] - origin, times[part[-1]] - origin
        first = (start + STEP_NS - 1) // STEP_NS * STEP_NS
        count = (stop - first) // STEP_NS + 1
        if count < WINDOW:
            quality["short_segments"] += 1
            quality["unfiltered_intervals"] += len(part)
            continue
        grid = first + np.arange(count, dtype=np.int64) * STEP_NS
        interpolated = np.interp(grid, times[part] - origin, speed[part])
        velocity, acceleration = smooth(interpolated)
        yield pd.DataFrame(dict(timestamp=pd.to_datetime(origin + grid, unit="ns", utc=True),
                                interpolated_mps=interpolated, speed_mps=velocity,
                                acceleration_mps2=acceleration, dt_s=STEP_NS / 1e9))


def _native_samples(times, speed, durations):
    # No 50 Hz reconstruction from sparse, thinned or headerless positions.
    # An isolated sub-0.5 s pair cannot establish a reliable recording-time speed.
    if len(times) == 1 and durations[0] < 0.5:
        return
    acceleration = np.r_[np.nan, np.diff(speed) / (np.diff(times) / 1e9)]
    yield pd.DataFrame(dict(timestamp=pd.to_datetime(times, unit="ns", utc=True),
                            speed_mps=speed, acceleration_mps2=acceleration, dt_s=durations))


def derive_motion(frame):
    if not isinstance(frame, pd.DataFrame):
        raise OperationError("invalid_data", "GNSS data must be a DataFrame")
    if frame.empty and frame.attrs.get("position_error"):
        raise OperationError("no_valid_position", frame.attrs["position_error"])
    if not {"latitude", "longitude"}.issubset(frame):
        raise OperationError("missing_columns", "GNSS requires latitude and longitude")
    if len(frame) < 2:
        raise OperationError("insufficient_data", "GNSS distance needs at least two samples")
    lat, lon = (pd.to_numeric(frame[c], errors="coerce").to_numpy(float, na_value=np.nan)
                for c in ("latitude", "longitude"))
    bag = recording_timestamps(frame).dt.as_unit("ns")
    bag_ns = bag.to_numpy(dtype="datetime64[ns]").view("i8")
    recording = "bag_timestamp_ns" if "bag_timestamp_ns" in frame else "bag_timestamp"
    header = any(key in frame for key in HEADER)
    times, valid_times = header_ns(frame) if header else (bag_ns, bag.notna().to_numpy())
    valid_coords = (np.abs(lat) <= 90) & (np.abs(lon) <= 180)
    valid_fix = np.ones(len(frame), dtype=bool)
    status = next((name for name in ("status.status", "status") if name in frame), None)
    if status:
        valid_fix = pd.to_numeric(frame[status], errors="coerce").ge(0).fillna(False).to_numpy(bool)
    valid = valid_coords & valid_times & valid_fix
    indices = np.flatnonzero(valid)
    if len(indices) < 2:
        raise OperationError("insufficient_data", "GNSS needs at least two valid coordinate/time/fix samples")
    changes = np.diff(times[indices])
    duplicate = changes == 0
    if np.any(changes < 0) or (not header and duplicate.any()):
        raise OperationError("invalid_time_order", "GNSS time must be strictly increasing after header deduplication "
                             f"(source={'header' if header else recording}, "
                             f"equal={int(duplicate.sum())}, reversed={int((changes < 0).sum())})")
    retained = indices[np.r_[True, ~duplicate]]
    if len(retained) < 2:
        raise OperationError("insufficient_data", "GNSS needs at least two distinct timestamps")
    interval = np.diff(times[retained])
    # A bad fix always breaks a sequence, even if a duplicate followed it.
    rejected = np.cumsum(~valid)
    split = np.diff(rejected[retained]) > 0
    fetch = frame.attrs.get("gnss_fetch", {})
    period = float(np.median(interval[~split])) if not split.all() else None
    filtered = (header and fetch.get("sample_every", 1) == 1 and period is not None
                and 0.9 * STEP_NS <= period <= 1.1 * STEP_NS)
    if filtered:
        long_gap = interval >= BREAK_NS
    elif period is not None:
        long_gap = interval >= max(BREAK_NS, 5 * period)
    else:
        long_gap = np.zeros_like(split)
    split |= long_gap
    distance, crs = _distances(lat[retained], lon[retained])
    distance[split] = np.nan
    if split.all():
        raise OperationError("insufficient_data", "GNSS has no consecutive valid sample pair; gaps are not bridged")
    if not np.isfinite(distance[~split]).all():
        raise OperationError("invalid_data", "GNSS distances are not finite")
    repeated_position = (np.diff(lat[indices]) == 0) & (np.diff(lon[indices]) == 0)
    quality = dict(
        sample_count=len(frame), valid_samples=len(indices), rejected_samples=len(frame)-len(indices),
        rejected_coordinates=int((~valid_coords).sum()), rejected_times=int((~valid_times).sum()),
        rejected_fixes=int((~valid_fix).sum()), recording_time_source=recording,
        motion_time_source="header.stamp" if header else recording, distance_crs=crs,
        distance_scope="consecutive_valid_samples", duplicate_times=int(duplicate.sum()),
        duplicate_positions=int(repeated_position.sum()), conflicting_duplicates=int((duplicate & ~repeated_position).sum()),
        retained_samples=len(retained), median_period_ns=period, long_time_gaps=int(long_gap.sum()),
        method="hampel_savgol_50hz" if filtered else "native_intervals",
        short_segments=0, unfiltered_intervals=0, valid_segments=0, filter_breaks=0,
    )
    if fetch:
        quality["gnss_fetch"] = fetch
    if filtered:
        quality.update(hampel_window_s=3, hampel_threshold=3, hampel_floor_mps=0.05,
                       hampel_scale="rolling_median_absolute_residual", gap_limit_ns=BREAK_NS,
                       grid_step_ns=STEP_NS, savgol_window=WINDOW, savgol_order=2)
    steps = pd.DataFrame(dict(source_row=retained, timestamp=pd.to_datetime(times[retained], unit="ns", utc=True),
                              bag_timestamp=bag.iloc[retained].array, distance_m=np.r_[np.nan, distance],
                              speed_mps=np.r_[np.nan, distance / (interval / 1e9)], outlier=False))
    chunks = []
    for run in _runs(np.arange(len(retained)), split):
        if len(run) < 2:
            continue
        quality["valid_segments"] += 1
        rows = run[1:]
        t = times[retained[rows]]
        v = steps.speed_mps.to_numpy()[rows]
        if filtered:
            bad = hampel(t, v)
            steps.loc[rows[bad], "outlier"] = True
            quality["filter_breaks"] += int(np.sum(np.diff(t[~bad]) >= BREAK_NS))
            parts = _filtered_samples(t[~bad], v[~bad], quality) if not bad.all() else ()
        else:
            parts = _native_samples(t, v, interval[rows - 1] / 1e9)
        for block in parts:
            block["segment"] = len(chunks)
            chunks.append(block)
    quality["hampel_outliers"] = int(steps.outlier.sum())
    quality["partial_coverage"] = any(quality[key] for key in
        ("rejected_samples", "long_time_gaps", "filter_breaks", "short_segments", "conflicting_duplicates"))
    samples = (pd.concat(chunks, ignore_index=True) if chunks else
               pd.DataFrame(columns=["timestamp", "speed_mps", "acceleration_mps2", "dt_s", "segment"]))
    quality["output_segments"] = len(chunks)
    return Motion(steps, samples, quality)
