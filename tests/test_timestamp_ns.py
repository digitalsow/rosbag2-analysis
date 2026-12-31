"""Exact ISO bounds on the Python 3.10 baseline, also when tested with newer Python."""
from datetime import datetime
import re
import unittest
from unittest.mock import patch

from src.core.configuration import ConfigError, _timestamp_ns


class Python310Datetime(datetime):
    @classmethod
    def fromisoformat(cls, value):
        fraction = re.search(r'\.(\d+)', value)
        if fraction and len(fraction[1]) not in (3, 6):
            raise ValueError('Invalid isoformat string: ' + repr(value))
        return super().fromisoformat(value)


class TimestampTests(unittest.TestCase):
    def test_all_supported_precisions_offsets_and_epoch_signs_remain_exact(self):
        for second, base in (('1970-01-01T00:00:00', 0), ('1969-12-31T23:59:59', -10**9)):
            for digits in range(10):
                fraction = '123456789'[:digits]
                suffix = '.' + fraction if digits else ''
                expected = base + int(fraction.ljust(9, '0'))
                with self.subTest(second=second, digits=digits), patch('src.core.configuration.datetime', Python310Datetime):
                    self.assertEqual(_timestamp_ns(second + suffix + 'Z', 'time'), expected)
        for offset in ('2026-09-09T09:52:33.698727040Z',
                       '2026-09-09T11:52:33.698727040+02:00',
                       '2026-09-09T04:22:33.698727040-05:30'):
            with self.subTest(offset=offset), patch('src.core.configuration.datetime', Python310Datetime):
                self.assertEqual(_timestamp_ns(offset, 'time'), 1788947553698727040)

    def test_invalid_calendar_timezone_precision_and_missing_zone_are_rejected(self):
        for value in ('2026-02-30T00:00:00.000000001Z', '2026-01-01T25:00:00Z',
                      '2026-01-01T00:00:00+24:00', '2026-01-01T00:00:00.1234567890Z',
                      '2026-01-01T00:00:00.000000001', 'invalid'):
            with self.subTest(value=value), self.assertRaises(ConfigError):
                _timestamp_ns(value, 'time')
