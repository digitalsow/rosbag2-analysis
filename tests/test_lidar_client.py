"""Real transport/NPZ/ZIP decoding against the handed-over API 1.0 contract."""
from copy import deepcopy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np
import pandas as pd

from lidar_fixtures import configuration, reference, STAMP
from test_rosbag_backend_client import response, zip_bytes
from src.core.pipeline_result import OperationError, PipelineResult, execute_step
from src.core.rosbag_backend_client import RosbagBackendClient, RosbagApiError
from src.exports.laz_export import lidar_laz_export


def pointcloud_npz(ref, points, **changes):
    raw = np.asarray(points, dtype='<f4').reshape(-1,3)
    meta = dict(reference=ref, ros_type="sensor_msgs/msg/PointCloud2", topic=ref["topic"],
                recording_timestamp_ns=ref["timestamp_ns"], frame_id="sensor_0", empty=len(raw)==0,
                width=len(raw), height=1, point_step=12, row_step=len(raw)*12,
                fields=[dict(name=name, offset=i*4, datatype=7, count=1) for i,name in enumerate('xyz')])
    meta.update(changes)
    out = io.BytesIO()
    np.savez(out, data=np.frombuffer(raw.tobytes(),dtype=np.uint8), meta=np.array(json.dumps(meta)))
    return out.getvalue()


class LidarClientTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cfg = dict(backend=dict(base_url="http://offline.invalid"),
            paths=dict(cache_dir=temp.name, rosbag_dir="/bags/run", lidar_export_dir="/exports/run",
                       local_lidar_out_dir=temp.name), time_window=dict(start_utc="start",stop_utc="end"))
        self.client = RosbagBackendClient(self.cfg)
        self.addCleanup(self.client.close)
        self.client.session.request = Mock(side_effect=AssertionError("Unexpected HTTP"))

    def test_discovery_and_index_are_scoped_and_preserve_exact_ns(self):
        # Local transport tuning must never leak into geometry/LAZ query options.
        self.cfg['lidar'] = dict(batch_max_frames=4, batch_max_bytes=4096, prefetch_batches=1,
                                playback_rate=2.0, adaptive_playback=False)
        self.client.close()
        self.client = RosbagBackendClient(self.cfg)
        self.addCleanup(self.client.close)
        self.client.session.request = Mock()
        context = configuration(["/lidar_left/cloud", "/lidar_right/cloud", "/sonar/cloud"])
        self.client.JSON_META_FILE.write_text(json.dumps({'/bags/run': {'topics_with_message_count': [
            {'topic_metadata': {'name': row['topic'], 'type': row['ros_type']}}
            for row in context['pointcloud_topics']]}}), encoding='utf-8')
        refs = [reference("/lidar_right/cloud", STAMP+1), reference("/lidar_left/cloud", STAMP)]
        index = pd.DataFrame(refs)
        index['timestamp'] = pd.to_datetime(index.timestamp_ns,utc=True)
        self.client.session.request.side_effect = [response(zip_bytes({"index.parquet": index.to_parquet()}))]
        actual = self.client.get_lidar_timestamps("start","end")
        calls = self.client.session.request.call_args_list
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].args[1], "http://offline.invalid/topic_index")
        params = calls[0].kwargs['params']
        self.assertEqual(params['bag_directory'], '/bags/run')
        self.assertEqual(params['topics'], '/lidar_left/cloud,/lidar_right/cloud')
        self.assertEqual(actual.timestamp_ns.tolist(), [STAMP, STAMP+1])
        self.assertNotIn('sensor_configuration', actual.attrs)
        self.client.session.request.side_effect = [response(json.dumps(context).encode())]
        self.assertEqual(self.client.lidar_configuration_for_index(actual)['revision'], 'revision-a')
        geometry = self.client.session.request.call_args.kwargs['params']
        self.assertEqual(geometry['point_topics'], '/lidar_left/cloud,/lidar_right/cloud')
        self.assertEqual((geometry['start_utc'], geometry['end_utc']), ('start', 'end'))
        self.assertNotIn('batch_max_frames', calls[0].kwargs['params'])
        self.assertNotIn('playback_rate', calls[0].kwargs['params'])
        self.assertNotIn('adaptive_playback', calls[0].kwargs['params'])
        self.assertFalse(hasattr(self.client, 'lidar_playback'))
        with self.client.camera_reader() as owned:
            self.assertEqual(owned._pointcloud_transport, self.client._pointcloud_transport)

    def test_explicit_override_remappings_and_target_are_transmitted(self):
        self.client.session.request.side_effect = [response(json.dumps(configuration()).encode())]
        xml = '<robot name="local"><link name="base"/></robot>'
        self.client.get_sensor_configuration('/bags/run', 'start', 'end', urdf_xml=xml,
            point_topics=['/scanner/cloud'], target_frame='hull', tf_static_topics=['/vessel/static'],
            robot_description_topics=['/vessel/model'])
        params = self.client.session.request.call_args.kwargs['params']
        self.assertNotIn('urdf_path', params)
        self.assertNotIn('urdf_xml', params)
        self.assertEqual(self.client.session.request.call_args.args[0], 'POST')
        self.assertEqual(self.client.session.request.call_args.kwargs['json'], {'urdf_xml': xml})
        self.assertEqual(params['tf_static_topics'], '/vessel/static')
        self.assertEqual(params['target_frame'], 'hull')

    def test_configured_lidar_index_needs_neither_metadata_nor_geometry(self):
        self.client._lidar_options['point_topics'] = ['/custom/scanner']
        frame = pd.DataFrame([reference('/custom/scanner')])
        self.client.session.request.side_effect = [response(zip_bytes({'i.parquet': frame.to_parquet()}))]
        with patch.object(self.client, 'get_sensor_configuration', side_effect=AssertionError('geometry scan')):
            result = self.client.get_lidar_timestamps('start', 'end')
        self.assertEqual(self.client.session.request.call_count, 1)
        self.assertEqual(result.attrs['sensor_selection'], dict(bag_directory='/bags/run', start_utc='start', end_utc='end'))

    def test_index_logs_selected_topics_counts_and_exact_utc_coverage(self):
        from src.core.lidar_observations import recording_time
        topics = ['/lidar_left/cloud', '/lidar_right/cloud', '/lidar_front/cloud']
        index = pd.DataFrame([reference(topics[0], STAMP+1), reference(topics[0], STAMP),
                              reference(topics[1], STAMP+50)])
        self.client.session.request.side_effect = [response(zip_bytes({'i.parquet': index.to_parquet()}))]
        with self.assertLogs('src.core.rosbag_backend_client', level='INFO') as logs:
            actual = self.client.get_lidar_timestamps('start', 'end', topics=topics)
        text = '\n'.join(logs.output)
        self.assertIn('frames=3 (index entries)', text)
        self.assertIn(f'topic={topics[0]} frames=2 first_utc={recording_time(STAMP)} '
                      f'last_utc={recording_time(STAMP+1)}', text)
        self.assertIn(f'topic={topics[2]} frames=0 first_utc=none last_utc=none', text)
        self.assertEqual(actual.attrs['selected_point_topics'], topics)

    def test_empty_index_logs_all_selections_without_inventing_time_coverage(self):
        topics = ['/lidar_left/cloud', '/lidar_right/cloud']
        self.client.session.request.side_effect = [response(zip_bytes({'i.parquet': pd.DataFrame().to_parquet()}))]
        with self.assertLogs('src.core.rosbag_backend_client', level='INFO') as logs:
            actual = self.client.get_lidar_timestamps('start', 'end', topics=topics)
        self.assertTrue(actual.empty)
        self.assertEqual(actual.attrs['selected_point_topics'], topics)
        self.assertEqual('\n'.join(logs.output).count('frames=0 first_utc=none last_utc=none'), 2)

    def test_index_summary_does_not_silently_round_float_nanoseconds(self):
        index = pd.DataFrame([reference(stamp=float(STAMP))])
        self.client.session.request.side_effect = [response(zip_bytes({'i.parquet': index.to_parquet()}))]
        with self.assertRaisesRegex(OperationError, 'exact integer nanoseconds'):
            self.client.get_lidar_timestamps('start', 'end', topics=['/lidar_front/points'])

    def test_recorded_comment_repair_uses_api_transform_with_original_xml(self):
        from src.core.lidar_context import transform_for_frame
        context = configuration()
        xml = '<robot><!-- -------------------- Sensors / Auxiliary Links -------------------- --></robot>'
        context['configuration_events'] = [dict(kind='urdf', timestamp_ns=STAMP, urdf=xml,
            reference=reference('/robot_description'))]
        context['warnings'] = [dict(code='recorded_urdf_comment_repaired', message='Corrected in memory')]
        self.client.session.request.side_effect = [response(json.dumps(context).encode())]
        with self.assertLogs('src.core.rosbag_backend_client', level='WARNING') as logs:
            result = self.client.get_sensor_configuration('/bags/run')
        matrix, target = transform_for_frame(result, '/lidar_front/points', 'sensor_0', STAMP)
        self.assertEqual((matrix[0, 3], target), (1.0, 'base_link'))
        self.assertIn('recorded_urdf_comment_repaired', '\n'.join(logs.output))
        self.assertNotIn(xml, '\n'.join(logs.output))
        self.client.session.request.assert_called_once()
        self.assertEqual(self.client.session.request.call_args.args[0], 'GET')

    def test_diagnostic_logs_show_parser_reason_without_dumping_urdf(self):
        context = configuration()
        reason = 'not well-formed (invalid token): line 18, column 9'
        context['warnings'] = [dict(code='invalid_recorded_urdf',message='One or more versions are invalid')]
        context['configuration_events'] = [dict(kind='urdf', timestamp_ns=STAMP,
            error=reason, urdf='FULL_URDF_CONTENT_MUST_NOT_BE_LOGGED', reference=reference('/robot_description'))]
        context['conflicts'] = [dict(code='invalid_recorded_urdf',timestamp_ns=STAMP+i, message=reason)
                                for i in range(3)]
        self.client.session.request.side_effect = [response(json.dumps(context).encode())]
        with self.assertLogs('src.core.rosbag_backend_client',level='WARNING') as logs:
            self.client.get_sensor_configuration('/bags/run')
        text = '\n'.join(logs.output)
        self.assertIn(reason,text)
        self.assertIn('/robot_description',text)
        self.assertNotIn('FULL_URDF_CONTENT_MUST_NOT_BE_LOGGED',text)
        self.assertEqual(text.count('Sensor configuration conflict invalid_recorded_urdf:'),1)

    def test_old_api_does_not_drop_override_or_retry_as_get(self):
        reply = response(b'{"error":"POST not supported"}', status=405)
        self.client.session.request.side_effect = [reply]
        with self.assertRaises(RosbagApiError):
            self.client.get_sensor_configuration('/bags/run', urdf_xml='<robot/>')
        self.client.session.request.assert_called_once()
        self.assertEqual(self.client.session.request.call_args.args[0], 'POST')
        reply.close.assert_called_once()

    def test_exact_frame_request_does_not_send_rounded_timestamp(self):
        ref = reference(ordinal=2)
        self.client.session.request.side_effect = [response(pointcloud_npz(ref, [[1,2,3]]))]
        points, meta = self.client.get_pointcloud_frame(ref)
        params = self.client.session.request.call_args.kwargs['params']
        self.assertNotIn('timestamp', params)
        self.assertEqual(params['timestamp_ns'], STAMP)
        self.assertEqual(params['timestamp_ordinal'], 2)
        self.assertEqual(params['split'], 'run_0.mcap')
        np.testing.assert_array_equal(points, [[1,2,3]])

    def test_empty_is_valid_but_wrong_reference_and_corrupt_layout_fail(self):
        ref = reference()
        self.client.session.request.side_effect = [response(pointcloud_npz(ref, []))]
        points, _ = self.client.get_pointcloud_frame(ref)
        self.assertEqual(points.shape, (0,3))
        for changes in (dict(reference=reference(stamp=STAMP+1)), dict(width=2), dict(empty=True)):
            self.client.session.request.side_effect = [response(pointcloud_npz(ref, [[1,2,3]], **changes))]
            with self.subTest(changes=changes), self.assertRaises((OperationError, ValueError)):
                self.client.get_pointcloud_frame(ref)

    def test_manifest_only_export_returns_success_with_warning_not_fake_points(self):
        self.cfg['lidar'] = dict(point_topics=['/scanner/cloud'], urdf_file=None)
        self.client._lidar_options = dict(point_topics=['/scanner/cloud'])
        stats = dict(frames_read=3, frames_empty=3, frames_nonempty=0, files_written=0)
        manifest = dict(complete=True, stats=stats, tiles=[],
            sensor_configuration=dict(revision='export-revision'),
            warnings=[dict(code='all_frames_empty',message='All frames empty')])
        self.client.session.request.side_effect = [response(zip_bytes({'metadata.json':json.dumps(manifest).encode()}))]
        result = PipelineResult()
        step = execute_step(result,'jobs.download_lidar_laz_tiles',lambda:lidar_laz_export(self.cfg,self.client))
        self.assertEqual(result.exit_code,0)
        self.assertEqual(step.quality['warnings'][0]['code'],'all_frames_empty')
        self.assertEqual(step.quality['stats']['files_written'],0)
        self.assertFalse(list(Path(step.artifacts['extract_dir']).rglob('*.laz')))
        params = self.client.session.request.call_args.kwargs['params']
        self.assertNotIn('urdf_path',params)
        self.assertEqual(params['point_topics'],'/scanner/cloud')

    def test_export_uploads_the_same_local_document_snapshot_as_discovery(self):
        path = Path(self.cfg['paths']['cache_dir']) / 'local.urdf'
        xml = '<robot name="client"><link name="base"/></robot>'
        path.write_text(xml, encoding='utf-8')
        self.cfg['lidar'] = dict(urdf_file=str(path))
        with RosbagBackendClient(self.cfg) as client:
            path.write_text('<changed/>', encoding='utf-8')
            client.session.request = Mock(side_effect=[response(json.dumps(configuration()).encode()),
                response(zip_bytes({'metadata.json': b'{}'}))])
            client.get_lidar_laz_tiles('/bags/run', '/exports/run', local_out_dir=self.cfg['paths']['cache_dir'])
            for call in client.session.request.call_args_list:
                self.assertEqual(call.args[0], 'POST')
                self.assertEqual(call.kwargs['json'], {'urdf_xml': xml})
                self.assertNotIn('urdf_xml', call.kwargs['params'])
                self.assertNotIn('urdf_path', call.kwargs['params'])
                self.assertNotIn(str(path), str(call.kwargs))

    def test_frame_cli_keeps_empty_npy_and_exact_csv_reference(self):
        import importlib.util
        from types import SimpleNamespace
        from contextlib import redirect_stdout
        source = Path(__file__).resolve().parents[1] / 'scripts/export_lidar_frames.py'
        spec = importlib.util.spec_from_file_location('frame_export_cli', source)
        cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        row = reference()
        frame = pd.DataFrame([row])
        frame['timestamp'] = pd.to_datetime(frame.timestamp_ns, utc=True)
        self.client.load_or_fetch_time_ranges = Mock()
        self.client.get_lidar_timestamps = Mock(return_value=frame)
        self.client.get_pointcloud_frame = Mock(return_value=(np.empty((0,3)),dict(frame_id='sensor_0')))
        self.client.iter_pointcloud_frames = Mock(side_effect=lambda refs: (
            (ref, *self.client.get_pointcloud_frame(ref)) for ref in refs))
        out_dir = Path(self.cfg['paths']['cache_dir'])/'frames'
        args = SimpleNamespace(config='unused', out_dir=str(out_dir), topic=row['topic'], max_frames=0)
        stdout = io.StringIO()
        with patch.object(cli, 'parse_args', return_value=args), patch.object(cli, 'load_yaml', return_value=self.cfg), \
             patch.object(cli, 'RosbagBackendClient', return_value=self.client), redirect_stdout(stdout):
            self.assertEqual(cli.main(),0)
        result = json.loads(stdout.getvalue())
        self.assertEqual(result['warnings'], ['all_frames_empty'])
        self.assertEqual(np.load(out_dir/'npy/frame_000000.npy').shape, (0,3))
        table = pd.read_csv(out_dir/'timestamps.csv',dtype={'timestamp_ns':'Int64'})
        self.assertEqual(table.timestamp_ns.iloc[0], STAMP)
        self.assertEqual(table['split'].iloc[0], row['split'])

    def test_bag_switch_does_not_reuse_previous_sensor_context(self):
        for bag, revision in [('/bags/run','revision-a'),('/bags/other','revision-b')]:
            self.client.session.request.side_effect = [response(json.dumps(configuration(directory=bag,revision=revision)).encode())]
            result = self.client.get_sensor_configuration(bag)
            self.assertEqual(result['bag']['directory'],bag)
            self.assertEqual(result['revision'],revision)

    def test_unsupported_schema_and_foreign_index_are_rejected(self):
        bad = configuration()
        bad['schema_version'] = '9.0'
        self.client.session.request.side_effect = [response(json.dumps(bad).encode())]
        with self.assertRaises(OperationError):
            self.client.get_sensor_configuration('/bags/run')
        index = pd.DataFrame([reference(directory='/bags/foreign')])
        self.client.session.request.side_effect = [response(zip_bytes({'i.parquet':index.to_parquet()}))]
        with self.assertRaises(OperationError):
            self.client.get_lidar_timestamps('start','end',topics=['/lidar_front/points'])
