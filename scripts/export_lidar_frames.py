#!/usr/bin/env python3
"""
Export LiDAR frames (same source as viewer) to local .npy plus timestamps CSV.

Usage:
  python3 scripts/export_lidar_frames.py \
    --config ./config/config.yaml \
    --topic /lidar_front/points_raw \
    --out-dir ./data/lidar_frames \
    --max-frames 500
"""

from __future__ import annotations

import argparse
from contextlib import closing
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from src.core.rosbag_backend_client import RosbagBackendClient  # noqa: E402
from src.core.api_formats import pointcloud_reference  # noqa: E402


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Export LiDAR frames and timestamps")
    p.add_argument("--config", default="./config/config.yaml", help="Path to runtime config")
    p.add_argument("--topic", required=True, help="PointCloud2 topic from the selected recording")
    p.add_argument("--out-dir", default="./data/lidar_frames", help="Output directory")
    p.add_argument("--max-frames", type=int, default=0, help="0 = all, otherwise cap number of frames")
    return p.parse_args()


def load_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        obj = yaml.safe_load(f) or {}
    if not isinstance(obj, dict):
        raise ValueError(f"YAML root must be dict: {path}")
    return obj


def main() -> int:
    args = parse_args()
    cfg = load_yaml(Path(args.config))
    start_utc = cfg["time_window"]["start_utc"]
    stop_utc = cfg["time_window"]["stop_utc"]

    out_dir = Path(args.out_dir)
    frames_dir = out_dir / "npy"
    out_dir.mkdir(parents=True, exist_ok=True)
    frames_dir.mkdir(parents=True, exist_ok=True)

    # Release the HTTP Session even when an export fails or is interrupted.
    with RosbagBackendClient(cfg) as client:
        client.load_or_fetch_time_ranges()

        ts_df = client.get_lidar_timestamps(start_utc, stop_utc, topics=[args.topic],
                                            bag_directory=cfg["paths"]["rosbag_dir"])
        if ts_df is None or len(ts_df) == 0:
            raise RuntimeError("No LiDAR timestamps received from backend")

        df = ts_df[ts_df["topic"] == args.topic].copy()
        if len(df) == 0:
            raise RuntimeError(f"No timestamps for topic: {args.topic}")

        df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True, errors="coerce")
        df = df.dropna(subset=["timestamp"]).sort_values("timestamp").reset_index(drop=True)

        if args.max_frames > 0 and len(df) > args.max_frames:
            idx = np.linspace(0, len(df) - 1, args.max_frames, dtype=int)
            df = df.iloc[idx].reset_index(drop=True)

        records: list[dict[str, Any]] = []
        empty_count = 0
        references = (pointcloud_reference(dict(zip(df.columns, row)))
                      for row in df.itertuples(index=False, name=None))
        with closing(client.iter_pointcloud_frames(references)) as stream:
            for i, (row, pts, meta) in enumerate(stream):
                ts = pd.Timestamp(row["timestamp_ns"], unit="ns", tz="UTC")
                directory = row["directory"]
                topic = row["topic"]
                if len(pts) == 0:
                    empty_count += 1
                pts = np.asarray(pts, dtype=np.float32)

                fname = f"frame_{i:06d}.npy"
                fpath = frames_dir / fname
                np.save(fpath, pts)

                records.append(
                    {
                        "frame_id": i,
                        "timestamp_utc": str(ts),
                        "timestamp_ns": int(row["timestamp_ns"]),
                        "split": row["split"],
                        "timestamp_ordinal": int(row["timestamp_ordinal"]),
                        "sensor_frame": meta.get("frame_id"),
                        "topic": str(topic),
                        "directory": str(directory),
                        "points_count": int(pts.shape[0]),
                        "file_npy": str(fpath),
                    }
                )

        csv_path = out_dir / "timestamps.csv"
        pd.DataFrame(records).to_csv(csv_path, index=False)

        print(
            json.dumps(
                {
                    "frames_written": len(records),
                    "frames_empty": empty_count,
                    "warnings": ["all_frames_empty"] if records and empty_count == len(records) else [],
                    "frames_dir": str(frames_dir),
                    "timestamps_csv": str(csv_path),
                    "topic": args.topic,
                },
                indent=2,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
