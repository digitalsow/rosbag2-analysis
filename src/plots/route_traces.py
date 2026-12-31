"""Shared map trace selection for the main client and the model-ship add-on."""
from dataclasses import dataclass

import pandas as pd


@dataclass
class TraceSpec:
    name: str
    df: pd.DataFrame
    kind: str
    mode: str = "lines"
    x_col: str | None = None
    y_col: str | None = None
    max_points: int = 8000


_ODOMETRY_LABELS = {
    "kiss": "KISS odometry (xy→latlon)",
    "odom_local": "odometry/local (xy→latlon)",
    "odom_gps_heck": "odometry/gps_heck (xy→latlon)",
    "odom_global": "odometry/global (xy→latlon)",
}


def route_traces(gnss_fix, filtered, odometry, columns, settings, *, clean, downsample, project):
    """Keep the original trace order, with the caller's filtering and anchoring rules."""
    gnss_limit = int(settings.get("gnss_max_points", 8000))
    traces = [TraceSpec("GNSS fix (NavSatFix)", downsample(gnss_fix, gnss_limit),
                        "latlon", max_points=gnss_limit)]
    if isinstance(filtered, pd.DataFrame) and not filtered.empty and {"latitude", "longitude"} <= set(filtered):
        traces.append(TraceSpec("gps/filtered_heck (lat/lon)", downsample(clean(filtered), gnss_limit), "latlon"))

    for name, label in _ODOMETRY_LABELS.items():
        frame = odometry.get(name)
        if not isinstance(frame, pd.DataFrame) or frame.empty:
            continue
        limit = int(settings.get("odom_max_points", 8000))
        if {"latitude", "longitude"} <= set(frame):
            geographic = downsample(clean(frame), limit)
        else:
            mapping = columns.get(name, {})
            geographic = project(
                frame, gnss_fix,
                x_col=mapping.get("x", "pose.pose.position.x"),
                y_col=mapping.get("y", "pose.pose.position.y"),
                max_points=limit,
            )
        if not geographic.empty:
            traces.append(TraceSpec(label, geographic, "latlon"))
    return traces
