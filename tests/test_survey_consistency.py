"""Synthetic tests for offline survey checks. No recordings, services or GUI required."""
import gzip
import hashlib

import numpy as np
import pandas as pd
import pytest

from src.core.survey_consistency import (
    associate, displacement, match_index, position_pairs, velocity_comparison,
)
from src.core.survey_studio import Window, read_window


T0 = 1_800_000_000_000_000_000
MS = 1_000_000


def channel(delta, split=None):
    return pd.DataFrame(dict(timestamp_ns=T0 + np.array(delta, dtype=np.int64),
                             split=["one"] * len(delta) if split is None else split))


def fixes(ix):
    n = len(ix)
    return pd.DataFrame({"bag_timestamp_ns": ix.timestamp_ns, "header.stamp.sec": [10] * n,
                         "header.stamp.nanosec": np.arange(n) * 20 * MS, "longitude": [13.3] * n,
                         "latitude": 52.5 + np.arange(n) * 1.8e-7, "status.status": [1] * n,
                         "position_covariance_type": [2] * n,
                         "position_covariance": ["[1 0 0 0 3 0 0 0 4]"] * n})


def velocity(ix):
    return pd.DataFrame({"bag_timestamp_ns": ix.timestamp_ns, "linear.x": 1., "linear.y": 0.})


def test_reciprocal_integer_nanoseconds_ties_and_splits():
    fix = channel([10, 20, 30, 40, 50, 51, 60], ["a"] * 6 + ["b"])
    tw = channel([9, 19, 21, 30, 30, 40, 51, 60], ["a"] * 8)
    dest, lag = match_index(fix, tw)
    assert dest.tolist() == [0, -1, -1, 5, -1, 6, -1]
    assert lag[0] == -1 and np.isnan(lag[1])
    assert match_index(channel([0, 0]), channel([0]))[0].tolist() == [-1, -1]
    with pytest.raises(ValueError, match="Unsorted"):
        match_index(channel([4, 3]), channel([4]))


def test_common_pairs_exclude_bad_fix_repeated_time_and_split():
    ix = channel([0, 70_000, 40*MS, 60*MS, 80*MS, 100*MS, 120*MS],
                 ["a", "a", "a", "a", "a", "b", "b"])
    fix = fixes(ix)
    fix.loc[2, "header.stamp.nanosec"] = 20 * MS
    fix.loc[3, "status.status"] = -1
    fix.loc[6, "longitude"] += .001
    fix.loc[6, "position_covariance_type"] = 0
    pairs = position_pairs(fix, ix)
    assert pairs.row.tolist() == [1, 6]
    assert pairs.group.tolist() == ["R", "beide"]
    assert pairs.s0_m.tolist() == [2., 2.]
    assert pd.isna(pairs.s1_m.iloc[1])
    with pytest.raises(ValueError, match="timestamps"):
        position_pairs(fix, channel(np.arange(7)))


def test_partial_payload_preserves_index_and_vector_order():
    ix = channel(np.arange(5) * 20 * MS)
    pairs = position_pairs(fixes(ix), ix)
    tw = velocity(ix).iloc[1:4].copy()
    tw.loc[1, "linear.x"] = -1.
    result = velocity_comparison(associate(pairs, ix, ix, tw), tw)
    assert result.row.tolist() == [2, 3]
    assert result.v_device.tolist() == [0., 1.]
    assert result.vn_device.tolist() == [0., 1.]
    assert result.error_EN.iloc[-1] < .01
    tw.loc[1, "bag_timestamp_ns"] += 1
    with pytest.raises(ValueError, match="Payload"):
        associate(pairs, ix, ix, tw)


def test_integrates_actual_intervals_and_keeps_gaps_open():
    ix = channel(np.arange(5) * 20 * MS)
    fix = fixes(ix)
    tw = velocity(ix)
    result = displacement(fix, ix, tw, ix, 1, 4)
    assert result["twist_N"] == pytest.approx(.08)
    assert result["residual_m"] < .001
    assert displacement(fix, ix, tw.drop(index=2), ix, 1, 4) is None
    assert displacement(fix, ix, tw, ix, 1, 5) is None
    fix.loc[2, "status.status"] = -1
    assert displacement(fix, ix, tw, ix, 1, 4) is None


def test_identical_repeat_is_ignored_only_for_quotients():
    ix = channel(np.arange(5) * 20 * MS)
    fix = fixes(ix)
    tw = velocity(ix)
    fix.loc[2, "header.stamp.nanosec"] = 20 * MS
    fix.loc[2, "latitude"] = fix.loc[1, "latitude"]
    assert position_pairs(fix, ix).row.tolist() == [1, 3, 4]
    result = displacement(fix, ix, tw, ix, 1, 4)
    assert result["repeated_headers"] == 1
    assert result["twist_N"] == pytest.approx(.08)
    fix.loc[2, "latitude"] += 1e-6
    assert displacement(fix, ix, tw, ix, 1, 4) is None


def test_window_identity_hash_and_crc(tmp_path):
    ix = channel([0, 20*MS, 40*MS])
    w = Window("part", "B01", T0 + 1, T0 + 40*MS)
    data = gzip.compress(velocity(ix).iloc[1:].to_csv(index=False).encode())
    manifest = pd.DataFrame([dict(window="part", topic="twist", bytes=len(data),
                                  sha256=hashlib.sha256(data).hexdigest())])
    path = tmp_path / "part" / "data-gps_data-gnss_heck-twist-00000.csv.gz"
    path.parent.mkdir()
    assert read_window(tmp_path, manifest, w, "twist", ix) is None
    path.write_bytes(data)
    assert read_window(tmp_path, manifest, w, "twist", ix).index.tolist() == [1, 2]
    with pytest.raises(ValueError, match="Time index"):
        read_window(tmp_path, manifest, w, "twist", channel([0, 20*MS+1, 40*MS]))
    damaged = data[:-8] + bytes([data[-8] ^ 1]) + data[-7:]
    path.write_bytes(damaged)
    with pytest.raises(ValueError, match="SHA-256"):
        read_window(tmp_path, manifest, w, "twist", ix)
    manifest.loc[0, "sha256"] = hashlib.sha256(damaged).hexdigest()
    with pytest.raises(gzip.BadGzipFile):
        read_window(tmp_path, manifest, w, "twist", ix)


def test_window_requires_zone_and_safe_identifier():
    with pytest.raises(ValueError, match="UTC"):
        Window.parse("short", "B01", "2026-01-01", "2026-01-02")
    with pytest.raises(ValueError, match="name"):
        Window.parse("../bad", "B01", "-", "-")
