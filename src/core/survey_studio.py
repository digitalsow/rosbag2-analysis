"""Read local survey data and explicitly selected, verified Studio table segments."""
from dataclasses import dataclass
import csv
import gzip
import hashlib
from io import BytesIO, StringIO
import json
import re
from zipfile import ZipFile

import numpy as np
import pandas as pd

from src.core.survey_consistency import timestamps
from src.core.survey_inputs import STERN


@dataclass(frozen=True)
class Window:
    name: str
    bag: str
    start: int | None
    stop: int | None

    @classmethod
    def parse(cls, name, bag, start, stop):
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
            raise ValueError("Invalid window name")
        if start == stop == "-":
            return cls(name, bag, None, None)
        a, b = pd.Timestamp(start), pd.Timestamp(stop)
        if a.tzinfo is None or b.tzinfo is None or a >= b:
            raise ValueError("Expected increasing timestamps with UTC offsets")
        return cls(name, bag, a.value, b.value)

    def mask(self, time):
        if self.start is None:
            return np.ones(len(time), dtype=bool)
        return (time >= self.start) & (time <= self.stop)


def survey_fixes(work, archive, name, meta):
    """Use the same source priority and archive provenance checks as load_stern."""
    path = work / (name + ".parquet")
    if path.exists():
        return pd.read_parquet(path)
    if archive and (archive / path.name).exists():
        info = json.loads((archive / "manifest.json").read_text(encoding="utf-8-sig"))[name]
        raw = (archive / path.name).read_bytes()
        if (info["topic"] != STERN or info["range_utc"] != meta["time_range"]
                or info["sha256"] != hashlib.sha256(raw).hexdigest()):
            raise ValueError(f"Archive identity mismatch for {name}")
        return pd.read_parquet(BytesIO(raw))
    source = work / (name + ".fix.zip")
    if source.exists():
        with ZipFile(source) as z:
            parts = [p for p in z.namelist() if "gnss_heck" in p and "nav_sat_fix" in p
                     and p.endswith(".parquet")]
            if len(parts) != 1:
                raise ValueError(f"Ambiguous fix export for {name}")
            return pd.read_parquet(BytesIO(z.read(parts[0])))
    return None


def channel_index(source, key, meta, topic, expected):
    """Verify the complete topic identity before any time slicing."""
    member = topic.strip("/").replace("/", "__") + "__index.parquet"
    with ZipFile(source) as z:
        if z.namelist().count(member) != 1:
            raise ValueError(f"Missing or duplicate {member}")
        index = pd.read_parquet(BytesIO(z.read(member)),
                                columns=["directory", "topic", "split", "timestamp_ns"])
    a, b = [pd.Timestamp(t).value for t in meta["time_range"]]
    if (len(index) != expected or index.isna().any().any()
            or not index.directory.eq(key).all() or not index.topic.eq(topic).all()
            or not index.split.isin(meta["relative_file_paths"]).all()
            or not index.timestamp_ns.between(a, b).all()):
        raise ValueError(f"Index identity mismatch for {topic}")
    timestamps(index)
    return index[["timestamp_ns", "split"]].reset_index(drop=True)


def _read_chunk(path, record, topic, expected):
    size = int(record.bytes)
    if size <= 0 or size > 12 * 1024**2 or path.stat().st_size != size:
        raise ValueError(f"Unexpected size of {path.name}")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != record.sha256:
        raise ValueError(f"SHA-256 mismatch for {path.name}")
    with gzip.GzipFile(fileobj=BytesIO(raw)) as stream:
        table = stream.read(12 * 1024**2 + 1)
    if len(table) > 12 * 1024**2:
        raise ValueError("Studio table too large")
    names = next(csv.reader(StringIO(table.decode("utf-8-sig"))), [])
    cols = ["bag_timestamp_ns"] + (["linear.x", "linear.y"] if topic == "twist" else ["level", "message"])
    if len(set(names)) != len(names) or not set(cols).issubset(names):
        raise ValueError(f"Unexpected columns in {path.name}")
    df = pd.read_csv(BytesIO(table), usecols=cols, keep_default_na=False,
                     dtype={"bag_timestamp_ns": "string"})
    if not df.bag_timestamp_ns.str.fullmatch(r"\d+").all():
        raise ValueError("Invalid recorder timestamp")
    df["bag_timestamp_ns"] = df.bag_timestamp_ns.astype("int64")
    if not np.array_equal(df.bag_timestamp_ns, expected):
        raise ValueError(f"Time index mismatch for {path.name}")
    return df


def read_window(directory, manifest, window, topic, index):
    """A missing tail stays missing. The returned index is the full topic row number."""
    records = manifest.loc[(manifest.window == window.name) & (manifest.topic == topic)]
    time = timestamps(index)
    rows = np.flatnonzero(window.mask(time))
    base = directory / window.name
    prefix = f"data-gps_data-gnss_heck-{topic}-"
    paths = sorted(base.glob(prefix + "*.csv.gz"))
    if not paths:
        return None
    if (len(paths) > len(records) or len(records) != (len(rows) + 4999) // 5000
            or not index.timestamp_ns.is_monotonic_increasing):
        raise ValueError(f"Inconsistent segment inventory for {window.name}/{topic}")
    if index.timestamp_ns.iloc[rows].duplicated().any():
        raise ValueError("Ambiguous recorder timestamp without split in Studio table")
    chunks = []
    for i, path in enumerate(paths):
        if path.name != f"{prefix}{i:05d}.csv.gz":
            raise ValueError(f"Nonconsecutive Studio parts in {window.name}")
        ids = rows[5000*i:5000*(i+1)]
        part = _read_chunk(path, records.iloc[i], topic, time[ids])
        part.index = ids
        chunks.append(part)
    return pd.concat(chunks)
