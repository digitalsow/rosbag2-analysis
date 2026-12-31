"""Optional local detector interface for rosbag2-analysis. No bundled model or runtime."""

from hashlib import sha256
from importlib.metadata import entry_points
import json
import math
from numbers import Integral, Real
from pathlib import Path
import re

from src.core.camera_annotations import draw_detections
from src.core.pipeline_result import OperationError


DEFAULT_MODEL = "none"
MODEL_ROOT = Path(__file__).resolve().parents[2] / "var" / "detectors"
GROUP = "rosbag2_analysis.detectors"
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}")


def _identifier(name):
    return isinstance(name, str) and _ID.fullmatch(name) and name != DEFAULT_MODEL


def registered_models():
    """Only the operator's registry can allow a provider and a local weight file."""
    try:
        models = json.loads((MODEL_ROOT / "models.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise OperationError("invalid_config", "Cannot read var/detectors/models.json") from exc
    if not isinstance(models, dict):
        raise OperationError("invalid_config", "Expected a mapping of detector IDs")
    for name, profile in models.items():
        if (
            not _identifier(name)
            or not isinstance(profile, dict)
            or set(profile) - {"provider", "label", "file", "sha256"}
            or not _identifier(profile.get("provider"))
            or not isinstance(profile.get("label", name), str)
        ):
            raise OperationError("invalid_config", "Invalid local camera detector registration")
        if "file" in profile or "sha256" in profile:
            file, checksum = profile.get("file"), profile.get("sha256")
            if (
                not isinstance(file, str)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", file)
                or not isinstance(checksum, str)
                or not re.fullmatch(r"[a-f0-9]{64}", checksum)
            ):
                raise OperationError(
                    "invalid_config", "Provide a local filename and its lowercase SHA-256"
                )
    return models


def _settings(value):
    value = {} if value is None else value
    if not isinstance(value, dict) or set(value) - {"enabled", "model", "confidence"}:
        raise OperationError("invalid_config", "Invalid camera.detection options")
    active = value.get("enabled", False)
    model = value.get("model", DEFAULT_MODEL)
    confidence = value.get("confidence", 0.25)
    if (
        type(active) is not bool
        or not isinstance(model, str)
        or (model != DEFAULT_MODEL and not _identifier(model))
    ):
        raise OperationError(
            "invalid_config", "Expected a boolean enabled flag and a local model ID"
        )
    if (
        isinstance(confidence, bool)
        or not isinstance(confidence, (int, float))
        or not 0 < confidence <= 1
    ):
        raise OperationError("invalid_config", "Detection confidence must be in (0, 1]")
    profile = registered_models().get(model) if active else None
    if active and profile is None:
        raise OperationError(
            "missing_model", "Register a local detector ID in var/detectors/models.json"
        )
    return dict(enabled=active, model=model, confidence=float(confidence)), profile


def detection_options(value=None):
    return _settings(value)[0]


def _provider(profile):
    matches = list(entry_points(group=GROUP, name=profile["provider"]))
    if len(matches) != 1:
        raise OperationError(
            "missing_dependency", "Expected exactly one installed detector provider"
        )
    return matches[0]


def _weights(profile, *, verify):
    if "file" not in profile:
        return None
    try:
        root = MODEL_ROOT.resolve(strict=True)
        path = (root / profile["file"]).resolve(strict=True)
        if path.parent != root or not path.is_file():
            raise OperationError("invalid_config", "Weights must be a file inside var/detectors")
        if verify:
            checksum = sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    checksum.update(block)
            if checksum.hexdigest() != profile["sha256"]:
                raise OperationError(
                    "model_checksum_mismatch",
                    "Local camera weights differ from their registered SHA-256",
                )
        return path
    except OSError as exc:
        raise OperationError(
            "missing_model", "Local camera weights are missing or unreadable"
        ) from exc


def model_catalog():
    """Report registrations without importing plugins or reading weight contents."""
    models = []
    for name, profile in registered_models().items():
        reason = ""
        try:
            _provider(profile)
            _weights(profile, verify=False)
        except OperationError as exc:
            reason = str(exc)
        models.append(
            dict(id=name, label=profile.get("label", name), available=not reason, reason=reason)
        )
    return models


def _predictions(items, width, height, threshold):
    """Normalize on the original pixel grid and keep only portable metadata."""
    if not isinstance(items, list) or len(items) > 100:
        raise OperationError("invalid_detection", "Expected a list of at most 100 detections")
    result = []
    for item in items:
        if not isinstance(item, dict):
            raise OperationError("invalid_detection", "Expected a detection object")
        label, name = item.get("class_id"), item.get("class_name")
        score, box = item.get("confidence"), item.get("xyxy")
        if (
            isinstance(label, bool)
            or not isinstance(label, Integral)
            or label < 0
            or not isinstance(name, str)
            or not name.strip()
            or len(name) > 128
            or not isinstance(box, (tuple, list))
            or len(box) != 4
            or any(
                isinstance(v, bool) or not isinstance(v, Real) or not math.isfinite(v)
                for v in (score, *box)
            )
            or not 0 <= score <= 1
        ):
            raise OperationError("invalid_detection", "Invalid class, score or bounding box")
        coords = [
            float(min(max(v, 0), limit - 1))
            for v, limit in zip(box, (width, height, width, height))
        ]
        if score < threshold or coords[0] >= coords[2] or coords[1] >= coords[3]:
            continue
        result.append(
            dict(class_id=int(label), class_name=name, confidence=float(score), xyxy=coords)
        )
    return result


class CameraDetector:
    """One user-provided detector per active camera reader, shared across its frames."""

    def __init__(self, options):
        self.options, self.profile = _settings(options)
        if not self.options["enabled"]:
            raise OperationError("invalid_config", "Camera detection is disabled")
        name = self.options["model"]
        weights = _weights(self.profile, verify=True)
        provider = _provider(self.profile)
        try:
            self.model = provider.load()(model_id=name, weights=weights)
        except Exception as exc:
            raise OperationError(
                "detector_load_failed", "Cannot initialize the registered detector"
            ) from exc
        if not callable(getattr(self.model, "predict", None)):
            raise OperationError(
                "invalid_config", "Detector must implement predict(rgb, *, confidence)"
            )
        self.frames = self.detections = 0

    def render(self, pixels, *, annotate=True):
        import numpy as np

        if pixels.dtype != np.uint8 or not pixels.size:
            raise OperationError("invalid_data", "Expected nonempty uint8 camera pixels")
        if pixels.ndim == 2:
            rgb = np.repeat(pixels[:, :, None], 3, axis=2)
        elif pixels.ndim == 3 and pixels.shape[2] in (3, 4):
            rgb = pixels[:, :, :3]
        else:
            raise OperationError("invalid_data", "Expected gray, RGB or RGBA camera pixels")
        threshold = self.options["confidence"]
        try:
            items = self.model.predict(rgb.copy(), confidence=threshold)
        except Exception as exc:
            raise OperationError("detector_failed", "Local detector prediction failed") from exc
        detections = _predictions(items, rgb.shape[1], rgb.shape[0], threshold)
        self.frames += 1
        self.detections += len(detections)
        image = draw_detections(rgb, detections) if annotate else rgb.copy()
        return image, dict(
            model=self.options["model"],
            model_sha256=self.profile.get("sha256"),
            coordinate_space="original_image_pixels",
            detections=detections,
        )

    def summary(self):
        return dict(
            model=self.options["model"],
            model_sha256=self.profile.get("sha256"),
            frames=self.frames,
            detections=self.detections,
            device=str(getattr(self.model, "device", "unknown")),
        )
