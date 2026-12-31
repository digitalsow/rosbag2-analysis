"""Read the project snapshots and call the client's original decoders and GNSS routine."""

import argparse
import hashlib
import json
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
from pyproj import Transformer
from scipy.spatial.transform import Rotation
from src.core.api_formats import structured_pointcloud
from src.core.gnss_motion import derive_motion
from src.core.gnss_options import gnss_options
from src.core.lidar_context import transform_for_frame

from scripts.paper import require_checks


def main():
    require_checks()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "output", type=Path, help="Study directory with inventory.json, keep private"
    )
    parser.add_argument("survey", type=Path, help="Sensor configurations")
    parser.add_argument("capture", type=Path, help="Saved API responses")
    parser.add_argument("coast", type=Path, help="B06 stern Parquet")
    parser.add_argument("canal", type=Path, help="B29 stern Parquet")
    parser.add_argument("world", type=Path, help="Local map with datum and water polygons")
    parser.add_argument("boxes", type=Path, help="Private semicolon-separated detection table")
    args = parser.parse_args()
    root, ber = args.output, args.world
    post = Path(__file__).resolve().parents[2]
    sha = lambda f: hashlib.sha256(f.read_bytes()).hexdigest()
    config = args.survey / "rosbag_20260909_095233.json"
    points = args.capture / "mixed.zip"
    waterfile = ber / "network/waters.json"
    datum = ber / "simulation.json"
    p0, p1 = args.coast, args.canal
    cfg = json.loads(config.read_bytes())
    inv = json.loads((root / "inventory.json").read_text("utf8"))
    mounts = {edge["child_frame"]: edge for edge in cfg["configuration_events"][0]["edges"]}
    t0 = 1788952200000000000
    matrices = {}
    for frame in inv["B29_lidar"]:
        m, target = transform_for_frame(cfg, "/" + frame + "/points_raw", frame, t0)
        assert target == "base_link" and mounts[frame]["parent_frame"] == target
        np.testing.assert_allclose(m[:3, 3], mounts[frame]["translation_m"], atol=1.0e-6)
        np.testing.assert_allclose(
            m[:3, :3], Rotation.from_quat(mounts[frame]["rotation_xyzw"]).as_matrix(), atol=1.0e-6
        )
        matrices[frame] = m
    gnss = {
        k: np.array([v["translation_m"] for v in [mounts[k]]])[0]
        for k in ["gnss_heck_link", "gnss_bug_link"]
    }
    origin = json.loads(datum.read_bytes())["datum_wgs84"]
    xy = Transformer.from_crs(
        4326,
        f"+proj=tmerc +lat_0={origin['latitude_deg']} +lon_0={origin['longitude_deg']} +k=1 +ellps=WGS84 +units=m",
        always_xy=True,
    )
    g = pd.read_parquet(p1)
    times = g.bag_timestamp_ns.to_numpy("int64")
    track = np.column_stack(xy.transform(g.longitude, g.latitude))
    valid = (g["status.status"].to_numpy() >= 0) & np.isfinite(track).all(axis=1)
    assert len(g) == 287817 and valid.sum() == 285917
    track[~valid] = np.nan

    def at(stamp):
        i = times.searchsorted(stamp)
        j = min([i - 1, i], key=lambda j: abs(int(times[j]) - int(stamp)))
        assert abs(times[j] - stamp) < 15e6 and valid[j]
        return track[j]

    course = at(t0 + 5 * 10**9) - at(t0 - 5 * 10**9)
    e = course / np.linalg.norm(course)
    rot = np.array([[e[0], -e[1]], [e[1], e[0]]])
    raw = {}
    with zipfile.ZipFile(points) as z:
        assert z.testzip() is None
        for f in json.loads(z.read("manifest.json"))["frames"]:
            meta = f["metadata"]
            ref = f["reference"]
            stamp = int(ref["timestamp_ns"])
            key = meta["frame_id"]
            assert "20260909_095233" in ref["directory"] and abs(stamp - t0) < 100_000_000
            m, target = transform_for_frame(cfg, ref["topic"], key, stamp)
            assert np.allclose(m, matrices[key])
            ar = structured_pointcloud(z.read(f["file"]), meta)
            xyz = np.column_stack([ar[d] for d in "xyz"])
            xyz = xyz[np.isfinite(xyz).all(axis=1)]
            local = xyz @ m[:3, :3].T + m[:3, 3]
            # Illustrative placement from the stern track and local course.
            # This is NOT a heading measurement or the dual-GNSS Studio algorithm.
            plane = (local[:, :2] - gnss["gnss_heck_link"][:2]) @ rot.T + at(stamp)
            raw[key] = (plane, stamp)
    series = pd.read_parquet(p0)
    series.attrs["gnss_fetch"] = gnss_options({})
    b = derive_motion(series)
    assert len(b.steps) == 5623 and b.steps.speed_mps.count() == 5622
    assert b.steps.outlier.sum() == 729
    assert len(series) == 5738 and b.quality["duplicate_times"] == 115
    assert np.isclose(b.steps.speed_mps.max(), 85.96479453) and np.isclose(
        b.samples.speed_mps.max(), 2.268353027
    )
    start = b.steps.timestamp.iloc[0]
    s0 = pd.DataFrame(
        {
            "t_s": (b.steps.timestamp - start).dt.total_seconds(),
            "v": b.steps.speed_mps,
            "outlier": b.steps.outlier,
        }
    )
    s1 = pd.DataFrame(
        {
            "t_s": (b.samples.timestamp - start).dt.total_seconds(),
            "v": b.samples.speed_mps,
            "acc": b.samples.acceleration_mps2,
            "segment": b.samples.segment,
        }
    )
    s0.to_csv(root / "speed.csv", index=False, float_format="%.8f")
    s1.to_csv(root / "motion.csv", index=False, float_format="%.8f")
    det = pd.read_csv(args.boxes, sep=";", decimal=",")
    imgs = det.drop_duplicates("Bild")
    assert (
        len(imgs) == 28
        and sum(imgs["Boxen im Bild"] > 0) == 15
        and sum(imgs["Boxen im Bild"]) == 23
    )
    assert det.Klasse.value_counts().to_dict() == {"bridge": 15, "boat/ship": 7, "buoy": 1}

    def pair_gaps(col):
        groups = imgs[col].str[3:].astype("int64").groupby(imgs.Bild.str[:6])
        assert len(groups) == 14 and (groups.size() == 2).all()
        return (groups.max() - groups.min()) / 1e6

    record = pair_gaps("Aufzeichnungszeit ns (Text)")
    header = pair_gaps("Header-Zeit ns (Text)")
    assert record.max() < 61 and header.min() > 206
    cams = {
        "images": len(imgs),
        "images_with_boxes": int(sum(imgs["Boxen im Bild"] > 0)),
        "classes": det.Klasse.value_counts().to_dict(),
        "pairs": len(record),
        "max_recorder_gap_ms": float(record.max()),
        "min_header_gap_ms": float(header.min()),
    }
    paths = [
        p0,
        p1,
        points,
        waterfile,
        config,
        datum,
        args.boxes,
        post / "src/core/gnss_motion.py",
        post / "src/core/lidar_context.py",
        post / "src/core/web_analysis.py",
    ]
    marks = []
    for img, alias in [("104600_01", "bridge")]:
        boxes = det[det.Bild == img]
        assert (
            len(boxes) == 1
            and boxes.iloc[0]["Kamera"] == "right"
            and boxes.iloc[0]["Klasse"] == "bridge"
        )
        assert np.isclose(boxes.iloc[0]["Konfidenz"], 0.900707)
        marks.append(
            at(int(det[det.Bild == img]["Aufzeichnungszeit ns (Text)"].iloc[0].split()[1]))
        )
        print(img, det[det.Bild == img][["Klasse", "Konfidenz"]].to_numpy())
    out = {
        "cameras": cams,
        "inputs": {f.name: sha(f) for f in paths},
        "mounts": {k: m[:3, 3].tolist() for k, m in matrices.items()},
        "gnss": {k: v.tolist() for k, v in gnss.items()},
        "point_samples": {k: [len(v), int(t - t0)] for k, (v, t) in raw.items()},
        "heading_proxy_deg_from_east": float(np.rad2deg(np.arctan2(e[1], e[0]))),
        "movement": {
            "max_before": float(s0.v.max()),
            "max_after": float(s1.v.max()),
            "flagged": int(s0.outlier.sum()),
            "peak_second": float(s1.t_s.iloc[s1.v.argmax()]),
        },
    }
    (root / "checks.json").write_text(json.dumps(out, indent=2) + "\n", encoding="utf8")
    print(out["point_samples"], out["movement"])
    # Temporary figure arrays stay within the project, no raw images or navigation data in the study archive.
    tmp = root / "build"
    tmp.mkdir(exist_ok=True)
    idx = np.unique(np.r_[np.arange(0, len(track), 15), np.where(~valid)[0], len(track) - 1])
    np.savez_compressed(
        tmp / "scene.npz",
        track=track[idx],
        center=at(t0),
        course=e,
        examples=np.stack(marks),
        **{k: v for k, (v, t) in raw.items()},
    )


if __name__ == "__main__":
    main()
