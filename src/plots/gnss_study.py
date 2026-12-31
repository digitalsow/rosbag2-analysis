"""Diagnostic figures for one continuous stern NavSatFix recording."""
import numpy as np
import pandas as pd

from src.core.gnss_motion import WINDOW, calculate_distances, smooth
from src.core.recording_time import recording_timestamps


def clock_diagnostics(frame, motion):
    """Replicate the historical datetime-to-ms path only for the comparison."""
    from src.core.gnss_motion import header_ns
    stamps, _ = header_ns(frame)
    bag = recording_timestamps(frame).dt.as_unit("ns").astype("int64").to_numpy()
    # Previously rounded to microseconds before formatting truncated milliseconds.
    legacy = pd.to_datetime(bag, unit="ns", utc=True).round("us").floor("ms").asi8
    dist = calculate_distances(frame.latitude.to_numpy(float), frame.longitude.to_numpy(float))
    data = pd.DataFrame(dict(header=pd.to_datetime(stamps, unit="ns", utc=True),
                             bag_ns=bag, distance_m=np.r_[np.nan, dist]))
    rows = []
    for name, times in (("bag_ms", legacy), ("bag_exact", bag), ("header", stamps)):
        ns = np.diff(times)
        delta = ns / 1e9
        data[f"dt_{name}_s"] = np.r_[np.nan, delta]
        # The old pandas float comparison includes some exact 1 ms boundaries.
        rows.append(dict(clock=name, pairs=len(ns), duplicates=int(sum(ns == 0)),
                         min_s=delta.min(), median_s=np.median(delta), max_s=delta.max(),
                         historical_count=int(sum(abs(delta - np.median(delta)) > .001)),
                         strict_count=int(sum(abs(ns - np.median(ns)) > 1_000_000))))
    data["raw_mps"] = data.distance_m / data.dt_bag_ms_s.where(data.dt_bag_ms_s > 0)
    data["retained"] = data.index.isin(motion.steps.source_row)
    return data, pd.DataFrame(rows)


def export_study(frame, motion, out, bag):
    import matplotlib.dates as mdates
    from matplotlib.figure import Figure

    samples, steps = motion.samples, motion.steps
    if (motion.quality["method"] != "hampel_savgol_50hz" or motion.quality["rejected_samples"]
            or samples.empty or not recording_timestamps(frame).notna().all()):
        raise ValueError("Detailed figures require a valid 50 Hz NavSatFix stream with both clocks")
    data, stats = clock_diagnostics(frame, motion)
    data.to_csv(out / "original.csv", index_label="source_row")
    stats.to_csv(out / "timing.csv", index=False)
    # Independent sensitivity check of the textbook definition in the thesis:
    # each residual in a window uses that window's single median. No floor.
    comparison = steps.copy()
    speed = steps.set_index("timestamp").speed_mps
    window = speed.rolling("3s", center=True, min_periods=3)
    mad = window.apply(lambda x: np.nanmedian(np.abs(x - np.nanmedian(x))), raw=True)
    comparison["outlier_single_median"] = ((speed - window.median()).abs() > 3 * 1.4826 * mad).to_numpy()
    comparison.to_csv(out / "steps.csv", index=False)
    blue, teal, amber, ink = "#5577b0", "#007f78", "#c86020", "#152d49"
    windows = (25, 51, 301, WINDOW)
    names = {25: "25 · 0,50 s", 51: "51 · 1,02 s", 301: "301 · 6,02 s", WINDOW: "151 · 3,02 s"}
    colors = {25: "#9cb6cf", 51: amber, WINDOW: ink, 301: teal}

    def panel(title, count, height):
        fig = Figure(figsize=(12, height), layout="constrained")
        axes = fig.subplots(count, 1, squeeze=False)[:, 0]
        fig.suptitle(title, x=.01, ha="left", fontsize=17, weight="bold", color=ink)
        for ax in axes:
            ax.spines[["top", "right", "left"]].set_visible(False)
            ax.spines["bottom"].set_color("#b5c5d0")
            ax.tick_params(length=0, pad=5, labelsize=9, colors=ink)
            ax.grid(axis="y", color="#dbe4ed", linewidth=.7)
            ax.set_axisbelow(True)
            ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M:%S", tz="UTC"))
            ax.set_ylabel("v  [m/s]", color=ink)
        axes[-1].set_xlabel(f"UTC     /     {bag}     /     GNSS Heck", color=ink, labelpad=12)
        return fig, axes

    def save(fig, name):
        fig.savefig(out / (name + ".png"), dpi=160)
        fig.savefig(out / (name + ".pdf"))
        fig.clear()

    def subtitle(ax, text):
        ax.set_title(text, loc="left", fontsize=11, color=ink, pad=8)

    fig, axes = panel("Vom Bag-Zeitstempel zur gefilterten Geschwindigkeit", 3, 9)
    subtitle(axes[0], "06    Rohwerte mit historischer Bag-Zeit in Millisekunden")
    axes[0].plot(data.header, data.raw_mps, lw=.8, color=blue)
    subtitle(axes[1], "07    Header-Zeit nach Entfernung doppelter Nachrichten")
    axes[1].plot(steps.timestamp, steps.speed_mps, lw=.85, color=blue)
    axes[1].scatter(steps.timestamp[steps.outlier], steps.speed_mps[steps.outlier],
                    color=amber, s=6, label="Hampel-Ausreißer", zorder=3)
    axes[1].legend(frameon=False, loc="upper right")
    subtitle(axes[2], "08    Verbleibende Geschwindigkeiten vor der Interpolation")
    keep = ~steps.outlier
    axes[2].scatter(steps.timestamp[keep], steps.speed_mps[keep], s=1.6, color=teal)
    for ax in axes:
        ax.set_xlim(data.header.iloc[0], data.header.iloc[-1])
    save(fig, "06-08_bereinigung")

    curves = samples[["timestamp", "segment", "interpolated_mps"]].copy()
    for window in windows:
        for _, block in samples.groupby("segment"):
            if len(block) < window:
                continue
            v, a = smooth(block.interpolated_mps.to_numpy(), window)
            curves.loc[block.index, f"v_{window}"] = v
            curves.loc[block.index, f"a_{window}"] = a
    curves.to_csv(out / "windows.csv", index=False)
    fig, axes = panel("Wie stark glättet das Zeitfenster?", 3, 9)
    subtitle(axes[0], "09    Geschwindigkeit im gesamten Manöver")
    subtitle(axes[1], "         Detail der ersten acht Sekunden")
    subtitle(axes[2], "10    Beschleunigung aus der ersten Ableitung des lokalen Polynoms")
    for window in windows:
        if f"v_{window}" not in curves:
            continue
        for index, (_, block) in enumerate(curves.groupby("segment")):
            for j, ax in enumerate(axes):
                field = "a" if j == 2 else "v"
                ax.plot(block.timestamp, block[f"{field}_{window}"], color=colors[window],
                        lw=1.8 if window == WINDOW else 1, label=names[window] if index == 0 else None)
    axes[0].legend(frameon=False, ncol=2, loc="lower center", fontsize=9)
    axes[1].set_xlim(data.header.iloc[0], data.header.iloc[0] + pd.Timedelta(seconds=8))
    detail = curves.loc[curves.timestamp <= data.header.iloc[0] + pd.Timedelta(seconds=8)]
    if not detail.empty:
        detail_values = detail.filter(regex="^v_")
        axes[1].set_ylim(detail_values.min().min() - .08, detail_values.max().max() + .08)
    axes[2].set_ylabel("a  [m/s²]")
    save(fig, "09-10_fenster")

    fig, axes = panel("Geschwindigkeit und Beschleunigung am Heck", 2, 6.8)
    subtitle(axes[0], "11    Vergleich im Bereich 0 bis 10 m/s  ·  vollständige Spitzen in Abbildung 06")
    axes[0].plot(data.header, data.raw_mps, lw=.85, color="#a6bfd8", label="Rohwerte")
    subtitle(axes[1], "         Beschleunigung entlang der Bahn")
    axes[1].axhline(0, lw=.8, color="#8295a9")
    for index, (_, block) in enumerate(samples.groupby("segment")):
        axes[0].plot(block.timestamp, block.speed_mps, lw=2, color=ink,
                     label="Aufbereitet · 151 Punkte" if index == 0 else None)
        axes[1].plot(block.timestamp, block.acceleration_mps2, lw=1.7, color=teal)
    axes[0].set_ylim(0, 10)
    axes[0].legend(frameon=False, loc="upper right")
    axes[1].set_ylabel("a  [m/s²]")
    for ax in axes:
        ax.set_xlim(data.header.iloc[0], data.header.iloc[-1])
    save(fig, "11_vergleich")
