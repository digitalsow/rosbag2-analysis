"""Exact source time and explicit GNSS gaps, without changing received rows."""
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from src.core.calculations import run_gps_calculations, calculate_distances
from src.core.pipeline_result import OperationError
from src.core.recording_time import recording_timestamps
from src.core.rosbag_backend_client import RosbagBackendClient

BASE = 1_763_337_600_000_000_000


def sample():
    return pd.DataFrame(dict(latitude=[52, 52.00001, 52.00002, 52.00003, 52.00004],
        longitude=[13.] * 5, bag_timestamp_ns=pd.array([BASE + n for n in (1, 2, 3, 1_000_000_000, 2_000_000_000)], dtype="Int64"),
        bag_timestamp=["2025-11-17 00:00:00.000"] * 5))


def calculate(frame):
    return run_gps_calculations({}, NS(), NS(gnss_heck=NS(nav_sat_fix=frame)))


def test_gps_uses_exact_ns_even_with_identical_legacy_milliseconds():
    frame = sample()
    original = frame.copy(deep=True)
    scalars, vectors = calculate(frame)
    assert scalars["total_distance_meters"] > 0
    assert vectors.quality["recording_time_source"] == "bag_timestamp_ns"
    assert vectors.quality["rejected_samples"] == 0
    pd.testing.assert_frame_equal(frame, original)


def test_normalization_keeps_row_order_index_and_submicroseconds():
    frame = sample().iloc[[1, 0, 2]]
    source = frame.bag_timestamp_ns.copy()
    backend = object.__new__(RosbagBackendClient)
    root = NS(gnss=NS(fix=frame))
    backend.normalize_fetched_timestamps(root)
    assert frame.bag_timestamp.astype("int64").tolist() == source.tolist()
    assert frame.index.tolist() == [1, 0, 2]


@pytest.mark.parametrize("value", [float(BASE), True, str(2**63), 2**64 - 1])
def test_invalid_exact_ns_never_falls_back_to_legacy_display_time(value):
    frame = sample()
    frame["bag_timestamp_ns"] = [value] * len(frame)
    with pytest.raises(OperationError):
        recording_timestamps(frame)


@pytest.mark.parametrize("bad", ["coordinate", "fix"])
def test_invalid_gnss_samples_split_distance_and_derivatives(bad):
    frame = sample()
    frame["bag_timestamp_ns"] = [BASE + n * 1_000_000_000 for n in range(5)]
    frame["latitude"] = [52, 52.00001, 0, 53, 53.00001]
    if bad == "coordinate":
        frame.loc[2, "latitude"] = np.nan
    else:
        frame["status.status"] = [0, 0, -1, 0, 0]
    scalars, vectors = calculate(frame)
    expected = calculate_distances(np.array([52, 52.00001]), np.array([13, 13])).sum()
    expected += calculate_distances(np.array([53, 53.00001]), np.array([13, 13])).sum()
    assert scalars["total_distance_meters"] == pytest.approx(expected)
    assert vectors.quality["rejected_samples"] == 1 and vectors.quality["valid_segments"] == 2
    assert np.isnan(vectors.distances_nav_sat_fix[1:3]).all()
    assert scalars["avg_acceleration_mps2"] is None  # No derivative across the gap.
    assert len(vectors.velocities_nav_sat_fix) == 2


def test_true_duplicate_or_reversed_exact_times_remain_explicit_errors():
    for values, text in (([1, 1, 2, 3, 4], "equal=1"), ([2, 1, 3, 4, 5], "reversed=1")):
        frame = sample()
        frame["bag_timestamp_ns"] = [BASE + n for n in values]
        with pytest.raises(OperationError, match=text) as exc:
            calculate(frame)
        assert exc.value.code == "invalid_time_order"


def test_pipeline_reports_rejected_gnss_samples_as_partial():
    from tests.test_pipeline import PipelineTests
    # Existing application fixture supplies metadata and avoids network/UI.
    case = PipelineTests(methodName="test_short_gnss_series_has_unknown_metrics_and_no_fake_zero")
    case.setUp()
    try:
        frame = sample()
        frame["bag_timestamp_ns"] = [BASE + n * 1_000_000_000 for n in range(5)]
        frame["status.status"] = [0, 0, -1, 0, 0]
        case.cfg["aquisition"]["fetch_gps_data"] = True
        def factory(cfg):
            client = case.backend(cfg)
            client.get_pose_gnss_imu_data.return_value = NS(gnss_heck=NS(nav_sat_fix=frame))
            return client
        from src.core.pipeline import run_pipeline
        result = run_pipeline(case.cfg, client_factory=factory)
        step = result.get("calculations.gps")
        assert step.status == "partial" and step.quality["rejected_samples"] == 1
        assert result.exit_code == 3
    finally:
        case.doCleanups()
