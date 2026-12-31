"""Audit a private capture of the B29 encounter and B22 split boundary without network access."""
import argparse
from collections import Counter
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd

from src.core.boris_retrieval import (
    CAMERAS, PAGE_LIMITS, SEPTEMBER, START, TOPICS,
    anchors, camera_request, cloud_groups, identity, index, manifest,
    reference, require, saved_keys, select,
)
from src.core.camera_pages import CameraPageSequence, parse_camera_page
from src.core.pointcloud_batches import parse_batch

LAYOUT = ("width", "height", "fields", "is_bigendian", "row_step", "point_step",
          "frame_id", "empty", "is_dense")


def sampled(keys, origin):
    first = {}
    for k in keys:
        first.setdefault((k[2], (k[3] - origin) // 500_000_000), k)
    return list(first.values())


def check_payloads(actual, expected):
    require(actual.keys() == expected.keys(), "Source references differ")
    for k, buf in expected.items():
        require(actual[k] == buf, f"Payload mismatch on {k[2]} at {k[3]}")


def read_pages(raw, prefix, directory, edge):
    req = camera_request(prefix, directory, edge)
    sequence = CameraPageSequence()
    payloads, counts = {}, []
    for i, size in enumerate(PAGE_LIMITS[prefix]):
        req["max_frames"] = size
        page = parse_camera_page((raw / f"{prefix}_{i}.zip").read_bytes(), req)
        sequence.commit(page, sequence.check(page))
        for frame in page.frames:
            k = identity(frame["reference"])
            require(k not in payloads, "Repeated camera reference")
            payloads[k] = page.detached(frame).data
            if prefix in ("full", "cross"):
                rgb = page.decode(frame)
                meta = frame["metadata"]
                require(rgb.shape == (meta["height"], meta["width"], 3), "Decoded dimensions differ")
        counts.append(len(page.frames))
        if page.manifest["complete"]:
            return payloads, counts, sequence.source
        req["cursor"] = page.manifest["next_cursor"]
    raise ValueError("Missing final camera page")


def export_images(path, topic, expected):
    with ZipFile(path) as z:
        report = json.loads(z.read("export_report.json"))
        rows = report["images"]
        require(report["complete"] is True and len(rows) == report["requested"]
                == report["unique_references"] == len(expected), "Partial image export")
        names = [row["file"] for row in rows] + ["export_report.json"]
        require(len(set(names)) == len(names) and sorted(z.namelist()) == sorted(names), "ZIP inventory")
        result = {}
        for row in rows:
            require(type(row["timestamp_ns"]) is int, "Expected integer in export report")
            k = identity(dict(row, topic=topic))
            require(k not in result, "Duplicate exported image")
            result[k] = z.read(row["file"])
    check_payloads(result, expected)


def single(path, k, payload, layout=None):
    with np.load(path, allow_pickle=False) as doc:
        data, meta = doc["data"], json.loads(doc["meta"].item())
        require(data.dtype == np.uint8 and data.ndim == 1, "Unexpected NPZ data")
        require(identity(meta["reference"]) == k and meta["recording_timestamp_ns"] == k[3]
                and meta["topic"] == k[2] and meta["search_diff_ms"] == 0, "Inexact NPZ reference")
        require(data.tobytes() == payload, "Single retrieval bytes differ")
        if layout is not None:
            require(all(meta[field] == layout[field] for field in LAYOUT), "Point layout differs")


def audit(raw, indices):
    window, images, scans, edge = select(indices)
    require(index(raw / "window.zip", TOPICS) == window, "Fresh and archived index differ")
    origin = pd.Timestamp(START).value
    reduced = sampled(window, origin)
    require(index(raw / "sparse.zip", TOPICS) == reduced, "Unexpected sampled index")
    directory = window[0][0]
    full, _, source = read_pages(raw, "full", directory, edge)
    require(list(full) == images, "Camera order differs from index")
    counts = {}
    for name, keys in (("paged", images), ("filtered", sampled(images, origin))):
        part, counts[name], current = read_pages(raw, name, directory, edge)
        require(current == source and list(part) == keys, "Camera sequence or archive changed")
        check_payloads(part, {k: full[k] for k in keys})
    cross, counts["cross"], _ = read_pages(raw, "cross", directory, edge)
    require(list(cross) == edge[:2], "Incorrect file transition")
    export_images(raw / "boundary_images.zip", CAMERAS[0], cross)
    for i, k in enumerate(anchors(images)):
        single(raw / f"camera_{i}.npz", k, full[k])
    for i, k in enumerate(edge[:2]):
        single(raw / f"boundary_{i}.npz", k, cross[k])
    saved = {}
    keys = saved_keys(raw / "archive")
    available = set(index(indices / (SEPTEMBER + ".index.zip"), CAMERAS))
    require(set(keys) <= available, "Saved frame missing from full index")
    for path in sorted((raw / "archive").glob("*.zip")):
        m = manifest(path)
        require(m["source"] == source and m["mode"] == "first_frame" and m["complete"] is True,
                "Saved selection is incomplete or from a different source")
        with ZipFile(path) as z:
            for frame in m["frames"]:
                saved[identity(frame["reference"])] = z.read(frame["file"])
    overlap = set(saved) & set(full)
    require(all(full[k] == saved[k] for k in overlap), "Previously saved bytes changed")
    for i, topic in enumerate(CAMERAS):
        for prefix, rows in (("fetch", full), ("saved", saved)):
            export_images(raw / f"{prefix}_{i}.zip", topic, {k: b for k, b in rows.items() if k[2] == topic})
    cloud_data, signature, points = {}, None, Counter()
    for name, group in cloud_groups(scans, edge):
        path = raw / (name + ".zip")
        cross_file = name == "boundary_scans"
        batch = parse_batch(path.read_bytes(), [reference(k) for k in group], 32 << 20,
                            None if cross_file else signature)
        signature = batch.source_signature
        with ZipFile(path) as z:
            for k, frame in zip(group, batch.frames):
                xyz, layout = batch.decode(reference(k))
                data = z.read(frame["file"])
                require(len(xyz) == layout["width"] * layout["height"], "Point count differs")
                match = f"boundary_{edge.index(k)}" if cross_file else f"scan_{scans.index(k):02d}"
                single(raw / (match + ".npz"), k, data, layout)
                require(k not in cloud_data, "Repeated scan")
                cloud_data[k] = data
                points["march" if cross_file else "september"] += len(xyz)
    require(set(cloud_data) == set(scans + edge[2:]), "Missing scan")
    with ZipFile(raw / "window.zip") as z:
        import pyarrow.parquet as pq
        header_columns = sum("header_timestamp_ns" in pq.read_schema(z.open(n)).names
                             for n in z.namelist() if n.endswith(".parquet"))
    all_images = {**full, **saved, **cross}
    return dict(september=dict(references=len(window), by_topic=dict(Counter(k[2] for k in window)),
                               images=len(images), scans=len(scans), returned_pages=counts["paged"],
                               filtered_pages=counts["filtered"], sampled_index=len(reduced),
                               saved_images=len(saved), overlap=len(overlap), header_columns=header_columns,
                               points=points["september"]),
                march=dict(images=len(cross), scans=len(edge[2:]), pages=counts["cross"], points=points["march"]),
                distinct_images=len(all_images), distinct_scans=len(cloud_data),
                jpeg_bytes=sum(map(len, all_images.values())), point_bytes=sum(map(len, cloud_data.values())),
                numpy_version=np.__version__, pandas_version=pd.__version__)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", type=Path)
    parser.add_argument("indices", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.raw, args.indices), indent=2))
