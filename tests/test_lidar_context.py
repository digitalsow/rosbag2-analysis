"""Bag identity, selection, epoch and transform direction contracts."""
from copy import deepcopy
import unittest
import tempfile
from pathlib import Path
import numpy as np

from lidar_fixtures import configuration, reference, STAMP
from src.core.api_formats import pointcloud_reference, structured_pointcloud
from src.core.lidar_context import (lidar_options, select_lidar_topics, transform_for_frame,
                                    conflict_details, validate_sensor_configuration, MAX_URDF_BYTES)
from src.core.pipeline_result import OperationError


class LidarContextTests(unittest.TestCase):
    def test_any_sensor_count_and_explicit_nonstandard_names(self):
        for count in (1, 2, 4):
            topics = [f"/vessel/lidar_{i}/cloud" for i in range(count)]
            context = configuration(topics + ["/sonar/points"])
            self.assertEqual(select_lidar_topics(context), topics)
        context = configuration(["/scanner/points", "/sonar/points"])
        with self.assertRaisesRegex(OperationError, "Select lidar.point_topics"):
            select_lidar_topics(context)
        self.assertEqual(select_lidar_topics(context, ["/scanner/points"]), ["/scanner/points"])
        with self.assertRaises(OperationError):
            select_lidar_topics(context, ["/foreign/topic"])

    def test_epoch_uses_exact_ns_and_never_crosses_unresolved_epoch(self):
        context = configuration()
        frames = context["pointcloud_topics"][0]["frame_observations"]
        second = deepcopy(frames[0]["resolution"][0])
        second["timestamp_ns"] = STAMP + 1
        second["matrix"][0][3] = 42
        frames[0]["resolution"].append(second)
        first, target = transform_for_frame(context, "/lidar_front/points", "/sensor_0", STAMP)
        after, _ = transform_for_frame(context, "/lidar_front/points", "sensor_0", STAMP+1)
        self.assertEqual(target, "base_link")
        self.assertEqual(first[0, 3], 1)
        self.assertEqual(after[0, 3], 42)
        frames[0]["resolution"].append(dict(status="unresolved", timestamp_ns=STAMP+2,
            code="dynamic_transform_not_supported", message="Moving joint"))
        with self.assertRaises(OperationError) as caught:
            transform_for_frame(context, "/lidar_front/points", "sensor_0", STAMP+2)
        self.assertEqual(caught.exception.code, "dynamic_transform_not_supported")
        with self.assertRaises(OperationError):
            transform_for_frame(context, "/lidar_front/points", "sensor_0", STAMP-1)

    def test_invalid_matrices_and_foreign_frames_are_not_identity_fallbacks(self):
        for matrix in ([[1]], [[1], [1, 2]], [['invalid']],
                       np.full((4,4), float("nan")).tolist(), np.diag([2,1,1,1]).tolist()):
            context = configuration()
            context["pointcloud_topics"][0]["frame_observations"][0]["resolution"][0]["matrix"] = matrix
            with self.assertRaises(OperationError):
                transform_for_frame(context, "/lidar_front/points", "sensor_0", STAMP)
        for frame in ("", "other_sensor"):
            with self.assertRaises(OperationError):
                transform_for_frame(configuration(), "/lidar_front/points", frame, STAMP)

    def test_local_urdf_file_supplies_content_and_old_server_paths_fail(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "maßgeblich.urdf"
            text = '<robot name="Schiff"><link name="base"/></robot>'
            path.write_text(text, encoding="utf-8")
            self.assertEqual(lidar_options(dict(lidar=dict(urdf_file=str(path)))), {"urdf_xml": text})
            path.write_text("", encoding="utf-8")
            with self.assertRaises(OperationError):
                lidar_options(dict(lidar=dict(urdf_file=str(path))))
        self.assertEqual(lidar_options(dict(lidar=dict(urdf_file=None))), {})
        for cfg in (dict(paths=dict(urdf_path="old-server-path")), dict(lidar=dict(urdf_path=None)),
                    dict(lidar=dict(urdf_file="absent.urdf"))):
            with self.assertRaises(OperationError):
                lidar_options(cfg)

    def test_urdf_read_is_bounded_accepts_bom_and_does_not_mutate_config(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'model.urdf'
            xml = '<robot name="test"/>'
            path.write_bytes(b'\xef\xbb\xbf' + xml.encode())
            cfg = dict(lidar=dict(urdf_file=str(path), point_topics=['/scanner/cloud']))
            before = deepcopy(cfg)
            actual = lidar_options(cfg)
            actual['point_topics'].append('/another/cloud')
            self.assertEqual(actual['urdf_xml'], xml)
            self.assertEqual(cfg, before)
            path.write_bytes(b'x' * (MAX_URDF_BYTES + 1))
            with self.assertRaisesRegex(OperationError, '2 MiB'):
                lidar_options(cfg)

    def test_inventory_validation_preserves_unresolved_epochs_and_rejects_duplicates(self):
        context = configuration()
        epoch = context['pointcloud_topics'][0]['frame_observations'][0]['resolution'][0]
        epoch.update(status='unresolved', code='missing_transform')
        self.assertIs(validate_sensor_configuration(context), context)
        context['pointcloud_topics'][0]['frame_observations'][0]['resolution'].append(deepcopy(epoch))
        with self.assertRaisesRegex(OperationError, 'duplicate resolution epoch'):
            validate_sensor_configuration(context)

    def test_exact_reference_rejects_float_ns_missing_split_and_rounding(self):
        self.assertEqual(pointcloud_reference(reference())["timestamp_ns"], STAMP)
        for change in (dict(timestamp_ns=float(STAMP)), dict(timestamp_ordinal=True), dict(split="../run.mcap"), dict(split=None)):
            with self.subTest(change=change), self.assertRaises(OperationError):
                pointcloud_reference(dict(reference(), **change))

    def test_empty_layouts_accept_padding_but_reject_corrupt_buffers(self):
        meta = dict(width=0, height=1, point_step=0, row_step=4, fields=[])
        self.assertEqual(len(structured_pointcloud(b"pad!", meta)), 0)
        with self.assertRaises(ValueError):
            structured_pointcloud(b"", meta)

    def test_conflict_message_contains_current_parser_cause_and_frame_reference(self):
        context = configuration()
        frame = context["pointcloud_topics"][0]["frame_observations"][0]
        frame["resolution"] = [dict(status="unresolved", timestamp_ns=STAMP,
            code="configuration_conflict", message="Recorded sensor configuration is inconsistent")]
        context["conflicts"] = [dict(code="invalid_recorded_urdf", timestamp_ns=STAMP,
            message="not well-formed (invalid token): line 18, column 9", overridden=False),
            dict(code="future_issue", timestamp_ns=STAMP+1, overridden=False)]
        with self.assertRaises(OperationError) as caught:
            transform_for_frame(context, "/lidar_front/points", "sensor_0", STAMP)
        self.assertEqual(caught.exception.code, "configuration_conflict")
        self.assertIn("invalid_recorded_urdf: not well-formed", str(caught.exception))
        self.assertIn("line 18, column 9", str(caught.exception))
        self.assertIn(str(STAMP), str(caught.exception))
        self.assertNotIn("future_issue", str(caught.exception))

    def test_conflict_snapshot_never_reports_superseded_or_overridden_issues(self):
        context = configuration()
        context["conflicts"] = [dict(code="old_issue", timestamp_ns=STAMP-1),
            dict(code="current_issue", timestamp_ns=STAMP),
            dict(code="ignored_issue", timestamp_ns=STAMP+1, overridden=True)]
        self.assertEqual([c["code"] for c in conflict_details(context, STAMP+2)], ["current_issue"])
