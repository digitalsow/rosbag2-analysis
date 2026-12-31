"""Versioned, bounded PointCloud2 batches and lazy prefetched consumption."""
from dataclasses import dataclass
from itertools import islice
import io
import json
import re
import zipfile

import numpy as np

from src.core.api_formats import pointcloud_reference, structured_pointcloud
from src.core.prefetch import Prefetch
from src.core.pipeline_result import OperationError
from src.core.observability import measure

FIELDS = ("directory", "split", "topic", "timestamp_ns", "timestamp_ordinal", "message_id")


def key(ref):
    return tuple(ref.get(k) for k in FIELDS)


def wire(ref):
    normalized = pointcloud_reference(ref)
    result = {k: v for k, v in normalized.items() if k != "directory"}
    for name in ("timestamp_ns", "message_id"):
        if name in result:
            result[name] = str(result[name])
    return result


@dataclass
class PointcloudBatch:
    payload: bytes
    frames: list
    source_signature: str

    def contains(self, reference):
        return any(key(frame["reference"]) == key(reference) for frame in self.frames)

    def decode(self, reference):
        with measure('pointcloud.decode', topic=reference.get('topic')):
            return self._decode(reference)

    def _decode(self, reference):
        frame = next((frame for frame in self.frames if key(frame["reference"]) == key(reference)), None)
        if frame is None:
            raise OperationError("missing_identity", "Pointcloud is absent from the batch")
        with zipfile.ZipFile(io.BytesIO(self.payload)) as archive:
            raw = archive.read(frame["file"])
        meta = dict(frame["metadata"], reference=frame["reference"], ros_type=frame["ros_type"],
                    recording_timestamp_ns=frame["reference"]["timestamp_ns"])
        try:
            pc = structured_pointcloud(raw, meta)
            if meta.get("empty") is not (len(pc) == 0):
                raise ValueError("Pointcloud empty flag disagrees with layout")
            if not all(k in (pc.dtype.names or ()) and pc[k].ndim == 1 for k in ("x", "y", "z")) and len(pc):
                raise ValueError("Pointcloud requires scalar x/y/z fields")
            xyz = (np.column_stack([pc[k] for k in ("x", "y", "z")]).astype(np.float32)
                   if len(pc) else np.empty((0, 3), np.float32))
        except (ValueError, TypeError, KeyError) as exc:
            raise OperationError("invalid_data", f"Invalid PointCloud2 batch: {exc}") from exc
        return xyz, meta


def parse_batch(payload, references, max_bytes, expected=None):
    try:
        if len(payload) > max_bytes:
            raise ValueError("Pointcloud ZIP exceeds requested byte limit")
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            infos = archive.infolist()
            names = [info.filename for info in infos]
            if (len(names) != len(set(names)) or any(info.compress_type != zipfile.ZIP_STORED for info in infos)
                    or sum(info.file_size for info in infos) > max_bytes):
                raise ValueError("Invalid pointcloud ZIP inventory/size/compression")
            if archive.testzip() is not None:
                raise ValueError("Pointcloud ZIP CRC failure")
            manifest = json.loads(archive.read("manifest.json"))
            signature = manifest["source_signature"]
            if (manifest["schema_version"] != "1.0" or manifest["complete"] is not True
                    or not isinstance(signature, str) or re.fullmatch("[0-9a-f]{64}", signature) is None):
                raise ValueError("Unsupported/incomplete pointcloud manifest")
            if expected is not None and signature != expected:
                raise OperationError("pointcloud_source_changed", "Pointcloud source changed between batches")
            frames = manifest["frames"]
            if not isinstance(frames, list) or len(frames) != len(references):
                raise ValueError("Pointcloud count differs from request")
            for number, (frame, requested) in enumerate(zip(frames, references)):
                ref = dict(frame["reference"])
                for name in ("timestamp_ns", "message_id"):
                    value = ref.get(name)
                    if value is None and name == "message_id":
                        ref.pop(name, None)
                        continue
                    if not isinstance(value, str) or re.fullmatch(r"-?[0-9]{1,20}", value) is None:
                        raise ValueError("Pointcloud ns/ID must be decimal strings")
                    ref[name] = int(value)
                ref = pointcloud_reference(ref)
                if key(ref) != key(requested) or manifest["bag_directory"] != ref["directory"]:
                    raise ValueError("Pointcloud reference differs from request")
                name = f"frames/{number:06d}.bin"
                if (frame["file"] != name or frame["ros_type"] != "sensor_msgs/msg/PointCloud2"
                        or type(frame["bytes"]) is not int or archive.getinfo(name).file_size != frame["bytes"]
                        or not isinstance(frame["metadata"], dict)):
                    raise ValueError("Invalid pointcloud payload metadata")
                meta = frame['metadata']
                if (any(type(meta.get(k)) is not int or meta[k] < 0 for k in ('height','width','point_step','row_step'))
                        or any(type(meta.get(k)) is not bool for k in ('is_dense','is_bigendian','empty'))
                        or not isinstance(meta.get('frame_id'), str) or len(meta['frame_id']) > 1024
                        or not isinstance(meta.get('header_timestamp_ns'), str)
                        or re.fullmatch(r'-?[0-9]{1,20}', meta['header_timestamp_ns']) is None
                        or not isinstance(meta.get('fields'), list) or len(meta['fields']) > 512
                        or frame['bytes'] != meta['height'] * meta['row_step']):
                    raise ValueError('Invalid pointcloud layout metadata')
                for field in meta['fields']:
                    if (not isinstance(field, dict) or not isinstance(field.get('name'), str)
                            or len(field['name']) > 256
                            or any(type(field.get(k)) is not int for k in ('offset','datatype','count'))):
                        raise ValueError('Invalid pointcloud field metadata')
                frame["reference"] = ref
            if set(names) != {"manifest.json", *(frame["file"] for frame in frames)}:
                raise ValueError("Unexpected pointcloud ZIP entries")
        return PointcloudBatch(payload, frames, signature)
    except OperationError:
        raise
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, OverflowError, zipfile.BadZipFile) as exc:
        raise OperationError("invalid_response", f"Invalid pointcloud batch: {exc}") from exc


def iter_batches(client, references, options, stopped):
    """Only byte-limit rejections are subdivided; accepted batches never repeat."""
    source = None
    rows = iter(references)
    while not stopped():
        group = list(islice(rows, options["batch_max_frames"]))
        if not group:
            return
        pending = [group]
        while pending and not stopped():
            current = pending.pop()
            try:
                batch = client.get_pointcloud_batch(current, max_bytes=options["batch_max_bytes"], source_signature=source)
            except Exception as exc:
                if getattr(exc, "code", None) != "pointcloud_batch_too_large" or len(current) == 1:
                    raise
                middle = len(current) // 2
                pending.extend((current[middle:], current[:middle]))
                continue
            if stopped():
                return
            if source is not None and batch.source_signature != source:
                raise OperationError("pointcloud_source_changed", "Pointcloud source changed between batches")
            source = batch.source_signature
            yield batch


def prefetched_frames(factory, references, options, stop=None, on_wait=None, prebuffer=False):
    def batches(stopped):
        with factory() as client:
            yield from iter_batches(client, references, options, stopped)
    with Prefetch(batches, capacity=options["prefetch_batches"], stop=stop) as reader:
        for batch in reader.items(on_wait, prebuffer=prebuffer):
            for frame in batch.frames:
                if reader.stopped():
                    return
                reference = frame["reference"]
                xyz, meta = batch.decode(reference)
                yield reference, xyz, meta
