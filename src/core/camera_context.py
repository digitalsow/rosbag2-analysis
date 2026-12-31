"""Explicit camera selection and exact bag-scoped recording references."""
import math
from numbers import Integral

import pandas as pd

from src.core.api_formats import normalize_image_items
from src.core.pipeline_result import OperationError

IMAGE_TYPES = {"sensor_msgs/msg/Image", "sensor_msgs/msg/CompressedImage"}


def camera_options(cfg, *, require_topics=False):
    """Validate local options without importing a desktop library or using HTTP."""
    value = cfg.get("camera", {})
    if not isinstance(value, dict) or set(value) - {"topics", "mode", "max_fps", "page_max_frames", "page_max_bytes", "window_seconds", "lidar_overlay", "overlay_matches_only", "overlay_max_delta_ms", "prefetch_pages", "playback_rate", "source_rate", "detection"}:
        raise OperationError("invalid_config", "Unknown camera setting")
    topics = value.get("topics", [])
    if (not isinstance(topics, list) or any(not isinstance(t, str) or not t.startswith("/")
            or not t.strip() or "," in t for t in topics) or len(topics) != len(set(topics))):
        raise OperationError("invalid_config", "camera.topics must be a list of unique absolute topic names")
    if require_topics and not topics:
        raise OperationError("invalid_config", "Select at least one camera.topics entry for the camera viewer/index")
    if len(topics) > 16:
        raise OperationError("invalid_config", "camera.topics supports at most 16 topics per selection")
    mode = value.get("mode", "first_frame")
    if mode not in ("first_frame", "stream"):
        raise OperationError("invalid_config", "camera.mode must be first_frame or stream")
    overlay = value.get("lidar_overlay", False)
    if type(overlay) is not bool:
        raise OperationError("invalid_config", "camera.lidar_overlay must be a boolean")
    matches_only = value.get('overlay_matches_only', False)
    if type(matches_only) is not bool:
        raise OperationError('invalid_config', 'camera.overlay_matches_only must be a boolean')
    fps = value.get("max_fps", 10)
    if isinstance(fps, bool) or not isinstance(fps, (int, float)) or not 0 < fps <= 60 or not math.isfinite(fps):
        raise OperationError("invalid_config", "camera.max_fps must be a number greater than 0 and at most 60")
    limits = {}
    for key, default, first, last in (("prefetch_pages", 2, 1, 4),
                                     ("page_max_frames", 128, 1, 512),
                                     ("page_max_bytes", 16777216, 4096, 67108864),
                                     ("window_seconds", 30, 1, 3600),
                                     ("overlay_max_delta_ms", 25, 0, 1000)):
        limit = value.get(key, default)
        if type(limit) is not int or not first <= limit <= last:
            raise OperationError("invalid_config", f"camera.{key} must be an integer between {first} and {last}")
        limits[key] = limit
    from src.core.sensor_controls import source_rate
    from src.core.camera_detection import detection_options
    return dict(source_rate=source_rate(value.get('source_rate')), topics=list(topics), mode=mode,
                max_fps=float(fps), lidar_overlay=overlay, overlay_matches_only=matches_only and overlay,
                detection=detection_options(value.get('detection')), **limits)


def camera_request(cfg):
    """Snapshot a new paged selection; never carry a previous run's cursor."""
    options = camera_options(cfg, require_topics=True)
    return dict(bag_directory=cfg["paths"]["rosbag_dir"], topics=options["topics"],
                start_utc=cfg["time_window"]["start_utc"], end_utc=cfg["time_window"]["stop_utc"],
                mode=options["mode"], max_frames=options["page_max_frames"], max_bytes=options["page_max_bytes"],
                **({'source_rate': options['source_rate'], 'sampling_origin_utc': cfg['time_window']['start_utc']}
                   if options['source_rate'] is not None else {}))


def camera_topics_from_metadata(metadata, bag_directory):
    """Topic names do not imply image type; use this bag's ROS type inventory."""
    return {item["topic_metadata"]["name"]: item["topic_metadata"]["type"]
            for item in metadata.get(bag_directory, {}).get("topics_with_message_count", [])
            if isinstance(item, dict) and isinstance(item.get("topic_metadata"), dict)
            and item["topic_metadata"].get("type") in IMAGE_TYPES
            and isinstance(item["topic_metadata"].get("name"), str)}


def validate_camera_selection(topics, metadata, bag_directory):
    candidates = camera_topics_from_metadata(metadata, bag_directory)
    missing = set(topics) - candidates.keys()
    if not topics or missing:
        raise OperationError("invalid_camera_topic", "Select Image/CompressedImage topics in the current bag: "
                             + ", ".join(sorted(missing or candidates)))
    return {topic: candidates[topic] for topic in topics}


def camera_reference(row, *, bag_directory=None, topics=None):
    """Never use a nearest timestamp or a split from another bag for an image."""
    directory, topic = row.get("directory"), row.get("topic")
    if not isinstance(directory, str) or not directory or not isinstance(topic, str) or not topic:
        raise OperationError("missing_identity", "Camera reference needs directory and topic")
    if (bag_directory is not None and directory != bag_directory
            or topics is not None and topic not in topics):
        raise OperationError("missing_identity", "Camera index belongs to a different bag or topic")
    try:
        ref = normalize_image_items([row])[0]
    except (ValueError, TypeError, OverflowError) as exc:
        raise OperationError("missing_identity", str(exc)) from exc
    # Playback ordering and displayed UTC time always use exact recording ns,
    # including DB3 references whose message_id alone would suffice for lookup.
    stamp = row.get("timestamp_ns")
    if "/" in ref["split"] or "\\" in ref["split"] or ref["split"] in (".", ".."):
        raise OperationError("missing_identity", "Camera split must be a file name")
    if isinstance(stamp, bool) or not isinstance(stamp, Integral):
        raise OperationError("missing_identity", "Camera index needs exact integer timestamp_ns")
    if ref["split"].lower().endswith(".mcap") and "timestamp_ordinal" not in ref:
        raise OperationError("missing_identity", "MCAP camera index needs timestamp_ordinal")
    return dict(ref, topic=topic, directory=directory)


def camera_index(payload, topics, bag_directory, validate_frame=None, *, max_uncompressed_bytes=8 << 30):
    """Decode and validate all rows before any frame is displayed."""
    from src.core.api_formats import iter_parquet_batches
    from contextlib import closing
    frames = []
    with closing(iter_parquet_batches(payload, max_uncompressed_bytes, index_only=True)) as batches:
        for _, frame in batches:
            if validate_frame is not None:
                validate_frame(frame)
            if frame.empty:
                continue
            # Use Parquet metadata when the service omits a redundant topic column.
            if "topic" not in frame and frame.attrs.get("rosbag_topic"):
                frame["topic"] = frame.attrs["rosbag_topic"]
            frames.extend(camera_reference(row, bag_directory=bag_directory, topics=topics)
                          for row in frame.to_dict("records"))
    result = pd.DataFrame(frames)
    if not result.empty:
        # Nullable IDs must never pass through float64, even for mixed DB3/MCAP.
        for key in ("message_id", "timestamp_ordinal"):
            if key in result:
                result[key] = pd.array([ref.get(key) for ref in frames], dtype="Int64")
        keys = ["timestamp_ns", "topic", "split"] + (["timestamp_ordinal"] if "timestamp_ordinal" in result else [])
        result = result.sort_values(keys, kind="stable").reset_index(drop=True)
    result.attrs.update(camera_topics=list(topics), bag_directory=bag_directory)
    return result
