"""Bag-scoped LiDAR policy and the API's resolved, time-dependent transforms.

The server owns URDF/TF parsing and graph resolution. This module only selects
topics and applies the returned matrices; it never imports ROS or desktop code.
An HTTP 200 diagnosis is not evidence that a particular frame can be transformed.

Public entry points, in pipeline order:
* lidar_options: snapshot the optional local URDF for the HTTP client.
* validate_sensor_configuration: validate the received inventory/envelope.
* select_lidar_topics: apply explicit selection or the LiDAR naming convention.
* transform_for_frame: select an epoch and validate its rigid transform.

No graph reconstruction happens here: even a plausible older matrix must not
be reused across an unresolved epoch or outside the observed time coverage.
"""
from copy import deepcopy
import re
from numbers import Integral
from pathlib import Path

import numpy as np

from src.core.pipeline_result import OperationError

MAX_URDF_BYTES = 2 * 1024 * 1024


def _read_urdf_xml(filename):
    """Bound local IO and preserve one UTF-8 document snapshot per client.

    XML syntax and graph consistency belong to the server. Reading one byte
    beyond the size limit detects an oversized file without loading it fully.
    A UTF-8 BOM is accepted; the local filename is never sent to the API.
    """
    try:
        with Path(filename).expanduser().open("rb") as stream:
            raw = stream.read(MAX_URDF_BYTES + 1)
        if len(raw) > MAX_URDF_BYTES:
            raise ValueError("URDF exceeds the 2 MiB UTF-8 limit")
        text = raw.decode("utf-8-sig")
        if not text.strip():
            raise ValueError("URDF is empty")
    except (OSError, UnicodeError, ValueError) as exc:
        raise OperationError("invalid_config", f"Cannot read lidar.urdf_file as UTF-8 XML: {exc}") from exc
    return text


def lidar_options(cfg):
    """Copy options without mutating YAML/UI state; load the optional override."""
    options = deepcopy(cfg.get("lidar", {}))
    if "urdf_path" in options or cfg.get("paths", {}).get("urdf_path"):
        raise OperationError("invalid_config", "urdf_path was removed; use lidar.urdf_file with a client-local file")
    filename = options.pop("urdf_file", None)
    if filename:
        options["urdf_xml"] = _read_urdf_xml(filename)
    return {key: value for key, value in options.items() if value not in (None, "", [])}


def validate_sensor_configuration(value):
    """Reject incompatible envelopes and ambiguous inventories before use.

    Unresolved epochs are legitimate API diagnostics, not malformed responses.
    Matrix checks are deferred until a nonempty frame actually needs that epoch.
    """
    if (not isinstance(value, dict) or value.get("schema_version") != "1.0"
            or not isinstance(value.get("bag"), dict)
            or not all(isinstance(value["bag"].get(k), str) and value["bag"][k]
                       for k in ("bag_id", "directory"))
            or not isinstance(value.get("revision"), str) or not value["revision"]
            or value.get("frame_observation_scope") != "analysis_window"
            or not isinstance(value.get("pointcloud_topics"), list)):
        raise OperationError("invalid_response", "Unsupported or incomplete sensor_configuration response")
    topics = set()
    for candidate in value["pointcloud_topics"]:
        if (not isinstance(candidate, dict) or not isinstance(candidate.get("topic"), str)
                or candidate["topic"] in topics or not isinstance(candidate.get("frame_observations"), list)):
            raise OperationError("invalid_response", "Malformed pointcloud candidate inventory")
        topics.add(candidate["topic"])
        for frame in candidate["frame_observations"]:
            _validate_frame_observation(frame)
    return value


def _validate_frame_observation(frame):
    """Each recording epoch must have exactly one resolution status."""
    if (not isinstance(frame, dict) or not isinstance(frame.get("frame_id"), str)
            or not isinstance(frame.get("resolution"), list)):
        raise OperationError("invalid_response", "Malformed frame observation")
    stamps = set()
    for epoch in frame["resolution"]:
        # JSON timestamps must be integers, not floats or bool (an int subtype).
        if (not isinstance(epoch, dict) or epoch.get("status") not in ("resolved", "unresolved")
                or type(epoch.get("timestamp_ns")) is not int or epoch["timestamp_ns"] in stamps):
            raise OperationError("invalid_response", "Malformed or duplicate resolution epoch")
        stamps.add(epoch["timestamp_ns"])


def select_lidar_topics(configuration, requested=None):
    """Respect explicit selections; name-based defaults never include all clouds.

    The API deliberately labels PointCloud2 candidates as unknown: sonar and
    processed maps may use the same message type. Nonstandard names need an
    explicit selection in YAML/UI rather than a guessed sensor role.
    """
    candidates = configuration["pointcloud_topics"]
    available = {p["topic"] for p in candidates if p.get("ros_type") == "sensor_msgs/msg/PointCloud2"}
    if requested:
        chosen = list(dict.fromkeys(requested))
        if set(chosen) - available:
            raise OperationError("invalid_point_topic", "Selected topics are not PointCloud2 candidates in this bag")
        return chosen
    chosen = [p["topic"] for p in candidates if p["topic"] in available
              and (p.get("sensor_role") == "lidar" or re.search(r"lidar", p["topic"], re.IGNORECASE))]
    if not chosen:
        raise OperationError("point_topics_required", "Select lidar.point_topics explicitly; candidates: "
                             + ", ".join(sorted(available)))
    return list(dict.fromkeys(chosen))


def conflict_details(configuration, timestamp_ns):
    """Select the server's conflict snapshot applicable to a recording time.

    Diagnosis responses can repeat issues at several epochs. Do not report a
    future conflict or an issue explicitly superseded by an URDF override.
    This is explanatory context only: the API resolution remains authoritative.
    """
    issues = [issue for issue in configuration.get("conflicts", [])
              if not issue.get("overridden", False) and issue.get("timestamp_ns", timestamp_ns) <= timestamp_ns]
    if not issues:
        return []
    epoch = max(issue.get("timestamp_ns", timestamp_ns) for issue in issues)
    return [issue for issue in issues if issue.get("timestamp_ns", timestamp_ns) == epoch]


def transform_for_frame(configuration, topic, frame_id, timestamp_ns):
    """Choose the latest resolution at/before the exact recording timestamp.

    Resolutions enumerate configuration epochs, including unresolved epochs.
    Never reuse an earlier successful transform across a later failed epoch.
    Empty clouds bypass this function: their extrinsics need not be available.
    """
    frame_id = (frame_id or "").lstrip("/")
    if not frame_id:
        raise OperationError("missing_frame_id", "PointCloud2 has no frame_id")
    observation = _observation_for_frame(configuration, topic, frame_id)
    resolution = _resolution_at(observation, timestamp_ns)
    if resolution["status"] != "resolved":
        raise _unresolved_error(configuration, resolution, topic, frame_id, timestamp_ns)
    if resolution.get("source_frame", "").lstrip("/") != frame_id:
        raise OperationError("invalid_response", "Resolved transform has a different source frame")
    return _rigid_matrix(resolution), resolution["target_frame"]


def _observation_for_frame(configuration, topic, frame_id):
    """A topic may contain different frame_ids; never pick the first blindly."""
    matches = [f for p in configuration["pointcloud_topics"] if p["topic"] == topic
               for f in p.get("frame_observations", []) if f["frame_id"].lstrip("/") == frame_id]
    if len(matches) != 1:
        raise OperationError("missing_transform", f"No unique frame observation for {topic}: {frame_id}")
    return matches[0]


def _resolution_at(observation, timestamp_ns):
    """Use recording time (not the sensor header clock) within known coverage."""
    first = observation.get("first_reference", {}).get("timestamp_ns")
    last = observation.get("last_reference", {}).get("timestamp_ns")
    if (not isinstance(timestamp_ns, Integral) or first is None or last is None
            or not first <= timestamp_ns <= last):
        raise OperationError("missing_transform", "Frame is outside the observed configuration coverage")
    epochs = [r for r in observation.get("resolution", []) if r["timestamp_ns"] <= timestamp_ns]
    if not epochs:
        raise OperationError("missing_transform", "No configuration valid at the recording timestamp")
    # Selecting by status first would silently skip an intervening failed epoch.
    return max(epochs, key=lambda r: r["timestamp_ns"])


def _unresolved_error(configuration, resolution, topic, frame_id, timestamp_ns):
    """Enrich the server's error with bounded diagnostics, never full URDF XML."""
    message = resolution.get("message", "Sensor transform is unresolved")
    if resolution.get("code") == "configuration_conflict":
        causes = []
        for issue in conflict_details(configuration, timestamp_ns):
            detail = issue.get("code", "configuration_conflict")
            if issue.get("message"):
                detail += ": " + str(issue["message"])[:240]
            if issue.get("child_frame"):
                detail += " (child=" + str(issue["child_frame"]) + ")"
            if detail not in causes:
                causes.append(detail)
        if causes:
            message += "; causes: " + "; ".join(causes[:6])
    message += f"; topic={topic}, frame={frame_id}, recording_timestamp_ns={timestamp_ns}"
    return OperationError(resolution.get("code", "missing_transform"), message)


def _rigid_matrix(resolution):
    """Validate p_target = R @ p_source + t, with metres and no scaling/shear.

    A homogeneous bottom row alone does not guarantee a rigid transform. Also
    require orthonormal rotation and determinant +1 (no mirrored coordinates).
    """
    try:
        matrix = np.asarray(resolution.get("matrix"), dtype=float)
    except (TypeError, ValueError) as exc:
        raise OperationError("invalid_response", "Sensor transform is not a numeric 4x4 matrix") from exc
    if (matrix.shape != (4, 4) or not np.isfinite(matrix).all()
            or not np.allclose(matrix[3], [0, 0, 0, 1], atol=1e-9)
            or not np.allclose(matrix[:3, :3].T @ matrix[:3, :3], np.eye(3), atol=1e-6)
            or not np.isclose(np.linalg.det(matrix[:3, :3]), 1, atol=1e-6)):
        raise OperationError("invalid_response", "Sensor transform is not a finite rigid 4x4 matrix")
    return matrix
