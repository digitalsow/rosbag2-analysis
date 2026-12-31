"""Compute GNSS motion and motor summaries while preserving legacy result keys."""
import logging

import numpy as np
import pandas as pd

from src.core.pipeline_result import OperationError
from src.core.workflow_contract import enabled
from src.core.gnss_motion import calculate_distances as calculate_distances, derive_motion

logger = logging.getLogger(__name__)


def reduce_minmax_simple(df, time_col, cols, target=1000):
    """Retain the extrema of each channel per time-ordered bucket."""
    df = df.sort_values(time_col)
    if len(df) <= target:
        return df

    bins = np.linspace(0, len(df), target + 1, dtype=int)
    extrema = set()
    for start, stop in zip(bins, bins[1:]):
        chunk = df.iloc[start:stop]
        for column in cols:
            extrema.add(chunk[column].idxmin())
            extrema.add(chunk[column].idxmax())

    return df.loc[list(extrema)].sort_values(time_col)


def run_calculations(cfg, calculated_scalars, calculated_vectors, extracted_data):
    calculations_cfg = cfg.get("aquisition", {})

    if enabled(calculations_cfg.get("fetch_gps_data", False)):
        calculated_scalars, calculated_vectors = run_gps_calculations(calculated_scalars, calculated_vectors, extracted_data.gps_data)
    if enabled(calculations_cfg.get("fetch_motors_data", False)):
        calculated_scalars, calculated_vectors = motor_main_func(
            calculated_scalars, calculated_vectors, extracted_data.motors_data)
    return calculated_scalars, calculated_vectors


def run_gps_calculations(calculated_scalars, calculated_vectors, gps_data):
    """Publish validated GNSS outputs. Inputs and row order remain unchanged."""
    try:
        frame = gps_data.gnss_heck.nav_sat_fix
    except AttributeError as error:
        raise OperationError("missing_data", "Missing gnss_heck.nav_sat_fix") from error
    motion = derive_motion(frame)
    return publish_motion(calculated_scalars, calculated_vectors, motion)


def publish_motion(calculated_scalars, calculated_vectors, motion):
    samples, quality = motion.samples, motion.quality
    velocity = samples.speed_mps.to_numpy(float)
    acceleration = samples.acceleration_mps2.dropna().to_numpy(float)
    distances = np.full(quality["sample_count"] - 1, np.nan)
    distances[motion.steps.source_row.to_numpy()[1:] - 1] = motion.steps.distance_m.to_numpy()[1:]

    scalars = {"total_distance_meters": float(np.nansum(distances))}
    for metric, values in (("velocity_mps", velocity), ("acceleration_mps2", acceleration)):
        if not np.isfinite(values).all():
            raise OperationError("invalid_data", "Derived GNSS metrics are not finite")
        for prefix, reduce in (("avg", np.mean), ("max", np.max), ("min", np.min)):
            scalars[f"{prefix}_{metric}"] = float(reduce(values)) if len(values) else None

    quality.update(velocity_sample_count=len(velocity), acceleration_sample_count=len(acceleration),
                   missing_metrics=[name for name, value in scalars.items() if value is None])
    calculated_scalars.update(scalars)
    calculated_vectors.gnss_motion = samples
    # Keep the original flags with their own time axis, separate from the resampled export.
    calculated_vectors.gnss_derivation = motion if quality["method"] == "hampel_savgol_50hz" else None
    calculated_vectors.velocities_nav_sat_fix = velocity
    calculated_vectors.distances_nav_sat_fix = distances
    calculated_vectors.velocities_timestamps_nav_sat_fix = samples.timestamp.to_numpy()
    calculated_vectors.dt_nav_sat_fix_velocities = samples.dt_s.to_numpy(float)
    calculated_vectors.accelerations_nav_sat_fix = acceleration
    calculated_vectors.accelerations_timestamps_nav_sat_fix = samples.loc[
        samples.acceleration_mps2.notna(), "timestamp"].to_numpy()
    calculated_vectors.quality = quality
    logger.info("GNSS method=%s time=%s rows=%d duplicate_times=%d rejected=%d outliers=%d speed_samples=%d",
                quality["method"], quality["motion_time_source"], quality["sample_count"], quality["duplicate_times"],
                quality["rejected_samples"], quality["hampel_outliers"], len(velocity))
    return calculated_scalars, calculated_vectors


def convert_bagtimestamp_to_datetime(bagtimestamp_series):
    return pd.to_datetime(bagtimestamp_series, errors="coerce", utc=True)


# Column order is part of the legacy vector and spreadsheet output.
MOTOR_POSITIONS = ("bb_heck", "sb_heck", "bb_bug", "sb_bug")
_MOTOR_SIGNALS = ("drehzahl", "ruderwinkel", "drehmoment", "strom", "spannung")


def _plot_motor_measurements(measurements):
    """Import the optional plotting dependency only for the desktop workflow."""
    import matplotlib.pyplot as plt

    timestamps = convert_bagtimestamp_to_datetime(measurements["bag_timestamp"])
    for panels in ((("drehzahl", "Drehzahl"), ("drehmoment", "Drehmoment")),
                   (("strom", "Stromstärke"), ("spannung", "Spannung"))):
        figure, axes = plt.subplots(2, 1, figsize=(14, 9))
        for axis, (signal, label) in zip(axes, panels):
            for position, color in zip(MOTOR_POSITIONS, "rbyk"):
                column = f"{signal}_{position}"
                axis.plot(timestamps, measurements[column], color=color, label=column)
            axis.set(xlabel="Zeit", ylabel=label, title=f"{label} über Zeit")
            axis.legend()
        figure.tight_layout()
    plt.show()

    voltage = measurements["spannung_bb_heck"]
    order = np.argsort(voltage)
    _, axis = plt.subplots()
    axis.plot(voltage.iloc[order], measurements["strom_bb_heck"].iloc[order])
    axis.set(xlabel="Spannung", ylabel="Stromstärke", title="Stromstärke über Spannung")
    plt.show()


def motor_main_func(calculated_scalars, calculated_vectors, motors_data):
    """Return one vector and three aggregate values per motor signal and position."""
    measurements = motors_data.antrieb.istwerte
    columns = [f"{signal}_{position}" for signal in _MOTOR_SIGNALS for position in MOTOR_POSITIONS]
    _plot_motor_measurements(measurements)
    for column in columns:
        values = measurements[column]
        calculated_scalars[f"{column}_min"] = values.min()
        calculated_scalars[f"{column}_max"] = values.max()
        calculated_scalars[f"{column}_mean"] = values.mean()
    logger.info("Motor summary: rows=%d channels=%d", len(measurements), len(columns))
    return calculated_scalars, measurements[columns]
