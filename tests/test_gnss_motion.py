"""Only analytical fixtures. The measured-data comparison is a separate run."""
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest
from pyproj import Transformer

from src.core.calculations import run_gps_calculations
from src.core.gnss_motion import STEP_NS, derive_motion, hampel, smooth
from src.core.gnss_options import thin_positions
from src.core.pipeline_result import OperationError
from src.core.web_analysis import WebExporter
from src.plots.gnss_study import clock_diagnostics

BASE = 1_773_399_189_512_041_039


def course(n=501):
    index = np.arange(n, dtype=np.int64)
    ns = BASE + index * STEP_NS
    lon, lat = Transformer.from_crs(32633, 4326, always_xy=True).transform(
        380_000 + .04 * index, np.full(n, 5_820_000.))
    return pd.DataFrame({"header.stamp.sec": ns // 10**9, "header.stamp.nanosec": ns % 10**9,
                         "latitude": lat, "longitude": lon, "status.status": 2,
                         "bag_timestamp_ns": ns + 14_000_000})


def gps(frame):
    return NS(gnss_heck=NS(nav_sat_fix=frame))


def test_measurement_clock_survives_bag_jitter_and_true_duplicate(tmp_path):
    frame = course()
    frame.loc[10, "bag_timestamp_ns"] = frame.loc[9, "bag_timestamp_ns"]
    frame = pd.concat([frame.iloc[:18], frame.iloc[17:]], ignore_index=True)
    before = frame.copy()
    result, vectors = run_gps_calculations({}, NS(), gps(frame))
    pd.testing.assert_frame_equal(before, frame)
    q = vectors.quality
    assert q["duplicate_times"] == q["duplicate_positions"] == 1
    assert q["distance_crs"] == "EPSG:32633" and q["motion_time_source"] == "header.stamp"
    assert q["savgol_window"] == 151 and q["hampel_outliers"] == 0
    assert result["total_distance_meters"] == pytest.approx(20)
    assert np.isnan(vectors.distances_nav_sat_fix[17])
    np.testing.assert_allclose(vectors.velocities_nav_sat_fix, 2, atol=1e-6)
    np.testing.assert_allclose(vectors.accelerations_nav_sat_fix, 0, atol=1e-6)
    assert vectors.gnss_motion.timestamp.iloc[0].value == BASE + STEP_NS
    assert (vectors.gnss_motion.timestamp.diff().dropna() == pd.Timedelta(milliseconds=20)).all()
    WebExporter(tmp_path).tables(vectors, "calculated")
    exported = pd.read_csv(tmp_path / "tables/calculated-gnss_motion-00000.csv.gz")
    assert len(exported) == 500 and np.allclose(exported.speed_mps, 2)


def test_hampel_removes_impulses_not_standstill_and_interpolates_short_holes():
    ns = BASE + np.arange(400, dtype=np.int64) * STEP_NS
    speed = np.zeros(400)
    speed[51] = 4
    assert np.flatnonzero(hampel(ns, speed)).tolist() == [51]
    frame = course()
    frame.loc[200, "longitude"] += .001
    result = derive_motion(frame)
    assert result.steps.loc[result.steps.outlier, "source_row"].tolist() == [200, 201]
    np.testing.assert_allclose(result.samples.speed_mps, 2, atol=1e-6)
    assert not result.quality["partial_coverage"]


@pytest.mark.parametrize("kind", ["fix", "time", "missing", "outliers"])
def test_gaps_do_not_connect(kind):
    frame = course()
    if kind == "fix":
        frame.loc[244, "status.status"] = -1
    elif kind == "time":
        frame.loc[244, "header.stamp.nanosec"] = 10**9
    elif kind == "missing":
        frame = frame.drop(index=range(244, 249))
    else:
        frame.loc[244:249, "longitude"] += np.arange(1, 7) * .001
    result = derive_motion(frame)
    assert result.quality["partial_coverage"]
    assert result.samples.segment.nunique() == 2
    assert not (result.samples.timestamp.astype("int64") == BASE + STEP_NS * 244).any()
    if kind != "outliers":
        assert result.steps.distance_m.sum() < 20
    np.testing.assert_allclose(result.samples.speed_mps, 2, atol=1e-6)


@pytest.mark.parametrize("quantity,marked,count", [("velocity", 2, 498), ("acceleration", 3, 496)])
def test_motion_plots_show_raw_spikes_without_crossing_gaps(monkeypatch, quantity, marked, count):
    from src.core.run_plots import _plot_series
    from src.plots import over_time_plots as plots

    frame = course()
    frame.loc[200, "longitude"] += .001
    frame.loc[260, "status.status"] = -1
    _, vectors = run_gps_calculations({}, NS(), gps(frame))
    monkeypatch.setattr(plots.plt, "show", lambda: None)
    _plot_series(plots, {f"plot_gnss_{quantity}_over_time"}, None, vectors)
    fig = plots.plt.gcf()
    try:
        raw, fit = fig.axes
        ordinary, flagged = (points.get_offsets() for points in raw.collections)
        assert len(flagged) == marked and len(ordinary) + marked == count
        assert raw.get_ylim()[1] >= max(flagged[:, 1]) > 100
        assert fit.get_ylim()[1] < 5
        assert len([line for line in fit.lines if len(line.get_xdata()) > 2]) == 2
    finally:
        plots.plt.close(fig)


def test_native_plot_does_not_claim_hampel_filtering(monkeypatch):
    from src.core.run_plots import _plot_series
    from src.plots import over_time_plots as plots

    _, vectors = run_gps_calculations({}, NS(), gps(course().iloc[::5]))
    monkeypatch.setattr(plots.plt, "show", lambda: None)
    _plot_series(plots, {"plot_gnss_velocity_over_time"}, None, vectors)
    fig = plots.plt.gcf()
    try:
        assert len(fig.axes) == 1 and not fig.axes[0].collections
    finally:
        plots.plt.close(fig)


def test_incomplete_or_reversed_header_never_changes_clock():
    frame = course()
    with pytest.raises(OperationError, match="Incomplete GNSS"):
        derive_motion(frame.drop(columns=["header.stamp.sec"]))
    frame.loc[7, "header.stamp.nanosec"] -= 50_000_000
    with pytest.raises(OperationError, match="reversed=1"):
        derive_motion(frame)


def test_thinning_does_not_invent_50hz_or_hide_invalid_header():
    frame = course()
    frame.loc[53, "header.stamp.nanosec"] = -1
    root = thin_positions(gps(frame), {"mode": "positions", "sample_every": 5}, position_only=True)
    result = derive_motion(root.gnss_heck.nav_sat_fix)
    assert result.quality["rejected_times"] == 1
    assert result.quality["method"] == "native_intervals"
    assert result.samples.segment.nunique() == 2


def test_short_segment_has_no_made_up_speed():
    scalars, vec = run_gps_calculations({}, NS(), gps(course(150)))
    assert scalars["avg_velocity_mps"] is None and scalars["total_distance_meters"] > 0
    assert vec.quality["short_segments"] == 1


def test_quadratic_derivative_uses_velocity_input_once():
    t = np.arange(420) * .02
    values = .2 + .1*t + .04*t**2
    smooth_v, a = smooth(values)
    np.testing.assert_allclose(smooth_v, values, atol=1e-10)
    np.testing.assert_allclose(a, .1 + .08*t, atol=1e-10)


def test_legacy_millisecond_boundary_is_not_physical_jitter():
    frame = course()
    frame.loc[30, "bag_timestamp_ns"] += 1_000_000
    _, stats = clock_diagnostics(frame, derive_motion(frame))
    legacy = stats.set_index("clock").loc["bag_ms"]
    assert legacy.historical_count == 2 and legacy.strict_count == 0
