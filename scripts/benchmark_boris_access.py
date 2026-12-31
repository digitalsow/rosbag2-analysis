"""Matched direct and loopback HTTP retrieval benchmark. No live vessel access.

Run from the postprocessing repository as a module or from the study directory
as a script. Only the exact precomputed requests are admitted by the local WSGI
wrapper. Each measured observation must pass the byte and metadata checks.
"""
from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import csv
import gc
import hashlib
from http.client import HTTPConnection
from importlib.metadata import version
from io import BytesIO
from itertools import count
import json
import os
from pathlib import Path
import platform
import random
import secrets
import sqlite3
import sys
import tempfile
from threading import Barrier, Event, Thread
from time import perf_counter_ns
import tracemalloc
from zipfile import ZipFile

if __package__:
    from scripts import check_boris_storage as source
    from src.core import recording_evidence as proof
else:
    import binding as source
    import recording_evidence as proof

NS = 10**9
SEED = 17122026
TYPE = "sensor_msgs/msg/PointCloud2"
ROUTE = "/pointcloud_frames"


def groups(sizes):
    if len(sizes) != 15 or min(sizes) <= 0:
        raise ValueError("Expected 15 nonempty scans")
    order = list(reversed(range(15)))
    return {"small": [[sizes.index(min(sizes))]], "large": [[sizes.index(max(sizes))]],
            "three": [order[:3]], "all": [order],
            "five_batches": [order[i:i+3] for i in range(0, 15, 3)],
            "singles": [[i] for i in order]}


def synthetic():
    from sensor_fixtures import cloud
    import numpy as np
    # Public smoke test with its own sizes and times. Never pool with vessel results.
    result = []
    rng = np.random.default_rng(SEED)
    for i in range(15):
        stamp = 1_700_000_000_000_000_000 + i*100_000_000
        xyz = rng.random(((5000, 21000, 5400)[i % 3] + i, 3), dtype=np.float32)
        result.append((f"/test_{i % 3}", TYPE, cloud(xyz, stamp), stamp))
    return result


def selection(keys):
    items = []
    for key in keys:
        item = {k: v for k, v in key.items() if k != "directory"}
        for k in ("timestamp_ns", "message_id"):
            if item[k] is not None:
                item[k] = str(item[k])
        items.append(item)
    return json.dumps(dict(bag_directory=keys[0]["directory"], items=items),
                      separators=(",", ":")).encode()


def decode(raw):
    return source.logical(source.STORE.deserialize_cdr(raw, TYPE))


class ReadCounter:
    """Bytes delivered by read(), not physical I/O or Python buffered read-ahead."""
    def __init__(self, stream):
        self.stream = stream
        self.n = 0

    def read(self, size=-1):
        block = self.stream.read(size)
        self.n += len(block)
        return block

    def __getattr__(self, name):
        return getattr(self.stream, name)


def direct_sqlite(path, keys):
    from core.storage_access import sqlite_readonly
    result, total = [], 0
    with sqlite_readonly(path) as con:
        for key in keys:
            stamp, topic, kind, ordinal, data = con.execute(
                "SELECT m.timestamp,t.name,t.type,(SELECT COUNT(*) FROM messages p WHERE "
                "p.topic_id=m.topic_id AND p.timestamp=m.timestamp AND p.id<m.id),m.data "
                "FROM messages m JOIN topics t ON m.topic_id=t.id WHERE m.id=?",
                (key["message_id"],)).fetchone()
            assert (stamp, topic, kind, ordinal) == (key["timestamp_ns"], key["topic"], TYPE,
                                                    key["timestamp_ordinal"])
            total += len(data)
            result.append(decode(data))
    return result, total


def direct_mcap(path, keys):
    from mcap.reader import make_reader
    stamps = [r["timestamp_ns"] for r in keys]
    wanted = [(r["topic"], r["timestamp_ns"], r["timestamp_ordinal"]) for r in keys]
    with path.open("rb") as f:
        stream = ReadCounter(f)
        reader = make_reader(stream, validate_crcs=True)
        assert reader.get_summary().chunk_indexes
        # The time window is half-open. Collect in physical order, then restore request order.
        rows = reader.iter_messages(topics=sorted({r["topic"] for r in keys}),
                                    start_time=min(stamps), end_time=max(stamps)+1, log_time_order=False)
        found, seen = {}, Counter()
        for schema, channel, msg in rows:
            assert schema.name == TYPE
            prefix = (channel.topic, msg.log_time)
            k = (*prefix, seen[prefix])
            seen[prefix] += 1
            if k in wanted:
                found[k] = decode(msg.data)
        return [found[k] for k in wanted], stream.n


def shared_mcap(path, keys):
    """Call the API's actual lower-level MCAP reader without HTTP or ZIP."""
    from core import camera_storage as storage
    budget = storage.Budget()
    positions = storage.exact_mcap_positions(path, keys, budget, {TYPE})
    result = []
    with storage.PayloadReader([path], budget) as reader:
        for k in keys:
            row = positions[(k["topic"], k["timestamp_ns"], k["timestamp_ordinal"])]
            result.append(decode(reader.fetch(dict(row, split_rank=0))))
    return result, budget.bytes


def reset_cache(directory):
    from core import sensor_cache, sensor_catalog
    sensor_cache.CHUNKS = sensor_cache.ByteCache(256 << 20, name="sensor_chunk_cache")
    sensor_cache.POSITIONS = sensor_cache.ByteCache(32 << 20, name="sensor_position_cache", ttl=3600)
    sensor_catalog.CATALOGS = sensor_catalog.Catalogs(directory)


class Endpoint:
    """Ephemeral local endpoint. No other operations or input paths are accepted."""
    def __init__(self, app, allowed):
        self.app, self.allowed = app, allowed
        self.secret = secrets.token_hex(24)
        self.pending = {}
        self.ids = count()

    def __call__(self, environ, start_response):
        key = environ.get("HTTP_X_CLIENT_REQUEST_ID")
        if (environ.get("HTTP_X_STUDY") != self.secret or key not in self.pending
                or environ["REQUEST_METHOD"] != "POST" or environ["PATH_INFO"] != ROUTE
                or environ["QUERY_STRING"] or environ.get("CONTENT_TYPE") != "application/json"
                or environ.get("CONTENT_LENGTH") != str(len(self.pending[key][0]))):
            start_response("404 Not Found", [("Content-Length", "0")])
            return []
        raw, finished, metrics = self.pending[key]
        if environ["wsgi.input"].read(len(raw)) != raw:
            start_response("400 Bad Request", [("Content-Length", "0")])
            return []
        environ["wsgi.input"] = BytesIO(raw)
        response = self.app(environ, start_response)

        def deliver():
            try:
                yield from response
            finally:
                response.close()
                metrics.update(response.state["metrics"].counts)
                finished.set()
        return deliver()

    def fetch(self, body):
        assert body in self.allowed
        key = str(next(self.ids))
        done, metrics = Event(), {}
        self.pending[key] = (body, done, metrics)
        client = HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            client.request("POST", ROUTE, body=body, headers={"Content-Type": "application/json",
                           "X-Study": self.secret, "X-Client-Request-ID": key, "Connection": "close"})
            response = client.getresponse()
            data = response.read()
            assert int(response.getheader("Content-Length")) == len(data)
            return response.status, data, (key, done, metrics)
        finally:
            client.close()

    def counters(self, record):
        key, done, metrics = record
        if not done.wait(timeout=30):
            raise RuntimeError("Missing completion metrics")
        del self.pending[key]
        return metrics


@contextmanager
def serve(app, allowed):
    from werkzeug.serving import make_server, WSGIRequestHandler

    class Quiet(WSGIRequestHandler):
        def log(self, *args, **kwargs):
            pass

    endpoint = Endpoint(app, allowed)
    server = make_server("127.0.0.1", 0, endpoint, threaded=True, request_handler=Quiet)
    endpoint.port = server.server_port
    worker = Thread(target=server.serve_forever, kwargs={"poll_interval": .03}, daemon=True)
    worker.start()
    try:
        yield endpoint
    finally:
        server.shutdown()
        worker.join()
        server.server_close()


def unpack(data, keys):
    with ZipFile(BytesIO(data)) as z:
        doc = json.loads(z.read("manifest.json"))
        frames = doc["frames"]
        assert doc["complete"] is True and len(frames) == len(keys)
        result = []
        for frame, key in zip(frames, keys):
            ref = frame["reference"].copy()
            for field in ("timestamp_ns", "message_id"):
                if ref[field] is not None:
                    assert type(ref[field]) in (str, int)
                    ref[field] = int(ref[field])
            assert frame["ros_type"] == TYPE and ref == key
            buf = z.read(frame["file"])
            assert len(buf) == frame["bytes"]
            result.append((frame["metadata"], buf))
        return result

def validate(actual, expected):
    if actual != expected:
        raise ValueError("Wrong order, point layout, header or sensor bytes")


def run_once(endpoint, plan, mode, trace=False, barrier=None):
    """Time from already selected references to returned metadata and byte arrays."""
    path, batches, expected = plan
    if barrier is not None:
        barrier.wait(timeout=45)
    if trace:
        tracemalloc.start()
    start = perf_counter_ns()
    rows, requests, read = [], [], 0
    tx = rx = 0
    status = 200
    for keys in batches:
        assert all(r["directory"] == str(path.parent) and r["split"] == path.name for r in keys)
        if mode == "http":
            body = selection(keys)
            status, data, record = endpoint.fetch(body)
            requests.append(record)
            tx += len(body)
            rx += len(data)
            if status != 200:
                assert status == 429 and json.loads(data)["code"] == "pointcloud_busy"
                assert len(batches) == 1
                break
            rows.extend(unpack(data, keys))
        else:
            fetch = shared_mcap if mode == "shared" else (
                direct_sqlite if path.suffix == ".db3" else direct_mcap)
            result, n = fetch(path, keys)
            rows.extend(result)
            read += n
    stop = perf_counter_ns()
    peak = tracemalloc.get_traced_memory()[1] if trace else None
    if trace:
        tracemalloc.stop()
    # Wait for the WSGI accounting hook only after stopping the client timer.
    reports = [endpoint.counters(r) for r in requests]
    if status == 200:
        validate(rows, expected)
        if mode == "http":
            read = sum(r["pointcloud_read_bytes"] for r in reports)
            assert sum(r["output_bytes"] for r in reports) == rx
    else:
        assert not rows
        read = None
    return dict(start=start, stop=stop, elapsed_ns=stop-start, status=status,
                scans=len(rows), payload_bytes=sum(len(buf) for _, buf in rows),
                logical_read_bytes=read, request_bytes=tx, response_bytes=rx,
                calls=len(batches), traced_peak_bytes=peak)


def round_of_runs(pool, endpoint, plan, mode, workers, trace=False):
    if workers == 1:
        results = [run_once(endpoint, plan, mode, trace)]
    else:
        assert not trace
        barrier = Barrier(workers)
        tasks = [pool.submit(run_once, endpoint, plan, mode, False, barrier) for _ in range(workers)]
        results = [t.result() for t in tasks]
    wall = max(row["stop"] for row in results) - min(row["start"] for row in results)
    for row in results:
        del row["stop"], row["start"]
        row["wave_ns"] = wall
    return results


def conditions(fmt):
    """(selection, route, application cache, simultaneous clients)."""
    modes = ["direct", "http"] + (["shared"] if fmt == "mcap" else [])
    result = []
    for mode in modes:
        state = "primed" if fmt == "mcap" and mode != "direct" else "reopen"
        for name in ("small", "large", "three", "all", "five_batches", "singles"):
            # Compare the same 15 scans in 15, 5 and 1 calls over HTTP.
            if name in ("five_batches", "singles") and mode != "http":
                continue
            result.append((name, mode, state, 1))
        if mode != "shared":
            result.extend(("all", mode, state, n) for n in (2, 4))
        if state == "primed":
            result.append(("all", mode, "empty", 1))
    return result


def benchmark(root, app, original, repeats, memory_runs, writer):
    from sensor_fixtures import sensor_bag

    inputs = [source.logical(r[2]) for r in original]
    sizes = [len(buf) for _, buf in inputs]
    batches = groups(sizes)
    assert len({r[3] for r in original}) == 15
    files, plans, allowed = {}, {}, set()
    for fmt in ("sqlite3", "mcap"):
        path, = sensor_bag(root / fmt, fmt, original)
        keys = source.references(path, original)
        files[fmt] = dict(file_bytes=path.stat().st_size,
                          sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        for name, partitions in batches.items():
            selections = [[keys[i] for i in part] for part in partitions]
            expected = [inputs[i] for part in partitions for i in part]
            plans[fmt, name] = (path, selections, expected)
            allowed.update(selection(part) for part in selections)

    schedule = [(fmt, *condition) for fmt in files for condition in conditions(fmt)]
    rng = random.Random(SEED)
    generations = count()
    with serve(app, allowed) as endpoint, ThreadPoolExecutor(max_workers=4) as pool:
        def execute(condition, stage, iteration):
            fmt, name, mode, state, workers = condition
            plan = plans[fmt, name]
            if fmt == "mcap" and mode != "direct":
                reset_cache(root / f"catalog-{next(generations)}")
                if state == "primed":
                    # Prime exactly the measured selection, including its set of topics.
                    warm = run_once(endpoint, plan, mode)
                    assert warm["status"] == 200
            if stage == "memory":
                gc.collect()
            measured = round_of_runs(pool, endpoint, plan, mode, workers, stage == "memory")
            if workers == 1:
                assert measured[0]["status"] == 200
            if stage != "preflight":
                for i, sample in enumerate(measured):
                    writer.writerow(dict(stage=stage, iteration=iteration, fmt=fmt, selection=name,
                                         route=mode, cache=state, clients=workers, participant=i, **sample))

        for condition in schedule:
            if condition[-1] == 1:
                execute(condition, "preflight", 0)
        print("Preflight passed for both formats and all serial paths", flush=True)
        for stage, rounds in (("timing", repeats), ("memory", memory_runs)):
            for iteration in range(1, rounds+1):
                order = [c for c in schedule if stage == "timing" or c[-1] == 1]
                rng.shuffle(order)
                for condition in order:
                    execute(condition, stage, iteration)
                print(stage, iteration, "of", rounds, flush=True)
    return dict(inputs=sizes, selections=batches, files=files, timing_rounds=repeats,
                memory_rounds=memory_runs, seed=SEED)


COLUMNS = ("stage iteration fmt selection route cache clients participant elapsed_ns status scans "
           "payload_bytes logical_read_bytes request_bytes response_bytes calls traced_peak_bytes wave_ns").split()


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("api", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--capture", type=Path, help="Private raw directory. Omit for a synthetic test.")
    parser.add_argument("--rounds", default=15, type=int)
    parser.add_argument("--memory", default=3, type=int)
    args = parser.parse_args()
    if not __debug__ or args.rounds < 1 or args.memory < 1:
        sys.exit("Run without -O and with positive repetition counts")
    api = args.api.resolve(strict=True)
    capture = args.capture.resolve(strict=True) if args.capture else None
    dest = args.destination.resolve()
    sys.path.insert(0, str(api / "api/tests"))
    import conftest
    import numpy as np
    source.np, source.proof = np, proof
    dest.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as temp, source.study_directory(temp):
        root = Path(temp).resolve()
        tempfile.tempdir = str(root)
        os.environ["ROSBAG_LOG_DIR"] = str(root / "logs")
        os.environ["ROSBAG_CONSOLE_LOG_LEVEL"] = "ERROR"
        from sensor_fixtures import STORE
        from services import pointcloud_frames as pf
        from create_app import create_app
        source.STORE = STORE
        pf.get_message = lambda typename: typename
        pf.deserialize_message = STORE.deserialize_cdr
        original = source.originals(capture) if capture else synthetic()
        app = create_app()
        try:
            with (dest / "observations.csv").open("x", encoding="utf-8", newline="") as file:
                writer = csv.DictWriter(file, fieldnames=COLUMNS, lineterminator="\n")
                writer.writeheader()
                summary = benchmark(root, app, original, args.rounds, args.memory, writer)
        finally:
            app.extensions["observability"].close()
    summary.update(sample="B29" if capture else "synthetic", python=sys.version.split()[0],
                   os=platform.system(), os_release=platform.release(), arch=platform.machine(),
                   logical_cpus=os.cpu_count(), sqlite=sqlite3.sqlite_version,
                   packages={k: version(k) for k in ("mcap", "flask", "werkzeug", "rosbags", "numpy", "pyarrow")})
    (dest / "setup.json").write_text(json.dumps(summary, indent=2)+"\n", encoding="utf-8")


if __name__ == "__main__":
    main()
