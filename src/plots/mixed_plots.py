"""Match pose and wind records on recording time before plotting."""
import pandas as pd
import matplotlib.pyplot as plt
from src.core.calculations import reduce_minmax_simple
from src.core.recording_time import recording_timestamps
from src.core.pipeline_result import OperationError
import numpy as np


def plot_pose_w_over_anemometer_compass(
    GPS_data,
    Anemometer_data,
    target: int = 1000,
    tolerance: str | None = None,
):
    """
    Plot GPS pose orientation.w over Anemometer compass value.
    Timestamp pairing uses nearest-neighbour (no interpolation) via merge_asof.

    Steps:
    1) Extract time series
    2) Optional reduce_for_plot on each (if > target points)
    3) merge_asof(nearest) to assign compass to each GPS timestamp
    4) Plot w vs compass (paired points)

    Parameters
    ----------
    GPS_data : object
        Expected to have GPS_data.gnss_heck.pose DataFrame with columns:
        - bag_timestamp
        - orientation.w
    Anemometer_data : object
        Expected to have Anemometer_data.hd52_3d.data DataFrame with columns:
        - bag_timestamp
        - compass
    target : int
        Downsampling target applied to each time series before pairing.
    tolerance : str | None
        Optional pandas timedelta string, e.g. "200ms" or "1s".
        If set, pairs beyond this gap are dropped (remain NaN and then removed).
    """
    gps = GPS_data.gnss_heck.pose.copy()
    wind = Anemometer_data.hd52_3d.data.copy()

    # timestamps
    gps["bag_timestamp"] = recording_timestamps(gps)
    wind["bag_timestamp"] = recording_timestamps(wind)
    for frame, column in ((gps,'orientation.w'),(wind,'compass')):
        if column not in frame:
            raise OperationError('missing_columns', 'Comparison requires '+column)
        frame[column] = pd.to_numeric(frame[column], errors='coerce')
        frame.loc[~np.isfinite(frame[column]), column] = np.nan
    gps = gps.dropna(subset=["bag_timestamp"]).sort_values("bag_timestamp")
    wind = wind.dropna(subset=["bag_timestamp"]).sort_values("bag_timestamp")

    # optional reduction (speeds up merge and plot)
    if len(gps) > target:
        gps = reduce_minmax_simple(gps, time_col="bag_timestamp", cols=["orientation.w"], target=target)
    if len(wind) > target:
        wind = reduce_minmax_simple(wind, time_col="bag_timestamp", cols=["compass"], target=target)

    # nearest-neighbour matching in time
    tol = pd.to_timedelta(tolerance) if tolerance is not None else None
    merged = pd.merge_asof(
        gps,
        wind,
        on="bag_timestamp",
        direction="nearest",
        tolerance=tol,
    )

    merged = merged.dropna(subset=["orientation.w", "compass"])
    if merged.empty:
        raise RuntimeError(
            "No matched samples between GPS and Anemometer after nearest-neighbour pairing."
            + (f" (tolerance={tolerance})" if tolerance else "")
        )

    # Plot: orientation.w over compass
    figure = plt.figure(figsize=(10, 6))
    plt.scatter(
        merged["compass"],
        merged["orientation.w"],
        s=5,
        alpha=0.4
    )
    plt.xlabel("Anemometer compass")
    plt.ylabel("GPS orientation.w")
    plt.title("GPS orientation.w über Anemometer compass (nearest-neighbour pairing)")
    plt.grid(True)
    plt.tight_layout()
    plt.show()
    return figure
