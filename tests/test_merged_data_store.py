"""Offline coverage of the extraction cache in the structured application pipeline."""
from concurrent.futures import ThreadPoolExecutor
import importlib.util
from pathlib import Path
import sqlite3
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd
import pytest

from src.core.data_store import load_combined_extracted_data, save_extracted_data
from tests import test_pipeline as fixtures
from src.core.pipeline import run_pipeline


@pytest.fixture
def case():
    fixture = fixtures.PipelineTests(methodName="test_invalid_configuration_never_creates_client_or_fetches")
    fixture.setUp()
    try:
        yield fixture
    finally:
        fixture.doCleanups()


def test_acquisition_cache_keeps_other_bags_and_replaces_repeated_bag(case):
    case.cfg["aquisition"]["fetch_gps_data"] = True
    case.cfg["paths"]["extracted_data_store"] = str(case.root / "combined.sqlite3")
    first = case.run_pipeline()
    assert first.get("data_store.save").status == "succeeded"
    assert first.get("data_store.save").artifacts == {
        "extracted_data_store": str(case.root / "combined.sqlite3")}
    original = load_combined_extracted_data(case.cfg).bag.gps_data.gnss_heck.nav_sat_fix

    case.cfg["time_window"]["bagfolder_name"] = "second-bag"
    assert case.run_pipeline().exit_code == 0

    case.cfg["time_window"]["bagfolder_name"] = "bag"
    def factory(cfg):
        client = case.backend(cfg)
        client.get_pose_gnss_imu_data.return_value = fixtures.gps(samples=5)
        return client
    updated = run_pipeline(case.cfg, client_factory=factory)
    assert updated.exit_code == 0
    stored = load_combined_extracted_data(case.cfg)
    assert set(vars(stored)) == {"bag", "second-bag"}
    assert len(stored.bag.gps_data.gnss_heck.nav_sat_fix) == 5
    pd.testing.assert_frame_equal(
        getattr(stored, "second-bag").gps_data.gnss_heck.nav_sat_fix, original)


def test_failed_optional_acquisition_preserves_cache_and_remains_partial(case):
    case.cfg["aquisition"]["fetch_gps_data"] = True
    assert case.run_pipeline().exit_code == 0
    cache = case.root / "cache" / "extracted_data_all.sqlite3"
    before = cache.read_bytes()
    case.cfg["aquisition"]["fetch_gps_data"] = {"enabled": True, "required": False}
    def factory(cfg):
        client = case.backend(cfg)
        client.get_pose_gnss_imu_data.side_effect = RuntimeError("offline acquisition failed")
        return client
    result = run_pipeline(case.cfg, client_factory=factory)
    assert result.get("data_store.save").status == "skipped"
    assert result.exit_code == 3
    assert cache.read_bytes() == before


def test_store_error_is_reported_without_disabling_gnss_calculation(case):
    case.cfg["aquisition"]["fetch_gps_data"] = True
    with patch("src.core.data_store.save_extracted_data", side_effect=OSError("disk full")):
        result = case.run_pipeline()
    assert result.get("data_store.save").status == "failed"
    assert result.get("data_store.save").message == "disk full"
    assert result.get("calculations.gps").status == "succeeded"
    assert result.exit_code == 3


def test_metadata_only_does_not_create_combined_cache(case):
    result = case.run_pipeline()
    assert result.exit_code == 0
    assert result.get("data_store.save") is None
    assert not (case.root / "cache" / "extracted_data_all.sqlite3").exists()


def test_legacy_cache_is_skipped_by_default_and_rejected_as_an_override(tmp_path):
    legacy_file = tmp_path / "extracted_data_all.pkl"
    legacy_file.write_bytes(b"old cache fixture")
    cfg = {"paths": {"cache_dir": tmp_path}, "time_window": {"bagfolder_name": "bag"}}
    assert not vars(load_combined_extracted_data(cfg))
    save_extracted_data(cfg, SimpleNamespace())
    assert legacy_file.read_bytes() == b"old cache fixture"

    cfg["paths"]["extracted_data_store"] = legacy_file
    with pytest.raises(ValueError, match="re-run acquisition"):
        load_combined_extracted_data(cfg)
    with pytest.raises(ValueError, match="re-run acquisition"):
        save_extracted_data(cfg, SimpleNamespace())

    cfg["paths"]["extracted_data_store"] = tmp_path / "invalid.sqlite3"
    cfg["paths"]["extracted_data_store"].write_bytes(legacy_file.read_bytes())
    with pytest.raises(sqlite3.DatabaseError):
        load_combined_extracted_data(cfg)


def test_concurrent_bag_saves_and_failed_replacement_preserve_existing_data(tmp_path):
    paths = {"cache_dir": tmp_path}
    frame = pd.DataFrame({"time": pd.to_datetime(["2026-01-01T00:00:00.000000001Z"]),
                          "count": pd.array([None], dtype="Int64")})
    selection = {"topics": ["/camera/image"], "mode": "stream"}
    extracted = SimpleNamespace(data=SimpleNamespace(frame=frame), empty=SimpleNamespace(), image_timestamps=selection)

    def save(bag):
        save_extracted_data({"paths": paths, "time_window": {"bagfolder_name": bag}}, extracted)

    with ThreadPoolExecutor(max_workers=2) as executor:
        list(executor.map(save, ("first", "second")))
    with pytest.raises(TypeError):
        save_extracted_data({"paths": paths, "time_window": {"bagfolder_name": "first"}},
                            SimpleNamespace(frame=frame, invalid=object()))

    combined = load_combined_extracted_data({"paths": paths})
    assert set(vars(combined)) == {"first", "second"}
    for bag in vars(combined).values():
        pd.testing.assert_frame_equal(bag.data.frame, frame)
        assert not vars(bag.empty)
        assert bag.image_timestamps == selection


def test_namespace_inspection_has_no_state_between_calls():
    path = Path(__file__).resolve().parents[1] / "scripts/main.py"
    spec = importlib.util.spec_from_file_location("merged_cli", path)
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    paths, columns = cli.find_namespace_paths(
        SimpleNamespace(gps=SimpleNamespace(fix=pd.DataFrame({"latitude": [52]}))))
    assert paths == ["gps.fix"]
    assert columns == {"gps.fix": ["latitude"]}
    assert cli.find_namespace_paths(SimpleNamespace()) == ([], {})
