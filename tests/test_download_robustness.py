"""Real transport/format and filesystem failures using temporary local fixtures."""
from contextlib import contextmanager
import io
from pathlib import Path
import tempfile
from unittest.mock import patch

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import requests

from src.core.rosbag_backend_client import RosbagApiError, RosbagBackendClient
from src.core import api_artifacts
from src.core.api_formats import parquet_frames
from tests.test_rosbag_backend_client import response, zip_bytes


@pytest.fixture
def backend(tmp_path):
    with RosbagBackendClient({"backend": {"base_url": "http://offline.invalid"},
                              "paths": {"cache_dir": str(tmp_path / "cache")}}) as client:
        yield client


def test_spool_rollover_keeps_exact_large_ids_and_does_not_read_content(backend, monkeypatch):
    sink = io.BytesIO()
    pq.write_table(pa.table({"message_id": pa.array([2**60 + 1, None], pa.int64()),
                            "timestamp_ns": [1700000000000000001, 1700000000000000002]}), sink)
    body = zip_bytes({"a__index.parquet": sink.getvalue()})
    reply = response(body)
    monkeypatch.setattr(backend.session, "request", lambda *a, **kw: reply)
    original = tempfile.SpooledTemporaryFile
    spools = []
    def small(*a, **kw):
        kw["max_size"] = 32
        stream = original(*a, **kw)
        spools.append(stream)
        return stream
    monkeypatch.setattr(tempfile, "SpooledTemporaryFile", small)
    frames = backend._get_parquet_frames("/topic_index")
    assert frames[0][1]["message_id"].iloc[0] == 2**60 + 1
    assert frames[0][1]["timestamp_ns"].iloc[0] == 1700000000000000001
    assert reply._content is False
    assert all(s.closed and s._rolled for s in spools)
    reply.close.assert_called_once()


@pytest.mark.parametrize("headers,body,code", [
    ({"Content-Length": "20"}, b"short", "incomplete_download"),
    ({"Content-Length": "bad"}, b"", "invalid_response"),
    ({"Content-Length": "200"}, b"", "download_limit"),
    ({}, b"x" * 101, "download_limit"),
])
def test_invalid_or_oversize_download_is_closed(backend, monkeypatch, headers, body, code):
    backend.max_download_bytes = 100
    reply = response(body, headers=headers)
    monkeypatch.setattr(backend.session, "request", lambda *a, **kw: reply)
    with pytest.raises(RosbagApiError) as caught:
        with backend._get_spooled("/download_topic_data"):
            pytest.fail("invalid body reached parser")
    assert caught.value.code == code
    reply.close.assert_called_once()


def test_late_error_removes_spool_and_retains_previous_export(backend, tmp_path, monkeypatch):
    (tmp_path / "export.zip").write_bytes(b"old zip")
    (tmp_path / "export").mkdir()
    (tmp_path / "export/keep").write_text("old")
    reply = response()
    def broken(**kwargs):
        yield b"partial"
        raise requests.ConnectionError("lost stream")
    reply.iter_content = broken
    monkeypatch.setattr(backend.session, "request", lambda *a, **kw: reply)
    with pytest.raises(RosbagApiError):
        backend.download_and_extract_zip("/download", {}, str(tmp_path))
    assert (tmp_path / "export.zip").read_bytes() == b"old zip"
    assert (tmp_path / "export/keep").read_text() == "old"
    assert not list(tmp_path.glob(".api-download-*"))
    reply.close.assert_called_once()


@pytest.mark.parametrize("member", ["../outside", "/absolute", "C:/absolute", "a/../../outside"])
def test_unsafe_archive_does_not_replace_previous_artifacts(backend, tmp_path, monkeypatch, member):
    old = tmp_path / "export.zip"
    old.write_bytes(b"old")
    reply = response(zip_bytes({member: b"x"}))
    monkeypatch.setattr(backend.session, "request", lambda *a, **kw: reply)
    with pytest.raises(ValueError, match="Unsafe"):
        backend.download_and_extract_zip("/download", {}, str(tmp_path))
    assert old.read_bytes() == b"old"
    assert not (tmp_path / "export").exists()
    assert not list(tmp_path.glob(".api-download-*"))


def test_publish_rollback_restores_both_previous_artifacts(backend, tmp_path, monkeypatch):
    old = tmp_path / "export.zip"
    old.write_bytes(b"old zip")
    (tmp_path / "export").mkdir()
    (tmp_path / "export/keep").write_text("old")
    reply = response(zip_bytes({"new.txt": b"new"}))
    monkeypatch.setattr(backend.session, "request", lambda *a, **kw: reply)
    replace = Path.replace
    def failing(path, target):
        if path.name == "extracted":
            raise OSError("publish failed")
        return replace(path, target)
    monkeypatch.setattr(Path, "replace", failing)
    with pytest.raises(OSError, match="publish failed"):
        backend.download_and_extract_zip("/download", {}, str(tmp_path))
    assert old.read_bytes() == b"old zip"
    assert (tmp_path / "export/keep").read_text() == "old"


def test_timestamp_normalization_preserves_api_order_and_exact_ns(backend):
    from types import SimpleNamespace
    frame = pd.DataFrame({"bag_timestamp": ["2026-01-01T00:00:02Z", "2026-01-01T00:00:01Z"],
                          "bag_timestamp_ns": [1767225602000000001, 1767225601000000002],
                          "value": [7, 8]}, index=[5, 6])
    root = SimpleNamespace(topic=frame)
    assert backend.normalize_fetched_timestamps(root) is root
    assert root.topic is frame
    assert list(frame.index) == [5, 6]
    assert frame["value"].tolist() == [7, 8]
    assert frame["bag_timestamp_ns"].tolist() == [1767225602000000001, 1767225601000000002]
    assert pd.api.types.is_datetime64_any_dtype(frame["bag_timestamp"])


def test_target_lock_excludes_second_writer(tmp_path):
    lock = tmp_path / ".export.zip.lock"
    with api_artifacts.target_lock(lock):
        with pytest.raises(RuntimeError, match="Another download"):
            with api_artifacts.target_lock(lock):
                pytest.fail("second writer acquired target")


def test_unexpected_existing_target_is_preserved(backend, tmp_path, monkeypatch):
    old = tmp_path / "export.zip"
    old.mkdir()
    (old / "keep").write_text("user data")
    reply = response(zip_bytes({"new": b"data"}))
    monkeypatch.setattr(backend.session, "request", lambda *a, **kw: reply)
    with pytest.raises(ValueError, match="unexpected file types"):
        backend.download_and_extract_zip("/download", {}, str(tmp_path))
    assert (old / "keep").read_text() == "user data"
