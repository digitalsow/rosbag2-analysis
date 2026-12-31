"""Wire-format helpers: nullable image references, index ZIPs and PointCloud2."""
import io
import zipfile
import shutil
import tempfile
from numbers import Integral

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from src.core.pipeline_result import OperationError
from src.core.observability import measure


def pointcloud_reference(row):
    """Keep exact API references out of float timestamps and nearest lookups."""
    result = {}
    for key in ("directory", "topic", "split"):
        value = row.get(key)
        if not isinstance(value, str) or not value:
            raise OperationError("missing_identity", f"Pointcloud reference needs {key}")
        result[key] = value
    if "/" in result["split"] or "\\" in result["split"] or result["split"] in (".", ".."):
        raise OperationError("missing_identity", "Pointcloud split must be a file name")
    for key in ("timestamp_ns", "timestamp_ordinal", "message_id"):
        value = row.get(key)
        if key == "message_id" and (value is None or pd.isna(value)):
            continue
        if isinstance(value, (bool, np.bool_)) or not isinstance(value, Integral):
            raise OperationError("missing_identity", f"Pointcloud reference needs exact integer {key}")
        if key != "timestamp_ns" and value < 0:
            raise OperationError("missing_identity", f"Invalid {key}")
        result[key] = int(value)
    return result


INDEX_COLUMNS = ('directory', 'bag_id', 'topic', 'split', 'timestamp', 'timestamp_ns',
                 'timestamp_ordinal', 'message_id', 'storage_id', 'frame_id', 'header_timestamp_ns')


class _SeekableReader:
    """Read-only file protocol for Python 3.10's incomplete spool interface.

    ZIP and Arrow need capability methods absent from SpooledTemporaryFile
    before Python 3.11. Delegate IO without copying data or owning the stream.
    """
    def __init__(self, stream):
        self.stream = stream

    def __getattr__(self, name):
        return getattr(self.stream, name)

    def seekable(self):
        self.stream.tell()  # Preserve closed-stream errors.
        return True

    def readable(self):
        self.stream.tell()
        return True

    def writable(self):
        return False


def _reader(stream):
    return stream if hasattr(stream, 'seekable') and hasattr(stream, 'readable') else _SeekableReader(stream)


def iter_parquet_batches(payload, max_uncompressed_bytes=8 << 30, *, columns=None,
                         batch_size=65536, index_only=False):
    """Lazily decode bounded Arrow batches from raw Parquet or ZIP members.

    The caller owns an input spool. The generator owns ZIP/member spools and
    releases them on exhaustion or close. Optional projection avoids decoding
    unused columns; integer identities never pass through float64.
    """
    if type(batch_size) is not int or not 1 <= batch_size <= 1_000_000:
        raise ValueError('Parquet batch_size must be an integer from 1 to 1000000')
    source = _reader(io.BytesIO(payload) if isinstance(payload, (bytes, bytearray)) else payload)
    def frames(stream):
        with measure('parquet.open'):
            reader = pq.ParquetFile(_reader(stream))
        selected = ([key for key in INDEX_COLUMNS if key in reader.schema_arrow.names] if index_only else columns)
        metadata = {key: value.decode() for key in ('rosbag_topic', 'rosbag_kind', 'rosbag_source_rate', 'rosbag_sampling_origin_ns')
                    if (value := (reader.schema_arrow.metadata or {}).get(key.encode()))}
        iterator = iter(reader.iter_batches(batch_size=batch_size, columns=selected))
        emitted = False
        while True:
            with measure('parquet.decode'):
                batch = next(iterator, None)
                if batch is None:
                    break
                result = batch.to_pandas(types_mapper=lambda dtype: pd.Int64Dtype() if dtype == pa.int64() else None)
                result.attrs.update(metadata)
            emitted = True
            yield result
        if not emitted:
            table = reader.schema_arrow.empty_table()
            if selected is not None:
                table = table.select(selected)
            result = table.to_pandas(types_mapper=lambda dtype: pd.Int64Dtype() if dtype == pa.int64() else None)
            result.attrs.update(metadata)
            yield result
    source.seek(0)
    magic = source.read(4)
    source.seek(0)
    if magic == b"PAR1":
        for frame in frames(source):
            yield None, frame
        return
    with zipfile.ZipFile(source) as archive:
        if sum(info.file_size for info in archive.infolist()) > max_uncompressed_bytes:
            raise ValueError("Uncompressed API ZIP exceeds byte limit")
        names = set()
        for info in archive.infolist():
            if not info.filename.endswith(".parquet"):
                continue
            if info.filename in names:
                raise ValueError("Duplicate Parquet entry in API ZIP")
            names.add(info.filename)
            with archive.open(info) as member, tempfile.SpooledTemporaryFile(max_size=8 << 20) as spool:
                with measure('archive.member_spool'):
                    shutil.copyfileobj(member, spool, length=1024 * 1024)
                spool.seek(0)
                for frame in frames(spool):
                    yield info.filename, frame


def parquet_frames(payload, max_uncompressed_bytes=8 << 30):
    """Compatibility adapter: one complete DataFrame per member, in source order."""
    from itertools import groupby
    result = []
    for name, group in groupby(iter_parquet_batches(payload, max_uncompressed_bytes), key=lambda item: item[0]):
        chunks = [frame for _, frame in group]
        result.append((name, chunks[0] if len(chunks) == 1 else pd.concat(chunks, ignore_index=True)))
    return result


def normalize_image_items(items):
    normalized = []
    for item in items:
        split = item.get("split")
        if not isinstance(split, str) or not split:
            raise ValueError("Image index row has no split")
        ref = {"split": split}
        if isinstance(item.get("topic"), str):
            ref["topic"] = item["topic"]
        directory = item.get("directory")
        if directory is not None and not pd.isna(directory):
            ref["directory"] = str(directory)
        mid = item.get("message_id")
        if mid is not None and not pd.isna(mid):
            if isinstance(mid, (bool, np.bool_)):
                raise ValueError("Image ID must be an integer")
            if isinstance(mid, (float, np.floating)) and (not float(mid).is_integer() or abs(mid) > 2**53):
                raise ValueError("Image ID has lost integer precision")
            ref["message_id"] = int(mid)
        stamp = item.get("timestamp_ns")
        if stamp is not None and not pd.isna(stamp):
            if isinstance(stamp, (float, np.floating, bool, np.bool_)):
                raise ValueError("timestamp_ns must be an integer, not a float")
            ref["timestamp_ns"] = int(stamp)
        else:
            stamp = item.get("timestamp")
            if stamp is not None and not pd.isna(stamp):
                parsed = pd.to_datetime(stamp, utc=True, errors="raise")
                ref["timestamp_ns"] = int(parsed.value)
        ordinal = item.get("timestamp_ordinal")
        if ordinal is not None and not pd.isna(ordinal):
            if isinstance(ordinal, (bool, np.bool_)) or int(ordinal) != ordinal or int(ordinal) < 0:
                raise ValueError("timestamp_ordinal must be a non-negative integer")
            ref["timestamp_ordinal"] = int(ordinal)
        if split.lower().endswith(".mcap"):
            if "timestamp_ns" not in ref:
                raise ValueError("MCAP references require an exact recording timestamp")
            ref.pop("message_id", None)
        elif "message_id" not in ref:
            raise ValueError("DB3 references require message_id")
        normalized.append(ref)
    if not normalized:
        raise ValueError("No image references selected")
    return normalized


def structured_pointcloud(data, meta):
    step, width, height = int(meta.get("point_step", 0)), int(meta.get("width", 0)), int(meta.get("height", 1))
    if step < 0 or width < 0 or height < 0 or (step == 0 and width * height):
        raise ValueError("Invalid pointcloud dimensions")
    types = {1: "i1", 2: "u1", 3: "i2", 4: "u2", 5: "i4", 6: "u4", 7: "f4", 8: "f8"}
    names, formats, offsets = [], [], []
    for field in meta.get("fields", []):
        code, count, offset = int(field["datatype"]), int(field["count"]), int(field["offset"])
        if code not in types or count < 1 or offset < 0:
            raise ValueError("Invalid PointField")
        dtype = np.dtype(types[code]).newbyteorder(">" if meta.get("is_bigendian") else "<")
        if offset + count * dtype.itemsize > step or field["name"] in names:
            raise ValueError("Invalid PointField layout")
        names.append(field["name"])
        formats.append(dtype if count == 1 else (dtype, (count,)))
        offsets.append(offset)
    dtype = np.dtype(dict(names=names, formats=formats, offsets=offsets, itemsize=step))
    row_step = int(meta.get("row_step", width * step))
    raw = data.tobytes() if isinstance(data, np.ndarray) else data
    if row_step < width * step or len(raw) != height * row_step:
        raise ValueError("Pointcloud buffer/row_step mismatch")
    if not width or not height:
        return np.empty(0, dtype=dtype)
    return np.ndarray((height, width), dtype=dtype, buffer=raw, strides=(row_step, step)).reshape(-1)
