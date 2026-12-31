"""API 1.0 camera pages: exact identity and bounded, validated ZIP containers.

The cursor is opaque. We check the manifest's public selection/source fields
and physical ordering, never parse or synthesize continuation tokens. Pixel
decoding is lazy so a page does not become 128 simultaneous decoded images.
"""
from copy import deepcopy
from dataclasses import dataclass
import io
import json
import re
import zipfile

from src.core.camera_context import IMAGE_TYPES
from src.core.pipeline_result import OperationError
from src.core.observability import measure

CAMERA_ERROR_CODES = frozenset((
    "invalid_request", "camera_cursor_invalid", "camera_bag_not_found", "camera_topic_not_found",
    "camera_source_changed", "camera_cursor_mismatch", "camera_cursor_expired", "camera_frame_too_large",
    "camera_page_too_large", "camera_request_too_large", "camera_scan_limit", "camera_source_limit",
    "camera_record_limit", "camera_compression_unsupported", "camera_encoding_unsupported",
    "camera_topic_type_unsupported", "camera_cdr_unsupported", "camera_storage_compression_unsupported",
    "camera_decode_error", "camera_storage_error", "camera_busy", "camera_deadline_exceeded", "internal_error"))


def _require(condition, message):
    if not condition:
        raise OperationError("invalid_response", "Camera page: " + message)


def _decimal(value, name):
    _require(isinstance(value, str) and re.fullmatch(r"-?[0-9]+", value) is not None,
             f"{name} must be an exact decimal string")
    result = int(value)
    _require(-(2**63) <= result < 2**63, f"{name} exceeds signed int64")
    return result


def _integer(value, name, minimum=0):
    _require(type(value) is int and value >= minimum, f"invalid {name}")
    return value


def _basename(value):
    return isinstance(value, str) and value not in ("", ".", "..") and "/" not in value and "\\" not in value


def validate_request(value):
    """Validate a request snapshot, including exact inclusive recording bounds."""
    from src.core.configuration import _timestamp_ns
    _require(isinstance(value, dict), "selection must be an object")
    required = {"bag_directory", "topics", "start_utc", "end_utc", "mode", "max_frames", "max_bytes"}
    _require(required <= value.keys() and not value.keys() - required - {"cursor", "source_rate", "sampling_origin_utc"}, "incomplete/unknown selection fields")
    _require(isinstance(value["bag_directory"], str) and bool(value["bag_directory"]), "missing bag identity")
    topics = value["topics"]
    _require(isinstance(topics, list) and 1 <= len(topics) <= 16 and
             all(isinstance(t, str) and t.startswith("/") and len(t) <= 256 for t in topics), "invalid topics")
    _require(len(set(topics)) == len(topics) and value["mode"] in ("first_frame", "stream"), "invalid topics/mode")
    _require(type(value["max_frames"]) is int and 1 <= value["max_frames"] <= 512, "invalid frame limit")
    _require(type(value["max_bytes"]) is int and 4096 <= value["max_bytes"] <= 67108864, "invalid byte limit")
    cursor = value.get("cursor")
    _require(cursor is None or isinstance(cursor, str) and 1 <= len(cursor) <= 8192, "invalid cursor")
    first, last = (_timestamp_ns(value[key], key) for key in ("start_utc", "end_utc"))
    _require(-(2**63) <= first <= last < 2**63, "invalid recording window")
    from src.core.sensor_controls import source_rate
    rate = source_rate(value.get('source_rate'))
    if rate is not None:
        origin = _timestamp_ns(value.get('sampling_origin_utc', value['start_utc']), 'sampling_origin_utc')
        _require(-(2**63) <= origin <= first, 'invalid sampling origin')
    else:
        _require(value.get('sampling_origin_utc') is None, 'sampling origin without source rate')
    return first, last


@dataclass
class EncodedCameraFrame:
    data: bytes
    filename: str
    metadata: dict

    def decode(self, frame):
        from src.core.camera_frames import decode_camera_payload
        with measure('camera.decode', topic=frame['topic']):
            return decode_camera_payload(self.data, self.filename, self.metadata)


@dataclass
class CameraPage:
    manifest: dict
    frames: list
    payload: bytes

    def detached(self, frame):
        with zipfile.ZipFile(io.BytesIO(self.payload)) as archive:
            return EncodedCameraFrame(archive.read(frame["file"]), frame["file"], frame["metadata"])

    def decode(self, frame):
        from src.core.camera_frames import decode_camera_payload
        with measure('camera.decode', topic=frame['topic']), zipfile.ZipFile(io.BytesIO(self.payload)) as archive:
            return decode_camera_payload(archive.read(frame["file"]), frame["file"], frame["metadata"])


def parse_camera_page(payload, request):
    """Validate the entire envelope/manifest/CRC before handing over any frames."""
    from src.core.configuration import _timestamp_ns
    first, last = validate_request(request)
    _require(len(payload) <= request["max_bytes"], "ZIP exceeds requested byte limit")
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            infos = archive.infolist()
            names = [info.filename for info in infos]
            _require(len(names) == len(set(names)) and "manifest.json" in names, "duplicate entries or missing manifest")
            _require(sum(info.file_size for info in infos) <= request["max_bytes"], "expanded ZIP exceeds byte limit")
            _require(all(not info.is_dir() for info in infos), "unexpected ZIP directories")
            manifest = json.loads(archive.read("manifest.json"))
            _require(isinstance(manifest, dict) and manifest.get("schema_version") == "1.0", "unsupported manifest schema")
            _require(manifest.get("page_complete") is True and type(manifest.get("complete")) is bool, "incomplete page")
            cursor = manifest.get("next_cursor")
            _require("next_cursor" in manifest and (cursor is None if manifest["complete"] else
                     isinstance(cursor, str) and 1 <= len(cursor) <= 8192 and cursor != request.get("cursor")), "invalid continuation")
            _require(manifest.get("mode") == request["mode"], "mode changed")
            selection = manifest.get("selection", {})
            _require(isinstance(selection, dict) and isinstance(selection.get("topics"), list), "missing selection")
            _require(sorted(selection["topics"]) == sorted(request["topics"]), "topics changed")
            try:
                actual_window = tuple(_timestamp_ns(selection.get(key), "selection." + key)
                                      for key in ("start_utc", "end_utc"))
            except OperationError as exc:
                raise OperationError("invalid_response", "Camera page: invalid manifest time window") from exc
            _require(actual_window == (first, last), "time window changed")
            _require(selection.get('source_rate') == request.get('source_rate'), 'source rate changed/unsupported API')
            if request.get('source_rate') is not None:
                _require(_timestamp_ns(selection.get('sampling_origin_utc'), 'sampling_origin_utc') ==
                         _timestamp_ns(request.get('sampling_origin_utc', request['start_utc']), 'sampling_origin_utc'),
                         'sampling origin changed')
            limits = manifest.get("limits")
            _require(isinstance(limits, dict) and all(type(limits.get(key)) is int and limits[key] == request[key]
                     for key in ("max_frames", "max_bytes")), "limits changed")
            source = manifest.get("source", {})
            _require(isinstance(source, dict) and source.get("bag_directory") == request["bag_directory"], "bag changed")
            _require(source.get("signature_algorithm") == "stat-v1" and isinstance(source.get("signature"), str)
                     and re.fullmatch("[0-9a-f]{64}", source["signature"]) is not None, "invalid source signature")
            splits = source.get("splits")
            _require(isinstance(splits, list) and 1 <= len(splits) <= 32, "missing split inventory")
            split_names = []
            for split in splits:
                _require(isinstance(split, dict) and _basename(split.get("file")), "invalid split file")
                _integer(split.get("size"), "split size")
                _decimal(split.get("mtime_ns"), "split mtime_ns")
                split_names.append(split["file"])
            _require(len(set(split_names)) == len(split_names), "duplicate split inventory")
            missing = manifest.get("topics_without_frames")
            _require(isinstance(missing, list) and all(isinstance(t, str) for t in missing)
                     and len(set(missing)) == len(missing) and set(missing) <= set(request["topics"]), "invalid absent topics")
            frames = manifest.get("frames")
            _require(isinstance(frames, list) and len(frames) <= request["max_frames"], "invalid frame list")
            _require(_integer(manifest.get("returned_frames"), "returned_frames") == len(frames), "frame count mismatch")
            _require(manifest["complete"] or bool(frames), "nonfinal page has no progress")
            normalized, files, total_bytes = [], [], 0
            for frame in frames:
                item = _frame(frame, request, split_names, missing, first, last)
                filename = item["file"]
                _require(filename in names and filename not in files, "missing/duplicate frame file")
                info = archive.getinfo(filename)
                _require(info.compress_type == zipfile.ZIP_STORED and info.file_size == frame["bytes"], "frame size/storage mismatch")
                # Reading checks each CRC without keeping every image in memory.
                _require(len(archive.read(filename)) == frame["bytes"], "truncated image")
                files.append(filename)
                total_bytes += frame["bytes"]
                normalized.append(item)
            _require(set(names) == {"manifest.json", *files}, "unlisted ZIP entries")
            _require(_integer(manifest.get("payload_bytes"), "payload_bytes") == total_bytes, "payload byte count mismatch")
            return CameraPage(manifest, normalized, payload)
    except OperationError:
        raise
    except (ValueError, KeyError, TypeError, OSError, zipfile.BadZipFile, RuntimeError) as exc:
        raise OperationError("invalid_response", f"Invalid camera page: {exc}") from exc


def _frame(frame, request, splits, missing, first, last):
    """Normalize wire decimal strings directly to Python integers, never floats."""
    _require(isinstance(frame, dict), "invalid frame")
    _require(isinstance(frame.get("file"), str) and re.fullmatch(r"frames/[0-9]+\.(jpg|png|npz)", frame["file"]), "invalid frame filename")
    _integer(frame.get("bytes"), "frame bytes", 1)
    topic = frame.get("topic")
    _require(isinstance(topic, str) and topic in request["topics"] and topic not in missing, "unselected/absent topic returned")
    _require(frame.get("ros_type") in IMAGE_TYPES, "unexpected ROS type")
    stamp = _decimal(frame.get("recording_timestamp_ns"), "recording_timestamp_ns")
    _require(first <= stamp <= last, "frame outside recording window")
    ref = deepcopy(frame.get("reference"))
    _require(isinstance(ref, dict) and ref.get("directory") == request["bag_directory"] and ref.get("topic") == topic,
             "frame reference belongs to another bag/topic")
    _require(ref.get("split") in splits, "unknown split")
    ref["timestamp_ns"] = _decimal(ref.get("timestamp_ns"), "reference.timestamp_ns")
    _require(ref["timestamp_ns"] == stamp, "recording/reference timestamps differ")
    _integer(ref.get("timestamp_ordinal"), "timestamp_ordinal")
    if ref.get("storage_id") == "sqlite3":
        _require(ref["split"].lower().endswith(".db3"), "storage/split mismatch")
        ref["message_id"] = _decimal(ref.get("message_id"), "message_id")
    else:
        _require(ref.get("storage_id") == "mcap" and ref["split"].lower().endswith(".mcap") and
                 "message_id" in ref and ref["message_id"] is None, "invalid MCAP identity")
    meta = deepcopy(frame.get("metadata"))
    _require(isinstance(meta, dict), "missing format metadata")
    for key in ("width", "height"):
        _integer(meta.get(key), key, 1)
    _require(isinstance(meta.get("frame_id"), str), "missing sensor frame_id")
    meta["header_timestamp_ns"] = _decimal(meta.get("header_timestamp_ns"), "header_timestamp_ns")
    raw = frame["ros_type"] == "sensor_msgs/msg/Image"
    if raw:
        _require(meta.get("format") == "raw_npz" and meta.get("media_type") == "application/x-npz"
                 and frame["file"].endswith(".npz") and isinstance(meta.get("encoding"), str)
                 and meta.get("compressed_format") is None and type(meta.get("is_bigendian")) is bool, "invalid raw format metadata")
        _integer(meta.get("step"), "step", 1)
    else:
        codec = meta.get("format")
        _require(codec in ("jpeg", "png") and meta.get("media_type") == "image/" + codec and
                 frame["file"].endswith(".jpg" if codec == "jpeg" else ".png") and
                 isinstance(meta.get("compressed_format"), str) and meta.get("encoding") is None and
                 meta.get("step") is None and meta.get("is_bigendian") is None, "invalid compressed format metadata")
    return dict(frame, reference=ref, recording_timestamp_ns=stamp, metadata=meta)


class CameraPageSequence:
    """Cross-page continuity in constant memory (plus at most 16 topic names)."""
    def __init__(self):
        self.source = None
        self.last_key = None
        self.topics_seen = set()
        self.missing = None
        self.last_bins = {}

    def check(self, page):
        manifest = page.manifest
        if self.source is not None:
            _require(manifest["source"] == self.source, "source signature/inventory changed between pages")
            _require(set(manifest["topics_without_frames"]) == self.missing, "absent topic inventory changed")
        ranks = {split["file"]: rank for rank, split in enumerate(manifest["source"]["splits"])}
        previous, seen = self.last_key, set(self.topics_seen)
        bins = dict(self.last_bins)
        rate = manifest['selection'].get('source_rate') if manifest['mode']=='stream' else None
        if rate is not None:
            from src.core.configuration import _timestamp_ns
            from src.core.sensor_controls import source_bin
            origin = _timestamp_ns(manifest['selection']['sampling_origin_utc'], 'sampling_origin_utc')
        for frame in page.frames:
            ref = frame["reference"]
            key = (frame["recording_timestamp_ns"], ranks[ref["split"]], frame["topic"],
                   ref["message_id"] if ref["storage_id"] == "sqlite3" else ref["timestamp_ordinal"])
            _require(previous is None or key > previous, "duplicate or out-of-order physical frame")
            if rate is not None:
                number = source_bin(frame['recording_timestamp_ns'],rate,origin)
                _require(frame['topic'] not in bins or number > bins[frame['topic']], 'multiple frames in a sampled interval')
                bins[frame['topic']] = number
            if manifest["mode"] == "first_frame":
                _require(frame["topic"] not in seen, "more than one first frame for a topic")
            seen.add(frame["topic"])
            previous = key
        if manifest["complete"]:
            _require(seen | set(manifest["topics_without_frames"]) == set(manifest["selection"]["topics"]), "incomplete topic coverage")
        return previous, seen, bins

    def commit(self, page, state):
        """Commit a validated encoded page before independently prefetching."""
        self.source = deepcopy(page.manifest["source"])
        self.missing = set(page.manifest["topics_without_frames"])
        self.last_key, self.topics_seen, self.last_bins = state
