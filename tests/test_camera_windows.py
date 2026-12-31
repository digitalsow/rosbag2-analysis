"""Long recordings: exact time partitions, local cursors and global identity."""
from contextlib import contextmanager
from threading import Event
import unittest
from unittest.mock import Mock

from camera_page_fixtures import STAMP, selection, ref, page
from src.core.camera_context import camera_options, camera_request
from src.core.camera_pages import validate_request
from src.core.camera_stream import CameraFrameReader
from src.core.camera_windows import recording_windows, window_request
from src.core.pipeline_result import OperationError
from src.core.rosbag_backend_client import RosbagApiError

SECOND = 1_000_000_000


def chunk_limit():
    return RosbagApiError("Window covers more than 65536 MCAP chunks",
                          code="camera_source_limit", status_code=413)


class CameraWindowTests(unittest.TestCase):
    def request(self, topics=('/custom/camera',), mode='stream', duration=2*SECOND):
        return window_request(selection(topics, mode), STAMP, STAMP + duration, topics)

    def read(self, request, fetch, *, window_seconds=1):
        fake = Mock(get_camera_page=Mock(side_effect=fetch))
        closed = Event()
        @contextmanager
        def factory():
            try:
                yield fake
            finally:
                closed.set()
        reader = CameraFrameReader(factory, request, window_seconds=window_seconds)
        reader.start()
        events = []
        try:
            for _ in range(100):
                event = reader.events.get(timeout=3)
                events.append(event)
                if event[0] in ('done', 'error'):
                    break
            else:
                self.fail('Unbounded camera reader events')
        finally:
            reader.close()
        self.assertTrue(closed.wait(1))
        return events, [call.args[0] for call in fake.get_camera_page.call_args_list]

    def test_default_and_validated_duration_is_not_a_wire_field(self):
        self.assertEqual(camera_options({})['window_seconds'], 30)
        for value in (0, -1, True, 1.5, 3601, '30'):
            with self.subTest(value=value), self.assertRaises(OperationError):
                camera_options({'camera': {'window_seconds': value}})
        cfg = dict(camera=dict(topics=['/custom/camera'], window_seconds=7),
                   paths=dict(rosbag_dir='/bags/run'),
                   time_window=dict(start_utc=selection()['start_utc'], stop_utc=selection()['end_utc']))
        self.assertNotIn('window_seconds', camera_request(cfg))

    def test_exact_inclusive_boundaries_with_final_single_nanosecond(self):
        request = self.request()
        self.assertEqual(list(recording_windows(request, 1)),
                         [(STAMP, STAMP+SECOND-1), (STAMP+SECOND, STAMP+2*SECOND-1),
                          (STAMP+2*SECOND, STAMP+2*SECOND)])
        for first, last in recording_windows(request, 1):
            self.assertEqual(validate_request(window_request(request, first, last, request['topics'])), (first, last))

    def test_stream_keeps_boundary_frames_ordinals_and_window_local_cursors(self):
        request = self.request()
        rows = [ref(stamp=STAMP), ref(stamp=STAMP+SECOND-1),
                ref(stamp=STAMP+SECOND, ordinal=0), ref(stamp=STAMP+SECOND, ordinal=1),
                ref(stamp=STAMP+2*SECOND)]
        def fetch(q):
            first, last = validate_request(q)
            found = [r for r in rows if first <= r['timestamp_ns'] <= last]
            return (page(q, found[1:]) if q.get('cursor') else
                    page(q, found[:1], complete=len(found) == 1,
                         cursor=None if len(found) == 1 else 'window-local'))
        events, calls = self.read(request, fetch)
        self.assertEqual(events[-1][0], 'done')
        self.assertEqual([e[1] for e in events if e[0] == 'frame'], rows)
        self.assertEqual([q.get('cursor') for q in calls], [None, 'window-local', None, 'window-local', None])
        self.assertEqual(events[-1][1]['windows_read'], 3)
        self.assertEqual(events[-1][1]['topics_without_frames'], [])
        self.assertEqual(request, self.request())  # caller selection was not mutated

    def test_first_frame_searches_late_topics_without_repeating_earlier_topics(self):
        request = self.request(('/early', '/late', '/absent'), 'first_frame')
        rows = [ref('/early'), ref('/late', STAMP+SECOND)]
        def fetch(q):
            first, last = validate_request(q)
            found = [r for r in rows if r['topic'] in q['topics'] and first <= r['timestamp_ns'] <= last]
            return page(q, found, missing=set(q['topics']) - {r['topic'] for r in found})
        events, calls = self.read(request, fetch)
        self.assertEqual([e[1] for e in events if e[0] == 'frame'], rows)
        self.assertEqual([q['topics'] for q in calls], [['/early', '/late', '/absent'], ['/late', '/absent'], ['/absent']])
        self.assertEqual(events[-1][1]['topics_without_frames'], ['/absent'])

    def test_first_frame_stops_when_all_topics_found(self):
        events, calls = self.read(self.request(mode='first_frame'), lambda q: page(q, [ref()]))
        self.assertEqual(len(calls), 1)
        self.assertEqual(events[-1][0], 'done')

    def test_empty_window_does_not_declare_topic_globally_absent(self):
        def fetch(q):
            first, last = validate_request(q)
            return page(q, [ref(stamp=first)]) if first > STAMP else page(q, [], missing=q['topics'])
        events, calls = self.read(self.request(), fetch)
        self.assertEqual(len(calls), 3)
        self.assertEqual(events[-1][1]['topics_without_frames'], [])
        self.assertEqual(sum(e[0] == 'frame' for e in events), 2)

    def test_source_change_between_windows_stops_before_displaying_new_frames(self):
        def fetch(q):
            first, last = validate_request(q)
            result = page(q, [ref(stamp=first)])
            if first > STAMP:
                result.manifest['source']['signature'] = 'b'*64
            return result
        events, calls = self.read(self.request(), fetch)
        self.assertEqual(events[-1][1].code, 'camera_source_changed')
        self.assertEqual(len(calls), 2)
        self.assertEqual(sum(e[0] == 'frame' for e in events), 1)

    def test_dense_window_is_split_once_without_overlap_or_old_cursor(self):
        request = self.request(duration=SECOND-1)
        def fetch(q):
            first, last = validate_request(q)
            if last - first >= SECOND-1:
                raise chunk_limit()
            return page(q, [ref(stamp=first), ref(stamp=last)])
        events, calls = self.read(request, fetch)
        self.assertEqual(events[-1][0], 'done')
        self.assertEqual([validate_request(q) for q in calls],
                         [(STAMP, STAMP+SECOND-1), (STAMP, STAMP+SECOND//2-1),
                          (STAMP+SECOND//2, STAMP+SECOND-1)])
        self.assertTrue(all('cursor' not in q for q in calls))
        self.assertEqual(events[-1][1]['window_splits'], 1)
        self.assertEqual(events[-1][1]['windows_read'], 2)

    def test_unrecoverable_density_is_bounded_and_preserves_original_error(self):
        error = chunk_limit()
        events, calls = self.read(self.request(), Mock(side_effect=error))
        self.assertEqual(len(calls), 9)  # initial + eight shrinking intervals
        self.assertIs(events[-1][1], error)

    def test_single_nanosecond_limit_is_not_subdivided(self):
        error = chunk_limit()
        events, calls = self.read(self.request(duration=0), Mock(side_effect=error))
        self.assertEqual(len(calls), 1)
        self.assertIs(events[-1][1], error)

    def test_other_resource_limits_and_transport_errors_are_never_retried(self):
        for code, message, status in (
                ('camera_source_limit', 'At most 32 splits per camera selection', 413),
                ('camera_source_limit', 'MCAP schema/channel declarations exceed 16 MiB', 413),
                ('camera_scan_limit', 'Read budget exceeded', 413),
                ('camera_busy', 'Busy', 429),
                ('camera_deadline_exceeded', 'Timeout', 504)):
            error = RosbagApiError(message, code=code, status_code=status)
            with self.subTest(code=code, message=message):
                events, calls = self.read(self.request(), Mock(side_effect=error))
                self.assertEqual(len(calls), 1)
                self.assertIs(events[-1][1], error)

    def test_cursor_failure_never_restarts_a_partially_displayed_window(self):
        error = chunk_limit()
        def fetch(q):
            if q.get('cursor'):
                raise error
            return page(q, [ref()], complete=False, cursor='next')
        events, calls = self.read(self.request(), fetch)
        self.assertEqual(len(calls), 2)
        self.assertEqual(sum(e[0] == 'frame' for e in events), 1)
        self.assertIs(events[-1][1], error)
