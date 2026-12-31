"""Benchmark logic only. No vessel data, web server, ROS or network required."""
import csv
from io import BytesIO
import json
from zipfile import ZipFile

import pytest

from scripts.benchmark_boris_access import COLUMNS, conditions, groups, selection, unpack, validate
from scripts.summarize_boris_access import summarise


def test_comparison_partitions_are_identical_and_reversed():
    matrix = groups(list(range(1, 16)))
    assert matrix["small"] == [[0]] and matrix["large"] == [[14]]
    assert matrix["three"] == [[14, 13, 12]]
    for name in ("all", "five_batches", "singles"):
        assert [i for block in matrix[name] for i in block] == list(reversed(range(15)))
    with pytest.raises(ValueError):
        groups([1] * 14)


def test_wrong_array_or_metadata_fails():
    original = [({"width": 1}, b"aa"), ({"width": 1}, b"bb")]
    validate(original, original)
    for wrong in (original[::-1], original[:1], [({"width": 2}, b"aa"), original[1]]):
        with pytest.raises(ValueError):
            validate(wrong, original)


def test_transport_preserves_integer_keys_and_rejects_relabelled_result():
    k = dict(directory="example", split="a.db3", topic="/lidar", timestamp_ns=1788952200018299198,
             timestamp_ordinal=0, message_id=2**53+1)
    item, = json.loads(selection([k]))["items"]
    assert item["timestamp_ns"] == str(k["timestamp_ns"]) and item["message_id"] == str(k["message_id"])
    raw = BytesIO()
    with ZipFile(raw, "w") as z:
        frame = dict(file="data", reference=dict(item, directory=k["directory"]), metadata={},
                     bytes=2, ros_type="sensor_msgs/msg/PointCloud2")
        z.writestr("manifest.json", json.dumps(dict(complete=True, frames=[frame])))
        z.writestr("data", b"xx")
    assert unpack(raw.getvalue(), [k]) == [({}, b"xx")]
    with pytest.raises(AssertionError):
        unpack(raw.getvalue(), [dict(k, timestamp_ns=k["timestamp_ns"]+1)])


def fake_run(dest):
    sizes = list(range(1, 16))
    plan = groups(sizes)
    setup = dict(sample="test", inputs=sizes, selections=plan, timing_rounds=2, memory_rounds=1)
    (dest/"setup.json").write_text(json.dumps(setup), encoding="utf-8")
    rows = []
    for fmt in ("sqlite3", "mcap"):
        for name, mode, state, n in conditions(fmt):
            for stage in (["timing", "memory"] if n == 1 else ["timing"]):
                for i in range(setup[stage+"_rounds"]):
                    for j in range(n):
                        busy = mode == "http" and j > 0
                        indices = [] if busy else [k for part in plan[name] for k in part]
                        rows.append(dict(stage=stage, iteration=i+1, fmt=fmt, selection=name,
                                         route=mode, cache=state, clients=n, participant=j,
                                         elapsed_ns=100 if busy else 10**9, wave_ns=10**9,
                                         status=429 if busy else 200, scans=len(indices),
                                         payload_bytes=sum(sizes[k] for k in indices),
                                         logical_read_bytes=None if busy else 1000, calls=len(plan[name]),
                                         request_bytes=10 if mode == "http" else 0,
                                         response_bytes=200 if mode == "http" else 0,
                                         traced_peak_bytes=2048 if stage == "memory" else None))
    return rows


def write(dest, rows):
    with (dest/"observations.csv").open("w", newline="", encoding="utf-8") as file:
        w = csv.DictWriter(file, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)


def test_wave_throughput_uses_wall_time_and_separates_rejections(tmp_path):
    write(tmp_path, fake_run(tmp_path))
    report = summarise(tmp_path)
    for value in report["conditions"]:
        if value["clients"] == 4:
            assert value["traced_peak_bytes_median"] is None
            if value["route"] == "http":
                assert value["successes"] == 2 and value["rejected"] == 6
                assert value["scans_per_s"] == 15
                assert value["success_ms_q1_median_q3"] == [1000.0]*3
            else:
                assert value["scans_per_s"] == 60 and value["rejected"] == 0


@pytest.mark.parametrize("change", ["drop", "duplicate", "wrong_size", "unexpected_status", "mixed_memory"])
def test_damaged_matrix_is_not_summarised(tmp_path, change):
    rows = fake_run(tmp_path)
    if change == "drop":
        rows.pop()
    elif change == "duplicate":
        rows.append(rows[0])
    elif change == "wrong_size":
        rows[0]["payload_bytes"] += 1
    elif change == "unexpected_status":
        rows[0]["status"] = 500
    else:
        rows[0]["traced_peak_bytes"] = 12
    write(tmp_path, rows)
    with pytest.raises(ValueError):
        summarise(tmp_path)
