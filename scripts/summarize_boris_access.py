"""Verify the complete benchmark matrix and summarise it without vessel data or ROS."""
from collections import Counter, defaultdict
import csv
from hashlib import sha256
import json
from pathlib import Path
from statistics import median, quantiles
import sys

if __package__:
    from scripts.benchmark_boris_access import COLUMNS, conditions, groups
else:
    from benchmark import COLUMNS, conditions, groups


def require(ok, message):
    if not ok:
        raise ValueError(message)


def parse(path):
    with path.open(encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file)
        require(reader.fieldnames == COLUMNS, "Unexpected columns")
        for record in reader:
            for field in COLUMNS:
                if field not in ("stage", "fmt", "selection", "route", "cache"):
                    record[field] = None if record[field] == "" else int(record[field])
            yield record


def interval(samples):
    if not samples:
        return None
    ms = [v / 1e6 for v in samples]
    quartiles = quantiles(ms, n=4, method="inclusive") if len(ms) > 1 else ms * 3
    return [round(a, 4) for a in quartiles]


def summarise(directory):
    setup = json.loads((directory / "setup.json").read_text(encoding="utf-8"))
    path = directory / "observations.csv"
    sizes = setup["inputs"]
    require(setup["selections"] == groups(sizes), "Selection plan changed")
    matrix = {}
    for fmt in ("sqlite3", "mcap"):
        for name, mode, state, clients in conditions(fmt):
            for stage in (["timing", "memory"] if clients == 1 else ["timing"]):
                for i in range(1, setup[stage+"_rounds"]+1):
                    matrix[stage, i, fmt, name, mode, state, clients] = {}
    counts = Counter()
    for r in parse(path):
        k = tuple(r[p] for p in ("stage", "iteration", "fmt", "selection", "route", "cache", "clients"))
        stage, _, fmt, name, mode, state, clients = k
        require(k in matrix and r["participant"] not in matrix[k], "Unexpected or duplicate observation")
        require(r["elapsed_ns"] > 0 and r["wave_ns"] >= r["elapsed_ns"], "Invalid duration")
        require((r["traced_peak_bytes"] is None if stage == "timing" else r["traced_peak_bytes"] > 0),
                "Memory observations must be separate")
        plan = setup["selections"][name]
        expect = [sizes[i] for batch in plan for i in batch]
        require(r["calls"] == len(plan), "Wrong partition")
        if mode == "http":
            require(r["request_bytes"] > 0 and r["response_bytes"] > r["payload_bytes"], "Missing HTTP bytes")
        else:
            require(r["request_bytes"] == r["response_bytes"] == 0, "Unexpected transport")
        if r["status"] == 200:
            require((r["scans"], r["payload_bytes"]) == (len(expect), sum(expect)), "Incomplete success")
            require(r["logical_read_bytes"] >= 0, "Missing read metrics")
        else:
            require(mode == "http" and clients > 1 and r["status"] == 429 and r["scans"] == r["payload_bytes"] == 0
                    and r["logical_read_bytes"] is None, "Unexpected rejection or partial output")
        matrix[k][r["participant"]] = r
        counts[stage+"_attempts"] += 1
        counts[stage+"_scans"] += r["scans"]
        if mode == "http":
            counts[stage+"_http_calls"] += r["calls"]
            counts[stage+"_http_429"] += int(r["status"] == 429)

    aggregated = defaultdict(list)
    memory = defaultdict(list)
    for (stage, i, *condition), wave in matrix.items():
        key = tuple(condition)
        require(set(wave) == set(range(key[-1])), "Incomplete wave")
        require(len({x["wave_ns"] for x in wave.values()}) == 1, "Conflicting elapsed times")
        if stage == "memory":
            memory[key].append(wave[0]["traced_peak_bytes"])
        else:
            aggregated[key].append(list(wave.values()))
    conditions_out = []
    serial = {}
    for key, waves in aggregated.items():
        fmt, name, mode, state, clients = key
        rows = [r for wave in waves for r in wave]
        good = [r for r in rows if r["status"] == 200]
        rejected = [r for r in rows if r["status"] == 429]
        elapsed = sum(wave[0]["wave_ns"] for wave in waves) / 1e9
        if clients == 1:
            serial[key[:-1]] = [r["elapsed_ns"] for r in rows]
        metrics = {k: median([r[k] for r in good]) if good else None
                   for k in ("payload_bytes", "logical_read_bytes", "request_bytes", "response_bytes")}
        conditions_out.append(dict(fmt=fmt, selection=name, route=mode, cache=state, clients=clients,
                                   attempts=len(rows), successes=len(good), rejected=len(rejected),
                                   success_ms_q1_median_q3=interval([r["elapsed_ns"] for r in good]),
                                   rejected_ms_q1_median_q3=interval([r["elapsed_ns"] for r in rejected]),
                                   median_success_bytes=metrics,
                                   scans_per_s=round(sum(r["scans"] for r in good) / elapsed, 3),
                                   point_MiB_per_s=round(sum(r["payload_bytes"] for r in good) / elapsed / 2**20, 3),
                                   traced_peak_bytes_median=median(memory[key]) if clients == 1 else None))
    ratios = {}
    for fmt in ("sqlite3", "mcap"):
        state = "primed" if fmt == "mcap" else "reopen"
        full = serial[fmt, "all", "http", state]
        for label, other in [("singles", serial[fmt, "singles", "http", state]),
                             ("five_batches", serial[fmt, "five_batches", "http", state]),
                             ("direct", serial[fmt, "all", "direct", "reopen"])]:
            paired = [x/y for x, y in zip(other, full, strict=True)]
            ratios[fmt+"_"+label+"_over_one_batch"] = dict(median=round(median(paired), 5),
                                                            one_batch_faster=sum(x > 1 for x in paired))
    return dict(sample=setup["sample"], observations_sha256=sha256(path.read_bytes()).hexdigest(),
                counts=dict(counts), ratios=ratios, conditions=conditions_out)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Pass the directory containing observations.csv and setup.json")
    print(json.dumps(summarise(Path(sys.argv[1])), indent=2))
