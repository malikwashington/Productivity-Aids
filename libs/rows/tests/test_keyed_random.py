"""Tests for keyed_random.

The defining behaviours: adding an entity does not change any other entity's draw, and the same key
under the same seed draws identically across variants (common random numbers). A suite over one global
seed would pass against `random.seed(n)`, which has neither property.

    python3 -B -m unittest discover -s libs/rows/tests -t libs/rows
"""
from __future__ import annotations

import unittest

import _libpath  # noqa: F401
from ground_rules.errors import EmptyInput, InputError, NonFinite
from rows import keyed_random as kr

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


class TestDefects(unittest.TestCase):
    def test_b2_D9_the_algorithm_name_records_the_change(self):
        self.assertEqual(kr.ALGORITHM, "sha256-parts-mt19937")
        self.assertEqual(kr.provenance(SEED)["algorithm"], "sha256-parts-mt19937")

    def test_b2_D9_a_control_character_in_the_seed_cannot_forge_a_key(self):
        """The old join used \\x1f, so ("a\\x1fb", "c") and ("a", "b\\x1fc") drew one stream."""
        left = kr.stream_for("a\x1fb", key="c").random()
        right = kr.stream_for("a", key="b\x1fc").random()
        self.assertNotEqual(left, right)

    def test_b2_D9_moving_text_between_key_and_purpose_changes_the_stream(self):
        self.assertNotEqual(kr.stream_for(SEED, key="a\x1fb", purpose="c").random(),
                            kr.stream_for(SEED, key="a", purpose="b\x1fc").random())
        self.assertNotEqual(kr.stream_for(SEED, key="x", purpose="").random(),
                            kr.stream_for(SEED, key="x", purpose=" ").random())

    def test_b2_D9_a_key_that_is_not_a_str_is_an_input_error(self):
        for bad in (1, True, None, 1.5, b"a", ("a",)):
            with self.subTest(bad=bad):
                with self.assertRaises(InputError):
                    kr.stream_for(SEED, key=bad)

    def test_b2_D9_a_number_no_longer_draws_the_stream_of_its_text(self):
        with self.assertRaises(InputError):
            kr.stream_for(SEED, key=7)
        kr.stream_for(SEED, key="7")

    def test_b2_D9_a_seed_or_purpose_that_is_not_a_str_is_refused(self):
        for bad in (1, None, b"s"):
            with self.subTest(bad=bad):
                with self.assertRaises(InputError):
                    kr.stream_for(bad, key="a")
                with self.assertRaises(InputError):
                    kr.stream_for(SEED, key="a", purpose=bad)
                with self.assertRaises(InputError):
                    kr.provenance(bad)

    def test_the_streams_are_pinned_by_goldens(self):
        """Literals made once: a change of interpreter or of the byte encoding moves them."""
        self.assertEqual(kr.stream_for("run-2026-12", key="acct-1", purpose="age").random(), 0.26135934671049177)
        self.assertEqual(kr.shuffled("run-2026-12", key="acct-1", purpose="order", items=list(range(10))),
                         [5, 9, 3, 8, 4, 2, 7, 1, 0, 6])
        self.assertEqual(kr.choice("run-2026-12", key="acct-1", purpose="c", options=["red", "green", "blue"]),
                         "red")


class TestBadInput(unittest.TestCase):
    def test_non_finite_bounds_and_probabilities_are_refused(self):
        for bad in (float("nan"), float("inf"), True, "5"):
            with self.subTest(bad=bad):
                with self.assertRaises(NonFinite):
                    kr.uniform(SEED, key="a", purpose="x", low=bad, high=10)
                with self.assertRaises(NonFinite):
                    kr.uniform(SEED, key="a", purpose="x", low=0, high=bad)
                with self.assertRaises(NonFinite):
                    kr.chance(SEED, key="a", purpose="x", probability=bad)

    def test_options_and_items_must_be_a_non_empty_list(self):
        for bad in ("abc", {"a": 1}, None):
            with self.subTest(bad=bad):
                with self.assertRaises(InputError):
                    kr.choice(SEED, key="a", purpose="x", options=bad)
                with self.assertRaises(InputError):
                    kr.shuffled(SEED, key="a", purpose="x", items=bad)
        with self.assertRaises(EmptyInput):
            kr.shuffled(SEED, key="a", purpose="x", items=[])
        with self.assertRaises(EmptyInput):
            kr.choice(SEED, key="a", purpose="x", options=())


if __name__ == "__main__":
    unittest.main()
