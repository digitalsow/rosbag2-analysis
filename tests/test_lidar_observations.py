"""Viewer diagnostics without a GUI, ROS or a running API."""
import unittest
from itertools import combinations

from src.core.lidar_observations import SensorObservation, recording_time, topic_color, topic_colors
from src.core.pipeline_result import OperationError


class LidarObservationTests(unittest.TestCase):
    def test_time_is_utc_and_retains_adjacent_nanoseconds(self):
        stamp = 1778578956026448451
        self.assertEqual(recording_time(stamp), '2026-05-12 09:42:36.026448451Z')
        self.assertEqual(recording_time(stamp+1), '2026-05-12 09:42:36.026448452Z')
        for invalid in (float(stamp), True, '1778578956026448451', 10**30):
            with self.subTest(timestamp=invalid), self.assertRaises(OperationError):
                recording_time(invalid)

    def test_colors_are_bound_to_topics_not_selection_order_or_sensor_count(self):
        topics = ['/lidar_left/points_raw', '/lidar_right/points_raw', '/lidar_front/points_raw']
        forward = {topic: topic_color(topic) for topic in topics}
        reverse = {topic: topic_color(topic) for topic in reversed(topics)}
        self.assertEqual(forward, reverse)
        self.assertEqual(len(set(forward.values())), len(topics))
        for rgb in forward.values():
            self.assertTrue(all(0 <= value <= 1 for value in rgb))

    def test_absent_pending_empty_and_nonfinite_are_distinct(self):
        absent = SensorObservation('/lidar/a', 0)
        pending = SensorObservation('/lidar/b', 8)
        empty = pending.received(1, 0, 0)
        filtered = pending.received(2, 10, 6)
        self.assertIn('unbekannt (keine Indexeinträge', absent.text)
        self.assertIn('unbekannt (noch kein Frame)', pending.text)
        self.assertIn('Punkte: 0 (leer)', empty.text)
        self.assertIn('1970-01-01 00:00:00.000000001Z', empty.text)
        self.assertIn('Punkte: 10 (6 endliche XYZ sichtbar)', filtered.text)
        self.assertIsNone(pending.timestamp_ns)  # Other topics/previous states stay untouched.

    def test_five_sensor_colors_have_large_pairwise_separation(self):
        topics = [f'/lidar_{name}/points_raw' for name in ('aft', 'front', 'left', 'long_range_left', 'right')]
        colors = topic_colors(topics)
        for a, b in combinations(colors.values(), 2):
            # Catch the screenshot's near-identical greens/purples. The five
            # categorical colors differ strongly in RGB, beyond mere inequality.
            self.assertGreater(sum((x-y)**2 for x, y in zip(a, b)), 0.5)
        for topic in topics:
            self.assertEqual(colors[topic], topic_colors([topic])[topic])
        self.assertEqual(colors, topic_colors(reversed(topics)))

    def test_unknown_topics_receive_distinct_colors_and_keep_them_in_status_updates(self):
        # Deliberately find collisions in the small preferred-color palette.
        topics = [f'/custom_scanner_{i}/cloud' for i in range(20)]
        self.assertLess(len({topic_color(topic) for topic in topics}), len(topics))
        colors = topic_colors(topics)
        self.assertEqual(len(set(colors.values())), len(topics))
        self.assertEqual(colors, topic_colors(reversed(topics)))
        for topic, color in colors.items():
            status = SensorObservation(topic, 1, rgb=color).received(1, 0, 0)
            self.assertEqual(status.color, color)
            self.assertTrue(all(0 <= channel <= 1 for channel in color))
