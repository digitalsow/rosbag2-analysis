"""Offline transport regressions using real Requests responses and format fixtures.

Only Session.request is replaced; the actual client, response consumption,
Parquet/ZIP/NPZ decoders and resource cleanup execute. No ROS, live API or bags
are needed. Format fixtures reflect the current working tree, including the
pre-existing LiDAR ZIP correction.
"""
import datetime
from contextlib import nullcontext
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import zipfile

import numpy as np
import pandas as pd
import pyarrow as pa
import requests
from urllib3.exceptions import ReadTimeoutError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.core.rosbag_backend_client import RosbagApiError, RosbagBackendClient
from src.core.pipeline_result import OperationError


def response(body=b"", status=200, headers=None):
    result = requests.Response()
    result.status_code = status
    result.headers.update(headers or {})
    result.encoding = "utf-8"
    # Exercise Requests' real streamed .content/.json()/iter_content behavior.
    result.raw = io.BytesIO(body)
    result.close = Mock(wraps=result.close)
    return result


def zip_bytes(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for name, payload in files.items():
            archive.writestr(name, payload)
    return buf.getvalue()


class RosbagBackendClientTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.cfg = {"backend": {"base_url": "http://offline.invalid/service/"},
                    "paths": {"cache_dir": str(Path(self.temp.name) / "cache"), "rosbag_dir": "/bags/run"}}
        self.client = RosbagBackendClient(self.cfg)
        self.addCleanup(self.client.close)
        self.client.session.request = Mock(side_effect=AssertionError("Unexpected HTTP request"))
        # Catch regressions that bypass Session and would otherwise use the network.
        for name in ("requests.get", "requests.post"):
            guard = patch(name, side_effect=AssertionError("Transport bypass"))
            guard.start()
            self.addCleanup(guard.stop)

    def assert_request(self, method, endpoint, read_timeout):
        self.client.session.request.assert_called_once()
        args, kwargs = self.client.session.request.call_args
        self.assertEqual(args, (method, "http://offline.invalid/service" + endpoint))
        self.assertEqual(kwargs["timeout"], (5.0, read_timeout))
        self.assertIs(kwargs["stream"], True)
        self.assertIs(kwargs["allow_redirects"], False)
        return kwargs

    def test_construction_is_local_and_default_adapters_do_not_retry(self):
        with patch.object(requests.Session, "request", side_effect=AssertionError("Constructor contacted API")):
            with RosbagBackendClient(self.cfg) as client:
                for scheme in ("http://", "https://"):
                    self.assertEqual(client.session.get_adapter(scheme).max_retries.total, 0)
        self.assertFalse(Path(self.cfg["paths"]["cache_dir"]).exists())

    def test_cloud_georeference_posts_exact_ns_with_selected_trajectory(self):
        cfg={**self.cfg,'paths':{**self.cfg['paths'],'post_process_rosbag_dir':'/bags/post'},
             'time_window':{'start_utc':'2026-09-09T09:52:33Z','stop_utc':'2026-09-09T09:53:00Z'}}
        reply=response(json.dumps({'status':'unavailable','reason':'fixture'}).encode())
        self.client.session.request.return_value=reply
        self.client.session.request.side_effect=None
        stamp=1788947553698727041
        value=self.client.get_cloud_georeference(cfg,[stamp],'base_link')
        request=self.assert_request('POST','/cloud_georeference',self.client.export_timeout_s)
        self.assertEqual(request['json']['timestamps_ns'],[stamp])
        self.assertEqual(request['json']['trajectory_directory'],'/bags/post')
        self.assertEqual(value['status'],'unavailable')
        reply.close.assert_called()

    def test_cloud_georeference_batches_large_frame_selections(self):
        cfg={**self.cfg,'time_window':{'start_utc':None,'stop_utc':None}}
        frames=[{'timestamp_ns':str(1788947553698727040+i)} for i in range(1001)]
        replies=[response(json.dumps({'status':'estimated','method':'fixture','frames':batch}).encode())
                 for batch in (frames[:1000],frames[1000:])]
        self.client.session.request.side_effect=replies
        result=self.client.get_cloud_georeference(cfg,[int(f['timestamp_ns']) for f in frames],'base_link')
        self.assertEqual(result['frames'],frames)
        self.assertEqual([len(c.kwargs['json']['timestamps_ns']) for c in self.client.session.request.call_args_list],[1000,1])

    def test_dual_gnss_batches_aggregate_baseline_residuals_and_share_urdf_snapshot(self):
        cfg={**self.cfg,'time_window':{'start_utc':None,'stop_utc':None}}
        self.client._lidar_options['urdf_xml']='<robot name="fixture"/>'
        replies=[response(json.dumps({'status':'estimated','method':'dual_gnss_recorded_mounts','rms_m':rms,
            'frames':[{'status':'estimated','timestamp_ns':str(1788947553698727040+i),'baseline_residual_m':rms}]}).encode())
                 for i,rms in enumerate((.1,.3))]
        self.client.session.request.side_effect=replies
        value=self.client.get_cloud_georeference(cfg,list(range(1001)),'base_link')
        self.assertAlmostEqual(value['rms_m'],np.sqrt(.05))
        self.assertTrue(all(call.kwargs['json']['urdf_xml']=='<robot name="fixture"/>'
            for call in self.client.session.request.call_args_list))

    def test_selected_pixhawk_imu_replaces_alias_topics_and_maps_channels(self):
        cfg = {**self.cfg, "imu_source": "pixhawk_imu"}
        client = RosbagBackendClient(cfg)
        self.addCleanup(client.close)
        source_frame = pd.DataFrame({
            "bag_timestamp": [1, 2],
            "gyro_rad": ["[1, 2, 3]", "[4, 5, 6]"],
            "accelerometer_m_s2": ["[7, 8, 9]", "[10, 11, 12]"],
        })
        root = SimpleNamespace(fmu=SimpleNamespace(out=SimpleNamespace(sensor_combined=source_frame)))
        with patch.object(client, "_get_spooled", return_value=nullcontext(io.BytesIO(b"fixture"))) as request:
            with patch.object(client, "load_topic_zip", return_value=root):
                result = client.get_pose_gnss_imu_data("start", "end")

        topics = request.call_args.kwargs["params"]["topics"].split(",")
        self.assertIn("/fmu/out/sensor_combined", topics)
        self.assertNotIn("/gnss_heck/imu", topics)
        self.assertNotIn("/gnss_heck/imu_raw", topics)
        np.testing.assert_array_equal(result.gnss_heck.imu["angular_velocity.x"], [1, 4])
        np.testing.assert_array_equal(result.gnss_heck.imu["linear_acceleration.z"], [9, 12])
        self.assertTrue(result.gnss_heck.imu["orientation.x"].isna().all())
        self.assertTrue(result.gnss_heck.imu_raw.equals(result.gnss_heck.imu))

    def test_invalid_imu_source_is_rejected_during_construction(self):
        with self.assertRaisesRegex(ValueError, "imu_source must be"):
            RosbagBackendClient({**self.cfg, "imu_source": "unknown"})

    def test_position_views_fetch_only_fixes_with_exact_times_and_no_unused_imu(self):
        source = pd.DataFrame({'bag_timestamp_ns': pd.array([1_000_000_001, 2_000_000_002], dtype='Int64'),
                               'latitude': [52., 52.00001], 'longitude': [13., 13.]})
        payload = zip_bytes({'gnss_heck__nav_sat_fix.parquet': source.to_parquet()})
        cases = [
            {'plot_route_map': True},
            {'plot_route_map_all_odom': True},
            {'plot_nav_sat_fix_over_time': True},
            {'plot_gnss_velocity_over_time': True, 'plot_gnss_acceleration_over_time': True},
            {'plot_route_map': {'enabled': True}, 'show_camera_viewer': True,
             'plot_imu_over_time': {'enabled': False}},
        ]
        for plots in cases:
            with self.subTest(plots=plots), RosbagBackendClient({**self.cfg, 'plots': plots,
                                                               'imu_source': 'pixhawk_imu'}) as client:
                client.session.request = Mock(return_value=response(payload))
                result = client.get_pose_gnss_imu_data('start', 'end')
                params = client.session.request.call_args.kwargs['params']
                self.assertEqual(params['topics'], '/gnss_heck/nav_sat_fix')
                self.assertEqual(params['bag_directory'], '/bags/run')
                frame = result.gnss_heck.nav_sat_fix
                self.assertEqual(frame.bag_timestamp_ns.tolist(), source.bag_timestamp_ns.tolist())
                self.assertFalse(hasattr(result.gnss_heck, 'imu'))

    def test_other_gnss_consumers_and_acquisition_only_keep_the_full_topic_profile(self):
        payload = zip_bytes({'gnss_heck__nav_sat_fix.parquet': pd.DataFrame(
            {'bag_timestamp': [1, 2], 'latitude': [52., 52.00001]}).to_parquet()})
        for plots in ({}, {'show_camera_viewer': True},
                      {'plot_route_map': True, 'plot_imu_over_time': True},
                      {'plot_route_map': True, 'plot_pose_w_over_anemometer_compass': True}):
            with self.subTest(plots=plots), RosbagBackendClient({**self.cfg, 'plots': plots}) as client:
                client.session.request = Mock(return_value=response(payload))
                client.get_pose_gnss_imu_data('start', 'end')
                topics = client.session.request.call_args.kwargs['params']['topics'].split(',')
                self.assertIn('/gnss_heck/imu', topics)
                self.assertIn('/gnss_bug/pose', topics)

    def test_explicit_reduced_fetch_thins_before_caching_and_full_mode_keeps_all_topics(self):
        source=pd.DataFrame(dict(bag_timestamp_ns=np.arange(8,dtype='int64')*1_000_000_000+1788947553698727040,
                                latitude=np.arange(8)*.00001+52,longitude=[13.]*8))
        payload=zip_bytes({'gnss_heck__nav_sat_fix.parquet':source.to_parquet()})
        for mode in ('positions','full'):
            with self.subTest(mode=mode),RosbagBackendClient({**self.cfg,'plots':{'plot_route_map':True},'gnss':dict(mode=mode,sample_every=2)}) as client:
                client.session.request=Mock(return_value=response(payload))
                result=client.get_pose_gnss_imu_data('start','end')
                topics=client.session.request.call_args.kwargs['params']['topics'].split(',')
                self.assertEqual(len(result.gnss_heck.nav_sat_fix),5)
                self.assertEqual(result.gnss_heck.nav_sat_fix.attrs['gnss_fetch']['rows_fetched'],8)
                self.assertEqual('/gnss_heck/twist' in topics,mode=='full')
                self.assertEqual('/gnss_heck/barometric_pressure' in topics,mode=='full')

    def test_position_view_rejects_a_bag_without_gnss_before_starting_an_export(self):
        from src.core.run_aquisition import AcquisitionRunner
        cfg = {**self.cfg, 'plots': {'plot_route_map': True},
               'paths': {**self.cfg['paths'], 'rosbag_dir': '/bags/a-swarm-20260812'}}
        client = Mock(recording_profile=None)
        runner = AcquisitionRunner(cfg, client, SimpleNamespace(), ['/unilidar/imu'])
        with self.assertRaises(OperationError) as raised:
            runner.fetch_gps_data()
        self.assertEqual(raised.exception.code, 'missing_gnss_topic')
        self.assertIn('/bags/a-swarm-20260812', str(raised.exception))
        client.get_pose_gnss_imu_data.assert_not_called()

    def test_metadata_uses_real_route_and_closes_response(self):
        resp = response(b"[{},{},{},{}]")
        self.client.session.request.side_effect = None
        self.client.session.request.return_value = resp
        self.assertEqual(self.client.fetch_metadata(), [{}, {}, {}, {}])
        self.assert_request("GET", "/metadata", 300.0)
        resp.close.assert_called_once()
        self.assertFalse(Path(self.cfg["paths"]["cache_dir"]).exists())

    def test_ping_uses_health_and_only_accepts_valid_health_payload(self):
        for body, expected in [(b'{"status":"ok"}', True), (b"{}", False),
                               (b"<html>invalid</html>", False), (b"[]", False)]:
            with self.subTest(body=body):
                resp = response(body)
                self.client.session.request.reset_mock(side_effect=True)
                self.client.session.request.return_value = resp
                self.assertIs(self.client.ping(), expected)
                self.assert_request("GET", "/health", 5.0)
                resp.close.assert_called_once()

    def test_ping_falls_back_only_for_missing_health_route(self):
        missing = response(b"Not found", 404)
        metadata = response(b"[{},{},{},{}]")
        self.client.session.request.side_effect = [missing, metadata]
        self.assertTrue(self.client.ping())
        calls = self.client.session.request.call_args_list
        self.assertEqual([call.args[1] for call in calls], [
            "http://offline.invalid/service/health", "http://offline.invalid/service/metadata"])
        self.assertEqual([call.kwargs["timeout"] for call in calls], [(5.0, 5.0), (5.0, 300.0)])
        missing.close.assert_called_once()
        metadata.close.assert_called_once()
        self.assertFalse(Path(self.cfg["paths"]["cache_dir"]).exists())

        for failure in (response(b"busy", 429), response(b"unavailable", 503), requests.ReadTimeout("stalled")):
            with self.subTest(failure=type(failure).__name__):
                self.client.session.request.reset_mock()
                self.client.session.request.side_effect = failure if isinstance(failure, Exception) else None
                self.client.session.request.return_value = failure
                self.assertFalse(self.client.ping())
                self.assert_request("GET", "/health", 5.0)
                if isinstance(failure, requests.Response):
                    failure.close.assert_called_once()

    def test_malformed_metadata_is_not_success_and_response_is_closed(self):
        for body in (b"<html>not JSON</html>", b"{}", b"[{},{}]"):
            with self.subTest(body=body):
                resp = response(body)
                self.client.session.request.side_effect = None
                self.client.session.request.return_value = resp
                with self.assertRaises(RosbagApiError) as caught:
                    self.client.fetch_metadata()
                self.assertEqual(caught.exception.code, "invalid_response")
                resp.close.assert_called_once()
                self.client.session.request.return_value = response(body)
                self.assertFalse(self.client.ping())

    def test_http_errors_include_bounded_detail_status_and_busy_hint(self):
        cases = [(429, b'{"error":"another export is running"}', "busy", "another export"),
                 (404, b"<html><h1>Not found</h1></html>", "http_error", "Not found"),
                 (500, b'{"error":"worker failed"}', "http_error", "worker failed"),
                 (503, b"x" * 10000, "http_error", "x"),
                 (302, b"redirect", "http_error", "redirect")]
        for status, body, code, detail in cases:
            with self.subTest(status=status):
                resp = response(body, status, {"Retry-After": "12"})
                self.client.session.request.reset_mock()
                self.client.session.request.side_effect = None
                self.client.session.request.return_value = resp
                with self.assertRaises(RosbagApiError) as caught:
                    self.client.get_motors_data("start", "end")
                error = caught.exception
                self.assertEqual((error.code, error.status_code, error.retry_after), (code, status, "12"))
                self.assertEqual((error.method, error.endpoint), ("GET", "/service/download_topic_data"))
                self.assertIn(detail, str(error))
                self.assertLess(len(str(error)), 400)
                self.assert_request("GET", "/download_topic_data", 1800.0)
                resp.close.assert_called_once()

    def test_failed_error_body_preserves_http_status(self):
        resp = response(status=429)
        resp.iter_content = Mock(side_effect=requests.ReadTimeout("error body stalled"))
        self.client.session.request.side_effect = None
        self.client.session.request.return_value = resp
        with self.assertRaises(RosbagApiError) as caught:
            self.client.fetch_metadata()
        self.assertEqual(caught.exception.code, "busy")
        self.assertIn("Error body unavailable", str(caught.exception))
        resp.close.assert_called_once()

    def test_transport_errors_are_not_retried_or_misreported_as_empty_data(self):
        cases = [(requests.ConnectTimeout("connect"), "timeout"),
                 (requests.ReadTimeout("read"), "timeout"),
                 (requests.ConnectionError("connection"), "connection_error"),
                 (requests.RequestException("other"), "request_error")]
        for failure, code in cases:
            with self.subTest(failure=type(failure).__name__):
                self.client.session.request.reset_mock()
                self.client.session.request.side_effect = failure
                with self.assertRaises(RosbagApiError) as caught:
                    self.client._fetch_npz(datetime.datetime.now(datetime.timezone.utc), "bag", "/points")
                self.assertEqual(caught.exception.code, code)
                self.assertIs(caught.exception.__cause__, failure)
                self.assert_request("GET", "/message_by_timestamp", 300.0)

    def test_body_failure_after_headers_is_mapped_and_closed(self):
        for failure, code in [(requests.ReadTimeout("late read"), "timeout"),
                              (requests.ConnectionError("wrapped read timeout"), "connection_error"),
                              (requests.ConnectionError(ReadTimeoutError(None, "/export", "stalled")), "timeout"),
                              (requests.exceptions.ChunkedEncodingError("truncated"), "request_error")]:
            with self.subTest(code=code):
                resp = response()
                resp.iter_content = Mock(side_effect=failure)
                self.client.session.request.reset_mock()
                self.client.session.request.side_effect = None
                self.client.session.request.return_value = resp
                with self.assertRaises(RosbagApiError) as caught:
                    self.client.get_motors_data("start", "end")
                self.assertEqual(caught.exception.code, code)
                self.client.session.request.assert_called_once()
                resp.close.assert_called_once()

    def test_all_topic_and_camera_methods_preserve_zip_decoding_and_parameters(self):
        payload = zip_bytes({"gnss_heck__nav_sat_fix.parquet": pd.DataFrame(
            {"bag_timestamp": [2, 1], "latitude": [20.0, 10.0]}).to_parquet()})
        methods = [self.client.get_pose_gnss_imu_data, self.client.get_post_process_odom_data,
                   self.client.get_motors_data, self.client.get_anemometer_data,
                   lambda start, stop: self.client.get_camera_timestamps(start, stop, "/camera")]
        for index, invoke in enumerate(methods):
            with self.subTest(index=index):
                resp = response(payload)
                self.client.session.request.reset_mock()
                self.client.session.request.side_effect = None
                self.client.session.request.return_value = resp
                result = invoke("start", "end")
                kwargs = self.assert_request("GET", "/topic_index" if index == 4 else "/download_topic_data", 1800.0)
                self.assertEqual((kwargs["params"]["start_date"], kwargs["params"]["end_date"]), ("start", "end"))
                if index < 4:
                    self.assertEqual(kwargs["params"]["bag_directory"], "/bags/run")
                if index == 1:
                    self.assertEqual(kwargs["params"]["post_processed"], "True")
                self.assertEqual(result.gnss_heck.nav_sat_fix["latitude"].tolist(),
                                 [20.0, 10.0])  # Never silently reorder server rows.
                resp.close.assert_called_once()

    def test_lidar_index_errors_use_same_http_boundary(self):
        resp = response(b'{"error":"busy"}', 429)
        self.client.session.request.side_effect = None
        self.client.session.request.return_value = resp
        with self.assertRaises(RosbagApiError) as caught:
            self.client.get_lidar_timestamps("start", "end", topics=["/lidar_front/points_raw"], bag_directory="bag")
        self.assertEqual(caught.exception.code, "busy")
        self.assert_request("GET", "/topic_index", 1800.0)
        resp.close.assert_called_once()

    def test_table_export_without_bag_never_falls_back_to_collection(self):
        self.client._bag_directory = None
        with self.assertRaisesRegex(OperationError, "paths.rosbag_dir"):
            self.client.get_pose_gnss_imu_data("start", "end")
        self.client.session.request.assert_not_called()

    def test_processed_tables_use_their_explicit_bag_without_resorting(self):
        self.client._post_processed_bag_directory = "/bags/processed"
        frame = pd.DataFrame({"bag_timestamp": ["2026-01-01T00:00:02Z", "2026-01-01T00:00:01Z"],
                              "value": [2, 1]})
        root = SimpleNamespace(topic=frame)
        with patch.object(self.client, "_get_topic_tables", return_value=root) as download:
            self.assertIs(self.client.get_post_process_odom_data("start", "end"), root)
        self.assertEqual(download.call_args.kwargs["params"]["bag_directory"], "/bags/processed")
        self.assertEqual(frame.value.tolist(), [2, 1])
        self.assertTrue(pd.api.types.is_datetime64_any_dtype(frame.bag_timestamp))

    def test_lidar_zip_index_is_decoded_with_topic_and_response_cleanup(self):
        payload = zip_bytes({"lidar_front__points_raw__index.parquet":
                             pd.DataFrame({"timestamp": [1], "timestamp_ns": [1], "timestamp_ordinal": [0],
                                           "directory": ["bag"], "split": ["run.mcap"]}).to_parquet()})
        resp = response(payload)
        self.client.session.request.side_effect = None
        self.client.session.request.return_value = resp
        frame = self.client.get_lidar_timestamps("start", "end", topics=["/lidar_front/points_raw"], bag_directory="bag")
        self.assertEqual(frame["timestamp"].tolist(), [1])
        self.assertEqual(frame["topic"].tolist(), ["/lidar_front/points_raw"])
        resp.close.assert_called_once()

    def test_all_laz_exports_stream_through_same_session(self):
        methods = [(self.client.get_sonar_laz_tiles, ("bag", "remote-out", "start", "end"), "/download_sonar_laz_tiles"),
                   (self.client.get_lidar_laz_tiles, ("bag", "remote-out", "start", "end"), "/download_lidar_laz_tiles"),
                   (self.client.get_kiss_local_map_laz_tiles, ("bag", "start", "end"), "/download_kiss_local_map_laz_tiles")]
        for index, (invoke, args, endpoint) in enumerate(methods):
            with self.subTest(endpoint=endpoint):
                resp = response(zip_bytes({"tile.laz": b"fixture"}))
                self.client.session.request.reset_mock()
                self.client.session.request.side_effect = None
                self.client.session.request.return_value = resp
                options = {"point_topics": ["/scanner/points"]} if endpoint == "/download_lidar_laz_tiles" else {}
                result = invoke(*args, local_out_dir=str(Path(self.temp.name) / str(index)), **options)
                self.assert_request("GET", endpoint, 1800.0)
                self.assertEqual((Path(result["extract_dir"]) / "tile.laz").read_bytes(), b"fixture")
                resp.close.assert_called_once()

    def test_stream_interruption_closes_response_and_does_not_retry(self):
        for failure in (requests.ReadTimeout("stream stalled"), KeyboardInterrupt()):
            with self.subTest(failure=type(failure).__name__):
                resp = response()
                def chunks(chunk_size):
                    yield b"partial"
                    raise failure
                resp.iter_content = chunks
                self.client.session.request.reset_mock()
                self.client.session.request.side_effect = None
                self.client.session.request.return_value = resp
                expected = KeyboardInterrupt if isinstance(failure, KeyboardInterrupt) else RosbagApiError
                with self.assertRaises(expected):
                    self.client.get_sonar_laz_tiles("bag", "out", "start", "end", self.temp.name)
                resp.close.assert_called_once()
                self.assert_request("GET", "/download_sonar_laz_tiles", 1800.0)
        # Partial download cleanup/atomic publishing is explicitly package 5.

    def test_npz_sensor_response_retains_payload_and_metadata(self):
        buf = io.BytesIO()
        np.savez(buf, data=np.array([1, 2, 3], dtype=np.uint8), meta=json.dumps({"topic": "/points"}))
        resp = response(buf.getvalue())
        self.client.session.request.side_effect = None
        self.client.session.request.return_value = resp
        data, meta = self.client._fetch_npz(datetime.datetime(2026, 10, 13, tzinfo=datetime.timezone.utc), "bag", "/points")
        np.testing.assert_array_equal(data, [1, 2, 3])
        self.assertEqual(meta, {"topic": "/points"})
        self.assert_request("GET", "/message_by_timestamp", 300.0)
        resp.close.assert_called_once()

    def test_image_post_preserves_normalized_items_and_returns_bytes(self):
        payload = zip_bytes({"frame.raw": b"fixture"})
        resp = response(payload)
        self.client.session.request.side_effect = None
        self.client.session.request.return_value = resp
        result = self.client.fetch_images_bundle(topic="/camera", items=[
            {"split": "part.db3", "message_id": 7, "timestamp": "2026-10-13T00:00:00Z"}])
        self.assertEqual(result, payload)
        kwargs = self.assert_request("POST", "/fetch_images", 1800.0)
        self.assertEqual(kwargs["json"]["items"][0]["message_id"], 7)
        self.assertEqual(kwargs["json"]["items"][0]["timestamp_ns"], 1791849600000000000)
        resp.close.assert_called_once()

    def test_admin_stop_is_explicit_and_redacts_custom_token(self):
        token = "explicit-admin-secret"
        resp = response(json.dumps({"error": "Denied token " + token}).encode(), 401)
        self.client.session.request.side_effect = None
        self.client.session.request.return_value = resp
        with self.assertRaises(RosbagApiError) as caught:
            self.client.force_quit(token=token)
        self.assertNotIn(token, str(caught.exception))
        kwargs = self.assert_request("POST", "/force_quit", 5.0)
        self.assertEqual(kwargs["json"], {"token": token})
        resp.close.assert_called_once()
        self.client.session.request.return_value = response(b"denied", 401)
        with self.assertLogs(level="WARNING") as logs:
            self.assertFalse(self.client.force_quit(silent=True, token=token))
        self.assertNotIn(token, " ".join(logs.output))

    def test_admin_stop_success_closes_acknowledgement(self):
        resp = response(b'{"message":"stop signal sent"}')
        self.client.session.request.side_effect = None
        self.client.session.request.return_value = resp
        self.assertTrue(self.client.force_quit())
        self.assert_request("POST", "/force_quit", 5.0)
        resp.close.assert_called_once()

    def test_two_clients_busy_response_never_triggers_global_stop(self):
        with RosbagBackendClient(self.cfg) as other:
            other.session.request = Mock(return_value=response(b'{"error":"already running"}', 429))
            self.client.session.request.side_effect = None
            self.client.session.request.return_value = response(b"[{},{},{},{}]")
            self.assertEqual(self.client.fetch_metadata(), [{}, {}, {}, {}])
            with self.assertRaises(RosbagApiError) as caught:
                other.fetch_metadata()
            self.assertEqual(caught.exception.code, "busy")
            for client in (self.client, other):
                client.session.request.assert_called_once()
                self.assertEqual(client.session.request.call_args.args[0], "GET")
                self.assertTrue(client.session.request.call_args.args[1].endswith("/metadata"))
            self.assertIsNot(self.client.session, other.session)

    def test_session_is_closed_once_even_on_exception_and_cannot_be_reused(self):
        self.client.session.close = Mock(wraps=self.client.session.close)
        with self.assertRaisesRegex(ValueError, "pipeline failed"):
            with self.client:
                raise ValueError("pipeline failed")
        self.client.close()
        self.client.session.close.assert_called_once()
        with self.assertRaises(RosbagApiError) as caught:
            self.client.fetch_metadata()
        self.assertEqual(caught.exception.code, "client_closed")
        self.client.session.request.assert_not_called()

    def test_timeout_configuration_and_explicit_override_are_finite(self):
        self.cfg["backend"]["http"] = {"connect_timeout_s": 2, "request_timeout_s": 11,
                                      "metadata_timeout_s": 22, "export_timeout_s": 33}
        with RosbagBackendClient(self.cfg) as client:
            client.session.request = Mock(return_value=response(b"bytes"))
            self.assertEqual(client._get_bytes("/endpoint", timeout=(3, 7)), b"bytes")
            self.assertEqual(client.session.request.call_args.kwargs["timeout"], (3.0, 7.0))
            client.session.request.return_value = response(b"bytes")
            client._get_bytes("/endpoint", timeout=None)
            self.assertEqual(client.session.request.call_args.kwargs["timeout"], (2.0, 11.0))
            client.session.request.return_value = response(b"[{},{},{},{}]")
            client.fetch_metadata()
            self.assertEqual(client.session.request.call_args.kwargs["timeout"], (2.0, 22.0))
            client.session.request.return_value = response(zip_bytes({"a": b"b"}))
            client.get_kiss_local_map_laz_tiles("bag", "start", "end", self.temp.name)
            self.assertEqual(client.session.request.call_args.kwargs["timeout"], (2.0, 33.0))

    def test_bad_timeout_configuration_fails_before_session_or_network(self):
        for value in (0, -1, None, True, "5", float("nan"), float("inf")):
            with self.subTest(value=value), patch("requests.Session") as constructor:
                self.cfg["backend"]["http"] = {"export_timeout_s": value}
                with self.assertRaises(ValueError):
                    RosbagBackendClient(self.cfg)
                constructor.assert_not_called()

    def test_cross_origin_download_and_query_url_are_rejected_before_network(self):
        for url in ("http://elsewhere.invalid/export", "//elsewhere.invalid/export", "/metadata?token=secret"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.client._get_bytes(url)
        self.client.session.request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
