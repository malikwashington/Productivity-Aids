import unittest

from vouched_freshness import (
    CANNOT_VOUCH,
    CLOCK_FAULT,
    FRESH,
    REFUSE,
    STALE_OK,
    Windows,
    assess,
    marker_ttl,
    validate,
)

NOW = 1_000_000.0
WINDOWS = Windows(refresh_seconds=300, max_stale_seconds=3600)


class TwoWindowsNotOne(unittest.TestCase):
    def test_inside_the_refresh_window_is_fresh(self):
        result = assess(NOW - 60, windows=WINDOWS, now=NOW)
        self.assertEqual(result.state, FRESH)
        self.assertTrue(result.may_serve)
        self.assertFalse(result.should_refresh)

    def test_between_the_windows_serves_and_refreshes(self):
        result = assess(NOW - 1800, windows=WINDOWS, now=NOW)
        self.assertEqual(result.state, STALE_OK)
        self.assertTrue(result.may_serve)
        self.assertTrue(result.should_refresh)

    def test_past_the_staleness_limit_refuses(self):
        result = assess(NOW - 7200, windows=WINDOWS, now=NOW)
        self.assertEqual(result.state, REFUSE)
        self.assertFalse(result.may_serve)

    def test_the_refresh_boundary_is_inclusive(self):
        self.assertEqual(assess(NOW - 300, windows=WINDOWS, now=NOW).state, FRESH)

    def test_the_staleness_boundary_is_inclusive(self):
        self.assertEqual(assess(NOW - 3600, windows=WINDOWS, now=NOW).state, STALE_OK)

    def test_equal_windows_are_refused_as_a_single_threshold(self):
        with self.assertRaises(ValueError) as caught:
            validate(Windows(refresh_seconds=300, max_stale_seconds=300))
        self.assertIn("whatever avoids pages", str(caught.exception))

    def test_a_non_positive_refresh_window_is_refused(self):
        with self.assertRaises(ValueError):
            validate(Windows(refresh_seconds=0, max_stale_seconds=3600))


class AFutureTimestampIsAFault(unittest.TestCase):
    def test_a_future_read_time_is_not_the_freshest_possible_reading(self):
        # The defining property: skew produces the most confident possible pass,
        # and it is the one case where the real age is unknown.
        result = assess(NOW + 600, windows=WINDOWS, now=NOW)
        self.assertEqual(result.state, CLOCK_FAULT)
        self.assertFalse(result.may_serve)
        self.assertIn("real age is unknown", result.reason)


class NothingEverReadRefuses(unittest.TestCase):
    def test_an_absent_timestamp_refuses_rather_than_reading_as_age_zero(self):
        result = assess(None, windows=WINDOWS, now=NOW)
        self.assertEqual(result.state, REFUSE)
        self.assertIsNone(result.age_seconds)
        self.assertIn("unknown age is not a zero age", result.reason)


class AnIncompleteScanCannotVouch(unittest.TestCase):
    def test_an_incomplete_scan_answers_neither_way(self):
        result = assess(
            NOW - 60,
            windows=WINDOWS,
            now=NOW,
            scan_complete=False,
            incomplete_reason="budget spent",
        )
        self.assertEqual(result.state, CANNOT_VOUCH)
        self.assertFalse(result.may_serve)
        self.assertIn("budget spent", result.reason)

    def test_incompleteness_outranks_a_fresh_timestamp(self):
        self.assertEqual(
            assess(NOW, windows=WINDOWS, now=NOW, scan_complete=False).state, CANNOT_VOUCH
        )

    def test_the_reason_notes_that_nothing_new_needs_a_finished_scan(self):
        result = assess(NOW - 60, windows=WINDOWS, now=NOW, scan_complete=False)
        self.assertIn("scan that finished", result.reason)


class MarkerLifetime(unittest.TestCase):
    def test_a_marker_cannot_outlive_the_data_it_vouches_for(self):
        self.assertEqual(marker_ttl(3600, 600), 3000)

    def test_a_fully_elapsed_lifetime_floors_at_zero(self):
        self.assertEqual(marker_ttl(3600, 7200), 0)

    def test_the_floor_is_configurable(self):
        self.assertEqual(marker_ttl(3600, 7200, floor=30), 30)

    def test_a_non_positive_data_lifetime_is_refused(self):
        with self.assertRaises(ValueError):
            marker_ttl(0, 10)

    def test_negative_elapsed_time_is_refused(self):
        with self.assertRaises(ValueError):
            marker_ttl(3600, -1)

    def test_a_negative_floor_is_refused(self):
        with self.assertRaises(ValueError):
            marker_ttl(3600, 10, floor=-1)


class ClockIsSupplied(unittest.TestCase):
    def test_the_same_timestamp_assessed_later_changes_state(self):
        self.assertEqual(assess(NOW, windows=WINDOWS, now=NOW).state, FRESH)
        self.assertEqual(assess(NOW, windows=WINDOWS, now=NOW + 7200).state, REFUSE)


if __name__ == "__main__":
    unittest.main()
