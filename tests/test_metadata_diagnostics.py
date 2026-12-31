import datetime
import importlib.util
import logging
from pathlib import Path
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("metadata_diagnostics", Path(__file__).resolve().parents[1] / "src/core/metadata_diagnostics.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class MetadataDiagnosticsTests(unittest.TestCase):
    logger = logging.getLogger("metadata-test")

    def test_iso_ranges_and_empty_postprocessed_data(self):
        ranges = {"bag": ["2026-10-01T10:00:00+00:00", "2026-10-01T11:00:00+00:00"]}
        self.assertEqual(module.validate_time_ranges(ranges, "original", self.logger), {datetime.date(2026, 10, 1)})
        self.assertEqual(module.validate_time_ranges({}, "postprocessed", self.logger), set())

    def test_nanosecond_metadata_keeps_the_recorded_calendar_day(self):
        class Python310Datetime(datetime.datetime):
            @classmethod
            def fromisoformat(cls, value):
                if '.698727040' in value:
                    raise ValueError('Invalid isoformat string: ' + repr(value))
                return super().fromisoformat(value)

        ranges = {'bag': ['2026-09-09T00:52:33.698727040+02:00',
                          '2026-09-09T00:52:35.698727040+02:00']}
        with patch.object(datetime, 'datetime', Python310Datetime):
            self.assertEqual(module.validate_time_ranges(ranges, 'original', self.logger),
                             {datetime.date(2026, 9, 9)})

    def test_mixed_ranges_log_exact_mcap_bag_and_types(self):
        ranges = {"yaml-bag": ["2026-10-01T10:00:00Z", "2026-10-01T11:00:00Z"],
                  "/data/bagfiles/2026-09-23_11-46-51/rosbag": [1790156817396658629, 1790157691949715026]}
        with self.assertLogs(self.logger, level="INFO") as logs:
            with self.assertRaisesRegex(ValueError, "first bag=/data/bagfiles"):
                module.validate_time_ranges(ranges, "original", self.logger)
        output = "\n".join(logs.output)
        self.assertIn("1790156817396658629", output)
        self.assertIn("'int', 'int'", output)
        self.assertIn("valid=1 invalid=1", output)

    def test_malformed_shapes_and_dates(self):
        for ranges in ([], {"bad": 42}, {"bad": ["invalid", "date"]}, {"bad": ["one"]}):
            with self.assertLogs(self.logger, level="ERROR"):
                with self.assertRaises(ValueError):
                    module.validate_time_ranges(ranges, "postprocessed", self.logger)


if __name__ == "__main__":
    unittest.main()
