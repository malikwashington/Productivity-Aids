"""Tests for coverage_denominator.

The defining behaviour: a subject the run never observed is counted as UNKNOWN, not omitted — because
omitting it RAISES the coverage figure, which is how a stale glob silently improves a metric. A suite
over covered/total would pass against the ratio this replaces.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import coverage_denominator as cd  # noqa: E402

POPULATION = ["mod_a", "mod_b", "mod_c", "mod_d"]


class TestUnobservedIsNotOmitted(unittest.TestCase):
    def test_a_subject_the_run_never_saw_is_unknown(self):
        """The defining behaviour: omitting it would raise the figure."""
        got = cd.measure(declared=POPULATION, covered=["mod_a"], observed=["mod_a", "mod_b"])
        self.assertEqual(got.unknown, ["mod_c", "mod_d"])

    def test_the_declared_population_is_the_denominator(self):
        got = cd.measure(declared=POPULATION, covered=["mod_a"], observed=["mod_a"])
        self.assertEqual(got.population, 4)
        self.assertEqual(got.ratio, 0.25)

    def test_the_honest_ratio_treats_unknown_as_uncovered(self):
        got = cd.measure(declared=POPULATION, covered=["mod_a", "mod_b"], observed=["mod_a", "mod_b"])
        self.assertEqual(got.ratio, 0.5)
        self.assertEqual(got.honest_ratio, 0.5)

    def test_the_two_ratios_agree_when_nothing_is_unknown(self):
        got = cd.measure(declared=POPULATION, covered=POPULATION, observed=POPULATION)
        self.assertEqual(got.ratio, got.honest_ratio)

    def test_measured_is_false_when_something_was_never_observed(self):
        got = cd.measure(declared=POPULATION, covered=["mod_a"], observed=["mod_a"])
        self.assertFalse(got.measured)

    def test_measured_is_true_when_everything_was_seen(self):
        got = cd.measure(declared=POPULATION, covered=["mod_a"], observed=POPULATION)
        self.assertTrue(got.measured)
        self.assertEqual(got.unknown, [])

    def test_omitting_observed_assumes_everything_was_seen(self):
        """The optimistic assumption, available only when the run visits every subject by construction."""
        got = cd.measure(declared=POPULATION, covered=["mod_a"])
        self.assertEqual(got.unknown, [])
        self.assertEqual(len(got.uncovered), 3)


class TestOutOfScopeCoverage(unittest.TestCase):
    def test_covering_something_undeclared_is_reported_as_extra(self):
        """Usually means the declared population is stale, not that the coverage is a bonus."""
        got = cd.measure(declared=POPULATION, covered=["mod_a", "vendored_x"], observed=POPULATION)
        self.assertEqual(got.extra, ["vendored_x"])

    def test_extra_coverage_does_not_inflate_the_ratio(self):
        got = cd.measure(declared=["mod_a"], covered=["mod_a", "extra1", "extra2"], observed=["mod_a"])
        self.assertEqual(got.ratio, 1.0)
        self.assertEqual(got.population, 1)


class TestUnmeasurable(unittest.TestCase):
    def test_an_empty_population_raises(self):
        """Neither 0% nor 100% is a true answer."""
        with self.assertRaises(cd.Unmeasurable) as caught:
            cd.measure(declared=[], covered=[])
        self.assertIn("enumerator is broken or the scope is wrong", str(caught.exception))

    def test_a_duplicate_in_the_population_is_refused(self):
        """It inflates the denominator by something that cannot be covered twice."""
        with self.assertRaises(ValueError) as caught:
            cd.measure(declared=["a", "a", "b"], covered=["a"])
        self.assertIn("a", str(caught.exception))


class TestDescribe(unittest.TestCase):
    def test_it_leads_with_the_fraction_not_a_percentage(self):
        """A fraction carries its denominator; a percentage does not."""
        got = cd.measure(declared=POPULATION, covered=["mod_a"], observed=POPULATION)
        self.assertTrue(got.describe().startswith("1/4 covered"))

    def test_it_names_the_unobserved_count(self):
        got = cd.measure(declared=POPULATION, covered=["mod_a"], observed=["mod_a"])
        self.assertIn("3 never observed", got.describe())

    def test_it_names_out_of_scope_coverage(self):
        got = cd.measure(declared=["a"], covered=["a", "b"], observed=["a"])
        self.assertIn("1 covered but not declared", got.describe())

    def test_a_clean_description_omits_the_extras(self):
        got = cd.measure(declared=["a"], covered=["a"], observed=["a"])
        self.assertEqual(got.describe(), "1/1 covered")


class TestScenario(unittest.TestCase):
    def test_a_stale_glob_does_not_silently_improve_the_figure(self):
        """The whole point: losing sight of a subject must not raise coverage."""
        healthy = cd.measure(declared=POPULATION, covered=["mod_a", "mod_b"], observed=POPULATION)
        # The glob stops matching mod_c and mod_d entirely.
        stale = cd.measure(declared=POPULATION, covered=["mod_a", "mod_b"],
                           observed=["mod_a", "mod_b"])
        self.assertEqual(healthy.ratio, stale.ratio, "the declared denominator holds")
        self.assertFalse(stale.measured)
        self.assertTrue(healthy.measured)


if __name__ == "__main__":
    unittest.main()
