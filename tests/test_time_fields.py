"""UTC form formatting preserves exact bounds and validates before saving."""
import unittest

from src.core.configuration import _timestamp_ns
from src.core.pipeline_result import OperationError
from src.user_interface.time_fields import display_utc, config_window, duration_text


class TimeFieldTests(unittest.TestCase):
    def test_nine_digits_survive_display_edit_and_yaml_round_trip(self):
        iso = '2026-09-09T09:52:33.696711362+00:00'
        shown = display_utc(iso)
        self.assertEqual(shown, '09.09.2026 09:52:33.696711362')
        self.assertEqual(config_window(shown, shown), (iso, iso))
        first, last = config_window(shown, '09.09.2026 09:52:33.696711363')
        self.assertEqual(_timestamp_ns(last, 'end') - _timestamp_ns(first, 'start'), 1)
        self.assertEqual(duration_text(shown, display_utc(last)), '0 h 00 min 00.000000001 s')

    def test_offset_iso_input_becomes_utc_and_trailing_zeros_are_only_formatting(self):
        self.assertEqual(display_utc('2026-09-09T11:52:33.120000000+02:00'), '09.09.2026 09:52:33.12')
        first, last = config_window('2026-09-09T11:52:33.120000000+02:00', '09.09.2026 09:52:34')
        self.assertEqual(first, '2026-09-09T09:52:33.12+00:00')
        self.assertEqual(last, '2026-09-09T09:52:34+00:00')

    def test_duration_handles_day_boundary_and_does_not_wrap_hours(self):
        self.assertEqual(duration_text('08.09.2026 23:59:59.999999999', '10.09.2026 01:00:00'),
                         '25 h 00 min 00.000000001 s')
        self.assertEqual(duration_text('09.09.2026 09:52:33.696711362', '09.09.2026 11:28:30.348901866'),
                         '1 h 35 min 56.652190504 s')

    def test_empty_post_window_is_optional_but_partial_or_inverted_windows_are_invalid(self):
        self.assertEqual(config_window('', '', optional=True), ('', ''))
        for start, stop in (('', ''), ('09.09.2026 12:00:00', ''),
                            ('', '09.09.2026 12:00:00'),
                            ('09.09.2026 12:00:01', '09.09.2026 12:00:00')):
            with self.subTest(start=start, stop=stop), self.assertRaises(OperationError):
                config_window(start, stop)

    def test_invalid_dates_timezones_and_overprecise_input_are_rejected(self):
        for text in ('31.02.2026 12:00:00', '09.09.2026 25:00:00',
                     '09.09.2026 12:00:00.1234567890', '2026-09-09T12:00:00', 'invalid'):
            with self.subTest(text=text), self.assertRaises(OperationError):
                config_window(text, text)
            self.assertEqual(display_utc(text), text)
        self.assertEqual(duration_text('', ''), '—')
        self.assertEqual(duration_text('invalid', ''), 'Zeiten unvollständig oder ungültig')
        self.assertEqual(duration_text('09.09.2026 12:00:01', '09.09.2026 12:00:00'), 'Ende liegt vor Start')
