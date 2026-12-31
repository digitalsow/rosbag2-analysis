"""Shared selection rules for the two fixed Boris Kluge retrieval samples."""
import json
from pathlib import Path
from zipfile import ZipFile

import pandas as pd
import pyarrow.parquet as pq

from src.core.pointcloud_batches import FIELDS, key

CAMERAS = ("/right/camera/image_raw/compressed", "/aft/camera/image_raw/compressed")
LIDARS = ("/lidar_right/points_raw", "/lidar_aft/points_raw", "/lidar_front/points_raw")
TOPICS = CAMERAS + LIDARS
SEPTEMBER = "rosbag_20260909_095233"
MARCH = "rosbag_20260313_114054"
START = "2026-09-09T11:09:59Z"
STOP = "2026-09-09T11:10:01Z"
PAGE_LIMITS = {"full": [128], "paged": [7, 23, 11, 64], "filtered": [3, 20], "cross": [1, 1]}


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def identity(ref):
    """MCAP only. Reject floats, including integral floats above the safe range."""
    require(all(k in ref for k in FIELDS) and ref["message_id"] is None, "Incomplete MCAP reference")
    stamp = ref["timestamp_ns"]
    if isinstance(stamp, str) and stamp.isascii() and stamp.isdecimal():
        stamp = int(stamp)
    require(type(stamp) is int and 0 <= stamp < 2**63, "Inexact recording time")
    require(type(ref["timestamp_ordinal"]) is int and ref["timestamp_ordinal"] >= 0, "Invalid ordinal")
    require(all(isinstance(ref[k], str) and ref[k] for k in FIELDS[:3]), "Missing source")
    require(ref["split"].endswith(".mcap") and ref["topic"] in TOPICS, "Unexpected source")
    return key(dict(ref, timestamp_ns=stamp))


def reference(k):
    return dict(zip(FIELDS, k))


def manifest(path):
    with ZipFile(path) as archive:
        return json.loads(archive.read("manifest.json"))


def index(path, topics, window=False):
    """Read only the selected Parquet columns and topics, in recording order."""
    rows = []
    with ZipFile(path) as z:
        for topic in topics:
            member = topic[1:].replace("/", "__") + "__index.parquet"
            require(z.namelist().count(member) == 1, "Missing or duplicate topic index")
            with z.open(member) as f:
                tab = pq.read_table(f, columns=list(FIELDS))
            if window:
                t = tab["timestamp_ns"].to_numpy()
                tab = tab.filter((t >= pd.Timestamp(START).value) & (t <= pd.Timestamp(STOP).value))
            records = [identity(r) for r in tab.to_pylist()]
            require(records and all(k[2] == topic for k in records), "Unexpected index topic")
            rows.extend(records)
    require(len(rows) == len(set(rows)), "Duplicate index reference")
    return sorted(rows, key=lambda k: (k[3], k[1], k[2], k[4]))


def select(indices):
    september = indices / (SEPTEMBER + ".index.zip")
    window = index(september, TOPICS, window=True)
    require(len({k[0] for k in window}) == 1 and Path(window[0][0]).name == SEPTEMBER, "Wrong September source")
    images = [k for k in window if k[2] in CAMERAS]
    scans = [k for k in window if k[2] in LIDARS]
    require((len(images), len(scans)) == (97, 15), "Unexpected September sample")
    march = index(indices / (MARCH + ".index.zip"), (CAMERAS[0], LIDARS[0]))
    require(len({k[0] for k in march}) == 1 and Path(march[0][0]).name == MARCH, "Wrong March source")
    edge = []
    for topic in (CAMERAS[0], LIDARS[0]):
        group = [k for k in march if k[2] == topic]
        switches = [i for i in range(1, len(group)) if group[i][1] != group[i-1][1]]
        require(len(switches) == 1, "Expected one split boundary per topic")
        i = switches[0]
        edge.extend(group[i-1:i+1])
    require([k[1] for k in edge[:2]] == [k[1] for k in edge[2:]], "Different file boundaries")
    return window, images, scans, edge


def camera_request(prefix, directory, edge):
    cross = prefix == "cross"
    req = dict(bag_directory=directory, topics=list(CAMERAS), start_utc=START, end_utc=STOP,
               mode="stream", max_bytes=16 << 20)
    if cross:
        req.update(bag_directory=edge[0][0], topics=[CAMERAS[0]], max_bytes=4 << 20,
                   start_utc=pd.Timestamp(edge[0][3], unit="ns", tz="UTC").isoformat(),
                   end_utc=pd.Timestamp(edge[1][3], unit="ns", tz="UTC").isoformat())
    if prefix == "filtered":
        req["source_rate"] = dict(count=2, unit="s")
    return req


def anchors(images):
    return [next(k for k in images if k[2] == t and k[3] >= pd.Timestamp(START).value + 10**9)
            for t in CAMERAS]


def cloud_groups(scans, edge):
    for i in (6, 0, 3, 9, 12):
        yield ("mixed" if i == 6 else f"mixed_{i}"), scans[i:i+3][::-1]
    yield "boundary_scans", edge[2:][::-1]


def saved_keys(archive):
    keys = [identity(frame["reference"]) for path in sorted(archive.glob("*.zip"))
            for frame in manifest(path)["frames"]]
    require(len(set(keys)) == len(keys) == 36 and all(k[2] in CAMERAS for k in keys),
            "Expected 36 distinct saved camera references")
    return keys
