"""Small independent examples for the two different study clocks."""

import pandas as pd
import pytest

from scripts.paper.overlay import pairs
from scripts.paper.repetitions import count_repetitions


def test_repeated_headers_compare_every_payload_field_in_recording_order():
    frame = pd.DataFrame(
        {
            "bag_timestamp_ns": [11, 12, 13, 14],
            "bag_timestamp": list("abcd"),
            "header.stamp.sec": [1, 1, 1, 1],
            "header.stamp.nanosec": [2, 2, 2, 1],
            "latitude": [1, 1, 2, 2],
            "altitude": [None, None, None, 4],
        }
    )
    assert count_repetitions(frame, [11, 12, 13, 14]) == dict(
        reports=4, fields=4, repeated=2, identical=1, backwards=1
    )
    with pytest.raises(ValueError, match="topic index"):
        count_repetitions(frame, [11, 12, 14, 13])


def frame(ns, directory="test"):
    return {
        "reference": {"directory": directory},
        "metadata": {"header_timestamp_ns": str(1788952200000000000 + ns)},
    }


def test_header_pair_is_mutual_and_includes_exact_25_ms():
    images = [frame(0), frame(100_000_000)]
    scans = [("a", frame(25_000_000)), ("b", frame(74_999_999)), ("c", frame(76_000_000))]
    assert [name for name, *_ in pairs(images, scans)] == ["a", "c"]
    assert list(pairs(images[:1], [("late", frame(25_000_001))])) == []
    assert list(pairs(images[:1], [("far", frame(3)), ("near", frame(1))]))[0][0] == "near"
    with pytest.raises(ValueError, match="directories"):
        list(pairs(images, [("x", frame(0, "other"))]))


def test_projection_keeps_only_visible_finite_points_without_real_calibration():
    import numpy as np
    from src.core.lidar_camera_projection import LidarCameraProjection

    profile = dict(
        image_size=[16, 16],
        intrinsics=[[8, 0, 8], [0, 8, 8], [0, 0, 1]],
        distortion=[0] * 5,
        lidar_to_camera=np.eye(4),
        max_points=10,
        point_radius=1,
        color_distance_m=60,
        calibration="synthetic",
    )
    pixels = np.zeros((16, 16, 3), np.uint8)
    points = [[0, 0, 2], [0, 0, -1], [100, 0, 1], [np.nan, 0, 1]]
    rendered, counts = LidarCameraProjection(profile).render(pixels, points)
    assert counts["input_points"] == 4 and counts["finite_points"] == 3
    assert counts["projected_points"] == 1
    assert rendered[8, 8].any() and not pixels.any()


def test_camera_size_probe_checks_the_exact_reference_and_step():
    from unittest.mock import Mock
    import numpy as np
    from scripts.paper.camera_samples import measure

    ref = dict(
        directory="/fixture",
        split="a.mcap",
        topic="/aft/camera/image_raw",
        timestamp_ns=1788952200000000001,
        timestamp_ordinal=0,
    )
    meta = dict(
        reference=dict(ref, message_id=None),
        directory=ref["directory"],
        topic=ref["topic"],
        recording_timestamp_ns=ref["timestamp_ns"],
        search_diff_ms=0,
        step=6,
        width=2,
        height=2,
        ros_type="sensor_msgs/msg/Image",
        encoding="rgb8",
    )
    client = Mock()
    client._fetch_npz.return_value = (np.zeros(12, np.uint8), meta)
    result = measure(client, "B34", 10, 0.1, ref)
    assert result["timestamp_ns"] == str(ref["timestamp_ns"]) and result["bytes"] == 12
    meta["reference"]["timestamp_ordinal"] = 1
    with pytest.raises(ValueError, match="Inexact"):
        measure(client, "B34", 10, 0.1, ref)
    meta["reference"]["timestamp_ordinal"] = 0
    meta["step"] = 5
    with pytest.raises(ValueError, match="layout"):
        measure(client, "B34", 10, 0.1, ref)
