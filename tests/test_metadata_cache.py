"""Snapshot publication failures never replace the last complete generation."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from src.core import metadata_cache as cache
from src.core.pipeline_result import OperationError
from src.core.rosbag_backend_client import RosbagBackendClient, RosbagApiError


class MetadataCacheTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def sections(self, value):
        return {name: {'version': value} for name in cache.NAMES}

    def test_publication_is_one_pointer_and_readers_keep_their_generation(self):
        first = cache.publish_snapshot(self.root, self.sections(1), 'http://offline.invalid')
        reader = cache.read_snapshot(self.root)
        second = cache.publish_snapshot(self.root, self.sections(2), 'http://offline.invalid')
        self.assertNotEqual(first.generation, second.generation)
        for name in cache.NAMES:
            self.assertEqual(json.loads(reader.path(name).read_text())['version'], 1)
            self.assertEqual(json.loads(cache.resolve_metadata_path(self.root/name).read_text())['version'], 2)

    def test_concurrent_publications_never_mix_sections(self):
        with ThreadPoolExecutor(max_workers=3) as workers:
            snapshots = list(workers.map(lambda number: cache.publish_snapshot(self.root, self.sections(number),
                                        'http://offline.invalid'), range(6)))
        current = cache.read_snapshot(self.root)
        self.assertIn(current.generation, [s.generation for s in snapshots])
        self.assertEqual(len({json.loads(current.path(name).read_text())['version'] for name in cache.NAMES}), 1)

    def test_failed_section_write_and_failed_pointer_swap_keep_previous_snapshot(self):
        old = cache.publish_snapshot(self.root, self.sections(1), 'http://offline.invalid')
        before = (self.root/cache.POINTER).read_bytes()
        original = cache._json_file
        def fail_section(path, value):
            if path.name == cache.NAMES[2]:
                raise OSError('Disk full')
            original(path, value)
        with patch.object(cache, '_json_file', side_effect=fail_section), self.assertRaises(OSError):
            cache.publish_snapshot(self.root, self.sections(2), 'http://offline.invalid')
        with patch.object(cache.os, 'replace', side_effect=PermissionError('Locked')), self.assertRaises(OSError):
            cache.publish_snapshot(self.root, self.sections(3), 'http://offline.invalid')
        self.assertEqual((self.root/cache.POINTER).read_bytes(), before)
        self.assertEqual(cache.read_snapshot(self.root).generation, old.generation)
        self.assertEqual(len(list((self.root/'metadata-snapshots').iterdir())), 1)

    def test_legacy_is_only_used_without_a_pointer_and_wrong_backend_is_rejected(self):
        (self.root/'metadata.json').write_text('{}')
        self.assertIsNone(cache.read_snapshot(self.root).generation)
        cache.publish_snapshot(self.root, self.sections(1), 'http://first.invalid')
        with self.assertRaises(OperationError):
            cache.read_snapshot(self.root, 'http://other.invalid')
        (self.root/cache.POINTER).write_text('{broken')
        with self.assertRaises(OperationError):
            cache.resolve_metadata_path(self.root/'metadata.json')

    def test_transient_windows_pointer_sharing_failure_retries_without_removing_active_file(self):
        first = cache.publish_snapshot(self.root, self.sections(1), 'http://offline.invalid')
        original, calls = cache.os.replace, []
        def sharing_once(source, target):
            calls.append(target)
            if len(calls) == 1:
                self.assertEqual(cache.read_snapshot(self.root).generation, first.generation)
                error = PermissionError('Temporary Windows sharing conflict')
                error.winerror = 32
                raise error
            return original(source, target)
        with patch.object(cache.os, 'replace', side_effect=sharing_once), patch.object(cache, 'sleep') as pause:
            second = cache.publish_snapshot(self.root, self.sections(2), 'http://offline.invalid')
        self.assertEqual(len(calls), 2)
        pause.assert_called_once_with(.01)
        self.assertEqual(cache.read_snapshot(self.root).generation, second.generation)

    def test_invalid_refresh_archives_diagnosis_and_preserves_all_valid_sections(self):
        cfg = dict(backend=dict(base_url='http://offline.invalid'), paths=dict(cache_dir=str(self.root)))
        valid = [{'bag': {}}, {'bag': ['2026-11-16T00:00:00Z', '2026-11-16T00:00:01Z']}, {}, {}]
        with RosbagBackendClient(cfg) as client:
            client.fetch_metadata = Mock(return_value=valid)
            client.load_or_fetch_time_ranges()
            generation = client.metadata_snapshot.generation
            pointer = (self.root/cache.POINTER).read_bytes()
            client.fetch_metadata.return_value = [{'bad': {}}, {'bad': ['broken', 'broken']}, {}, {}]
            with self.assertRaises(RosbagApiError):
                client.load_or_fetch_time_ranges()
            self.assertEqual(client.metadata_snapshot.generation, generation)
            self.assertEqual((self.root/cache.POINTER).read_bytes(), pointer)
            self.assertTrue((self.root/'metadata-rejected.json').is_file())

    def test_pointer_cannot_escape_and_missing_generation_is_not_legacy(self):
        for generation in ('../outside', 'a'*32):
            (self.root/cache.POINTER).write_text(json.dumps(dict(schema_version=1, generation=generation, backend='x')))
            with self.subTest(generation=generation), self.assertRaises(OperationError):
                cache.read_snapshot(self.root)

    def test_inconsistent_bag_sets_and_reversed_nanosecond_windows_do_not_publish(self):
        cfg = dict(backend=dict(base_url='http://offline.invalid'), paths=dict(cache_dir=str(self.root)))
        first = '2026-11-16T00:00:00.000000002Z'
        last = '2026-11-16T00:00:00.000000001Z'
        for invalid in ([{'bag': {}}, {}, {}, {}],
                        [{'bag': {}}, {'bag': [first, last]}, {}, {}],
                        [{'bag': {}}, {'bag': ['2026-11-16T00:00:00', '2026-11-16T00:00:01']}, {}, {}]):
            with self.subTest(sections=invalid), RosbagBackendClient(cfg) as client:
                client.fetch_metadata = Mock(return_value=invalid)
                with self.assertRaises(RosbagApiError):
                    client.load_or_fetch_time_ranges()
                self.assertFalse((self.root/cache.POINTER).exists())
