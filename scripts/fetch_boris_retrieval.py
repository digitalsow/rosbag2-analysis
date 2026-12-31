"""Collect the two fixed Boris Kluge samples in a new private folder, one request at a time."""
import argparse
from io import BytesIO
from pathlib import Path
import shutil
from urllib.parse import urlsplit
from zipfile import ZipFile

import requests

from src.core.boris_retrieval import (
    CAMERAS, PAGE_LIMITS, SEPTEMBER, START, STOP, TOPICS,
    anchors, camera_request, cloud_groups, index, manifest, reference, require, saved_keys, select,
)
from src.core.pointcloud_batches import wire


def capture(url, indices, archive, folder):
    parts = urlsplit(url)
    require(parts.scheme in ("http", "https") and parts.hostname and not parts.username
            and not parts.password and not parts.query and not parts.fragment, "Expected project base URL")
    window, images, scans, edge = select(indices)
    directory = window[0][0]
    saved = saved_keys(archive)
    require(set(saved) <= set(index(indices / (SEPTEMBER + ".index.zip"), CAMERAS)),
            "Saved images outside the September index")
    folder.mkdir(parents=True, exist_ok=False)
    (folder / "archive").mkdir()
    for page in archive.glob("*.zip"):
        shutil.copyfile(page, folder / "archive" / page.name)

    def download(name, route, params=None, body=None):
        target = folder / name
        with requests.request("POST" if body else "GET", url.rstrip("/") + "/" + route,
                              params=params, json=body, timeout=(8, 95), stream=True,
                              allow_redirects=False) as response:
            require(response.status_code == 200, f"{route} returned HTTP {response.status_code}")
            data = BytesIO()
            for chunk in response.iter_content(65536):
                require(data.tell() + len(chunk) <= 32 << 20, "Oversized reply")
                data.write(chunk)
        with ZipFile(data) as z:
            require(sum(i.file_size for i in z.infolist()) <= 64 << 20 and z.testzip() is None,
                    "Damaged or oversized archive")
        target.write_bytes(data.getbuffer())
        return target

    query = dict(bag_directory=directory, topics=",".join(TOPICS), start_date=START, end_date=STOP,
                 include_split="true", include_msg_id="true", unit="ns")
    fresh = download("window.zip", "topic_index", dict(query, include_header_stamp="true"))
    require(index(fresh, TOPICS) == window, "Index changed since survey")
    download("sparse.zip", "topic_index", dict(query, source_rate_count=2, source_rate_unit="s"))
    for name, sizes in PAGE_LIMITS.items():
        req = camera_request(name, directory, edge)
        for i, size in enumerate(sizes):
            req["max_frames"] = size
            page = manifest(download(f"{name}_{i}.zip", "camera_frames", body=req))
            require(page["page_complete"], "Partial page")
            if page["complete"]:
                break
            req["cursor"] = page["next_cursor"]
        else:
            raise ValueError("Incomplete sequence")
    signature = None
    for name, keys in cloud_groups(scans, edge):
        body = dict(bag_directory=keys[0][0], items=[wire(reference(k)) for k in keys], max_bytes=32 << 20)
        if signature and keys[0][0] == directory:
            body["source_signature"] = signature
        signature = manifest(download(name + ".zip", "pointcloud_frames", body=body))["source_signature"]

    def exact(k):
        return {name: v for name, v in reference(k).items() if v is not None}

    def photos(name, topic, keys):
        download(name + ".zip", "fetch_images", dict(topic=topic, format="raw"),
                 dict(items=[exact(k) for k in keys if k[2] == topic]))

    for i, topic in enumerate(CAMERAS):
        photos(f"fetch_{i}", topic, images)
        photos(f"saved_{i}", topic, saved)
    photos("boundary_images", CAMERAS[0], edge[:2])
    for i, k in enumerate(scans):
        download(f"scan_{i:02d}.npz", "message_by_timestamp", exact(k))
    for prefix, rows in (("camera", anchors(images)), ("boundary", edge)):
        for i, k in enumerate(rows):
            download(f"{prefix}_{i}.npz", "message_by_timestamp", exact(k))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base_url")
    parser.add_argument("indices", type=Path)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    capture(args.base_url, args.indices, args.archive, args.output)
