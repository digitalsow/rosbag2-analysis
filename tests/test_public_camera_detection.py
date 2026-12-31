"""The public detector contract, exercised with synthetic data and no inference runtime."""

from contextlib import nullcontext
from hashlib import sha256
import json
from pathlib import Path
import sys
from types import ModuleType
from unittest.mock import Mock

import numpy as np
import pytest

from camera_page_fixtures import page, ref, selection
from src.core import camera_detection as runtime
from src.core.camera_context import camera_options
from src.core.camera_stream import CameraFrameReader
from src.core.pipeline_result import OperationError

# Exercise the exact publication adapter in both checkouts.
if (Path(__file__).resolve().parents[1] / "publication/overrides/camera_detection.py").is_file():
    from publication.overrides import camera_detection as plugins
else:
    plugins = runtime

OPTIONS = dict(enabled=True, model="harbor", confidence=0.25)
BOX = dict(class_id=2, class_name="fixture", confidence=0.9, xyxy=[0, 0, 2, 1])


@pytest.fixture(autouse=True)
def registry(tmp_path, monkeypatch):
    monkeypatch.setattr(plugins, "MODEL_ROOT", tmp_path)
    if plugins is not runtime:
        monkeypatch.setattr(runtime, "CameraDetector", plugins.CameraDetector)
        monkeypatch.setattr(runtime, "detection_options", plugins.detection_options)

    def register(**options):
        record = {"provider": "my_detector", **options}
        (tmp_path / "models.json").write_text(json.dumps({"harbor": record}), encoding="utf-8")

    return register


def test_default_does_not_import_or_discover_any_provider(monkeypatch, tmp_path):
    discovery = Mock(side_effect=AssertionError)
    monkeypatch.setattr(plugins, "entry_points", discovery)
    assert plugins.DEFAULT_MODEL == "none"
    assert plugins.model_catalog() == []
    (tmp_path / "models.json").write_text("broken", encoding="utf-8")
    assert camera_options({})["detection"] == dict(enabled=False, model="none", confidence=0.25)
    with pytest.raises(OperationError, match="models.json"):
        plugins.registered_models()
    discovery.assert_not_called()


@pytest.mark.parametrize(
    "extra",
    [
        {"provider": "a.b"},
        {"file": "x"},
        {"model": "../path"},
        {"enabled": "true"},
        {"confidence": True},
        {"confidence": 0},
        {"confidence": float("nan")},
    ],
)
def test_config_accepts_only_model_ids_and_valid_options(extra):
    with pytest.raises(OperationError) as err:
        plugins.detection_options({**OPTIONS, **extra})
    assert err.value.code == "invalid_config"


@pytest.mark.parametrize(
    "fields",
    [
        {"file": "../escape.pt", "sha256": "a" * 64},
        {"file": "https://example.org/a", "sha256": "a" * 64},
        {"file": "missing_hash.bin"},
        {"sha256": "b" * 64},
        {"file": "weights.bin", "sha256": "short"},
        {"provider": "pkg:factory"},
    ],
)
def test_reject_unsafe_or_incomplete_registrations(registry, fields):
    registry(**fields)
    with pytest.raises(OperationError) as err:
        plugins.CameraDetector(OPTIONS)
    assert err.value.code == "invalid_config"


def test_registration_and_entry_point_must_be_unambiguous(registry, monkeypatch):
    with pytest.raises(OperationError) as err:
        plugins.CameraDetector(OPTIONS)
    assert err.value.code == "missing_model"
    registry()
    provider = Mock()
    for providers in ([], [provider, provider]):
        monkeypatch.setattr(plugins, "entry_points", Mock(return_value=providers))
        assert not plugins.model_catalog()[0]["available"]
        with pytest.raises(OperationError) as err:
            plugins.CameraDetector(OPTIONS)
        assert err.value.code == "missing_dependency"
    provider.load.assert_not_called()


def test_verify_file_before_loading_and_keep_original_pixels(registry, tmp_path, monkeypatch):
    weights = tmp_path / "local.bin"
    digest = sha256(b"fixture").hexdigest()
    registry(file=weights.name, sha256=digest, label="Local")
    provider = Mock()
    monkeypatch.setattr(plugins, "entry_points", Mock(return_value=[provider]))
    assert not plugins.model_catalog()[0]["available"]
    with pytest.raises(OperationError) as err:
        plugins.CameraDetector(OPTIONS)
    assert err.value.code == "missing_model"
    weights.write_bytes(b"changed")
    with pytest.raises(OperationError) as err:
        plugins.CameraDetector(OPTIONS)
    assert err.value.code == "model_checksum_mismatch"
    weights.write_bytes(b"fixture")
    assert plugins.model_catalog() == [dict(id="harbor", label="Local", available=True, reason="")]
    provider.load.assert_not_called()

    def predict(rgb, *, confidence):
        assert rgb.shape == (32, 64, 3) and rgb.dtype == np.uint8 and confidence == 0.25
        rgb[:] = 0
        return [
            dict(BOX, xyxy=[-1, 0, 90, 80], extra="discard"),
            dict(BOX, confidence=0.2),
            dict(BOX, xyxy=[1, 0, 1, 2]),
        ]

    model = Mock(predict=predict, device="test")
    factory = Mock(return_value=model)
    provider.load.return_value = factory
    detector = plugins.CameraDetector(OPTIONS)
    for shape in [(32, 64), (32, 64, 3), (32, 64, 4)]:
        raw = np.full(shape, 42, dtype=np.uint8)
        plain, info = detector.render(raw, annotate=False)
        painted, _ = detector.render(raw)
        assert np.all(raw == 42) and np.all(plain == 42) and np.any(painted != 42)
        assert plain.shape == painted.shape == (32, 64, 3)
        assert json.loads(json.dumps(info)) == dict(
            model="harbor",
            model_sha256=digest,
            coordinate_space="original_image_pixels",
            detections=[dict(BOX, xyxy=[0, 0, 63, 31])],
        )
    factory.assert_called_once_with(model_id="harbor", weights=weights.resolve())
    assert detector.summary() == dict(
        model="harbor", model_sha256=digest, device="test", frames=6, detections=6
    )


@pytest.mark.parametrize(
    "bad",
    [
        None,
        [BOX] * 101,
        [dict(BOX, class_id=-1)],
        [dict(BOX, class_name="")],
        [dict(BOX, confidence=float("inf"))],
        [dict(BOX, xyxy=[0, 0, 1, float("nan")])],
    ],
)
def test_invalid_predictions_do_not_become_empty_results(registry, monkeypatch, bad):
    registry()
    provider = Mock()
    monkeypatch.setattr(plugins, "entry_points", Mock(return_value=[provider]))
    provider.load.return_value.return_value.predict.return_value = bad
    detector = plugins.CameraDetector(OPTIONS)
    with pytest.raises(OperationError) as err:
        detector.render(np.zeros((8, 8, 3), dtype=np.uint8))
    assert err.value.code == "invalid_detection"
    assert detector.summary()["frames"] == 0


def test_camera_reader_with_installed_entry_point_without_weights(registry, tmp_path, monkeypatch):
    # Discover a local distribution through real Python package metadata.
    registry()
    dist = tmp_path / "synthetic_camera-1.0.dist-info"
    dist.mkdir()
    (dist / "METADATA").write_text("Name: synthetic-camera\nVersion: 1.0\n", encoding="utf-8")
    (dist / "entry_points.txt").write_text(
        "[rosbag2_analysis.detectors]\nmy_detector = synthetic_camera:create\n", encoding="utf-8"
    )
    module = ModuleType("synthetic_camera")
    module.create = Mock(return_value=Mock(predict=Mock(return_value=[BOX]), device="fixture"))
    monkeypatch.setitem(sys.modules, "synthetic_camera", module)
    monkeypatch.syspath_prepend(str(tmp_path))
    options = camera_options({"camera": {"detection": OPTIONS}})["detection"]
    client = Mock(get_camera_page=Mock(side_effect=lambda req: page(req, [ref()])))
    reader = CameraFrameReader(
        lambda: nullcontext(client), selection(mode="first_frame"), detection_options=options
    )
    reader.start()
    try:
        assert reader.events.get(timeout=5)[0] == "page"
        kind, metadata, pixels = reader.events.get(timeout=5)
        assert kind == "frame" and np.any(pixels)
        assert metadata["detection"]["detections"] == [BOX]
        kind, summary, _ = reader.events.get(timeout=5)
        assert kind == "done" and summary["detection"]["frames"] == 1
        assert summary["detection"]["model_sha256"] is None
        module.create.assert_called_once_with(model_id="harbor", weights=None)
        assert "detection" not in client.get_camera_page.call_args.args[0]
    finally:
        reader.close()
