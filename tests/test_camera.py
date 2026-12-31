"""Offline camera selection, wire identity, raw pixels and bounded reader tests."""
from contextlib import contextmanager
from copy import deepcopy
import io
import json
from pathlib import Path
from queue import Empty
import tempfile
from threading import Event
import unittest
from unittest.mock import Mock

import cv2
import numpy as np
import pandas as pd

from src.core.camera_context import camera_options, camera_reference, camera_index, validate_camera_selection
from src.core.camera_frames import decode_camera_bundle
from src.core.camera_stream import CameraFrameReader
from src.core.pipeline_result import OperationError
from src.core.rosbag_backend_client import RosbagBackendClient
from test_rosbag_backend_client import response, zip_bytes

STAMP = 1788947553698727040


def reference(topic='/custom/camera', stamp=STAMP, **changes):
    return dict(directory='/bags/run', split='run_0.mcap', topic=topic,
                timestamp_ns=stamp, timestamp_ordinal=0, **changes)


def bundle(ref, payload=None, filename='frame.png', **changes):
    if payload is None:
        ok, image = cv2.imencode('.png', np.array([[[0, 0, 255]]], dtype=np.uint8))
        assert ok
        payload = image.tobytes()
    record = {key: ref[key] for key in ('directory', 'split', 'message_id', 'timestamp_ns', 'timestamp_ordinal') if key in ref}
    record.update(file=filename, **changes)
    return zip_bytes({filename: payload, 'export_report.json': json.dumps(dict(complete=True, images=[record])).encode()})


def npz_image(data, **meta):
    out = io.BytesIO()
    np.savez(out, data=np.frombuffer(data, dtype=np.uint8), **meta)
    return out.getvalue()


class CameraContractTests(unittest.TestCase):
    def test_options_require_explicit_topics_and_validate_mode_and_rate(self):
        self.assertEqual(camera_options({})['mode'], 'first_frame')
        for value in ({}, {'topics': []}, {'topics': ['/a', '/a']}, {'topics': ['relative']},
                      {'topics': ['/a'], 'mode': 'live'}, {'topics': ['/a'], 'max_fps': True},
                      {'topics': ['/a'], 'max_fps': 0}, {'topics': ['/a'], 'max_fps': float('nan')},
                      {'topics': ['/a'], 'max_fps': 10**1000},
                      {'topics': ['/a'], 'page_max_frames': 0}, {'topics': ['/a'], 'page_max_frames': 513},
                      {'topics': ['/a'], 'page_max_bytes': 4095}, {'topics': ['/a'], 'page_max_bytes': True},
                      {'topics': [f'/cam/{i}' for i in range(17)]}):
            with self.subTest(value=value), self.assertRaises(OperationError):
                camera_options({'camera': value}, require_topics=True)

    def test_selection_uses_image_types_of_current_bag(self):
        metadata = {'/bags/run': dict(topics_with_message_count=[dict(topic_metadata=dict(name='/arbitrary', type='sensor_msgs/msg/Image'))])}
        self.assertEqual(validate_camera_selection(['/arbitrary'], metadata, '/bags/run'), {'/arbitrary': 'sensor_msgs/msg/Image'})
        with self.assertRaises(OperationError):
            validate_camera_selection(['/arbitrary'], metadata, '/bags/other')

    def test_reference_rejects_rounded_ns_wrong_bag_and_missing_mcap_ordinal(self):
        self.assertEqual(camera_reference(reference())['timestamp_ns'], STAMP)
        for changes in (dict(timestamp_ns=float(STAMP)), dict(directory='/bags/other'),
                        dict(timestamp_ordinal=None), dict(split='../other.mcap')):
            with self.subTest(changes=changes), self.assertRaises(OperationError):
                camera_reference(dict(reference(), **changes), bag_directory='/bags/run')

    def test_index_preserves_large_db3_ids_mcap_ordinals_and_nanoseconds(self):
        rows = [dict(reference(stamp=STAMP+1), split='run_0.db3', message_id=2**60+3),
                dict(reference(), message_id=None, timestamp_ordinal=1),
                dict(reference(), message_id=None, timestamp_ordinal=0)]
        frame = pd.DataFrame(rows)
        frame['message_id'] = pd.array([row['message_id'] for row in rows], dtype='Int64')
        result = camera_index(zip_bytes({'i.parquet': frame.to_parquet()}), ['/custom/camera'], '/bags/run')
        self.assertEqual(result.timestamp_ns.tolist(), [STAMP, STAMP, STAMP+1])
        self.assertEqual(result.timestamp_ordinal.iloc[:2].tolist(), [0, 1])
        self.assertEqual(result.message_id.iloc[-1], 2**60+3)
        for row in result.to_dict('records'):
            camera_reference(row, bag_directory='/bags/run')
        with self.assertRaises(OperationError):
            camera_index(zip_bytes({'i.parquet': frame.to_parquet()}), ['/other'], '/bags/run')

    def test_decoder_skips_json_report_and_matches_reference_before_pixels(self):
        ref = reference()
        np.testing.assert_array_equal(decode_camera_bundle(bundle(ref), ref), [[[255, 0, 0]]])
        with self.assertRaises(OperationError) as caught:
            decode_camera_bundle(bundle(ref, timestamp_ns=STAMP+1), ref)
        self.assertEqual(caught.exception.code, 'missing_identity')
        for payload in (b'bad zip', zip_bytes({'export_report.json': b'{}'}), bundle(ref, b'bad image')):
            with self.assertRaises(OperationError):
                decode_camera_bundle(payload, ref)
        with self.assertRaises(OperationError) as caught:
            decode_camera_bundle(bundle(ref, b'unsupported compression', 'frame.bin'), ref)
        self.assertEqual(caught.exception.code, 'unsupported_encoding')

    def test_raw_bgr_padding_mono16_endianness_and_bad_layouts(self):
        ref = reference()
        payload = npz_image(bytes([0, 0, 255, 99, 99]), width=1, height=1, step=5, encoding='bgr8', is_bigendian=0)
        np.testing.assert_array_equal(decode_camera_bundle(bundle(ref, payload, 'frame.npz'), ref), [[[255, 0, 0]]])
        payload = npz_image(b'\x12\x34', width=1, height=1, step=2, encoding='mono16', is_bigendian=1)
        np.testing.assert_array_equal(decode_camera_bundle(bundle(ref, payload, 'frame.npz'), ref), [[18]])
        mosaic = np.tile(np.array([[255, 0], [0, 0]], dtype=np.uint8), (2, 2))
        payload = npz_image(mosaic.tobytes(), width=4, height=4, step=4, encoding='bayer_rggb8', is_bigendian=0)
        pixels = decode_camera_bundle(bundle(ref, payload, 'frame.npz'), ref)
        np.testing.assert_array_equal(pixels[2, 2], [255, 0, 0])
        for encoding, step in [('32FC1', 3), ('rgb8', 2)]:
            payload = npz_image(b'abc', width=1, height=1, step=step, encoding=encoding, is_bigendian=0)
            with self.assertRaises(OperationError):
                decode_camera_bundle(bundle(ref, payload, 'frame.npz'), ref)

    def test_http_index_is_bag_scoped_and_exact_frame_request_is_decoded(self):
        with tempfile.TemporaryDirectory() as folder:
            cfg = dict(backend=dict(base_url='http://offline.invalid'), paths=dict(cache_dir=folder, rosbag_dir='/bags/run'))
            with RosbagBackendClient(cfg) as client:
                frame = pd.DataFrame([reference()])
                client.session.request = Mock(side_effect=[response(zip_bytes({'i.parquet': frame.to_parquet()})), response(bundle(reference()))])
                index = client.get_camera_index('start', 'end', ['/custom/camera'])
                params = client.session.request.call_args.kwargs['params']
                self.assertEqual(params['bag_directory'], '/bags/run')
                self.assertEqual(params['unit'], 'ns')
                pixels = client.get_camera_frame(index.iloc[0].to_dict())
                sent = client.session.request.call_args.kwargs['json']['items'][0]
                self.assertEqual(sent['timestamp_ns'], STAMP)
                self.assertEqual(sent['directory'], '/bags/run')
                np.testing.assert_array_equal(pixels, [[[255, 0, 0]]])
                with client.camera_reader() as other:
                    self.assertIsNot(other.session, client.session)
                    self.assertEqual(other.BASE_URL, client.BASE_URL)


class CameraReaderTests(unittest.TestCase):
    def test_worker_reads_in_order_and_closes_its_own_client(self):
        from camera_page_fixtures import selection, ref, page
        refs = [ref(stamp=STAMP+i) for i in range(3)]
        request = selection()
        fake = Mock(get_camera_page=Mock(side_effect=lambda q: page(q, refs[:2], complete=False, cursor='next')
                     if not q.get('cursor') else page(q, refs[2:])))
        closed = Event()
        @contextmanager
        def factory():
            try:
                yield fake
            finally:
                closed.set()
        reader = CameraFrameReader(factory, request)
        reader.start()
        try:
            self.assertEqual(reader.events.get(timeout=2)[0], 'page')
            for ref in refs[:2]:
                event = reader.events.get(timeout=2)
                self.assertEqual(event[0:2], ('frame', ref))
            self.assertEqual(reader.events.get(timeout=2)[0], 'page')
            self.assertEqual(reader.events.get(timeout=2)[0:2], ('frame', refs[2]))
            self.assertEqual(reader.events.get(timeout=2)[0], 'done')
        finally:
            reader.close()
        self.assertTrue(closed.wait(1))
        self.assertNotIn('cursor', fake.get_camera_page.call_args_list[0].args[0])
        self.assertEqual(fake.get_camera_page.call_args_list[1].args[0]['cursor'], 'next')

    def test_close_during_request_does_not_start_next_request_or_block(self):
        import time
        from camera_page_fixtures import selection, ref, page
        started, release, closed = Event(), Event(), Event()
        fake = Mock()
        def fetch(request):
            started.set()
            release.wait(2)
            return page(request, [ref()], complete=False, cursor='next')
        fake.get_camera_page.side_effect = fetch
        @contextmanager
        def factory():
            try:
                yield fake
            finally:
                closed.set()
        reader = CameraFrameReader(factory, selection())
        reader.start()
        try:
            self.assertTrue(started.wait(1))
            start = time.monotonic()
            self.assertTrue(reader.close())
            self.assertLess(time.monotonic()-start, .5)
        finally:
            release.set()
        self.assertTrue(closed.wait(1))
        fake.get_camera_page.assert_called_once()

    def test_transport_errors_are_delivered_without_silent_skips(self):
        from camera_page_fixtures import selection
        @contextmanager
        def factory():
            yield Mock(get_camera_page=Mock(side_effect=OperationError('camera_busy', 'API busy')))
        reader = CameraFrameReader(factory, selection())
        reader.start()
        try:
            kind, exc, _ = reader.events.get(timeout=2)
            self.assertEqual(kind, 'error')
            self.assertEqual(exc.code, 'camera_busy')
        finally:
            reader.close()

    def test_decode_failure_discards_prefetch_without_delivering_more_pixels(self):
        from camera_page_fixtures import selection, ref, page
        request = selection()
        first = page(request, [ref()], complete=False, cursor='prefetch-next')
        first.decode = Mock(side_effect=OperationError('invalid_data', 'Bad pixels'))
        second = page(dict(request, cursor='prefetch-next'), [ref(stamp=ref()['timestamp_ns']+1)])
        second.decode = Mock(side_effect=AssertionError('Queued pixels must be discarded'))
        fake = Mock(get_camera_page=Mock(side_effect=[first, second]))
        @contextmanager
        def factory():
            yield fake
        reader = CameraFrameReader(factory, request)
        reader.start()
        try:
            self.assertEqual(reader.events.get(timeout=2)[0], 'page')
            kind, error, _ = reader.events.get(timeout=2)
            self.assertEqual(kind, 'error')
            self.assertEqual(error.code, 'invalid_data')
        finally:
            reader.close()
        self.assertLessEqual(fake.get_camera_page.call_count, 2)
        first.decode.assert_called_once()
        second.decode.assert_not_called()
