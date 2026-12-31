"""Reconstruct Table II image sampling. Network access requires an explicit API URL."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

import cv2
import numpy as np
import pyarrow.parquet as pq

from src.core.api_formats import pointcloud_reference
from src.core.rosbag_backend_client import RosbagBackendClient

BAGS = {"B29": "rosbag_20260909_095233", "B34": "rosbag2_2026_10_12-08_31_14"}


def plan(survey):
    source = (survey / "metadata.json").read_bytes()
    catalog = json.loads(source)[0]
    inventory, jobs = {}, []
    for label, bag in BAGS.items():
        (directory,) = [name for name in catalog if Path(name).name == bag]
        counts = {
            item["topic_metadata"]["name"]: item["message_count"]
            for item in catalog[directory]["topics_with_message_count"]
            if item["topic_metadata"]["name"].startswith(
                ("/right/camera/image_", "/aft/camera/image_")
            )
        }
        inventory[label] = dict(
            bag=bag, camera_topics=counts, catalogue_sha256=sha256(source).hexdigest()
        )
        with ZipFile(survey / (bag + ".index.zip")) as archive:
            for side in ("aft", "right"):
                kinds = ["image_raw/compressed"]
                if label == "B34":
                    kinds += ["image_raw", "image_rect"]
                for kind in kinds:
                    topic = f"/{side}/camera/{kind}"
                    member = topic[1:].replace("/", "__") + "__index.parquet"
                    with archive.open(member) as stream:
                        table = pq.read_table(
                            stream,
                            columns=["directory", "split", "timestamp_ns", "timestamp_ordinal"],
                        )
                    if len(table) != counts[topic] or len(table) < 3:
                        raise ValueError(f"Unexpected image count for {label} {topic}")
                    for tenth in (1, 5, 9):
                        row = table.slice(len(table) * tenth // 10, 1).to_pylist()[0]
                        if row["directory"] != directory or not row["split"].endswith(".mcap"):
                            raise ValueError("Unexpected MCAP source")
                        ref = pointcloud_reference(dict(row, topic=topic))
                        jobs.append((label, len(table), tenth / 10, ref))
    return inventory, jobs


def measure(client, label, count, position, ref):
    data, meta = client._fetch_npz(reference=ref)
    returned = meta["reference"]
    if (
        pointcloud_reference(returned) != ref
        or returned["message_id"] is not None
        or meta["topic"] != ref["topic"]
        or meta["directory"] != ref["directory"]
        or meta["recording_timestamp_ns"] != ref["timestamp_ns"]
        or meta["search_diff_ms"] != 0
    ):
        raise ValueError("Inexact image response")
    if data.dtype != np.uint8 or data.ndim != 1:
        raise ValueError("Expected uint8 image payload")
    fields = {k: meta[k] for k in ("width", "height", "step", "encoding", "ros_type") if k in meta}
    if ref["topic"].endswith("/compressed"):
        decoded = cv2.imdecode(data, cv2.IMREAD_UNCHANGED)
        if data[:2].tobytes() != b"\xff\xd8" or decoded is None:
            raise ValueError("Expected JPEG")
        fields.update(width=decoded.shape[1], height=decoded.shape[0], format="JPEG")
    elif fields["height"] * fields["step"] != data.nbytes:
        raise ValueError("Inconsistent image layout")
    return dict(
        id=label,
        topic=ref["topic"],
        count=count,
        timestamp_ns=str(ref["timestamp_ns"]),
        position=position,
        bytes=data.nbytes,
        sha256=sha256(data.tobytes()).hexdigest(),
        **fields,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("survey", type=Path, help="Local metadata.json and B29/B34 topic indices")
    parser.add_argument("output", type=Path, help="New private directory")
    parser.add_argument("--base-url", help="Also request the 24 messages from this API")
    args = parser.parse_args()
    inventory, jobs = plan(args.survey)
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "camera_inventory.json").write_text(
        json.dumps(inventory, indent=2), encoding="utf-8"
    )
    print(f"Selected {len(jobs)} indexed references")
    if args.base_url:
        cfg = dict(
            backend=dict(base_url=args.base_url, http=dict(max_download_bytes=27500000)),
            paths=dict(cache_dir=str(args.output / "cache")),
        )
        with RosbagBackendClient(cfg) as client:
            samples = [measure(client, *job) for job in jobs]
        (args.output / "payload_meta.json").write_text(
            json.dumps(samples, indent=2), encoding="utf-8"
        )


if __name__ == "__main__":
    main()
