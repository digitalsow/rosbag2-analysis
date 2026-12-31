"""Recheck Fig. 3 geometry from archived responses, without detector inference."""

import argparse
import json
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

import cv2
import numpy as np
from src.core.api_formats import structured_pointcloud
from src.core.lidar_camera_projection import LidarCameraProjection, load_profile

from scripts.paper import require_checks

CAMERA = "/right/camera/image_raw/compressed"
SCANNER = "/lidar_front/points_raw"
ARCHIVES = ("mixed_0.zip", "mixed_3.zip", "mixed.zip", "mixed_9.zip", "mixed_12.zip")


def header(frame):
    return int(frame["metadata"]["header_timestamp_ns"])


def recorded(frame):
    return int(frame["reference"]["timestamp_ns"])


def pairs(images, scans):
    """Use only the clip. Prefer the earlier image on a tie, then check mutuality."""
    for name, scan in scans:
        image = min(images, key=lambda f: (abs(header(f) - header(scan)), header(f)))
        if abs(header(image) - header(scan)) > 25_000_000:
            continue
        if min(scans, key=lambda item: abs(header(item[1]) - header(image)))[1] is not scan:
            continue
        if image["reference"]["directory"] != scan["reference"]["directory"]:
            raise ValueError("Mismatched recording directories")
        yield name, scan, image


def frames(path, topic):
    with ZipFile(path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        if not manifest["complete"]:
            raise ValueError("Incomplete manifest")
        return [f for f in manifest["frames"] if f["reference"]["topic"] == topic]


def audit(raw, calibration):
    profile = load_profile(calibration)
    assert profile["matching_clock"] == "header" and profile["pairs"][CAMERA] == SCANNER
    assert profile["reference_recording"] == "rosbag_20260909_095233"
    projection = LidarCameraProjection(profile)
    images = frames(raw / "full_0.zip", CAMERA)
    scans = [(name, f) for name in ARCHIVES for f in frames(raw / name, SCANNER)]
    assert len(images) == 48 and len(scans) == 5
    results = []
    for name, scan, image in pairs(images, scans):
        directory = Path(scan["reference"]["directory"])
        assert directory.name == profile["reference_recording"]
        with ZipFile(raw / "full_0.zip") as archive:
            data = archive.read(image["file"])
        rgb = cv2.cvtColor(
            cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR), cv2.COLOR_BGR2RGB
        )
        with ZipFile(raw / name) as archive:
            cloud = structured_pointcloud(archive.read(scan["file"]), scan["metadata"])
        _, stats = projection.render(rgb, np.column_stack([cloud[dim] for dim in "xyz"]))
        results.append(
            dict(
                scan=name,
                camera_ns=str(recorded(image)),
                lidar_ns=str(recorded(scan)),
                camera_header_ns=str(header(image)),
                lidar_header_ns=str(header(scan)),
                header_delta_ms=(header(scan) - header(image)) / 1e6,
                recorder_delta_ms=(recorded(scan) - recorded(image)) / 1e6,
                **stats,
            )
        )
    assert len(results) == 4
    (displayed,) = [r for r in results if r["scan"] == "mixed_9.zip"]
    assert displayed["projected_points"] == 3807 and displayed["header_delta_ms"] == 1.861793
    assert displayed["recorder_delta_ms"] == 183.881545
    return dict(
        pairs=results,
        calibration=profile["calibration"],
        calibration_sha256=sha256(calibration.read_bytes()).hexdigest(),
    )


if __name__ == "__main__":
    require_checks()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("calibration", type=Path, help="Approved R03 YAML (not distributed)")
    args = parser.parse_args()
    print(json.dumps(audit(args.capture, args.calibration), indent=2))
