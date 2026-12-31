"""Offline application tests: real preflight, planning, results and calculations."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
import zipfile
from unittest.mock import Mock, patch

import pandas as pd
import yaml

from src.core.configuration import ConfigError, read_yaml, validate_config
from src.core.pipeline import run_pipeline
from src.core.pipeline_result import OperationError, PipelineResult, StepResult, StepValue
from src.core.workflow_contract import ACQUISITIONS, JOBS, PLOT_DEPENDENCIES


def gps(samples=3, interval="1s"):
    frame = pd.DataFrame({"latitude": [52.0 + i * .00001 for i in range(samples)],
                          "longitude": [13.0] * samples,
                          "bag_timestamp": pd.date_range("2026-10-13", periods=samples, freq=interval, tz="UTC")})
    return SimpleNamespace(gnss_heck=SimpleNamespace(nav_sat_fix=frame))


class Backend:
    def __init__(self, cfg):
        self.cfg = deepcopy(cfg)
        self.close = Mock()
        self.load_or_fetch_time_ranges = Mock(side_effect=self.metadata)
        self.get_pose_gnss_imu_data = Mock(return_value=gps())
        self.get_post_process_odom_data = Mock(return_value=SimpleNamespace())
        self.get_motors_data = Mock(return_value=SimpleNamespace(antrieb=SimpleNamespace(istwerte=pd.DataFrame({"x": [1]}))))
        self.get_anemometer_data = Mock(return_value=SimpleNamespace(hd52_3d=SimpleNamespace(data=pd.DataFrame({"x": [1]}))))
        self.get_lidar_timestamps = Mock(return_value=pd.DataFrame())
        self.get_camera_timestamps = Mock(return_value=SimpleNamespace())
        self.get_camera_index = Mock(return_value=pd.DataFrame())
        self.get_sonar_laz_tiles = Mock(return_value={"zip_path": "sonar.zip", "extract_dir": "sonar"})
        self.get_lidar_laz_tiles = Mock(side_effect=self.lidar_export)
        self.get_kiss_local_map_laz_tiles = Mock(return_value={"zip_path": "kiss.zip", "extract_dir": "kiss"})

    def lidar_export(self, *args, **kwargs):
        path = Path(self.cfg["paths"]["cache_dir"]).parent / "lidar.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("metadata.json", json.dumps({"complete": True, "stats": {"files_written": 1}, "warnings": []}))
        return {"zip_path": str(path), "extract_dir": "lidar"}

    def metadata(self):
        path = Path(self.cfg["paths"]["cache_dir"])
        path.mkdir(parents=True, exist_ok=True)
        (path / "metadata.json").write_text(json.dumps({"bag": {"topics_with_message_count": [
            {"topic_metadata": {"name": "/gnss_heck/nav_sat_fix"}}]}}), encoding="utf-8")
        return {}, set()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        (self.root / "preconditions.yaml").write_text("plots: {}\njobs: {}\n", encoding="utf-8")
        self.cfg = {"backend": {"base_url": "http://offline.invalid"},
                    "paths": {"cache_dir": str(self.root / "cache"), "preconditions_dir": str(self.root),
                              "rosbag_dir": "bag", "local_sonar_out_dir": str(self.root / "sonar"),
                              "sonar_export_dir": "remote-out", "lidar_export_dir": "remote-out",
                              "local_lidar_out_dir": str(self.root / "lidar")},
                    "time_window": {"start_utc": "2026-10-13T00:00:00Z", "stop_utc": "2026-10-13T00:01:00Z",
                                    "post_start_utc": "", "post_stop_utc": "", "bagfolder_name": "bag"},
                    "aquisition": {key: False for key in ACQUISITIONS},
                    "jobs": {key: False for key in JOBS}, "plots": {key: False for key in PLOT_DEPENDENCIES}}
        self.clients = []
        self.factory = Mock(side_effect=self.backend)

    def backend(self, cfg):
        client = Backend(cfg)
        self.clients.append(client)
        return client

    def test_reduced_gnss_rejects_incompatible_consumers_before_any_fetch(self):
        cfg=deepcopy(self.cfg);cfg['gnss']=dict(mode='positions',sample_every=2)
        cfg['aquisition']['fetch_gps_data']=True;cfg['plots']['plot_barometric_pressure_over_time']=True
        with self.assertRaises(ConfigError):validate_config(cfg)
        result=run_pipeline(cfg,client_factory=self.factory)
        self.assertEqual(result.status,'invalid_configuration');self.factory.assert_not_called()

    def run_pipeline(self, **kwargs):
        return run_pipeline(self.cfg, client_factory=self.factory, **kwargs)

    def test_invalid_configuration_never_creates_client_or_fetches(self):
        changes = [lambda cfg: cfg["plots"].update(plot_nav_sat_fix_over_time=True),
                   lambda cfg: cfg["jobs"].update(typo=True),
                   lambda cfg: cfg["aquisition"].update(fetch_gps_data="true"),
                   lambda cfg: cfg["jobs"].update(download_sonar_laz_tiles={"enabled": True, "required": "false"}),
                   lambda cfg: cfg["backend"].update(http={"export_timeout_s": 0}),
                   lambda cfg: cfg["backend"].update(base_url="http://[invalid"),
                   lambda cfg: cfg["backend"].update(http={"export_timeout_s": 10**1000}),
                   lambda cfg: cfg["paths"].update(preconditions_dir=str(self.root / "missing"))]
        for change in changes:
            with self.subTest(change=change):
                cfg = deepcopy(self.cfg)
                change(cfg)
                result = run_pipeline(cfg, client_factory=self.factory)
                self.assertEqual(result.exit_code, 2)
                self.assertEqual(result.status, "invalid_configuration")
                self.factory.assert_not_called()
                self.assertFalse((self.root / "cache").exists())

    def test_equal_and_nanosecond_windows_and_timezone_offsets(self):
        self.cfg["aquisition"]["fetch_motors_data"] = True
        self.cfg["time_window"].update(start_utc="2026-10-13T02:00:00.000000001+02:00",
                                       stop_utc="2026-10-13T00:00:00.000000001Z")
        validate_config(self.cfg)
        self.cfg["time_window"]["stop_utc"] = "2026-10-13T00:00:00.000000000Z"
        with self.assertRaises(ConfigError):
            validate_config(self.cfg)
        self.factory.assert_not_called()

    def test_missing_or_invalid_rules_fail_closed(self):
        for text in ("{}", "plots: []\njobs: {}", "plots: {}\njobs: {}\njobs: {}",
                     "plots:\n  typo: {all: []}\njobs: {}",
                     "plots: {}\njobs: {download_sonar_laz_tiles: {all: [{type: [], key: x}]}}"):
            with self.subTest(text=text):
                (self.root / "preconditions.yaml").write_text(text, encoding="utf-8")
                self.assertEqual(self.run_pipeline().exit_code, 2)
                self.factory.assert_not_called()

    def test_empty_inactive_post_window_is_valid_and_cfg_is_not_mutated(self):
        before = deepcopy(self.cfg)
        result = self.run_pipeline()
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(self.cfg, before)
        self.clients[0].close.assert_called_once()

    def test_fetch_failure_skips_dependants_but_runs_independent_work(self):
        self.cfg["aquisition"].update(fetch_gps_data=True, fetch_anemometer_data=True)
        self.cfg["plots"].update(plot_gnss_velocity_over_time=True, plot_anemometer_data_over_time=True)
        def factory(cfg):
            client = self.backend(cfg)
            client.get_pose_gnss_imu_data.side_effect = OperationError("busy", "API busy")
            return client
        plot = Mock()
        result = run_pipeline(self.cfg, client_factory=factory, plot_runner=plot)
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(result.get("aquisition.fetch_gps_data").code, "busy")
        self.assertEqual(result.get("calculations.gps").status, "skipped")
        self.assertEqual(result.get("plots.plot_gnss_velocity_over_time").status, "skipped")
        self.assertEqual(result.get("aquisition.fetch_anemometer_data").status, "succeeded")
        plot.assert_called_once()
        self.assertTrue(plot.call_args.args[0]["plots"]["plot_anemometer_data_over_time"])
        self.clients[0].close.assert_called_once()

    def test_optional_failed_export_is_partial_and_keeps_successful_export(self):
        self.cfg["jobs"].update(download_sonar_laz_tiles={"enabled": True, "required": False},
                                download_lidar_laz_tiles=True)
        def factory(cfg):
            client = self.backend(cfg)
            client.get_sonar_laz_tiles.side_effect = RuntimeError("export failed")
            return client
        result = run_pipeline(self.cfg, client_factory=factory)
        self.assertEqual((result.status, result.exit_code), ("partial", 3))
        self.assertEqual(Path(result.get("jobs.download_lidar_laz_tiles").artifacts["zip_path"]).name, "lidar.zip")

    def test_lidar_config_allows_recorded_geometry_and_validates_options(self):
        self.cfg["jobs"]["download_lidar_laz_tiles"] = True
        self.cfg["lidar"] = dict(point_topics=["/scanner/cloud"], urdf_file=None, target_frame="base_link")
        validate_config(self.cfg)
        self.cfg['lidar'].update(batch_max_frames=32, batch_max_bytes=8388608, prefetch_batches=3,
                                 playback_rate=2.0, adaptive_playback=False)
        validate_config(self.cfg)
        for bad in (dict(point_topics="/scanner/cloud"), dict(point_topics=["/a", "/a"]),
                    dict(point_topics=["relative"]), dict(target_frame=False), dict(unknown=True),
                    dict(urdf_file=str(self.root / "absent.urdf")), dict(urdf_path="remote.urdf"),
                    dict(batch_max_frames=33), dict(prefetch_batches=True), dict(source_rate={'count':0,'unit':'s'})):
            with self.subTest(bad=bad), self.assertRaises(ConfigError):
                validate_config(dict(self.cfg, lidar=bad))

    def test_required_failed_export_is_never_success(self):
        self.cfg["jobs"]["download_sonar_laz_tiles"] = True
        def factory(cfg):
            client = self.backend(cfg)
            client.get_sonar_laz_tiles.return_value = None
            return client
        result = run_pipeline(self.cfg, client_factory=factory)
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(result.get("jobs.download_sonar_laz_tiles").code, "no_data")

    def test_false_excel_writer_is_explicit_failure(self):
        self.cfg["jobs"]["write_message_counts_excel"] = True
        with patch("src.exports.write_results.write_message_counts_to_excel", return_value=False):
            result = self.run_pipeline()
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(result.get("jobs.write_message_counts_excel").code, "write_failed")

    def test_incomplete_excel_export_is_partial_with_coverage_in_json(self):
        from src.exports.write_results import ExcelWriteReport
        self.cfg["jobs"]["write_message_counts_excel"] = True
        report = ExcelWriteReport(written_cells=1, matched_bags=1, metadata_bags=2,
                                  missing_bags=["/missing"])
        with patch("src.exports.write_results.write_message_counts_to_excel", return_value=report):
            result = self.run_pipeline()
        self.assertEqual((result.status, result.exit_code), ("partial", 3))
        step = result.get("jobs.write_message_counts_excel")
        self.assertEqual(step.quality["missing_bags"], ["/missing"])
        self.assertIn("excel_path", step.artifacts)
        json.dumps(result.to_dict(), allow_nan=False)

    def test_empty_fetches_and_unsupported_camera_do_not_succeed(self):
        for name in ("fetch_gps_data", "fetch_lidar_timestamps"):
            with self.subTest(name=name):
                cfg = deepcopy(self.cfg)
                cfg["aquisition"][name] = True
                def factory(cfg):
                    client = self.backend(cfg)
                    client.get_pose_gnss_imu_data.return_value = SimpleNamespace()
                    return client
                result = run_pipeline(cfg, client_factory=factory)
                self.assertEqual(result.get("aquisition." + name).code, "no_data")
                self.assertEqual(result.exit_code, 1)

    def test_healthy_gnss_metrics_are_finite_and_serializable(self):
        self.cfg["aquisition"]["fetch_gps_data"] = True
        result = self.run_pipeline()
        self.assertEqual(result.exit_code, 0)
        self.assertGreater(result.scalars["total_distance_meters"], 0)
        json.dumps(result.to_dict(), allow_nan=False)

    def test_camera_requires_explicit_selection_before_network_and_rejects_foreign_topics(self):
        self.cfg['aquisition']['fetch_camera_timestamps'] = True
        self.cfg['plots']['show_camera_viewer'] = True
        result = self.run_pipeline()
        self.assertEqual(result.exit_code, 2)
        self.factory.assert_not_called()
        self.cfg['camera'] = dict(topics=['/unknown/image'], mode='stream')
        result = self.run_pipeline()
        self.assertEqual(result.get('aquisition.fetch_camera_timestamps').code, 'invalid_camera_topic')
        self.clients[0].get_camera_index.assert_not_called()
        self.assertEqual(result.get('plots.show_camera_viewer').status, 'skipped')

    def test_camera_acquisition_hands_multitopic_index_and_mode_to_renderer(self):
        from test_camera import reference
        self.cfg['aquisition']['fetch_camera_timestamps'] = True
        self.cfg['plots']['show_camera_viewer'] = True
        self.cfg['camera'] = dict(topics=['/arbitrary/image', '/another/image'], mode='stream')
        def factory(cfg):
            client = self.backend(cfg)
            def metadata():
                client.metadata()
                (Path(cfg['paths']['cache_dir'])/'metadata.json').write_text(json.dumps({'bag': dict(topics_with_message_count=[
                    dict(topic_metadata=dict(name=topic, type='sensor_msgs/msg/Image')) for topic in cfg['camera']['topics']])}))
            client.load_or_fetch_time_ranges.side_effect = metadata
            client.get_camera_index.return_value = pd.DataFrame([dict(reference('/arbitrary/image'), directory='bag')])
            return client
        render = Mock(return_value=StepValue(quality=dict(frames_displayed=2)))
        result = run_pipeline(self.cfg, client_factory=factory, plot_runner=render)
        self.assertEqual(result.exit_code, 0)
        self.clients[0].get_camera_index.assert_not_called()
        self.assertEqual(render.call_args.args[0]['camera']['mode'], 'stream')
        descriptor = render.call_args.args[2].image_timestamps
        self.assertEqual(descriptor['topics'], self.cfg['camera']['topics'])
        self.assertEqual(descriptor['mode'], 'stream')
        self.assertEqual(descriptor['max_frames'], 128)
        self.assertNotIn('cursor', descriptor)

    def test_ui_bootstrap_can_choose_camera_topics_before_strict_revalidation(self):
        self.cfg['aquisition']['fetch_camera_timestamps'] = True
        self.cfg['plots']['show_camera_viewer'] = True
        args = SimpleNamespace(ui=True, config=str(self.root/'config.yaml'))
        ui = Mock(return_value=False)
        result = run_pipeline(self.cfg, args=args, client_factory=self.factory, ui_helper=ui)
        self.assertEqual(result.exit_code, 130)
        ui.assert_called_once()
        self.assertNotIn("backend", result.to_dict())

    def test_camera_overlay_preflight_requires_fetches_and_camera_plot(self):
        self.cfg['camera'] = dict(topics=['/right/camera/image_raw/compressed'], lidar_overlay=True)
        switches = [('aquisition', 'fetch_camera_timestamps'), ('aquisition', 'fetch_lidar_timestamps'),
                    ('plots', 'show_camera_viewer')]
        for missing in switches:
            candidate = deepcopy(self.cfg)
            for section, key in switches:
                candidate[section][key] = (section, key) != missing
            with self.subTest(missing=missing), self.assertRaises(ConfigError):
                validate_config(candidate)
        for section, key in switches:
            self.cfg[section][key] = True
        validate_config(self.cfg)  # A separate LiDAR window is not required.

    def test_camera_overlay_depends_on_successful_lidar_acquisition(self):
        self.cfg['camera'] = dict(topics=['/right/camera/image_raw/compressed'], lidar_overlay=True)
        self.cfg['aquisition'].update(fetch_camera_timestamps=True, fetch_lidar_timestamps=True)
        self.cfg['plots']['show_camera_viewer'] = True
        def factory(cfg):
            client = self.backend(cfg)
            def metadata():
                (Path(cfg['paths']['cache_dir'])/'metadata.json').write_text(json.dumps({'bag': dict(
                    topics_with_message_count=[dict(topic_metadata=dict(name=cfg['camera']['topics'][0],
                        type='sensor_msgs/msg/CompressedImage'))])}))
            client.load_or_fetch_time_ranges.side_effect = metadata
            client.get_lidar_timestamps = Mock(side_effect=OperationError('index_failed', 'Unavailable'))
            return client
        render = Mock()
        result = run_pipeline(self.cfg, client_factory=factory, plot_runner=render)
        self.assertEqual(result.get('plots.show_camera_viewer').status, 'skipped')
        render.assert_not_called()

    def test_short_gnss_series_has_unknown_metrics_and_no_fake_zero(self):
        self.cfg["aquisition"]["fetch_gps_data"] = True
        def factory(cfg):
            client = self.backend(cfg)
            client.get_pose_gnss_imu_data.return_value = gps(2)
            return client
        result = run_pipeline(self.cfg, client_factory=factory)
        self.assertEqual((result.status, result.exit_code), ("partial", 3))
        self.assertIsNone(result.scalars["max_acceleration_mps2"])
        self.assertIn("max_acceleration_mps2", result.get("calculations.gps").quality["missing_metrics"])
        json.dumps(result.to_dict(), allow_nan=False)

    def test_invalid_gnss_rows_are_rejected_without_publishing_metrics(self):
        from src.core.calculations import run_gps_calculations
        fixtures = [gps(0), gps(1), gps(3), gps(3), gps(3), gps(3), gps(3)]
        fixtures[2].gnss_heck.nav_sat_fix.loc[1, "latitude"] = 100
        fixtures[3].gnss_heck.nav_sat_fix["bag_timestamp"] = pd.NaT
        fixtures[4].gnss_heck.nav_sat_fix["bag_timestamp"] = pd.Timestamp("2026-10-13", tz="UTC")
        fixtures[5].gnss_heck.nav_sat_fix.drop(columns=["longitude"], inplace=True)
        fixtures[6].gnss_heck.nav_sat_fix["latitude"] = pd.Series([52, pd.NA, 52], dtype="Float64")
        for data in fixtures:
            with self.subTest(samples=len(data.gnss_heck.nav_sat_fix)):
                scalars, vectors = {}, SimpleNamespace()
                with self.assertRaises(OperationError):
                    run_gps_calculations(scalars, vectors, data)
                self.assertEqual(scalars, {})

    def test_two_dense_samples_still_report_distance_without_speed(self):
        from src.core.calculations import run_gps_calculations
        scalars, vectors = run_gps_calculations({}, SimpleNamespace(), gps(2, "100ms"))
        self.assertGreater(scalars["total_distance_meters"], 0)
        self.assertIsNone(scalars["avg_velocity_mps"])
        self.assertTrue(vectors.quality["missing_metrics"])

    def test_plot_failure_is_recorded_separately_and_independent_plot_runs(self):
        self.cfg["aquisition"].update(fetch_gps_data=True, fetch_anemometer_data=True)
        self.cfg["plots"].update(plot_route_map=True, plot_anemometer_data_over_time=True)
        self.cfg["map"] = {"mapbox_token": "local-test-value"}
        plot = Mock(side_effect=[RuntimeError("renderer unavailable"), None])
        result = self.run_pipeline(plot_runner=plot)
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(plot.call_count, 2)
        self.assertEqual(result.get("plots.plot_anemometer_data_over_time").status, "succeeded")

    def test_missing_plot_specific_topic_is_not_a_blank_success(self):
        self.cfg["aquisition"]["fetch_gps_data"] = True
        self.cfg["plots"]["plot_gps_pose_over_time"] = True
        plot = Mock()
        result = self.run_pipeline(plot_runner=plot)
        self.assertEqual(result.get("plots.plot_gps_pose_over_time").code, "no_data")
        plot.assert_not_called()

    def test_ui_changed_url_and_cache_use_new_client_and_validated_cfg(self):
        path = self.root / "config.yaml"
        updated = deepcopy(self.cfg)
        updated["backend"]["base_url"] = "http://new-backend.invalid"
        updated["paths"]["cache_dir"] = str(self.root / "new-cache")
        updated["aquisition"]["fetch_motors_data"] = True
        def ui(**kwargs):
            path.write_text(yaml.safe_dump(updated), encoding="utf-8")
            return True
        result = self.run_pipeline(args=SimpleNamespace(ui=True, config=str(path)), ui_helper=ui)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(len(self.clients), 2)
        self.assertEqual(self.clients[1].cfg["backend"]["base_url"], "http://new-backend.invalid")
        self.assertTrue((self.root / "new-cache/metadata.json").exists())
        self.clients[0].get_motors_data.assert_not_called()
        self.clients[1].get_motors_data.assert_called_once()
        for client in self.clients:
            client.close.assert_called_once()

    def test_invalid_ui_edit_does_not_start_final_acquisition(self):
        path = self.root / "config.yaml"
        changed = deepcopy(self.cfg)
        changed["plots"]["plot_nav_sat_fix_over_time"] = True
        def ui(**kwargs):
            path.write_text(yaml.safe_dump(changed), encoding="utf-8")
            return True
        result = self.run_pipeline(args=SimpleNamespace(ui=True, config=str(path)), ui_helper=ui)
        self.assertEqual(result.exit_code, 2)
        self.assertEqual(len(self.clients), 1)
        self.clients[0].close.assert_called_once()

    def test_ui_cancel_never_reads_final_config_or_runs_jobs_acquisition_or_plots(self):
        self.cfg["aquisition"]["fetch_gps_data"] = True
        self.cfg["jobs"]["write_message_counts_excel"] = True
        self.cfg["plots"]["plot_nav_sat_fix_over_time"] = True
        for response in (False, None):
            with self.subTest(response=response):
                self.clients.clear()
                plot = Mock()
                with patch("src.exports.write_results.write_message_counts_to_excel") as writer:
                    result = self.run_pipeline(args=SimpleNamespace(ui=True, config="does-not-exist.yaml"),
                                               ui_helper=Mock(return_value=response), plot_runner=plot)
                self.assertEqual((result.status, result.exit_code), ("cancelled", 130))
                self.assertEqual(result.get("configuration.ui").code, "cancelled_by_user")
                self.assertEqual(len(self.clients), 1)
                self.clients[0].close.assert_called_once()
                self.clients[0].get_pose_gnss_imu_data.assert_not_called()
                writer.assert_not_called()
                plot.assert_not_called()

    def test_plot_quality_from_renderer_survives_in_result(self):
        self.cfg["aquisition"]["fetch_gps_data"] = True
        self.cfg["plots"]["plot_nav_sat_fix_over_time"] = True
        result = self.run_pipeline(plot_runner=Mock(return_value=StepValue(
            quality={"dropped_samples": 1}, partial=True)))
        self.assertEqual(result.get("plots.plot_nav_sat_fix_over_time").status, "partial")
        self.assertEqual(result.get("plots.plot_nav_sat_fix_over_time").quality["dropped_samples"], 1)

    def test_interrupt_has_cancelled_outcome_and_closes_owned_client(self):
        self.cfg["aquisition"]["fetch_motors_data"] = True
        def factory(cfg):
            client = self.backend(cfg)
            client.get_motors_data.side_effect = KeyboardInterrupt()
            return client
        result = run_pipeline(self.cfg, client_factory=factory)
        self.assertEqual((result.status, result.exit_code), ("cancelled", 130))
        self.assertEqual(result.get("aquisition.fetch_motors_data").status, "cancelled")
        self.clients[0].close.assert_called_once()

    def test_constructor_failure_is_visible_and_metadata_error_blocks_work(self):
        self.factory.side_effect = RuntimeError("cannot create client")
        self.assertEqual(self.run_pipeline().exit_code, 1)
        self.cfg["aquisition"]["fetch_motors_data"] = True
        def factory(cfg):
            client = self.backend(cfg)
            client.load_or_fetch_time_ranges.side_effect = RuntimeError("invalid metadata")
            return client
        result = run_pipeline(self.cfg, client_factory=factory)
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(result.get("aquisition.fetch_motors_data").status, "skipped")
        self.clients[0].get_motors_data.assert_not_called()

    def test_caller_supplied_client_remains_caller_owned(self):
        client = Backend(self.cfg)
        result = run_pipeline(self.cfg, client=client)
        self.assertEqual(result.exit_code, 0)
        client.close.assert_not_called()

    def test_selected_bag_without_metadata_cannot_fetch_other_bag_data(self):
        self.cfg["paths"]["rosbag_dir"] = "unknown-bag"
        self.cfg["aquisition"]["fetch_motors_data"] = True
        result = self.run_pipeline()
        self.assertEqual(result.get("metadata.refresh").code, "missing_metadata")
        self.assertEqual(result.get("aquisition.fetch_motors_data").status, "skipped")
        self.clients[0].get_motors_data.assert_not_called()

    def test_calculation_writer_does_not_run_after_failed_calculation(self):
        self.cfg["aquisition"]["fetch_gps_data"] = True
        self.cfg["jobs"]["write_calculation_results_excel"] = True
        def factory(cfg):
            client = self.backend(cfg)
            client.get_pose_gnss_imu_data.return_value = gps(1)
            return client
        with patch("src.exports.write_results.write_calculation_summaries_to_excel") as writer:
            result = run_pipeline(self.cfg, client_factory=factory)
        self.assertEqual(result.get("jobs.write_calculation_results_excel").status, "skipped")
        writer.assert_not_called()

    def test_ui_enable_toggle_preserves_optional_flag_and_job_options(self):
        from src.core.workflow_contract import set_enabled
        value = {"enabled": False, "required": False, "items": 5}
        updated = set_enabled(value, True)
        self.assertEqual(updated, {"enabled": True, "required": False, "items": 5})
        self.assertIs(value["enabled"], False)


if __name__ == "__main__":
    unittest.main()
