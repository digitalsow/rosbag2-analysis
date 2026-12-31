"""Camera page transport/manifest/cursor regressions against API schema 1.0."""
from copy import deepcopy
import io
import json
import tempfile
import unittest
from unittest.mock import Mock

import numpy as np

from camera_page_fixtures import STAMP, selection, ref, manifest_and_files, zip_page, page
from src.core.camera_pages import parse_camera_page, CameraPageSequence
from src.core.pipeline_result import OperationError
from src.core.rosbag_backend_client import RosbagBackendClient, RosbagApiError
from test_rosbag_backend_client import response


class CameraPageTests(unittest.TestCase):
    def test_decimal_strings_preserve_adjacent_ns_and_large_db3_ids(self):
        request = selection()
        p = page(request, [ref(stamp=STAMP, split='run_0.db3', mid=2**60+3),
                           ref(stamp=STAMP+1, split='run_0.db3', mid=2**60+4)], splits=['run_0.db3'])
        self.assertEqual([f['reference']['timestamp_ns'] for f in p.frames], [STAMP, STAMP+1])
        self.assertEqual(p.frames[0]['reference']['message_id'], 2**60+3)
        self.assertIsInstance(p.manifest['frames'][0]['reference']['message_id'], str)
        np.testing.assert_array_equal(p.decode(p.frames[0]), np.zeros((2, 3, 3)))

    def test_bad_schema_selection_counts_cursor_and_archive_members_fail(self):
        request = selection()
        m, files = manifest_and_files(request, [ref()])
        mutations = [lambda x: x.update(schema_version='2.0'), lambda x: x.update(page_complete=False),
            lambda x: x.update(returned_frames=0), lambda x: x.update(payload_bytes=1),
            lambda x: x.update(next_cursor='unexpected'), lambda x: x['selection'].update(topics=['/foreign']),
            lambda x: x['selection'].update(start_utc='2026-09-09T09:52:33Z'),
            lambda x: x['selection'].update(start_utc='invalid date'),
            lambda x: x['source'].update(bag_directory='/bags/other'),
            lambda x: x['frames'][0].update(recording_timestamp_ns=float(STAMP)),
            lambda x: x['frames'][0]['reference'].update(timestamp_ns=STAMP),
            lambda x: x['frames'][0]['reference'].update(timestamp_ordinal=True),
            lambda x: x['frames'][0].update(file='../image.png'),
            lambda x: x['frames'][0]['metadata'].update(format='jpeg'),
            lambda x: x['frames'][0]['reference'].update(message_id='1')]
        for mutate in mutations:
            invalid = deepcopy(m)
            mutate(invalid)
            with self.subTest(mutate=mutate), self.assertRaises(OperationError):
                parse_camera_page(zip_page(invalid, files), request)
        with self.assertRaises(OperationError):
            parse_camera_page(zip_page(m, dict(files, unexpected=b'unknown')), request)
        with self.assertRaises(OperationError):
            parse_camera_page(zip_page(m, {}), request)
        with self.assertRaises(OperationError):
            parse_camera_page(zip_page(m, files)[:-30], request)

    def test_nonfinal_empty_page_and_cursor_loop_fail(self):
        request = selection()
        with self.assertRaises(OperationError):
            page(request, [], complete=False, cursor='next')
        request['cursor'] = 'opaque'
        with self.assertRaises(OperationError):
            page(request, [ref()], complete=False, cursor='opaque')

    def test_source_and_physical_order_are_checked_across_pages(self):
        request = selection()
        first = page(request, [ref(ordinal=0)], complete=False, cursor='opaque')
        sequence = CameraPageSequence()
        state = sequence.check(first)
        self.assertIsNone(sequence.source)  # validate does not commit early
        sequence.commit(first, state)
        after = page(dict(request, cursor='opaque'), [ref(ordinal=1)])
        sequence.check(after)
        for invalid in (first, page(request, [ref(stamp=STAMP-0)])):
            with self.assertRaises(OperationError):
                sequence.check(invalid)
        after.manifest['source']['signature'] = 'b'*64
        with self.assertRaises(OperationError):
            sequence.check(after)

    def test_split_rank_precedes_topic_name_and_natural_order_is_retained(self):
        request = selection(['/a', '/z'])
        p = page(request, [ref('/z', split='run_2.mcap'), ref('/a', split='run_10.mcap')],
                 splits=['run_2.mcap', 'run_10.mcap'])
        CameraPageSequence().check(p)
        p.frames.reverse()
        with self.assertRaises(OperationError):
            CameraPageSequence().check(p)

    def test_first_frame_is_unique_per_topic_across_pages(self):
        request = selection(mode='first_frame')
        sequence = CameraPageSequence()
        first = page(request, [ref()], complete=False, cursor='next')
        sequence.commit(first, sequence.check(first))
        with self.assertRaises(OperationError):
            sequence.check(page(request, [ref(stamp=STAMP+1)]))

    def test_empty_complete_selection_and_topic_coverage(self):
        request = selection(['/empty'])
        empty = page(request, [], missing=['/empty'])
        CameraPageSequence().check(empty)
        with self.assertRaises(OperationError):
            CameraPageSequence().check(page(request, []))

    def test_decoded_pixels_must_match_manifest_dimensions(self):
        p = page(selection(), [ref()])
        p.frames[0]['metadata']['width'] = 4
        with self.assertRaisesRegex(OperationError, 'dimensions'):
            p.decode(p.frames[0])

    def test_raw_page_retains_uppercase_encoding_stride_and_big_endian_bytes(self):
        request = selection()
        m, files = manifest_and_files(request, [ref()])
        buffer = io.BytesIO()
        np.savez(buffer, data=np.frombuffer(b'\x12\x34\xff\xff00', dtype=np.uint8),
                 width=2, height=1, step=6, encoding='16UC1', is_bigendian=1)
        payload = buffer.getvalue()
        frame = m['frames'][0]
        frame.update(file='frames/0000000000000001.npz', ros_type='sensor_msgs/msg/Image', bytes=len(payload))
        frame['metadata'].update(format='raw_npz', media_type='application/x-npz', compressed_format=None,
                                 encoding='16UC1', width=2, height=1, step=6, is_bigendian=True)
        m['payload_bytes'] = len(payload)
        p = parse_camera_page(zip_page(m, {frame['file']: payload}), request)
        np.testing.assert_array_equal(p.decode(p.frames[0]), [[18, 255]])


class CameraPageHttpTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.client = RosbagBackendClient(dict(backend=dict(base_url='http://offline.invalid'),
            paths=dict(cache_dir=folder.name, rosbag_dir='/bags/run')))
        self.addCleanup(self.client.close)

    def test_json_request_and_cursor_are_unchanged_and_response_is_closed(self):
        request = dict(selection(), cursor='opaque-token')
        reply = response(zip_page(*manifest_and_files(request, [ref()])), headers={'Content-Type': 'application/zip'})
        self.client.session.request = Mock(return_value=reply)
        self.client.get_camera_page(request)
        call = self.client.session.request.call_args
        self.assertEqual(call.args[:2], ('POST', 'http://offline.invalid/camera_frames'))
        self.assertEqual(call.kwargs['json'], request)
        self.assertNotIn('params', call.kwargs)
        reply.close.assert_called_once()

    def test_unsupported_sampling_api_gives_update_hint_without_retry_or_fallback(self):
        message='Expected camera selection JSON; unknown or missing fields'
        for rate, detail, expected in ((dict(count=3,unit='min'),message,'unsupported_api'),
                                       (None,message,'invalid_request'),
                                       (dict(count=3,unit='min'),'Invalid topics','invalid_request')):
            with self.subTest(rate=rate,detail=detail):
                request=selection(**({'source_rate':rate} if rate is not None else {}))
                reply=response(json.dumps(dict(code='invalid_request',error=detail)).encode(),status=400)
                self.client.session.request=Mock(return_value=reply)
                with self.assertRaises(RosbagApiError) as caught:
                    self.client.get_camera_page(request)
                self.assertEqual(caught.exception.code,expected)
                self.assertEqual(caught.exception.status_code,400)
                if expected=='unsupported_api':
                    self.assertIn('API-Prozess neu starten',str(caught.exception))
                self.client.session.request.assert_called_once()
                self.assertEqual(self.client.session.request.call_args.kwargs['json'],request)
                reply.close.assert_called_once()

    def test_api_errors_keep_code_status_and_retry_after_without_retries(self):
        for status, code in ((409, 'camera_source_changed'), (409, 'camera_cursor_expired'),
                             (415, 'camera_compression_unsupported'), (413, 'camera_frame_too_large'),
                             (429, 'camera_busy'), (404, 'camera_topic_not_found')):
            reply = response(json.dumps(dict(error='diagnosis', code=code)).encode(), status,
                             headers={'Retry-After': '1'})
            self.client.session.request = Mock(return_value=reply)
            with self.subTest(code=code), self.assertRaises(RosbagApiError) as caught:
                self.client.get_camera_page(selection())
            self.assertEqual(caught.exception.code, code)
            self.assertEqual(caught.exception.status_code, status)
            self.assertEqual(caught.exception.retry_after, '1')
            self.client.session.request.assert_called_once()
            reply.close.assert_called_once()

    def test_oversized_download_and_malformed_zip_close_the_response(self):
        for body in (b'x'*5000, b'not a ZIP'):
            request = dict(selection(), max_bytes=4096)
            reply = response(body)
            self.client.session.request = Mock(return_value=reply)
            with self.assertRaises(OperationError):
                self.client.get_camera_page(request)
            reply.close.assert_called_once()
