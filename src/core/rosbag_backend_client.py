"""HTTP client for the separate ROSbag backend.

Transport and response ownership live in one place. Endpoint methods build the
existing API parameters and decode the established response formats. Construction
never contacts or interrupts the server. Use the client as a context manager
(or call close); a client owns one Session and must not be shared across threads.
"""
from __future__ import annotations

from contextlib import contextmanager
import html
import io
import json
import logging
import math
from pathlib import Path
import re
import tempfile
import sys
from types import SimpleNamespace
from typing import Any, Dict, Iterator
from urllib.parse import urlsplit

import cv2
import numpy as np
import pandas as pd
import requests
from urllib3.exceptions import ReadTimeoutError

from src.core.metadata_diagnostics import validate_time_ranges
from src.core.api_formats import parquet_frames, iter_parquet_batches, normalize_image_items, structured_pointcloud, pointcloud_reference
from src.core.lidar_context import lidar_options, validate_sensor_configuration, select_lidar_topics
from src.core.lidar_observations import recording_time
from src.core.pipeline_result import OperationError
from src.core.observability import RunContext, current_run, observed_request, measure, run_scope
from src.core.metadata_cache import publish_snapshot, atomic_json
from src.core.imu_source import IMU_ALIASES, selected_imu_topic, adapt_imu_frame
from src.core.workflow_contract import gnss_position_only
from src.core.profile_client import ProfileClient


class RosbagApiError(RuntimeError):
    """Backend failure with machine-readable context and a short human message.

    A busy backend is never permission to stop another operation. A transport
    timeout does not imply that server-side export work has stopped.
    """

    def __init__(
        self, message: str, *, code: str = "backend_error", method: str | None = None,
        endpoint: str | None = None, status_code: int | None = None,
        retry_after: str | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.method = method
        self.endpoint = endpoint
        self.status_code = status_code
        self.retry_after = retry_after


class RosbagBackendClient(ProfileClient):
    """Synchronous client with finite timeouts and no automatic retries.

    timeout_s retains its role as the short connection/admin budget. Longer
    read-inactivity budgets are configurable via backend.http. Requests timeouts
    are not a total wall-clock limit for a streaming download.
    """

    # -------------------------------------------------------------------------
    # Configuration and Session ownership (no network work during construction)
    # -------------------------------------------------------------------------
    def __init__(self, cfg: Dict[str, Any], timeout_s: float = 5.0):
        self.imu_topic = selected_imu_topic(cfg)
        self._gnss_position_only = gnss_position_only(cfg)
        from src.core.gnss_options import gnss_options
        self._gnss_options = gnss_options(cfg)
        self.BASE_URL = cfg["backend"]["base_url"].rstrip("/")
        base = urlsplit(self.BASE_URL)
        if (base.scheme not in ("http", "https") or not base.hostname
                or base.username is not None or base.password is not None
                or base.query or base.fragment):
            raise ValueError("backend.base_url must be an HTTP(S) URL without credentials, query or fragment")
        self.CACHE_DIR = Path(cfg["paths"]["cache_dir"])
        self._bag_directory = cfg.get("paths", {}).get("rosbag_dir")
        self._post_processed_bag_directory = cfg.get("paths", {}).get("post_process_rosbag_dir") or self._bag_directory
        self._lidar_options = lidar_options(cfg)
        from src.core.sensor_controls import lidar_transport_options, source_rate
        self._pointcloud_transport = lidar_transport_options(cfg)
        self._lidar_source_rate = source_rate(self._lidar_options.pop('source_rate', None))
        self._camera_source_rate = source_rate(cfg.get('camera', {}).get('source_rate'))
        self._overlay_header_index = cfg.get('camera', {}).get('lidar_overlay', False)
        for name in (*self._pointcloud_transport, 'playback_rate', 'adaptive_playback'):
            self._lidar_options.pop(name, None)
        self.JSON_FILE = self.CACHE_DIR / "time_ranges.json"
        self.JSON_META_FILE = self.CACHE_DIR / "metadata.json"
        self.JSON_POST_FILE = self.CACHE_DIR / "post_process_time_ranges.json"
        self.JSON_POST_META_FILE = self.CACHE_DIR / "post_process_metadata.json"
        self.metadata_snapshot = None
        self.timeout_s = self._positive_timeout(timeout_s, "timeout_s")
        http = cfg["backend"].get("http", {})
        if not isinstance(http, dict):
            raise ValueError("backend.http must be a mapping")
        defaults = {"connect_timeout_s": self.timeout_s, "request_timeout_s": 300.0,
                    "metadata_timeout_s": 300.0, "export_timeout_s": 1800.0}
        self.max_download_bytes = http.get("max_download_bytes", 8 << 30)
        if (isinstance(self.max_download_bytes, bool) or not isinstance(self.max_download_bytes, int)
                or self.max_download_bytes < 1):
            raise ValueError("backend.http.max_download_bytes must be a positive integer")
        unknown = set(http) - set(defaults) - {"max_download_bytes"}
        if unknown:
            raise ValueError(f"Unknown backend.http settings: {', '.join(sorted(map(str, unknown)))}")
        for key, default in defaults.items():
            setattr(self, key, self._positive_timeout(http.get(key, default), f"backend.http.{key}"))
        self._force_quit_token = cfg["backend"].get("force_quit_token", "quit_process")
        self.logger = logging.getLogger(__name__)
        self.run_context = current_run() or RunContext()
        self._closed = False
        self.session = requests.Session()
        # Even GET routes can start exports. Never silently repeat those requests.
        for scheme in ("http://", "https://"):
            self.session.mount(scheme, requests.adapters.HTTPAdapter(max_retries=0))

    @staticmethod
    def _positive_timeout(value: Any, name: str) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{name} must be a finite positive number")
        result = float(value)
        if not math.isfinite(result) or result <= 0:
            raise ValueError(f"{name} must be a finite positive number")
        return result

    def close(self) -> None:
        """Release connections once, including after a failed pipeline."""
        if not self._closed:
            self._closed = True
            self.session.close()

    def __enter__(self) -> RosbagBackendClient:
        if self._closed:
            raise RosbagApiError("Client is closed", code="client_closed")
        self._run_binding = run_scope(self.run_context)
        self._run_binding.__enter__()
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        try:
            self.close()
        finally:
            self._run_binding.__exit__(exc_type, exc_value, traceback)

    # -------------------------------------------------------------------------
    # Single transport boundary: timeout, HTTP/body errors and response cleanup
    # -------------------------------------------------------------------------
    def _resolve_url(self, path: str) -> str:
        """Accept API paths and same-backend URLs used by the ZIP helper."""
        candidate = urlsplit(path)
        if candidate.query or candidate.fragment:
            raise ValueError("Pass query parameters via params, not in the download URL")
        if candidate.scheme or candidate.netloc:
            base = urlsplit(self.BASE_URL)
            if (candidate.scheme, candidate.netloc) != (base.scheme, base.netloc):
                raise ValueError("Download URL must use the configured backend origin")
            return path
        return f"{self.BASE_URL}/{path.lstrip('/')}"

    def _timeout_pair(self, timeout) -> tuple[float, float]:
        if timeout is None:
            return self.connect_timeout_s, self.request_timeout_s
        if isinstance(timeout, tuple) and len(timeout) == 2:
            return (self._positive_timeout(timeout[0], "connect timeout"),
                    self._positive_timeout(timeout[1], "read timeout"))
        return self.connect_timeout_s, self._positive_timeout(timeout, "read timeout")

    def _error_detail(self, response: requests.Response, redact_values: tuple[str, ...] = ()) -> tuple[str, str | None]:
        """Read one bounded prefix, returning sanitized text and optional code.

        A streamed error body cannot be consumed a second time to get its code.
        Callers decide which server codes are part of their endpoint contract.
        """
        try:
            chunk = next(response.iter_content(chunk_size=512), b"")[:512]
            detail = chunk.decode(response.encoding or "utf-8", errors="replace")
            try:
                payload = json.loads(detail)
            except ValueError:
                payload = None
            if isinstance(payload, dict):
                detail = str(payload.get("error", payload.get("message", detail)))
            detail = html.unescape(re.sub(r"<[^>]*>", " ", detail))
            detail = " ".join(detail.split())
            for secret in (self._force_quit_token, *redact_values):
                if isinstance(secret, str) and secret:
                    detail = detail.replace(secret, "[redacted]")
            code = payload.get("code") if isinstance(payload, dict) else None
            return detail[:300], code if isinstance(code, str) else None
        except (requests.RequestException, LookupError):
            # The status remains useful even if its error body cannot be read.
            return "Error body unavailable", None

    @contextmanager
    def _request(self, method: str, path: str, *, timeout=None,
                 _redact_values: tuple[str, ...] = (), _api_error_codes=frozenset(),
                 **kwargs) -> Iterator[requests.Response]:
        """Own the response until all body access/decoding in the caller is done.

        .content and iter_content can fail after HTTP headers arrive. Consumption
        inside this context gives late failures the same error contract and
        cleanup as connection failures. Redirects and retries are disabled.
        """
        if self._closed:
            raise RosbagApiError("Client is closed", code="client_closed", method=method)
        url = self._resolve_url(path)
        endpoint = urlsplit(url).path
        budget = self._timeout_pair(timeout)
        response = None
        try:
            response = observed_request(self.session, self.run_context,
                method, url, timeout=budget, stream=True, allow_redirects=False, **kwargs,
            )
            if not 200 <= response.status_code < 300:
                detail, server_code = self._error_detail(response, _redact_values)
                code = "busy" if response.status_code == 429 else "http_error"
                if server_code in _api_error_codes:
                    code = server_code
                body = kwargs.get('json')
                if (response.status_code == 400 and server_code == 'invalid_request'
                        and endpoint.endswith('/camera_frames') and isinstance(body, dict)
                        and body.get('source_rate') is not None
                        and 'Expected camera selection JSON; unknown or missing fields' in detail):
                    code = 'unsupported_api'
                    detail = ('Die laufende API akzeptiert die Quellraten-Anfrage noch nicht. '
                              'Aktuellen db3_rest_api-Code auf dem API-Host übernehmen und den '
                              'API-Prozess neu starten. Die konfigurierte Quellrate wird nicht weggelassen. '
                              f'Servermeldung: {detail}')
                error = RosbagApiError(
                    f"HTTP {response.status_code} while {method} {endpoint}: {detail}",
                    code=code,
                    method=method, endpoint=endpoint, status_code=response.status_code,
                    retry_after=response.headers.get("Retry-After"),
                )
                # Preserve the transport contract and expose only documented API codes.
                if (method == "GET" and response.status_code == 500
                        and endpoint.endswith(("/download_topic_data", "/topic_index"))
                        and server_code in ("export_failed", "internal_error")):
                    error.api_error_code = server_code
                raise error
            yield response
        except requests.exceptions.Timeout as exc:
            raise RosbagApiError(f"Timeout while {method} {endpoint}; server work may still be running",
                                 code="timeout", method=method, endpoint=endpoint) from exc
        except requests.exceptions.ConnectionError as exc:
            # Requests also wraps some streaming read timeouts in ConnectionError.
            # Classify its underlying urllib3 timeout while preserving the cause.
            if any(isinstance(cause, ReadTimeoutError) for cause in exc.args):
                raise RosbagApiError(f"Read timeout while {method} {endpoint}; server work may still be running",
                                     code="timeout", method=method, endpoint=endpoint) from exc
            raise RosbagApiError(f"Connection failed while {method} {endpoint}; server state is unknown",
                                 code="connection_error", method=method, endpoint=endpoint) from exc
        except requests.RequestException as exc:
            raise RosbagApiError(f"Request failed while {method} {endpoint}",
                                 code="request_error", method=method, endpoint=endpoint) from exc
        finally:
            error = sys.exc_info()[1]
            if isinstance(error, RosbagApiError):
                error.run_id = self.run_context.run_id
                if response is not None:
                    error.client_request_id = response.request_id
                    error.api_request_id = response.server_id
                else:
                    error.client_request_id = getattr(error.__cause__, 'client_request_id', None)
            if response is not None:
                response.close()

    def _get(self, path: str, **kwargs):
        return self._request("GET", path, **kwargs)

    def _post(self, path: str, **kwargs):
        return self._request("POST", path, **kwargs)

    def _get_bytes(self, path: str, **kwargs) -> bytes:
        with self._get(path, **kwargs) as response:
            return response.content

    def _copy_download(self, response, output, endpoint, chunk_size=1024 * 1024):
        expected = None
        if response.headers.get("Content-Encoding", "identity").lower() == "identity":
            value = response.headers.get("Content-Length")
            if value is not None:
                try:
                    expected = int(value)
                except ValueError as exc:
                    raise RosbagApiError("Invalid Content-Length", code="invalid_response", endpoint=endpoint) from exc
                if expected < 0:
                    raise RosbagApiError("Negative Content-Length", code="invalid_response", endpoint=endpoint)
        if expected is not None and expected > self.max_download_bytes:
            raise RosbagApiError("API download exceeds byte limit", code="download_limit", endpoint=endpoint)
        received = 0
        for block in response.iter_content(chunk_size=chunk_size):
            if not block:
                continue
            received += len(block)
            if received > self.max_download_bytes:
                raise RosbagApiError("API download exceeds byte limit", code="download_limit", endpoint=endpoint)
            output.write(block)
        if expected is not None and received != expected:
            raise RosbagApiError("Incomplete API download", code="incomplete_download", endpoint=endpoint)

    @contextmanager
    def _get_spooled(self, path, **kwargs):
        with self._get(path, **kwargs) as response:
            with tempfile.SpooledTemporaryFile(max_size=8 << 20) as spool:
                self._copy_download(response, spool, path)
                spool.seek(0)
                yield spool

    def _get_topic_tables(self, path, validate_frame=None, **kwargs):
        with self._get_spooled(path, **kwargs) as source:
            return self.load_topic_zip(source, **({'validate_frame': validate_frame} if validate_frame is not None else {}))

    def _get_parquet_frames(self, path, **kwargs):
        """Compatibility reader for callers that require one table per member."""
        with self._get_spooled(path, **kwargs) as source:
            return parquet_frames(source, max_uncompressed_bytes=self.max_download_bytes)

    def _iter_parquet_frames(self, path, **kwargs):
        with self._get_spooled(path, **kwargs) as source:
            yield from iter_parquet_batches(source, max_uncompressed_bytes=self.max_download_bytes, index_only=True)

    def iter_topic_batches(self, path, *, columns=None, batch_size=65536, **kwargs):
        """Streaming analysis entry: consume or close the iterator in a finally block."""
        with self._get_spooled(path, **kwargs) as source:
            yield from iter_parquet_batches(source, self.max_download_bytes, columns=columns, batch_size=batch_size)

    # -------------------------------------------------------------------------
    # Explicit probes and administrative operations
    # -------------------------------------------------------------------------
    def ping(self) -> bool:
        """Use /health, or scan metadata when an older server returns HTTP 404.

        The health probe means process availability, not export readiness. Only
        a missing health route permits the compatibility fallback, never Busy
        or a timeout. Neither route interrupts work or writes local caches.
        """
        try:
            try:
                with self._get("/health", timeout=self.timeout_s) as response:
                    try:
                        payload = response.json()
                    except ValueError:
                        return False
                    return isinstance(payload, dict) and payload.get("status") == "ok"
            except RosbagApiError as exc:
                if exc.status_code != 404:
                    return False
            # This is a different compatibility endpoint, not a retry of work.
            self.fetch_metadata()
            return True
        except RosbagApiError:
            return False

    def force_quit(self, silent: bool = False, *, token: str | None = None) -> bool:
        """Explicit global administrative stop, not a job-owned cancel.

        No constructor/download calls this. The legacy default token is retained;
        a deployment can set backend.force_quit_token or pass a token explicitly.
        """
        admin_token = self._force_quit_token if token is None else token
        if not isinstance(admin_token, str) or not admin_token:
            raise ValueError("force_quit token must be a non-empty string")
        try:
            with self._post("/force_quit", timeout=self.timeout_s, json={"token": admin_token},
                            _redact_values=(admin_token,)) as response:
                # Read the acknowledgement so late body errors are not success.
                response.content
            return True
        except RosbagApiError as exc:
            if silent:
                self.logger.warning("Explicit force_quit failed: code=%s status=%s", exc.code, exc.status_code)
                return False
            raise

    # -------------------------------------------------------------------------
    # Metadata and existing ZIP/DataFrame decoding
    # -------------------------------------------------------------------------
    def fetch_metadata(self):
        """Return original metadata/ranges followed by postprocessed metadata/ranges."""
        self.logger.info("Fetching backend metadata")
        with self._get("/metadata", timeout=self.metadata_timeout_s) as response:
            try:
                payload = response.json()
            except ValueError as exc:
                raise RosbagApiError("Invalid JSON from GET /metadata", code="invalid_response",
                                     method="GET", endpoint="/metadata") from exc
            if not isinstance(payload, list) or len(payload) != 4 or not all(isinstance(section, dict) for section in payload):
                raise RosbagApiError("Expected /metadata to return four mapping sections: metadata, time ranges, "
                                     "post metadata, post time ranges.", code="invalid_response",
                                     method="GET", endpoint="/metadata")
            self.logger.info("Metadata response: status=%s bytes=%d payload_type=%s sections=%s",
                             response.status_code, len(response.content), type(payload).__name__,
                             len(payload) if isinstance(payload, (list, dict)) else "n/a")
        return payload

    def load_topic_zip(self, buf, validate_frame=None) -> SimpleNamespace:
        from contextlib import closing
        with closing(iter_parquet_batches(buf, max_uncompressed_bytes=self.max_download_bytes)) as batches:
            return self._collect_topic_batches(batches, validate_frame)

    def _collect_topic_batches(self, batches, validate_frame=None):
        from itertools import groupby
        root = SimpleNamespace()
        for name, group in groupby(batches, key=lambda item: item[0]):
            chunks = [frame for _, frame in group]
            df = chunks[0] if len(chunks) == 1 else pd.concat(chunks, ignore_index=True)
            del chunks
            if validate_frame is not None:
                validate_frame(df)
            canonical = df.attrs.get("rosbag_topic")
            if canonical or (name and name.endswith("__index.parquet") and "topic" in df.columns and not df.empty):
                canonical = canonical or str(df["topic"].iloc[0])
                parts = [part for part in canonical.strip("/").split("/") if part]
                if df.attrs.get("rosbag_kind") == "index" or (name and name.endswith("__index.parquet")):
                    parts.append("index")
            elif name:
                key = name.replace("\\", "/").split("/")[-1][:-len(".parquet")]
                parts = [part for part in key.replace("__", ".").split(".") if part]
            else:
                raise RosbagApiError("Unlabelled Parquet cannot form a topic namespace", code="invalid_payload")
            cur = root
            for part in parts[:-1]:
                if not hasattr(cur, part):
                    setattr(cur, part, SimpleNamespace())
                cur = getattr(cur, part)
            setattr(cur, parts[-1], df)
        return root

    def normalize_fetched_timestamps(self, root):
        """Preserve API row order and exact ns; normalize legacy time strings."""
        from src.core.recording_time import recording_timestamps
        def walk(namespace):
            for value in vars(namespace).values():
                if isinstance(value, pd.DataFrame):
                    if "bag_timestamp_ns" in value:
                        value["bag_timestamp"] = recording_timestamps(value)
                        value.attrs["recording_time_source"] = "bag_timestamp_ns"
                        continue
                    column = next((name for name in ("bag_timestamp", "timestamp") if name in value), None)
                    if column is not None and not (
                        pd.api.types.is_datetime64_any_dtype(value[column])
                        or pd.api.types.is_numeric_dtype(value[column])
                    ):
                        converted = pd.to_datetime(value[column], errors="coerce", utc=False)
                        value[column] = (pd.to_numeric(value[column], errors="coerce")
                                         if converted.isna().all() else converted)
                elif isinstance(value, SimpleNamespace):
                    walk(value)
        if isinstance(root, SimpleNamespace):
            walk(root)
        return root

    def download_and_extract_zip(
        self,
        url: str,
        params: dict,
        out_dir: str,
        zip_filename: str = "export.zip",
        chunk_mb: int = 16,
        *, json_body: dict | None = None,
    ):
        """Download and validate both artifacts before replacing previous results."""
        if isinstance(chunk_mb, bool) or not isinstance(chunk_mb, int) or not 1 <= chunk_mb <= 64:
            raise ValueError("chunk_mb must be an integer from 1 to 64")
        from src.core.api_artifacts import download_archive
        method = "POST" if json_body is not None else "GET"
        body = {"json": json_body, "_redact_values": (json_body.get("urdf_xml", ""),)} if json_body is not None else {}
        with self._request(method, url, params=params, timeout=self.export_timeout_s, **body) as response:
            return download_archive(out_dir, zip_filename,
                                    lambda output: self._copy_download(response, output, url, chunk_mb * 1024 * 1024),
                                    self.max_download_bytes)

    # -------------------------------------------------------------------------
    # Metadata refresh and topic data acquisition
    # -------------------------------------------------------------------------
    def load_or_fetch_time_ranges(self):
        """Validate all sections before activating one immutable generation."""
        # Make sure cache directory exists
        self.CACHE_DIR.mkdir(parents=True, exist_ok=True)
        # Refresh even when a previous cache exists.
        metadata, time_ranges, metadata_post, time_ranges_post = self.fetch_metadata()
        sections = dict(zip(('metadata.json', 'time_ranges.json', 'post_process_metadata.json',
                             'post_process_time_ranges.json'), (metadata, time_ranges, metadata_post, time_ranges_post)))
        errors = []
        unique_days = set()
        for label, contents, ranges in (("original", metadata, time_ranges),
                                        ("postprocessed", metadata_post, time_ranges_post)):
            # Both sections must describe the same bag set before any reader
            # may activate this generation. Do not combine a new index with
            # old/missing time ranges, including when fetch_metadata is adapted.
            if (not isinstance(contents, dict) or any(not isinstance(bag, str) or not bag
                    or not isinstance(info, dict) for bag, info in contents.items())):
                errors.append(f'Metadata {label}: expected bag paths mapped to metadata dictionaries')
            elif isinstance(ranges, dict) and set(contents) != set(ranges):
                errors.append(f'Metadata {label}: metadata and time ranges describe different bag sets')
            try:
                days = validate_time_ranges(ranges, label, self.logger)
                if label == "original":
                    unique_days = days
            except ValueError as exc:
                errors.append(str(exc))
        if errors:
            try:
                atomic_json(self.CACHE_DIR, 'metadata-rejected.json', dict(
                    run_id=self.run_context.run_id, errors=errors, sections=sections))
            except (OSError, ValueError, TypeError):
                self.logger.warning('Rejected metadata could not be saved for diagnosis')
            raise RosbagApiError("; ".join(errors), code='invalid_response', method='GET', endpoint='/metadata')
        with measure('metadata.publish'):
            snapshot = publish_snapshot(self.CACHE_DIR, sections, self.BASE_URL, run_id=self.run_context.run_id)
        self.metadata_snapshot = snapshot
        self.JSON_FILE = snapshot.path('time_ranges.json')
        self.JSON_META_FILE = snapshot.path('metadata.json')
        self.JSON_POST_FILE = snapshot.path('post_process_time_ranges.json')
        self.JSON_POST_META_FILE = snapshot.path('post_process_metadata.json')
        self.logger.info('Activated metadata snapshot: generation=%s', snapshot.generation)
        return time_ranges, unique_days


    def get_pose_gnss_imu_data(self, queryStartDate, queryStopDate):
        if self.recording_profile:
            return self.profile_tables('gps', queryStartDate, queryStopDate)
        params = {
            "bag_directory": self._table_bag(),
            "start_date": queryStartDate,
            "end_date": queryStopDate,
            "topics": ",".join([
                "/gnss_heck/nav_sat_fix",
                "/gnss_heck/pose",
                "/gnss_heck/twist",
                "/gnss_heck/imu",
                "/gnss_heck/imu_raw",
                "/gnss_heck/magnetic_field",
                "/gnss_heck/barometric_pressure",
                "/gnss_heck/filter_status",
                "/gnss_heck/temperature",
                "/gnss_heck/system_status",
                "/gnss_bug/nav_sat_fix",
                "/gnss_bug/pose",
                "/gnss_bug/twist",
                "/gnss_bug/imu",
                "/gnss_bug/imu_raw",
                "/gnss_bug/magnetic_field",
                "/gnss_bug/barometric_pressure",
                "/gnss_bug/filter_status",
                "/gnss_bug/temperature",
                "/gnss_bug/system_status",
                "/sonar_position_data", # derived from gnss_bug
            ])
        }

        if self._gnss_position_only:
            params['topics'] = '/gnss_heck/nav_sat_fix'
        include_imu = self.imu_topic and not self._gnss_position_only
        if include_imu:
            topics = [topic for topic in params["topics"].split(",") if topic not in IMU_ALIASES]
            params["topics"] = ",".join([*topics, self.imu_topic])

        self.logger.info("Fetching GNSS/IMU data...")
        root = self._get_topic_tables("/download_topic_data", params=params, timeout=self.export_timeout_s)
        if include_imu:
            frame = root
            for part in self.imu_topic.strip("/").split("/"):
                frame = getattr(frame, part, None)
            if not isinstance(frame, pd.DataFrame) or frame.empty:
                raise RosbagApiError(
                    f"Selected IMU topic {self.imu_topic} has no data in this time window",
                    code="invalid_response",
                    method="GET",
                    endpoint="/download_topic_data",
                )
            frame = adapt_imu_frame(frame, self.imu_topic)
            if not hasattr(root, "gnss_heck"):
                root.gnss_heck = SimpleNamespace()
            root.gnss_heck.imu = frame
            root.gnss_heck.imu_raw = frame.copy()
        # The API owns stable ordering by exact bag_timestamp_ns.
        from src.core.gnss_options import thin_positions
        return thin_positions(self.normalize_fetched_timestamps(root), self._gnss_options,
                              position_only=self._gnss_position_only)


    def _table_bag(self, *, post_processed=False):
        bag = self._post_processed_bag_directory if post_processed else self._bag_directory
        if not isinstance(bag, str) or not bag:
            raise OperationError("missing_identity", "Table export requires paths.rosbag_dir")
        return bag

    def get_post_process_odom_data(self, postprocess_queryStartDate, postprocess_queryStopDate):
        if self.recording_profile:
            return self.profile_tables('odom', postprocess_queryStartDate, postprocess_queryStopDate)
        params = {
            "bag_directory": self._table_bag(post_processed=True),
            "start_date": postprocess_queryStartDate,
            "end_date": postprocess_queryStopDate,
            "post_processed": "True",
            "topics": ",".join([
                "/kiss/odometry",
                "/odometry/local",
                "/odometry/gps_heck",
                "/odometry/global",
                "/gps/filtered_heck",
            ])
        }

        self.logger.info("Fetching post-processed ODOM data...")
        root = self._get_topic_tables("/download_topic_data", params=params, timeout=self.export_timeout_s)
        return self.normalize_fetched_timestamps(root)


    def get_motors_data(self, queryStartDate, queryStopDate):
        if self.recording_profile:
            return self.profile_tables('motors', queryStartDate, queryStopDate)
        params = {
            "bag_directory": self._table_bag(),
            "start_date": queryStartDate,
            "end_date": queryStopDate,
            "topics": ",".join([
                "/antrieb/sollwerte",
                "/antrieb/istwerte",
                "/antrieb/status",
            ])
        }

        self.logger.info("Fetching Motors data...")
        return self._get_topic_tables("/download_topic_data", params=params, timeout=self.export_timeout_s)

    def get_anemometer_data(self, queryStartDate, queryStopDate):
        if self.recording_profile:
            return self.profile_tables('wind', queryStartDate, queryStopDate)
        params = {
            "bag_directory": self._table_bag(),
            "start_date": queryStartDate,
            "end_date": queryStopDate,
            "topics": ",".join([
                "/hd52_3d/data",
            ])
        }

        self.logger.info("Fetching Anemometer data...")
        return self._get_topic_tables("/download_topic_data", params=params, timeout=self.export_timeout_s)


    # -------------------------------------------------------------------------
    # Sensor indices (existing response contracts)
    # -------------------------------------------------------------------------
    def get_cloud_georeference(self, cfg, timestamps, source_frame):
        timestamps=[int(t) for t in timestamps]
        body=dict(bag_directory=cfg['paths']['rosbag_dir'],
            trajectory_directory=cfg['paths'].get('post_process_rosbag_dir') or cfg['paths']['rosbag_dir'],
            start_utc=cfg['time_window']['start_utc'],end_utc=cfg['time_window']['stop_utc'],
            source_frame=source_frame)
        if self._lidar_options.get('urdf_xml'):
            body['urdf_xml']=self._lidar_options['urdf_xml']
        if self.recording_profile:
            roles = self.recording_profile['roles']
            body['sources'] = {key: roles[role]['topic'] if role in roles and roles[role]['type']=='sensor_msgs/NavSatFix' else None for key, role in
                [('navsat_topic', 'position'), ('bow_navsat_topic', 'position_bow')]}
            body['sources']['odom_topic'] = self._profile_post_roles.get('kiss_odometry', {}).get('topic')
        result=None
        for first in range(0,len(timestamps),1000):
            with self._post('/cloud_georeference',json={**body,'timestamps_ns':timestamps[first:first+1000]},
                    timeout=self.export_timeout_s,_redact_values=(body['urdf_xml'],) if 'urdf_xml' in body else ()) as response:
                value=response.json()
            if not isinstance(value,dict) or value.get('status') not in ('estimated','unavailable'):
                raise OperationError('invalid_response','Invalid geographic placement response')
            if value['status']=='unavailable':return value
            if result is None:result={**value,'frames':[]}
            varying={'frames','rms_m'} if value.get('method')=='dual_gnss_recorded_mounts' else {'frames'}
            if {k:v for k,v in result.items() if k not in varying}!={k:v for k,v in value.items() if k not in varying}:
                raise OperationError('source_changed','Geographic reference changed between batches')
            result['frames'].extend(value['frames'])
        if result and result.get('method')=='dual_gnss_recorded_mounts':
            residuals=[f['baseline_residual_m'] for f in result['frames'] if f.get('status')=='estimated']
            result['rms_m']=float(np.sqrt(np.mean(np.square(residuals))))
        return result or dict(status='unavailable',reason='Keine Punktwolken ausgewählt.')

    def get_sensor_configuration(self, bag_directory, start_utc=None, end_utc=None, **options):
        """Read the API 1.0 diagnosis; unresolved frames remain explicit data.

        Configuration discovery can scan chunks, so use the export read budget.
        Results are request-local: changing bags never reuses another bag's TF.
        """
        allowed = {"point_topics", "target_frame", "urdf_xml", "robot_description_topics", "tf_static_topics"}
        if set(options) - allowed:
            raise ValueError("Unknown sensor configuration option")
        params = {"bag_directory": bag_directory}
        urdf_xml = options.pop("urdf_xml", None)
        for key, value in dict(start_utc=start_utc, end_utc=end_utc, **options).items():
            if value is not None and value != "" and value != []:
                params[key] = ",".join(value) if isinstance(value, (list, tuple)) else value
        if urdf_xml is None:
            payload = self._get_bytes("/sensor_configuration", params=params, timeout=self.export_timeout_s)
        else:
            with self._post("/sensor_configuration", params=params, json={"urdf_xml": urdf_xml},
                            timeout=self.export_timeout_s, _redact_values=(urdf_xml,)) as response:
                payload = response.content
        try:
            result = validate_sensor_configuration(json.loads(payload))
        except (ValueError, TypeError) as error:
            raise OperationError("invalid_response", "Invalid sensor configuration response") from error
        self.logger.info("Sensor configuration: bag=%s revision=%s override=%s",
                         result["bag"]["directory"], result["revision"], bool(result.get("override")))
        for warning in result.get("warnings", []):
            self.logger.warning("Sensor configuration %s: %s", warning["code"], warning["message"])
        # The summary warning alone hides the actionable parser error. Report
        # source references and short reasons, never the full recorded URDF.
        for event in result.get("configuration_events", []):
            if event.get("kind") == "urdf" and event.get("error"):
                ref = event.get("reference", {})
                self.logger.warning("Recorded URDF invalid: topic=%s split=%s recording_ns=%s reason=%s",
                    ref.get("topic"), ref.get("split"), event.get("timestamp_ns"), str(event["error"])[:300])
        seen = set()
        for conflict in result.get("conflicts", []):
            if conflict.get("overridden", False):
                continue
            detail = tuple(str(conflict.get(key, "")) for key in ("code", "message", "child_frame", "topic"))
            if detail not in seen:
                seen.add(detail)
                self.logger.warning("Sensor configuration conflict %s: %s child=%s topic=%s recording_ns=%s",
                    detail[0], detail[1][:300], detail[2], detail[3], conflict.get("timestamp_ns"))
        return result

    def get_lidar_timestamps(self, queryStartDate, queryStopDate, *, topics=None, bag_directory=None):
        """Recording-time index only. Geometry is resolved separately by its consumer."""
        bag_directory = bag_directory or self._bag_directory
        if not bag_directory:
            raise OperationError("missing_identity", "LiDAR index requires paths.rosbag_dir")
        if topics is None:
            topics = self._lidar_options.get("point_topics")
            if not topics:
                try:
                    metadata = json.loads(self.JSON_META_FILE.read_text(encoding="utf-8"))
                    entries = metadata[bag_directory]["topics_with_message_count"]
                    candidates = [{"topic": row["topic_metadata"]["name"],
                                   "ros_type": row["topic_metadata"]["type"]} for row in entries]
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    raise OperationError("missing_metadata", "Refresh metadata or select lidar.point_topics explicitly") from exc
                topics = select_lidar_topics({"pointcloud_topics": candidates})
        if not topics:
            raise OperationError("point_topics_required", "Select at least one pointcloud topic")
        topics = list(dict.fromkeys(topics))
        endpoint = "/topic_index"

        params = {
            'start_date': queryStartDate,
            'end_date': queryStopDate,
            'topics': ','.join(topics),
            'bag_directory': bag_directory,
            'unit': 'ns', 'include_split': 'true', 'include_msg_id': 'true',
            'post_processed': 'false',
        }

        self.logger.info("Fetching LiDAR index: topics=%d", len(topics))
        if self._overlay_header_index:
            params['include_header_stamp'] = 'true'
        if self._lidar_source_rate is not None:
            params.update(source_rate_count=self._lidar_source_rate['count'], source_rate_unit=self._lidar_source_rate['unit'])
        frames = []
        for name, frame in self._iter_parquet_frames(endpoint, params=params, timeout=self.export_timeout_s):
            self._check_source_rate(frame, self._lidar_source_rate, queryStartDate)
            if "topic" not in frame.columns and name:
                frame["topic"] = "/" + Path(name).name.removesuffix("__index.parquet").replace("__", "/")
            frames.append(frame)
        result = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
        if not result.empty:
            needed = {"directory", "split", "topic", "timestamp_ns", "timestamp_ordinal"}
            if not needed.issubset(result.columns):
                raise OperationError("missing_identity", "LiDAR index lacks exact source references; update the API")
            if (set(result["directory"]) != {bag_directory} or set(result["topic"]) - set(topics)):
                raise OperationError("invalid_response", "LiDAR index includes a different bag or topic")
            result = result.sort_values(["timestamp_ns", "topic", "split", "timestamp_ordinal"], kind="stable").reset_index(drop=True)
        result.attrs["sensor_selection"] = dict(bag_directory=bag_directory,
            start_utc=queryStartDate, end_utc=queryStopDate)
        # Retain zero-row selections for the legend. An indexed frame can still
        # be empty; index counts describe references, not point-cloud contents.
        result.attrs["selected_point_topics"] = topics
        self.logger.info("LiDAR index summary: bag=%s selected_topics=%s frames=%d (index entries)",
                         bag_directory, topics, len(result))
        for topic in topics:
            stamps = result.loc[result["topic"] == topic, "timestamp_ns"] if not result.empty else []
            self.logger.info("LiDAR index topic=%s frames=%d first_utc=%s last_utc=%s",
                             topic, len(stamps),
                             recording_time(min(stamps)) if len(stamps) else "none",
                             recording_time(max(stamps)) if len(stamps) else "none")
        return result

    def lidar_configuration_for_index(self, index):
        """Load full geometry only when a viewer/export actually needs transforms."""
        if index.attrs.get("sensor_configuration") is not None:
            return validate_sensor_configuration(index.attrs["sensor_configuration"])
        selection = index.attrs.get("sensor_selection")
        if not isinstance(selection, dict) or not selection.get("bag_directory"):
            raise OperationError("missing_identity", "LiDAR geometry requires the index's original selection")
        options = {**self._lidar_options, "point_topics": index.attrs["selected_point_topics"]}
        return self.get_sensor_configuration(**selection, **options)

    def get_camera_timestamps(self, queryStartDate, queryStopDate, topic):
        endpoint = "/topic_index"
        params = {
            'start_date': queryStartDate,
            'end_date': queryStopDate,
            'unit': 'ns',
            'include_split': 'true',
            'include_msg_id': 'true',
            'post_processed': 'false',
            'topics': topic
        }

        self.logger.info("Fetching camera timestamps: topic=%s", topic)
        if self._camera_source_rate is not None:
            if not self._bag_directory:
                raise OperationError('missing_identity', 'Source-rate sampling requires paths.rosbag_dir')
            params.update(bag_directory=self._bag_directory, source_rate_count=self._camera_source_rate['count'],
                          source_rate_unit=self._camera_source_rate['unit'])
            return self._get_topic_tables(endpoint, params=params, timeout=self.export_timeout_s,
                validate_frame=lambda frame: self._check_source_rate(frame, self._camera_source_rate, queryStartDate))
        return self._get_topic_tables(endpoint, params=params, timeout=self.export_timeout_s)

    # -------------------------------------------------------------------------
    # Explicit multi-camera viewer: index selection and worker-owned frame IO
    # -------------------------------------------------------------------------
    def get_camera_index(self, start_utc, end_utc, topics):
        """Bag-scoped multi-camera index; legacy ZIP export remains separate."""
        from src.core.camera_context import camera_index
        if not self._bag_directory or not topics:
            raise OperationError("missing_identity", "Camera index requires a bag and explicit topics")
        params = dict(start_date=start_utc, end_date=end_utc, topics=",".join(topics),
                      bag_directory=self._bag_directory, unit="ns", include_split="true",
                      include_msg_id="true", post_processed="false")
        self.logger.info("Fetching camera index: bag=%s topics=%s", self._bag_directory, topics)
        if self._camera_source_rate is not None:
            params.update(source_rate_count=self._camera_source_rate['count'], source_rate_unit=self._camera_source_rate['unit'])
        with self._get_spooled("/topic_index", params=params, timeout=self.export_timeout_s) as source:
            result = camera_index(source, topics, self._bag_directory,
                max_uncompressed_bytes=self.max_download_bytes,
                validate_frame=lambda frame: self._check_source_rate(frame, self._camera_source_rate, start_utc))
        for topic in topics:
            self.logger.info("Camera index: topic=%s frames=%d", topic,
                             0 if result.empty else int((result["topic"] == topic).sum()))
        return result

    @staticmethod
    def _check_source_rate(frame, rate, start_utc):
        if rate is None:
            return
        from src.core.configuration import _timestamp_ns
        try:
            actual = json.loads(frame.attrs.get('rosbag_source_rate', 'null'))
            origin = int(frame.attrs.get('rosbag_sampling_origin_ns', ''))
        except (ValueError, TypeError) as exc:
            raise OperationError('unsupported_api', 'API did not confirm source-rate sampling; update API') from exc
        if actual != rate or origin != _timestamp_ns(start_utc, 'start_utc'):
            raise OperationError('invalid_response', 'API source-rate selection differs from request')
        from src.core.sensor_controls import source_bin
        from numbers import Integral
        required = ['timestamp_ns','topic','directory']
        if any(key not in frame for key in required):
            raise OperationError('invalid_response', 'Sampled index is missing exact recording references')
        last = {}
        for stamp, topic, directory in frame[required].itertuples(index=False,name=None):
            if isinstance(stamp,(bool,np.bool_)) or not isinstance(stamp,Integral):
                raise OperationError('invalid_response', 'Sampled index has no exact integer recording timestamp')
            number = source_bin(stamp,rate,origin)
            key = directory,topic
            if number < 0 or key in last and number <= last[key]:
                raise OperationError('invalid_response', 'API returned multiple frames in a sampled interval')
            last[key] = number

    def camera_reader(self):
        """Create a frame-only client inside its worker, with a separate Session."""
        cfg = dict(backend=dict(base_url=self.BASE_URL, http={key: getattr(self, key) for key in (
            "connect_timeout_s", "request_timeout_s", "metadata_timeout_s", "export_timeout_s", "max_download_bytes")}),
            lidar=dict(self._pointcloud_transport),
            paths=dict(cache_dir=str(self.CACHE_DIR), rosbag_dir=self._bag_directory))
        client = RosbagBackendClient(cfg)
        client.run_context = self.run_context
        return client

    def get_camera_page(self, selection):
        """Read one bounded API 1.0 page; no implicit retry or legacy fallback."""
        from src.core.camera_pages import CAMERA_ERROR_CODES, parse_camera_page, validate_request
        validate_request(selection)
        self.logger.info("Fetching camera page: bag=%s mode=%s topics=%s continuation=%s max_frames=%d max_bytes=%d",
                         selection["bag_directory"], selection["mode"], selection["topics"],
                         bool(selection.get("cursor")), selection["max_frames"], selection["max_bytes"])
        with self._post("/camera_frames", json=selection, timeout=self.export_timeout_s,
                        _api_error_codes=CAMERA_ERROR_CODES) as response:
            mime = response.headers.get("Content-Type", "application/zip").split(";", 1)[0].strip().lower()
            if mime != "application/zip":
                raise OperationError("invalid_response", "Camera page is not application/zip")
            # Bound consumption even if a broken server ignores max_bytes or
            # omits Content-Length. Context cleanup also covers truncated reads.
            payload = bytearray()
            for chunk in response.iter_content(chunk_size=65536):
                if len(payload) + len(chunk) > selection["max_bytes"]:
                    raise OperationError("invalid_response", "Camera page exceeds the requested byte limit")
                payload.extend(chunk)
            page = parse_camera_page(bytes(payload), selection)
        self.logger.info("Camera page: frames=%d bytes=%d complete=%s missing_topics=%s",
                         len(page.frames), len(payload), page.manifest["complete"], page.manifest["topics_without_frames"])
        return page

    def get_camera_frame(self, reference):
        from src.core.camera_context import camera_reference
        from src.core.camera_frames import decode_camera_bundle
        ref = camera_reference(reference, bag_directory=self._bag_directory)
        return decode_camera_bundle(self.fetch_images_bundle(topic=ref["topic"], items=[ref]), ref)

    # -------------------------------------------------------------------------
    # Server-side LAZ exports: API parameters refer to the server filesystem
    # -------------------------------------------------------------------------
    def get_sonar_laz_tiles(self, bag_directory, output_root, start_utc, end_utc, local_out_dir):
        params = {
            "bag_directory": bag_directory,
            "output_root": output_root,
            "start_utc": start_utc,
            "end_utc": end_utc,
            "tile_size_m": 600.0,
            "scale_m": 0.001,
            "partition_by_day": "true",
            "assume_pose_constant": "true",
            "pose_mode": "nearest",
            #"manual_utm_offset_m": "26.598,19.632,0.0", ## manuell erstellt bei pose aus GNSS_heck
            "manual_utm_offset_m": "0,0,0",
            "max_points_per_part": 2_000_000,
            "verbose": "true",
        }

        if self.recording_profile:
            params.update(sonar_pointcloud_topic=self.profile_source('sonar_cloud'),
                sonar_position_topic=self.profile_source('sonar_position'), pose_topic=self.profile_source('pose'))
        url = f"{self.BASE_URL.rstrip('/')}/download_sonar_laz_tiles"
        return self.download_and_extract_zip(url, params, out_dir=local_out_dir, zip_filename="sonar_laz_tiles.zip")


    def get_lidar_laz_tiles(
        self,
        bag_directory: str,
        output_root: str,
        start_utc: str | None = None,
        end_utc: str | None = None,
        local_out_dir: str | None = None,
        *, urdf_xml=None, point_topics=None, target_frame=None, robot_description_topics=None, tf_static_topics=None,
    ):
        """
        Thin wrapper around download_and_extract_zip().
        Returns:
            {
                "zip_path": "...",
                "extract_dir": "..."
            }
        """

        options = dict(self._lidar_options)
        options.update({key: value for key, value in dict(urdf_xml=urdf_xml, target_frame=target_frame,
            robot_description_topics=robot_description_topics, tf_static_topics=tf_static_topics).items() if value})
        if point_topics is None:
            point_topics = options.get("point_topics")
        if point_topics is None:
            context = self.get_sensor_configuration(bag_directory, start_utc, end_utc, **options)
            point_topics = select_lidar_topics(context, options.get("point_topics"))
            bag_directory = context["bag"]["directory"]
        params = {
            "bag_directory": bag_directory,
            "output_root": output_root,

            "navsat_topic": self.profile_source('position', ros_type='sensor_msgs/msg/NavSatFix') if self.recording_profile else "/gnss_heck/nav_sat_fix",
            "point_topics": ",".join(point_topics),

            "start_utc": start_utc,
            "end_utc": end_utc,

            "tile_size_m": 600.0,
            "partition_by_day": "true",
            "scale_m": 0.001,
            "manual_utm_offset_m": "0.0,0.0,0.0",
            "max_points_per_part": 2_000_000,
            "verbose": "true",
        }
        for key, value in options.items():
            if key not in ("point_topics", "urdf_xml"):
                params[key] = ",".join(value) if isinstance(value, (tuple, list)) else str(value)

        url = f"{self.BASE_URL.rstrip('/')}/download_lidar_laz_tiles"

        return self.download_and_extract_zip(
            url=url,
            params=params,
            out_dir=local_out_dir,
            zip_filename="lidar_laz_tiles.zip",
            **({"json_body": {"urdf_xml": options["urdf_xml"]}} if "urdf_xml" in options else {}),
        )


    def get_kiss_local_map_laz_tiles(
        self,
        bag_name: str,
        start_utc: str,
        end_utc: str,
        local_out_dir: str,
    ):

        params = {
            "bag_name": bag_name,
            "local_map_topic": self.profile_source('kiss_map', post=True) if self.recording_profile else "/kiss/local_map",
            # georef via navsat + kiss odom
            "georef_mode": "fit_map_to_navsat", #"fit_map_to_navsat" or fit_map_to_global_odom
            "navsat_topic": self.profile_source('position', ros_type='sensor_msgs/msg/NavSatFix') if self.recording_profile else "/gnss_heck/nav_sat_fix",
            "local_odom_topic": self.profile_source('kiss_odometry', post=True) if self.recording_profile else "/kiss/odometry",
            "global_odom_topic": self.profile_source('gps_odometry', post=True, required=False) if self.recording_profile else "/odometry/gps_heck",
            "sample_every_n": 5,
            "max_pairs": 5000,
            "reject_outliers_m": 5.0,
            "export_strategy": "all", # "all" or "last_only", while last only does not make much sense
            "start_utc": start_utc,
            "end_utc": end_utc,
            "tile_size_m": 600.0,
            "partition_by_day": "true",
            "scale_m": 0.001,
            "max_points_per_part": 2_000_000,
            "verbose": "true",
        }

        url = f"{self.BASE_URL.rstrip('/')}/download_kiss_local_map_laz_tiles"

        return self.download_and_extract_zip(
            url=url,
            params=params,
            out_dir=local_out_dir,
            zip_filename="kiss_local_map_laz_tiles.zip",
        )

    # -------------------------------------------------------------------------
    # Single-message decoding and image bundles
    # -------------------------------------------------------------------------
    def _fetch_npz(self, timestamp=None, directory=None, topic=None, *, reference=None):
        """Fetch an exact source reference or use the legacy nearest-time lookup."""
        params = pointcloud_reference(reference) if reference is not None else {
            "timestamp": timestamp.strftime("%Y-%m-%d %H:%M:%S.%f"),
            "directory": directory,
            "topic": topic,
        }
        self.logger.debug("Fetching sensor message: exact_reference=%s", reference is not None)
        payload = self._get_bytes("/message_by_timestamp", params=params)
        # Close both the in-memory stream and the NPZ archive after decoding.
        with io.BytesIO(payload) as buf, np.load(buf, allow_pickle=False) as npz:
            data_u8 = npz["data"]                # uint8 1D
            meta = json.loads(str(npz["meta"]))  # dict
        return data_u8, meta

    def get_pointcloud_batch(self, references, *, max_bytes=33554432, source_signature=None):
        from src.core.pointcloud_batches import parse_batch, wire
        refs = [pointcloud_reference(ref) for ref in references]
        if not 1 <= len(refs) <= 32 or len({ref["directory"] for ref in refs}) != 1:
            raise ValueError("A pointcloud batch requires 1 to 32 references from one bag")
        if type(max_bytes) is not int or not 4096 <= max_bytes <= 67108864:
            raise ValueError("Pointcloud max_bytes must be from 4096 to 67108864")
        selection = dict(bag_directory=refs[0]["directory"], items=[wire(ref) for ref in refs], max_bytes=max_bytes)
        if source_signature is not None:
            selection["source_signature"] = source_signature
        codes = frozenset({"pointcloud_" + code for code in (
            "busy", "source_changed", "batch_too_large", "request_too_large", "frame_not_found",
            "type_unsupported", "decode_error", "storage_error", "record_limit", "scan_limit",
            "source_limit", "deadline_exceeded", "bag_not_found", "frame_too_large",
            "topic_not_found", "topic_type_unsupported", "storage_compression_unsupported")})
        with self._post("/pointcloud_frames", json=selection, timeout=self.export_timeout_s, _api_error_codes=codes) as response:
            if response.headers.get("Content-Type", "application/zip").split(";", 1)[0] != "application/zip":
                raise OperationError("invalid_response", "Pointcloud batch is not application/zip")
            data = bytearray()
            for chunk in response.iter_content(chunk_size=65536):
                if len(data) + len(chunk) > max_bytes:
                    raise OperationError("invalid_response", "Pointcloud batch exceeds max_bytes")
                data.extend(chunk)
            return parse_batch(bytes(data), refs, max_bytes, source_signature)

    def iter_pointcloud_frames(self, references, *, stop=None, on_wait=None, prebuffer=False):
        from src.core.pointcloud_batches import prefetched_frames
        return prefetched_frames(self.camera_reader, references, self._pointcloud_transport, stop, on_wait, prebuffer)

    def get_pointcloud_frame(self, reference):
        requested = pointcloud_reference(reference)
        data, meta = self._fetch_npz(reference=requested)
        with measure('pointcloud.decode_single', topic=requested.get('topic')):
            return self._decode_pointcloud_frame(requested, data, meta)

    def _decode_pointcloud_frame(self, reference, data, meta):
        """Return XYZ and metadata using an exact bag/split/nanosecond reference.

        No nearest-time fallback is allowed here. The legacy get_PointCloud
        method remains available to older callers, outside the new viewer path.
        """
        requested = pointcloud_reference(reference)
        actual = pointcloud_reference(meta.get("reference", {}))
        if any(actual.get(key) != value for key, value in requested.items()):
            raise OperationError("missing_identity", "Pointcloud response does not match the requested message")
        if meta.get("recording_timestamp_ns") != requested["timestamp_ns"]:
            raise OperationError("missing_identity", "Pointcloud recording time disagrees with its reference")
        if meta.get("ros_type") != "sensor_msgs/msg/PointCloud2":
            raise OperationError("invalid_data", "Requested message is not PointCloud2")
        pc = structured_pointcloud(data, meta)
        empty = len(pc) == 0
        if "empty" in meta and meta["empty"] is not empty:
            raise OperationError("invalid_data", "Pointcloud empty flag disagrees with its dimensions")
        if empty:
            return np.empty((0, 3), dtype=np.float32), meta
        if not all(name in (pc.dtype.names or ()) and pc[name].ndim == 1 for name in ("x", "y", "z")):
            raise OperationError("invalid_data", "Pointcloud requires scalar x, y and z fields")
        return np.column_stack([pc[name] for name in ("x", "y", "z")]).astype(np.float32), meta

    def get_PointCloud(self, timestamp, directory, topic, return_xyz=True):
        """
        Lädt eine PointCloud2-Message (roh) und reshaped sie anhand von meta['fields'].
        return_xyz=True -> gibt Nx3 float32 (x,y,z) zurück, falls Felder vorhanden sind.
                        sonst Structured-Array mit allen Feldern.
        """
        data_u8, meta = self._fetch_npz(timestamp, directory, topic)
        if data_u8 is None:
            return None

        pc = structured_pointcloud(data_u8, meta)
        if return_xyz and all(k in pc.dtype.names for k in ("x", "y", "z")):
            xyz = np.vstack([pc["x"], pc["y"], pc["z"]]).T.astype(np.float32, copy=False)
            return xyz  # shape: (N, 3)

        return pc  # structured array mit allen Feldern


    def _opencv_bayer_code(self, pattern: str, to_rgb: bool):
        """
        pattern: rggb/bggr/grbg/gbrg
        to_rgb: True => RGB output, else BGR
        """
        p = pattern.lower()
        if to_rgb:
            if p == "rggb": return cv2.COLOR_BayerRG2RGB
            if p == "bggr": return cv2.COLOR_BayerBG2RGB
            if p == "grbg": return cv2.COLOR_BayerGR2RGB
            if p == "gbrg": return cv2.COLOR_BayerGB2RGB
        else:
            if p == "rggb": return cv2.COLOR_BayerRG2BGR
            if p == "bggr": return cv2.COLOR_BayerBG2BGR
            if p == "grbg": return cv2.COLOR_BayerGR2BGR
            if p == "gbrg": return cv2.COLOR_BayerGB2BGR
        # fallback
        return cv2.COLOR_BayerRG2BGR

    def _postprocess_bayer_if_needed(self, decoded, *, bayer_pattern: str | None, output_colorspace: str):
        """
        decoded: np.ndarray aus cv2.imdecode
          - 3ch BGR => return (ggf. RGB)
          - 1ch => treat as Bayer mosaic and demosaic
        """
        pattern = (bayer_pattern or "rggb").lower()

        # already color
        if decoded.ndim == 3 and decoded.shape[2] == 3:
            if output_colorspace.lower() == "rgb":
                return cv2.cvtColor(decoded, cv2.COLOR_BGR2RGB)
            return decoded

        # Bayer mosaic
        if decoded.ndim == 2:
            to_rgb = (output_colorspace.lower() == "rgb")
            code = self._opencv_bayer_code(pattern, to_rgb)
            return cv2.cvtColor(decoded, code)

        # unexpected
        return decoded


    def fetch_images_bundle(self, *, topic: str, items: list[dict], out_format: str = "raw", post_processed: bool = False) -> bytes:
        """
        items: Liste von Pointern:
          [{"split": "..._0.db3", "message_id": 123, "timestamp": <optional>}, ...]
        out_format: raw/jpg/png/npz (serverseitig), für CompressedImage nimm 'raw'
        returns: zip bytes
        """
        params = {
            "topic": topic,
            "post_processed": "true" if post_processed else "false",
            "format": out_format,
        }

        norm_items = normalize_image_items(items)
        self.logger.info("Fetching image bundle: items=%d format=%s", len(norm_items), out_format)
        with self._post("/fetch_images", params=params, json={"items": norm_items},
                        timeout=self.export_timeout_s) as response:
            return response.content
