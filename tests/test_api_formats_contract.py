"""Precision and layout contracts shared with the DB3/MCAP API."""
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace
import tempfile
import zipfile

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.core.api_formats import normalize_image_items, parquet_frames, structured_pointcloud


class ApiFormatContracts(unittest.TestCase):
    def test_nullable_large_ids_and_exact_nanoseconds_survive_parquet_and_zip(self):
        table = pa.table({'message_id': pa.array([2**60 + 7, None], type=pa.int64()),
                          'timestamp_ns': [1700000000000000001, 1700000000000000002]})
        sink = io.BytesIO()
        pq.write_table(table, sink)
        raw = sink.getvalue()
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, 'w') as output:
            output.writestr('index.parquet', raw)
        for payload in (raw, archive.getvalue()):
            frame = parquet_frames(payload)[0][1]
            self.assertEqual(frame['message_id'].dtype, pd.Int64Dtype())
            self.assertEqual(frame['message_id'].iloc[0], 2**60 + 7)
            frame['split'] = ['split.db3', 'split.mcap']
            refs = normalize_image_items(frame.to_dict('records'))
            self.assertEqual(refs[0]['message_id'], 2**60 + 7)
            self.assertNotIn('message_id', refs[1])
            self.assertEqual(refs[1]['timestamp_ns'], 1700000000000000002)

    def test_rounded_float_ids_and_nanosecond_floats_are_rejected(self):
        for fields in ({'message_id': float(2**60)}, {'message_id': True},
                       {'message_id': 1, 'timestamp_ns': 1.0}, {'message_id': 1, 'timestamp_ordinal': .5}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                normalize_image_items([dict(split='x.db3', **fields)])

    def test_organized_big_endian_pointcloud_supports_padding_and_field_count(self):
        meta = dict(point_step=8, row_step=12, height=2, width=1, is_bigendian=True,
                    fields=[dict(name='vector', offset=0, datatype=7, count=2)])
        raw = b''.join(np.asarray(point, dtype='>f4').tobytes() + b'pad!' for point in ([1, 2], [3, 4]))
        np.testing.assert_array_equal(structured_pointcloud(raw, meta)['vector'], [[1, 2], [3, 4]])

    def test_short_pointcloud_buffer_fails_explicitly(self):
        with self.assertRaises(ValueError):
            structured_pointcloud(b'', dict(point_step=4, width=1, height=1, fields=[]))

    def test_camera_job_preserves_mcap_identity_and_excludes_report_from_image_count(self):
        from src.core import run_jobs
        topic = '/aft/camera/image_raw/compressed'
        frame = pd.DataFrame({'directory': ['bag'], 'split': ['same.mcap'], 'topic': [topic],
                              'timestamp_ns': pd.array([1700000000000000001], dtype='Int64'),
                              'timestamp_ordinal': [1], 'message_id': pd.array([None], dtype='Int64')})
        namespace = SimpleNamespace(left=SimpleNamespace(camera=SimpleNamespace(image_raw=SimpleNamespace(
            compressed=SimpleNamespace(index=frame)))))
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, 'w') as output:
            output.writestr('image.png', b'image')
            output.writestr('export_report.json', b'{"complete":true}')
        client = Mock()
        client.get_camera_index.return_value = frame
        client.fetch_images_bundle.return_value = archive.getvalue()
        with tempfile.TemporaryDirectory() as directory:
            cfg = {'paths': {'cache_dir': str(Path(directory) / 'cache'), 'rosbag_dir': 'bag'},
                   'time_window': {'start_utc': 'start', 'stop_utc': 'stop'}, 'camera': {'topics': [topic]}}
            with patch.object(run_jobs.topic_utils, 'get_topics_for_bag_from_metadata', return_value=[topic]):
                result = run_jobs.download_camera_images_zip(cfg, client)
            self.assertEqual(result.artifacts['file_count'], 1)
            client.get_camera_index.assert_called_once_with('start','stop',[topic])
            refs = client.fetch_images_bundle.call_args.kwargs['items']
            self.assertEqual(refs, [dict(directory='bag', split='same.mcap', topic=topic,
                                        timestamp_ns=1700000000000000001, timestamp_ordinal=1)])

    def test_selected_camera_exports_keep_multiple_topics_and_report_missing_ones(self):
        from src.core import run_jobs
        topics=['/aft/camera/image_raw/compressed','/right/camera/image_raw/compressed','/empty/image']
        def index(_start,_stop,selected):
            if selected==[topics[-1]]:return pd.DataFrame()
            return pd.DataFrame([dict(directory='bag',split='part.mcap',topic=selected[0],
                                      timestamp_ns=1700000000000000001,timestamp_ordinal=0)])
        archive=io.BytesIO()
        with zipfile.ZipFile(archive,'w') as output:
            output.writestr('image.png',b'image')
            output.writestr('export_report.json','{"complete":true}')
        client=Mock(get_camera_index=Mock(side_effect=index),fetch_images_bundle=Mock(return_value=archive.getvalue()))
        with tempfile.TemporaryDirectory() as directory:
            cfg=dict(paths=dict(cache_dir=str(Path(directory)/'cache'),rosbag_dir='bag'),
                     time_window=dict(start_utc='start',stop_utc='stop'),camera=dict(topics=topics))
            with patch.object(run_jobs.topic_utils,'get_topics_for_bag_from_metadata',return_value=topics):
                result=run_jobs.download_camera_images_zip(cfg,client)
            self.assertTrue(result.partial)
            self.assertEqual(result.quality['topics_without_frames'],topics[-1:])
            self.assertEqual([item['topic'] for item in result.artifacts['bundles']],topics[:2])
            self.assertEqual(client.fetch_images_bundle.call_count,2)
            client.get_camera_index.side_effect=None
            client.get_camera_index.return_value=pd.DataFrame([dict(directory='another-bag',split='part.mcap',
                topic=topics[0],timestamp_ns=1700000000000000001,timestamp_ordinal=0)])
            client.fetch_images_bundle.reset_mock()
            with patch.object(run_jobs.topic_utils,'get_topics_for_bag_from_metadata',return_value=topics),self.assertRaises(ValueError):
                run_jobs.download_camera_images_zip(cfg,client)
            client.fetch_images_bundle.assert_not_called()
