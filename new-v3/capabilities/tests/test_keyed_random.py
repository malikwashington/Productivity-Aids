"""Tests for keyed_random.

The defining behaviours: adding an entity does not change any other entity's draw, and the same key
under the same seed draws identically across variants (common random numbers). A suite over one global
seed would pass against `random.seed(n)`, which has neither property.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import keyed_random as kr  # noqa: E402

SEED = "run-2026-12"


class TestAddingAnEntityDisturbsNothing(unittest.TestCase):
    def test_each_entity_draws_independently_of_the_others(self):
        """The defining behaviour: a fixture diff shows one new row, not every row changed."""
        before = {key: kr.uniform(SEED, key=key, purpose="age", low=0, high=100)
                  for key in ("a", "b", "c")}
        # A new entity is inserted in the middle of the population.
        after = {key: kr.uniform(SEED, key=key, purpose="age", low=0, high=100)
                 for key in ("a", "a2", "b", "c")}
        for key in ("a", "b", "c"):
            self.assertEqual(before[key], after[key], key)

    def test_order_of_generation_does_not_matter(self):
        forward = [kr.uniform(SEED, key=k, purpose="x", low=0, high=1) for k in ("a", "b")]
        backward = [kr.uniform(SEED, key=k, purpose="x", low=0, high=1) for k in ("b", "a")]
        self.assertEqual(forward, list(reversed(backward)))

    def test_two_purposes_for_one_entity_are_independent(self):
        """So drawing a date and a limit for one person do not share an order-dependent stream."""
        first = kr.uniform(SEED, key="a", purpose="age", low=0, high=1)
        second = kr.uniform(SEED, key="a", purpose="limit", low=0, high=1)
        self.assertNotEqual(first, second)

    def test_the_same_purpose_is_stable(self):
        self.assertEqual(
            kr.uniform(SEED, key="a", purpose="age", low=0, high=1),
            kr.uniform(SEED, key="a", purpose="age", low=0, high=1),
        )


class TestCommonRandomNumbers(unittest.TestCase):
    def test_the_same_key_draws_identically_across_variants(self):
        """So comparing two configurations measures the configuration, not the noise."""
        variant_a = kr.chance(SEED, key="user-7", purpose="bucket", probability=0.5)
        variant_b = kr.chance(SEED, key="user-7", purpose="bucket", probability=0.5)
        self.assertEqual(variant_a, variant_b)

    def test_a_different_seed_gives_a_different_stream(self):
        first = [kr.uniform("seed-1", key=k, purpose="x", low=0, high=1) for k in "abcdef"]
        second = [kr.uniform("seed-2", key=k, purpose="x", low=0, high=1) for k in "abcdef"]
        self.assertNotEqual(first, second)

    def test_assignment_is_stable_for_an_entity(self):
        keys = [f"user-{i}" for i in range(200)]
        first = [kr.chance(SEED, key=k, purpose="b", probability=0.3) for k in keys]
        second = [kr.chance(SEED, key=k, purpose="b", probability=0.3) for k in keys]
        self.assertEqual(first, second)

    def test_the_share_is_roughly_right(self):
        keys = [f"user-{i}" for i in range(2000)]
        hits = sum(kr.chance(SEED, key=k, purpose="b", probability=0.3) for k in keys)
        self.assertGreater(hits, 450)
        self.assertLess(hits, 750)


class TestKeyDiscipline(unittest.TestCase):
    def test_an_empty_key_is_refused(self):
        """An empty key gives every entity one stream."""
        for bad in ("", "   "):
            with self.assertRaises(ValueError):
                kr.stream_for(SEED, key=bad)

    def test_the_separator_prevents_collisions(self):
        """Two different (key, purpose) pairs must not concatenate to one string."""
        self.assertNotEqual(
            kr.uniform(SEED, key="ab", purpose="c", low=0, high=1),
            kr.uniform(SEED, key="a", purpose="bc", low=0, high=1),
        )


class TestDrawHelpers(unittest.TestCase):
    def test_choice_picks_from_the_options(self):
        got = kr.choice(SEED, key="a", purpose="colour", options=["red", "green", "blue"])
        self.assertIn(got, ["red", "green", "blue"])

    def test_choice_on_empty_options_raises(self):
        with self.assertRaises(ValueError):
            kr.choice(SEED, key="a", purpose="x", options=[])

    def test_shuffled_does_not_mutate_the_input(self):
        """An in-place shuffle makes one entity's draw depend on who was processed first."""
        items = [1, 2, 3, 4, 5]
        kr.shuffled(SEED, key="a", purpose="x", items=items)
        self.assertEqual(items, [1, 2, 3, 4, 5])

    def test_shuffled_is_a_permutation(self):
        got = kr.shuffled(SEED, key="a", purpose="x", items=[1, 2, 3, 4, 5])
        self.assertEqual(sorted(got), [1, 2, 3, 4, 5])

    def test_uniform_respects_its_bounds(self):
        got = kr.uniform(SEED, key="a", purpose="x", low=10, high=20)
        self.assertGreaterEqual(got, 10)
        self.assertLessEqual(got, 20)

    def test_inverted_bounds_are_refused(self):
        with self.assertRaises(ValueError):
            kr.uniform(SEED, key="a", purpose="x", low=20, high=10)

    def test_a_probability_outside_zero_to_one_is_refused(self):
        for bad in (-0.1, 1.1):
            with self.assertRaises(ValueError):
                kr.chance(SEED, key="a", purpose="x", probability=bad)


class TestProvenance(unittest.TestCase):
    def test_it_records_the_algorithm_not_only_the_seed(self):
        """The seed alone was never enough to reproduce anything."""
        got = kr.provenance(SEED)
        self.assertEqual(got["seed"], SEED)
        self.assertEqual(got["algorithm"], kr.ALGORITHM)
        self.assertIn("python", got)

    def test_it_is_plain_data(self):
        import json

        json.dumps(kr.provenance(SEED))


if __name__ == "__main__":
    unittest.main()
