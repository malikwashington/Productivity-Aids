import unittest

import _libpath  # noqa: F401
from ground_rules.verdict import FAIL, PASS
from ground_rules.errors import NonFinite

from budgets.headroom import CRITICAL, EXCEEDED, OK, WARN, Bands, describe, measure, validate_bands

BANDS = Bands(warn=0.75, critical=0.9)


class Banding(unittest.TestCase):
    def test_below_warn_is_ok(self):
        self.assertEqual(measure(10, 100, bands=BANDS).band, OK)

    def test_the_warn_threshold_is_inclusive(self):
        self.assertEqual(measure(75, 100, bands=BANDS).band, WARN)

    def test_the_critical_threshold_is_inclusive(self):
        self.assertEqual(measure(90, 100, bands=BANDS).band, CRITICAL)

    def test_over_the_ceiling_is_its_own_band(self):
        self.assertEqual(measure(101, 100, bands=BANDS).band, EXCEEDED)

    def test_exactly_at_the_ceiling_is_critical_not_exceeded(self):
        self.assertEqual(measure(100, 100, bands=BANDS).band, CRITICAL)

    def test_at_least_orders_the_bands(self):
        reading = measure(92, 100, bands=BANDS)
        self.assertTrue(reading.at_least(WARN))
        self.assertTrue(reading.at_least(CRITICAL))
        self.assertFalse(reading.at_least(EXCEEDED))


class EveryObservationCarriesTheDistance(unittest.TestCase):
    def test_a_healthy_reading_still_reports_remaining_and_fraction(self):
        # The defining property: the approach to a limit is reported on every
        # observation, not only on the breach.
        reading = measure(40, 100, bands=BANDS)
        self.assertEqual(reading.band, OK)
        self.assertEqual(reading.remaining, 60.0)
        self.assertAlmostEqual(reading.fraction, 0.4)


class Growth(unittest.TestCase):
    def test_a_growing_value_projects_observations_to_exhaustion(self):
        reading = measure(40, 100, bands=BANDS, previous_used=20)
        self.assertEqual(reading.delta, 20)
        self.assertAlmostEqual(reading.observations_to_exhaustion, 3.0)

    def test_a_fast_approach_at_a_healthy_level_is_visible(self):
        # 40% doubling beats a flat 80%, and only the projection shows it.
        fast = measure(40, 100, bands=BANDS, previous_used=20)
        flat = measure(80, 100, bands=BANDS, previous_used=80)
        self.assertEqual(fast.band, OK)
        self.assertEqual(flat.band, WARN)
        self.assertLess(fast.observations_to_exhaustion, 4)
        self.assertIsNone(flat.observations_to_exhaustion)

    def test_a_flat_value_with_headroom_projects_nothing_rather_than_infinity(self):
        reading = measure(50, 100, bands=BANDS, previous_used=50)
        self.assertEqual(reading.delta, 0)
        self.assertIsNone(reading.observations_to_exhaustion)

    def test_a_shrinking_value_projects_nothing(self):
        self.assertIsNone(
            measure(30, 100, bands=BANDS, previous_used=60).observations_to_exhaustion
        )

    def test_no_previous_value_leaves_the_delta_absent(self):
        reading = measure(30, 100, bands=BANDS)
        self.assertIsNone(reading.delta)
        self.assertIsNone(reading.observations_to_exhaustion)

    def test_already_full_and_not_growing_has_no_runway_left(self):
        self.assertEqual(
            measure(100, 100, bands=BANDS, previous_used=100).observations_to_exhaustion, 0.0
        )


class HoldsNoState(unittest.TestCase):
    def test_repeated_calls_do_not_influence_each_other(self):
        first = measure(10, 100, bands=BANDS)
        second = measure(10, 100, bands=BANDS)
        self.assertEqual(first, second)


class InputValidation(unittest.TestCase):
    def test_an_absent_ceiling_is_an_error_not_an_unlimited_one(self):
        with self.assertRaises(ValueError) as caught:
            measure(10, 0, bands=BANDS)
        self.assertIn("not an unlimited one", str(caught.exception))

    def test_a_negative_ceiling_raises(self):
        with self.assertRaises(ValueError):
            measure(10, -1, bands=BANDS)

    def test_a_negative_usage_raises(self):
        with self.assertRaises(ValueError):
            measure(-1, 100, bands=BANDS)

    def test_bands_must_be_ordered(self):
        with self.assertRaises(ValueError):
            validate_bands(Bands(warn=0.9, critical=0.75))

    def test_bands_must_be_inside_the_ceiling(self):
        with self.assertRaises(ValueError):
            validate_bands(Bands(warn=0.5, critical=1.2))

    def test_bands_must_be_positive(self):
        with self.assertRaises(ValueError):
            validate_bands(Bands(warn=0.0, critical=0.9))


class Describe(unittest.TestCase):
    def test_the_line_carries_the_band_and_the_distance(self):
        line = describe(measure(92, 100, bands=BANDS))
        self.assertTrue(line.startswith("critical:"))
        self.assertIn("92", line)
        self.assertIn("remaining", line)

    def test_the_projection_appears_when_growing(self):
        line = describe(measure(40, 100, bands=BANDS, previous_used=20))
        self.assertIn("to exhaustion", line)

    def test_not_growing_is_said_rather_than_left_blank(self):
        self.assertIn("not growing", describe(measure(40, 100, bands=BANDS, previous_used=40)))


class DefectsB2D1(unittest.TestCase):
    """b2 D1: NaN and infinity went through the band comparisons as 'ok'."""

    def test_b2_D1_nan_used_is_refused(self):
        with self.assertRaises(NonFinite):
            measure(float("nan"), 100, bands=BANDS)

    def test_b2_D1_infinite_ceiling_is_refused(self):
        # inf is positive, so the old ceiling check let it through and every reading was 0% used.
        with self.assertRaises(NonFinite):
            measure(50, float("inf"), bands=BANDS)

    def test_b2_D1_infinite_used_is_refused(self):
        with self.assertRaises(NonFinite):
            measure(float("inf"), 100, bands=BANDS)

    def test_b2_D1_nan_previous_used_is_refused(self):
        with self.assertRaises(NonFinite):
            measure(50, 100, bands=BANDS, previous_used=float("nan"))

    def test_the_verdict_follows_the_band(self):
        self.assertEqual(measure(50, 100, bands=BANDS).verdict, PASS)
        self.assertEqual(measure(95, 100, bands=BANDS).verdict, PASS)
        self.assertEqual(measure(101, 100, bands=BANDS).verdict, FAIL)


if __name__ == "__main__":
    unittest.main()
