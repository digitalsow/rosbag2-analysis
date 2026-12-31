"""Offline test of archived message identity in the local Flask client. See README.md."""
from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from zipfile import ZipFile
import copy
import json
import os
import sys
import tempfile

TYPE = "sensor_msgs/msg/PointCloud2"


@contextmanager
def study_directory(path):
    """Like contextlib.chdir, including on the supported Python 3.10."""
    previous = Path.cwd()
    try:
        os.chdir(path)
        yield
    finally:
        os.chdir(previous)


def originals(raw):
    """The expected arrays and headers exist before we create any test files."""
    if raw is None:
        from bag_fixtures import START_NS
        from sensor_fixtures import cloud
        return [("/scanner", TYPE, cloud([xyz]), START_NS) for xyz in [(1, 2, 3), (4, 5, 6)]]
    rows = []
    types = STORE.types
    for p in raw.glob("mixed*.zip"):
        with ZipFile(p) as z:
            for frame in json.loads(z.read("manifest.json"))["frames"]:
                ref, meta = frame["reference"], frame["metadata"]
                stamp = int(meta["header_timestamp_ns"])
                header = types["std_msgs/msg/Header"](
                    types["builtin_interfaces/msg/Time"](*divmod(stamp, 10**9)), meta["frame_id"])
                fields = [types["sensor_msgs/msg/PointField"](**field) for field in meta["fields"]]
                msg = types[TYPE](header, meta["height"], meta["width"], fields, meta["is_bigendian"],
                                  meta["point_step"], meta["row_step"],
                                  np.frombuffer(z.read(frame["file"]), np.uint8), meta["is_dense"])
                rows.append((ref["topic"], TYPE, msg, int(ref["timestamp_ns"])))
    assert len(rows) == len({row[3] for row in rows}) == 15
    assert len({row[0] for row in rows}) == 3 and sum(r[2].width*r[2].height for r in rows) == 120915
    return sorted(rows, key=lambda row: row[3])


def logical(msg):
    s = msg.header.stamp
    layout = {key: getattr(msg, key) for key in
              ("width", "height", "row_step", "point_step", "is_bigendian", "is_dense")}
    layout.update(frame_id=msg.header.frame_id, header_timestamp_ns=str(s.sec*10**9+s.nanosec),
                  fields=[{k: getattr(f, k) for k in ("name", "offset", "datatype", "count")}
                          for f in msg.fields], empty=not (msg.width and msg.height))
    return layout, bytes(msg.data)


def references(file, rows):
    from core.time_utils import ns_to_iso
    from services.topic_indexing import build_topic_index_zip
    import pyarrow.parquet as pq

    index = build_topic_index_zip(bag_dirs=[str(file.parent)], topics=sorted({r[0] for r in rows}),
                                  start_utc=ns_to_iso(rows[0][3]), end_utc=ns_to_iso(rows[-1][3]+1),
                                  include_split=True, include_msg_id=True, unit="ns")
    with ZipFile(index) as arc:
        records = [r for f in arc.namelist() if f.endswith(".parquet")
                   for r in pq.read_table(BytesIO(arc.read(f))).to_pylist()]
    keys = [{k: row[k] for k in proof.FIELDS} for row in records]
    keys.sort(key=lambda r: (r["timestamp_ns"], r["timestamp_ordinal"]))
    assert len(keys) == len(rows)
    for i, ((topic, _, _, t), ref) in enumerate(zip(rows, keys)):
        ordinal = sum(r[0] == topic and r[3] == t for r in rows[:i])
        assert ref == dict(directory=str(file.parent), split=file.name, topic=topic,
                           timestamp_ns=t, timestamp_ordinal=ordinal,
                           message_id=i+1 if file.suffix == ".db3" else None)
    return keys


def request(client, keys, signature=None):
    items = []
    for key in keys:
        item = {k: v for k, v in key.items() if k != "directory"}
        for k in ("timestamp_ns", "message_id"):
            if item[k] is not None:
                item[k] = str(item[k])
        items.append(item)
    payload = dict(bag_directory=keys[0]["directory"], items=items)
    if signature:
        payload["source_signature"] = signature
    with client.post("/pointcloud_frames", json=payload) as reply:
        if reply.status_code != 200:
            assert reply.get_json()["code"] == {
                404: "pointcloud_frame_not_found", 409: "pointcloud_source_changed"}[reply.status_code]
            return reply.status_code, None, []
        with ZipFile(BytesIO(reply.get_data())) as z:
            doc = json.loads(z.read("manifest.json"))
            assert doc["complete"] is True and len(doc["frames"]) == len(keys)
            entries = []
            for key, f in zip(keys, doc["frames"]):
                assert proof.locator(key) == proof.locator(f["reference"])
                data = z.read(f["file"])
                assert len(data) == f["bytes"] and f["ros_type"] == TYPE
                entries.append(proof.entry(f["reference"], TYPE, f["metadata"], data))
            return 200, doc["source_signature"], entries


def convert(file, fmt, output):
    # Read the actual stored CDR in file order. Do not copy the original Python input objects.
    reader = StorageReader()
    reader.open(SimpleNamespace(uri=str(file), storage_id=fmt), None)
    rows = []
    while reader.has_next():
        topic, buf, stamp = reader.read_next()
        rows.append((topic, TYPE, STORE.deserialize_cdr(buf, TYPE), stamp))
    reader.close()
    dest = "sqlite3" if fmt == "mcap" else "mcap"
    target, = sensor_bag(output, dest, rows)
    file.rename(output / (file.name + ".original"))
    return target.rename(file.parent / target.name)


def trial(root, client, fmt, rows, action):
    from core.metadata_cache import bag_signature

    folder = root / action
    folder.mkdir()
    file, = sensor_bag(folder / "bag", fmt, rows)
    keys = references(file, rows)
    expected = [proof.entry(key, TYPE, *logical(row[2])) for key, row in zip(keys, rows)]
    context = dict(archive=f"trial-{fmt}-{len(rows)}", version="1",
                   origin="controlled inputs" if len(rows) == 2 else "B29 arrays reserialised for trial")
    body = proof.evidence(context, expected)
    pin = sha256(body).hexdigest()
    separate = folder / "evidence.json"
    separate.write_bytes(body)
    stats = bag_signature(file.parent)
    initial = file.stat()
    signature = None
    if action != "before_first":
        status, signature, original = request(client, keys)
        assert status == 200 and signature and original == expected
    if action in ("before_first", "replacement", "swap", "header_only", "ordinary"):
        changed = copy.deepcopy(rows)
        if action == "swap":
            assert len(rows) == 2
            changed.reverse()
        elif action == "header_only":
            changed[0][2].header.stamp.nanosec ^= 1
        else:
            changed[0][2].data[0] ^= 1
        copyfile, = sensor_bag(folder / "copy", fmt, changed)
        assert copyfile.stat().st_size == file.stat().st_size
        assert file.read_bytes() != copyfile.read_bytes()
        file.write_bytes(copyfile.read_bytes())
        shift = 2*10**9 if action in ("before_first", "ordinary") else 0
        os.utime(file, ns=(initial.st_atime_ns, initial.st_mtime_ns + shift))
        assert file.stat().st_mtime_ns == initial.st_mtime_ns + shift
    elif action == "rename":
        file = file.rename(file.with_name("renamed" + file.suffix))
    elif action == "convert":
        file = convert(file, fmt, folder / "other")
    else:
        assert action == "untouched"
    same = stats == bag_signature(file.parent)
    status, observed, returned = request(client, keys, signature)
    result = dict(same_file_metadata=same, sent_signature=bool(signature), http=status)
    if signature and not same:
        assert status == 409
    else:
        assert status == 200
        if signature:
            assert signature == observed
    if action in ("rename", "convert"):
        assert status == 409
        result["old_without_signature"] = request(client, keys)[0]
        assert result["old_without_signature"] == 404
        fresh = references(file, rows)
        new_status, _, new = request(client, fresh)
        assert new_status == 200 and len(new) == len(expected)
        assert all(a != b and left == right for (a, left), (b, right) in zip(expected, new))
        diff = proof.compare(separate.read_bytes(), pin, context, new)
        assert len(diff["missing"]) == len(diff["extra"]) == len(rows) and not diff["matched"]
        result.update(new_http=new_status, old_keys_rejected=len(diff["missing"]),
                      fresh_keys_same_content=len(new))
        return result
    if status == 409:
        # Distinguish the service's rejection from the offline content comparison.
        result["without_signature"], _, returned = request(client, keys)
        assert result["without_signature"] == 200
    diff = proof.compare(separate.read_bytes(), pin, context, returned)
    assert not (diff["missing"] or diff["extra"])
    n = 2 if action == "swap" else int(action in ("before_first", "replacement", "ordinary"))
    assert diff["payload"] == sorted(k for k, _ in expected[:n])
    assert diff["layout"] == ([expected[0][0]] if action == "header_only" else [])
    result.update(matched=diff["matched"], payload_changes=len(diff["payload"]),
                  metadata_changes=len(diff["layout"]))
    return result

if __name__ == "__main__":
    if not __debug__ or len(sys.argv) not in (2, 3):
        sys.exit("Pass API_REPO [PRIVATE_CAPTURE] and run without -O")
    api, *extra = [Path(p).resolve(strict=True) for p in sys.argv[1:]]
    if __package__:
        from src.core import recording_evidence as proof
    else:
        import recording_evidence as proof  # standalone study snapshot
    sys.path.insert(0, str(api / "api/tests"))
    import conftest
    import numpy as np
    with TemporaryDirectory() as temp, study_directory(temp):
        root = Path(temp).resolve()
        tempfile.tempdir = str(root)
        os.environ["ROSBAG_CONSOLE_LOG_LEVEL"] = "ERROR"
        os.environ["ROSBAG_LOG_DIR"] = str(root / "logs")
        from sensor_fixtures import STORE, StorageReader, sensor_bag
        from services import pointcloud_frames as pf
        from core import sensor_catalog
        from create_app import create_app
        sensor_catalog.CATALOGS = sensor_catalog.Catalogs(root / "catalogs")
        pf.get_message = lambda typename: typename
        pf.deserialize_message = STORE.deserialize_cdr
        app = create_app()
        app.config.update(TESTING=True)
        client = app.test_client()
        result = {}
        try:
            for raw in [None, *extra]:
                source = "synthetic" if raw is None else "B29"
                rows = originals(raw)
                result[source] = {}
                for fmt in ("sqlite3", "mcap"):
                    base = root / source / fmt
                    base.mkdir(parents=True)
                    cases = ("untouched", "before_first", "ordinary", "replacement", "header_only",
                             "rename", "convert") + (("swap",) if raw is None else ())
                    result[source][fmt] = {case: trial(base, client, fmt, rows, case) for case in cases}
        finally:
            app.extensions["observability"].close()
    print(json.dumps(result, indent=2))
