"""Display recorded sensor channels and derived motion against their own time axes."""
import logging

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import pandas as pd

from src.core.calculations import MOTOR_POSITIONS, reduce_minmax_simple

logger = logging.getLogger(__name__)

_ORIENTATION = tuple(f"orientation.{axis}" for axis in "xyzw")
_IMU_FIELDS = _ORIENTATION + tuple(
    f"{quantity}.{axis}" for quantity in ("angular_velocity", "linear_acceleration") for axis in "xyz"
)


def _by_recording_time(data):
    frame = data.copy()
    frame["bag_timestamp"] = pd.to_datetime(frame["bag_timestamp"], errors="coerce")
    return frame.sort_values("bag_timestamp")


def _show_series(title, legend_columns=2):
    plt.xlabel("Zeit")
    plt.ylabel("Wert")
    plt.title(title)
    plt.legend(ncol=legend_columns, fontsize=9)
    plt.grid(True)
    plt.tight_layout()
    plt.show()


def _plot_channels(data, columns, title):
    frame = _by_recording_time(data)
    plt.figure(figsize=(14, 6))
    for column in columns:
        plt.plot(frame["bag_timestamp"], frame[column], label=column, linewidth=1)
    _show_series(title)


def plot_gps_pose_over_time(GPS_data):
    _plot_channels(GPS_data.gnss_heck.pose, _ORIENTATION, "Pose-Daten über der Zeit -- GNSS HECK")


def plot_gps_pose_over_time_bug_vs_heck(GPS_data, target=1000):
    """
    Compare the available bow and stern pose channels after downsampling.
    """
    plt.figure(figsize=(14, 6))
    for sensor, label in (("gnss_heck", "Heck"), ("gnss_bug", "Bug")):
        if not hasattr(GPS_data, sensor):
            logger.warning("No pose data available for %s", sensor)
            continue
        frame = _by_recording_time(getattr(GPS_data, sensor).pose)
        if len(frame) > target:
            frame = reduce_minmax_simple(frame, time_col="bag_timestamp", cols=_ORIENTATION, target=target)
        for column in _ORIENTATION:
            plt.plot(frame["bag_timestamp"], frame[column], label=f" {label} {column}", linewidth=1)
    _show_series("Pose-Daten über der Zeit -- GNSS BUG vs. HECK")


def plot_nav_sat_fix_over_time(GPS_data):
    columns = ("status.status", "status.service", "latitude", "longitude", "altitude", "position_covariance_type")
    _plot_channels(GPS_data.gnss_heck.nav_sat_fix, columns, "GNSS /gnss_heck/nav_sat_fix über der Zeit")


def plot_twist_over_time(GPS_data):
    columns = [f"{quantity}.{axis}" for quantity in ("linear", "angular") for axis in "xyz"]
    _plot_channels(GPS_data.gnss_heck.twist, columns, "GNSS /gnss_heck/twist über der Zeit")


def plot_imu_over_time(GPS_data):
    _plot_channels(GPS_data.gnss_heck.imu, _IMU_FIELDS, "GNSS /gnss_heck/imu über der Zeit")


def plot_imu_raw_over_time(GPS_data):
    _plot_channels(GPS_data.gnss_heck.imu_raw, _IMU_FIELDS, "GNSS /gnss_heck/imu_raw über der Zeit")


def plot_imu_and_imu_raw_over_time(GPS_data):
    """Match colors per quantity, retaining each sensor stream's recording times."""
    imu = _by_recording_time(GPS_data.gnss_heck.imu)
    raw = _by_recording_time(GPS_data.gnss_heck.imu_raw)
    plt.figure(figsize=(14, 6))
    for column in _IMU_FIELDS:
        line, = plt.plot(imu["bag_timestamp"], imu[column], label=f"imu  {column}", linewidth=1.2, linestyle="-")
        plt.plot(raw["bag_timestamp"], raw[column], label=f"raw  {column}", linewidth=1.2,
                 linestyle="--", color=line.get_color(), alpha=0.85)
    _show_series("GNSS IMU vs IMU_RAW über der Zeit (gleiche Farbe = gleiche Größe)")


def plot_magnetic_field_over_time(GPS_data):
    columns = [f"magnetic_field.{axis}" for axis in "xyz"]
    _plot_channels(GPS_data.gnss_heck.magnetic_field, columns, "GNSS /gnss_heck/magnetic_field über der Zeit")


def plot_barometric_pressure_over_time(GPS_data):
    _plot_channels(GPS_data.gnss_heck.barometric_pressure, ("fluid_pressure", "variance"),
                   "GNSS /gnss_heck/barometric_pressure über der Zeit")


def plot_filter_status_over_time(GPS_data):
    """Only level is scalar. The values array cannot be plotted as a single channel."""
    _plot_channels(GPS_data.gnss_heck.filter_status, ("level",), "GNSS /gnss_heck/filter_status über der Zeit")


def plot_temperature_over_time(GPS_data):
    _plot_channels(GPS_data.gnss_heck.temperature, ("temperature", "variance"),
                   "GNSS /gnss_heck/temperature über der Zeit")


def plot_anemometer_data_over_time(Anemometer_data):
    columns = ("wind_speed", "wind_direction_sensor_north", "sonic_temperature", "compass")
    _plot_channels(Anemometer_data.hd52_3d.data, columns, "Anemometer-Rohdaten über der Zeit")


def plot_motor_over_time_propulsion_and_steering(motors_data):
    """Compare measured and commanded signals on their separate recording clocks."""
    sources = {}
    for name, label in (("istwerte", "IST"), ("sollwerte", "SOLL")):
        if hasattr(motors_data.antrieb, name):
            sources[label] = _by_recording_time(getattr(motors_data.antrieb, name))
        else:
            logger.warning("No %s motor data available for plotting.", label)

    plt.figure(figsize=(18, 8))
    for signal in ("drehzahl", "ruderwinkel"):
        for label, frame in sources.items():
            for position in MOTOR_POSITIONS:
                column = f"{signal}_{position}"
                plt.plot(frame["bag_timestamp"], frame[column], label=f"{label} {column}",
                         linestyle="--" if label == "SOLL" else "-", linewidth=1)
    if "SOLL" in sources:
        commands = sources["SOLL"]
        for lever in ("bb_schub", "sb_schub", "bb_ruder", "sb_ruder"):
            column = f"fahrhebel_{lever}"
            plt.plot(commands["bag_timestamp"], commands[column], label=f"SOLL {column}", linestyle="--", linewidth=1)
    _show_series("Motoren über der Zeit – Ist- und Sollwerte", legend_columns=3)


def plot_motor_over_time_powerconsumption(motors_data):
    """Show the recorded electrical channels and torque without inferring power."""
    measurements = _by_recording_time(motors_data.antrieb.istwerte)
    plt.figure(figsize=(18, 8))
    for signal in ("drehmoment", "strom", "spannung"):
        for position in MOTOR_POSITIONS:
            column = f"{signal}_{position}"
            plt.plot(measurements["bag_timestamp"], measurements[column], label=column, linewidth=1)
    _show_series("Drehmoment, Strom und Spannung über der Zeit", legend_columns=3)


def _plot_raw_motion(axis, steps, acceleration):
    speed = steps.speed_mps
    rejected = steps.outlier
    if acceleration:
        # Segment starts have NaN speed. Differencing keeps both sides of each gap open.
        values = speed.diff() / steps.timestamp.diff().dt.total_seconds()
        rejected = rejected | rejected.shift(fill_value=False)
        ordinary, flagged = "Rohdifferenz Δv/Δt", "Differenz mit Hampel-Ausreißer"
    else:
        values = speed
        ordinary, flagged = "Rohgeschwindigkeit", "Hampel-Ausreißer"
    valid = values.notna()
    normal, marked = valid & ~rejected, valid & rejected
    axis.scatter(steps.timestamp[normal], values[normal], s=9, linewidths=0,
                 color="#496B9B", alpha=.65, label=ordinary)
    axis.scatter(steps.timestamp[marked], values[marked], s=26, marker="x", linewidths=1.2,
                 color="#C64D0B", label=f"{flagged} ({marked.sum()})")
    axis.legend(loc="lower left", bbox_to_anchor=(0, 1), ncols=2, frameon=False, borderaxespad=0)


def _plot_motion(timestamps, values, segments, label, unit, clock, steps):
    data = pd.DataFrame(dict(time=pd.to_datetime(timestamps, utc=True), value=values,
                             segment=segments if segments is not None else 0))
    acceleration = unit == "m/s²"
    if steps is None:
        fig, axis = plt.subplots(figsize=(12, 4.5), layout="constrained")
    else:
        # Independent y scales keep the fit legible even with very large spikes.
        fig, (raw, axis) = plt.subplots(2, sharex=True, figsize=(12, 7), layout="constrained")
        _plot_raw_motion(raw, steps, acceleration)
        axis.set_title("Savitzky-Golay · " + ("erste Ableitung" if acceleration else "geglättete Geschwindigkeit"),
                       loc="left", fontsize=11, color="#00786B")
    for _, block in data.groupby("segment", sort=False):
        axis.plot(block.time, block.value, color="#00786B", linewidth=1.6,
                  marker="." if len(block) == 1 else None)
    for panel in fig.axes:
        if acceleration:
            panel.axhline(0, color="#627388", linewidth=0.8, zorder=0)
        panel.set_ylabel(f"{label} [{unit}]")
        panel.grid(alpha=.22)
        panel.set_axisbelow(True)
    fig.suptitle(f"GNSS · {label}", fontweight="bold")
    axis.set_xlabel("Header-Zeit (UTC)" if clock == "header.stamp" else "Aufnahmezeit (UTC)")
    axis.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M:%S", tz="UTC"))
    plt.show()


def plot_gnss_velocity_over_time(vel_timestamps, velocities, segments=None, clock=None, *, steps=None):
    _plot_motion(vel_timestamps, velocities, segments, "Geschwindigkeit", "m/s", clock, steps)


def plot_gnss_acceleration_over_time(acc_timestamps, accelerations, segments=None, clock=None, *, steps=None):
    _plot_motion(acc_timestamps, accelerations, segments, "Beschleunigung", "m/s²", clock, steps)
