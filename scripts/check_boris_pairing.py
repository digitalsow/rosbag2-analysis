"""Compare two nearest-scan selection rules on the private, audited B29 capture."""
import argparse
import json
from pathlib import Path

import pandas as pd

from src.core.boris_retrieval import (
    CAMERAS, LIDARS, START, TOPICS, anchors, identity, index, manifest, require,
)


def nearest_pair(image, scans, headers):
    """Use only the given candidates. Skip extrapolation and unresolved ties on either axis."""
    winners = []
    for value in (lambda k: k[3], headers.__getitem__):
        deltas = [value(k) - value(image) for k in scans]
        if not min(deltas) < 0 < max(deltas):
            return None
        best = min(map(abs, deltas))
        matches = [k for k, dt in zip(scans, deltas) if abs(dt) == best]
        if len(matches) != 1:
            return None
        winners.append(matches[0])
    return tuple(winners)


def analyse(raw):
    keys = index(raw / "window.zip", TOPICS)
    frames = [f for p in [raw / "full_0.zip", *raw.glob("mixed*.zip")] for f in manifest(p)["frames"]]
    headers = {}
    for f in frames:
        k = identity(f["reference"])
        h = f["metadata"].get("header_timestamp_ns")
        require(isinstance(h, str) and h.isascii() and h.isdecimal() and 0 < int(h) < 2**63,
                "Expected positive header time in ns")
        require(k not in headers, "Duplicate frame")
        headers[k] = int(h)
    require(set(headers) == set(keys), "Incomplete header coverage")
    result = {}
    for camera, lidar in zip(CAMERAS, LIDARS[:2]):
        images = [k for k in keys if k[2] == camera]
        scans = [k for k in keys if k[2] == lidar]
        require(images and len(scans) >= 2, "Insufficient candidates")
        pairs = [p for k in images if (p := nearest_pair(k, scans, headers)) is not None]
        result[camera] = dict(lidar=lidar, images=len(images), candidate_scans=len(scans),
                              eligible=len(pairs), different=sum(a != b for a, b in pairs))
    image = anchors(keys)[0]
    scans = [k for k in keys if k[2] == LIDARS[0]]
    choices = nearest_pair(image, scans, headers)
    require(choices, "Unresolved starboard anchor")
    example = dict(image_ns=str(image[3]), image_header_ns=str(headers[image]))
    for basis, k in zip(("recording", "header"), choices):
        example[basis] = dict(scan_ns=str(k[3]), scan_header_ns=str(headers[k]),
                              recording_delta_ns=k[3]-image[3], header_delta_ns=headers[k]-headers[image])
    files = {label: [s["size"] for s in manifest(raw / filename)["source"]["splits"]]
             for label, filename in (("B29", "full_0.zip"), ("B22", "cross_0.zip"))}
    return dict(split_bytes=files, window_start_ns=str(pd.Timestamp(START).value),
                manifest_headers=len(headers), comparisons=result, starboard=example)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", type=Path)
    print(json.dumps(analyse(parser.parse_args().raw), indent=2))
