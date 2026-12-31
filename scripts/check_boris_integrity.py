"""Create once, then verify the private B29/B22 evidence using independently saved digests."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np

from scripts.check_boris_retrieval import LAYOUT
from src.core.boris_retrieval import CAMERAS, MARCH, SEPTEMBER, identity, manifest, reference, require
from src.core.recording_evidence import compare, entry, evidence

BAGS = {"B22": MARCH, "B29": SEPTEMBER}
IMAGE = "sensor_msgs/msg/CompressedImage"
CLOUD = "sensor_msgs/msg/PointCloud2"


def context(indices, label):
    path = indices / (BAGS[label] + ".index.zip")
    digest = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return dict(archive=BAGS[label], version="index-sha256:" + digest.hexdigest(),
                origin="Boris Kluge | 2026-12-17 | fetch_images raw + message_by_timestamp NPZ")


def reference_exports(folder):
    """Baseline route, independent of the batch and camera page manifests."""
    for name in ("fetch_0", "fetch_1", "saved_0", "saved_1", "boundary_images"):
        with ZipFile(folder / (name + ".zip")) as z:
            report = json.loads(z.read("export_report.json"))
            require(report["complete"] is True and len(report["images"]) == report["requested"]
                    == report["unique_references"], "Incomplete image export")
            topic = CAMERAS[int(name.endswith("_1"))]
            for row in report["images"]:
                keys = {k: row[k] for k in ("directory", "split", "message_id", "timestamp_ns", "timestamp_ordinal")}
                yield dict(keys, topic=topic), IMAGE, {}, z.read(row["file"])
    for name in [*(f"scan_{i:02d}" for i in range(15)), "boundary_2", "boundary_3"]:
        with np.load(folder / (name + ".npz"), allow_pickle=False) as doc:
            meta = json.loads(doc["meta"].item())
            require(meta["search_diff_ms"] == 0 and meta["ros_type"] == CLOUD
                    and doc["data"].dtype == np.uint8 and doc["data"].ndim == 1, "Invalid single scan")
            yield meta["reference"], CLOUD, {k: meta[k] for k in LAYOUT}, doc["data"].tobytes()


def replay_exports(folder):
    """Comparison route. Include saved first frames and both sides of the March boundary."""
    cameras = [folder / p for p in ("full_0.zip", "cross_0.zip", "cross_1.zip")]
    cameras.extend(sorted((folder / "archive").glob("*.zip")))
    scans = [*sorted(folder.glob("mixed*.zip")), folder / "boundary_scans.zip"]
    for path in cameras + scans:
        doc = manifest(path)
        if path in cameras:
            require(doc["page_complete"] is True, "Partial camera page")
        require(doc["complete"] is (path != folder / "cross_0.zip"), "Unexpected sequence boundary")
        with ZipFile(path) as z:
            for frame in doc["frames"]:
                kind = IMAGE if path in cameras else CLOUD
                require(frame["ros_type"] == kind, "Sensor type changed")
                layout = {k: frame["metadata"][k] for k in LAYOUT} if kind == CLOUD else {}
                data = z.read(frame["file"])
                require(len(data) == frame["bytes"], "Invalid payload size")
                yield frame["reference"], kind, layout, data


def samples(rows):
    groups = {label: {} for label in BAGS}
    duplicates, seen = set(), set()
    for ref, kind, layout, data in rows:
        k = identity(ref)
        require(ref.get("storage_id", "mcap") == "mcap", "Unexpected storage type")
        ref = reference(k)
        label, = (label for label, name in BAGS.items() if Path(k[0]).name == name)
        require(bool(data) and (k[2] in CAMERAS) == (kind == IMAGE), "Unexpected sensor data")
        if k in seen:
            require(k not in duplicates and kind == IMAGE and label == "B29"
                    and groups[label][k] == (ref, kind, layout, data), "Inconsistent duplicate")
            duplicates.add(k)
        else:
            groups[label][k] = (ref, kind, layout, data)
            seen.add(k)
    require(len(duplicates) == 2, "Unexpected overlap with saved pages")
    for label, count in (("B22", (2, 2)), ("B29", (131, 15))):
        values = list(groups[label].values())
        require(tuple(sum(r[1] == t for r in values) for t in (IMAGE, CLOUD)) == count, "Wrong sample size")
    return groups


def freeze(folder, indices, destination):
    groups = samples(reference_exports(folder))
    documents = {}
    for label, group in groups.items():
        documents[label] = evidence(context(indices, label), (entry(*r) for r in group.values()))
    destination.mkdir(parents=True, exist_ok=False)
    anchors = {}
    for label, body in documents.items():
        with (destination / (label + ".json")).open("xb") as file:
            file.write(body)
        anchors[label] = sha256(body).hexdigest()
    return anchors


def verify(folder, indices, destination, anchors):
    require(set(anchors) == set(BAGS), "Expected both independent digests")
    results = {}
    for label, group in samples(replay_exports(folder)).items():
        body = (destination / (label + ".json")).read_bytes()
        source = context(indices, label)

        def assess(rows):
            return compare(body, anchors[label], source, (entry(*r) for r in rows))

        clean = assess(group.values())
        require(clean["matched"] == len(group) and not any(clean[k] for k in ("missing", "extra", "payload", "layout")),
                f"{label} differs from the baseline")
        # In-memory negative control only. Keep the original references and lengths.
        altered = assess((ref, kind, layout, bytes([buf[0] ^ 1]) + buf[1:])
                         for ref, kind, layout, buf in group.values())
        require(len(altered["payload"]) == len(group) and not altered["matched"]
                and not (altered["missing"] or altered["extra"] or altered["layout"]), "Control failed")
        results[label] = dict(matched=clean["matched"], changed_arrays_flagged=len(altered["payload"]))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("freeze", "verify"))
    parser.add_argument("raw", type=Path)
    parser.add_argument("indices", type=Path)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--anchors", type=Path, help="Previously retained JSON with B22 and B29 digests")
    args = parser.parse_args()
    if args.action == "freeze":
        require(not args.anchors, "New baseline needs a fresh output folder")
        result = freeze(args.raw, args.indices, args.directory)
    else:
        require(args.anchors is not None, "A separate trusted digest file is required")
        result = verify(args.raw, args.indices, args.directory,
                        json.loads(args.anchors.read_text(encoding="utf-8-sig")))
    print(json.dumps(result, indent=2))
