"""Offline audit of the selected camera channels. Uses counts, not sample sizes, for weights."""

import argparse
import io
import json
import zipfile
from pathlib import Path

from scripts.paper import require_checks


def main():
    require_checks()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Study directory with inventory.json")
    parser.add_argument("cameras", type=Path, help="Counts by image topic (camera_inventory.json)")
    parser.add_argument(
        "payloads", type=Path, help="24 sampled layouts and references (payload_meta.json)"
    )
    parser.add_argument(
        "--indices", type=Path, help="Also verify the samples against both index archives"
    )
    args = parser.parse_args()
    here = args.output
    load = lambda s: json.loads((here / s).read_text("utf8"))
    data = json.loads(args.payloads.read_text("utf-8"))
    meta = json.loads(args.cameras.read_text("utf-8"))
    inventory = load("inventory.json")["trials"]
    assert len(data) == 24
    for sample in data:
        stamp = sample["timestamp_ns"]
        if not (
            isinstance(stamp, str)
            and stamp.isascii()
            and stamp.isdecimal()
            and str(int(stamp)) == stamp
        ):
            raise ValueError("Expected absolute nanoseconds as a canonical decimal string")

    streams = ["image_raw", "image_rect"]
    names = ["right", "aft"]
    counts = {}
    for bag in ["B29", "B34"]:
        cat = meta[bag]
        assert sum(count > 0 for count in cat["camera_topics"].values()) == (
            4 if bag == "B29" else 16
        )
        for name in names:
            for kind in ["image_raw/compressed"] + streams:
                topic = f"/{name}/camera/{kind}"
                n = cat["camera_topics"].get(topic, 0)
                sub = [r for r in data if r["id"] == bag and r["topic"] == topic]
                if bag == "B29" and kind in streams:
                    assert not sub and n == 0
                    continue
                assert len(sub) == 3 and {r["position"] for r in sub} == {0.1, 0.5, 0.9}
                assert len(set(r["timestamp_ns"] for r in sub)) == 3
                assert all(r["count"] == n and r["bytes"] > 0 for r in sub)
                size = (3840, 2160) if kind == "image_rect" else (640, 480)
                assert all((r["width"], r["height"]) == size for r in sub)
                if kind in streams:
                    assert all(
                        r["step"] == size[0] * 3
                        and r["encoding"] == "rgb8"
                        and r["bytes"] == r["height"] * r["step"]
                        for r in sub
                    )
                    totals = counts.setdefault(
                        kind, dict(frames=0, bytes_per_image=sub[0]["bytes"], estimated_gb=0)
                    )
                    totals["frames"] += n
                    totals["estimated_gb"] += n * sub[0]["bytes"] / 1e9
                else:
                    assert all(r["format"] == "JPEG" for r in sub)
    assert counts["image_raw"]["frames"] == 91913 and counts["image_rect"]["frames"] == 11838
    rate = {b: inventory[b]["gb"] / inventory[b]["elapsed_min"] for b in meta}
    gb = sum(v["estimated_gb"] for v in counts.values())
    per_min = gb / inventory["B34"]["elapsed_min"]
    res = dict(
        samples=len(data),
        storage_gb_per_min=rate,
        ratio=rate["B34"] / rate["B29"],
        file_rate_difference_gb_per_min=rate["B34"] - rate["B29"],
        uncompressed_rgb=counts,
        estimated_rgb_gb=gb,
        estimated_rgb_gb_per_min=per_min,
        note="Assumes constant sampled layouts. Payload excludes headers and precedes file compression. This is not a measured on-disk allocation.",
    )
    if args.indices:
        import pyarrow.parquet as pq

        base = args.indices
        for b, item in meta.items():
            path = base / (item["bag"] + ".index.zip")
            with zipfile.ZipFile(path) as z:
                for r in data:
                    if r["id"] != b:
                        continue
                    entry = r["topic"].strip("/").replace("/", "__") + "__index.parquet"
                    a = pq.read_table(
                        io.BytesIO(z.read(entry)), columns=["timestamp_ns", "timestamp_ordinal"]
                    )
                    ix = int(len(a) * r["position"])
                    assert len(a) == r["count"] and a["timestamp_ns"][ix].as_py() == int(
                        r["timestamp_ns"]
                    )
                    assert a["timestamp_ordinal"][ix].as_py() == 0
        print("24 exact index references verified")
    (here / "storage.json").write_text(json.dumps(res, indent=2) + "\n", encoding="utf8")
    print(res)


if __name__ == "__main__":
    main()
