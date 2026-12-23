import unittest

from worker.app.tasks import build_trim_options, effective_trim_duration


class TrimDurationTests(unittest.TestCase):
    def test_trimmed_duration_drives_target_size_math(self):
        self.assertEqual(effective_trim_duration(600, '0', '60'), 60)
        self.assertEqual(effective_trim_duration(600, None, '60'), 60)
        self.assertEqual(effective_trim_duration(600, '120', None), 480)

    def test_trim_end_is_clamped_to_source_duration(self):
        self.assertEqual(effective_trim_duration(60, None, '600'), 60)

    def test_invalid_trim_ranges_fail_clearly(self):
        with self.assertRaisesRegex(ValueError, 'greater'):
            effective_trim_duration(60, '30', '20')
        with self.assertRaisesRegex(ValueError, 'beyond'):
            effective_trim_duration(60, '60', None)

    def test_build_trim_options_normalizes_and_validates_end_time_only(self):
        in_opts, dur_opts, start_s, end_s = build_trim_options('00:01:30.5', '00:02:00')
        self.assertEqual(in_opts, ['-ss', '90.5'])
        self.assertEqual(dur_opts, ['-t', '29.5'])
        self.assertEqual(start_s, 90.5)
        self.assertEqual(end_s, 120.0)

        in_only, dur_only, start_only, end_only = build_trim_options(None, '00:00:45')
        self.assertEqual(in_only, [])
        self.assertEqual(dur_only, ['-to', '45'])
        self.assertIsNone(start_only)
        self.assertEqual(end_only, 45.0)

        for bad_end in ('0', '-5', 'nan', 'inf', 'not-a-time'):
            with self.assertRaisesRegex(RuntimeError, 'Invalid end time'):
                build_trim_options(None, bad_end)
        for bad_start in ('-1', 'nan', 'inf', 'not-a-time'):
            with self.assertRaisesRegex(RuntimeError, 'Invalid start time'):
                build_trim_options(bad_start, None)
        with self.assertRaisesRegex(RuntimeError, 'Invalid trim range'):
            build_trim_options('30', '10')

