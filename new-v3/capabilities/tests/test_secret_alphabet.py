import math
import unittest

from secret_alphabet import (
    ALPHANUMERIC,
    GLOB_SPECIALS,
    SHELL_SPECIALS,
    Comparator,
    effective_alphabet,
    entropy_bits,
    minimum_length,
    plan,
    require_strength,
)

STRICT = Comparator("case-folding matcher", folds_case=True)
GLOB = Comparator("glob matcher", special_characters=GLOB_SPECIALS)


class TheNarrowestComparatorDecides(unittest.TestCase):
    def test_case_folding_halves_an_alphanumeric_alphabet(self):
        # The secret still looks mixed-case and half the entropy is gone.
        self.assertEqual(len(set(ALPHANUMERIC)), 62)
        self.assertEqual(len(effective_alphabet(ALPHANUMERIC, [STRICT])), 36)

    def test_one_folding_comparator_among_several_folds_the_alphabet(self):
        comparators = [Comparator("exact"), STRICT, Comparator("another exact")]
        self.assertEqual(len(effective_alphabet(ALPHANUMERIC, comparators)), 36)

    def test_special_characters_are_removed(self):
        alphabet = ALPHANUMERIC + GLOB_SPECIALS
        effective = effective_alphabet(alphabet, [GLOB])
        for character in GLOB_SPECIALS:
            self.assertNotIn(character, effective)

    def test_specials_from_every_comparator_are_removed(self):
        alphabet = ALPHANUMERIC + "*$"
        effective = effective_alphabet(
            alphabet, [GLOB, Comparator("shell", special_characters=SHELL_SPECIALS)]
        )
        self.assertNotIn("*", effective)
        self.assertNotIn("$", effective)

    def test_no_comparators_leaves_the_alphabet_alone(self):
        self.assertEqual(len(effective_alphabet(ALPHANUMERIC, [])), 62)

    def test_the_result_is_deduplicated_and_ordered(self):
        self.assertEqual(effective_alphabet("bbaa", []), "ab")

    def test_an_empty_alphabet_is_refused(self):
        with self.assertRaises(ValueError):
            effective_alphabet("", [])


class EntropyIsReported(unittest.TestCase):
    def test_bits_follow_from_the_alphabet_and_the_length(self):
        self.assertAlmostEqual(entropy_bits(ALPHANUMERIC, 10), 10 * math.log2(62))

    def test_a_single_character_alphabet_carries_no_entropy(self):
        with self.assertRaises(ValueError):
            entropy_bits("a", 10)

    def test_a_zero_length_is_refused(self):
        with self.assertRaises(ValueError):
            entropy_bits(ALPHANUMERIC, 0)

    def test_the_plan_reports_the_effective_bits_not_the_generator_s(self):
        sized = plan(ALPHANUMERIC, [STRICT], length=10, floor_bits=50)
        self.assertAlmostEqual(sized.bits, 10 * math.log2(36))
        self.assertLess(sized.bits, entropy_bits(ALPHANUMERIC, 10))

    def test_the_plan_names_the_narrowing_comparators(self):
        sized = plan(ALPHANUMERIC, [STRICT, GLOB], length=10, floor_bits=50)
        self.assertIn("case-folding matcher", sized.narrowed_by)
        self.assertIn("glob matcher", sized.narrowed_by)
        self.assertIn("narrowed by", sized.reason)

    def test_a_non_positive_floor_is_refused(self):
        with self.assertRaises(ValueError):
            plan(ALPHANUMERIC, [], length=10, floor_bits=0)


class TheFloorIsAsserted(unittest.TestCase):
    def test_a_sufficient_length_clears_the_floor(self):
        sized = require_strength(ALPHANUMERIC, [STRICT], length=64, floor_bits=320)
        self.assertTrue(sized.ok)
        self.assertGreaterEqual(sized.bits, 320)

    def test_a_length_sized_against_the_wide_alphabet_fails_the_floor(self):
        # 54 characters of 62 symbols clears 320 bits; of 36 symbols it does not.
        self.assertGreater(entropy_bits(ALPHANUMERIC, 54), 320)
        with self.assertRaises(ValueError) as caught:
            require_strength(ALPHANUMERIC, [STRICT], length=54, floor_bits=320)
        self.assertIn("the narrowest comparator's is", str(caught.exception))

    def test_the_minimum_length_is_computable_in_advance(self):
        needed = minimum_length(ALPHANUMERIC, [STRICT], floor_bits=320)
        self.assertGreaterEqual(entropy_bits(effective_alphabet(ALPHANUMERIC, [STRICT]), needed), 320)

    def test_the_minimum_is_larger_through_a_narrowing_comparator(self):
        self.assertGreater(
            minimum_length(ALPHANUMERIC, [STRICT], floor_bits=320),
            minimum_length(ALPHANUMERIC, [], floor_bits=320),
        )

    def test_the_plan_is_reported_rather_than_a_secret_generated(self):
        # Keeping generation elsewhere keeps the randomness source explicit.
        sized = plan(ALPHANUMERIC, [STRICT], length=64, floor_bits=320)
        self.assertEqual(
            set(sized._fields),
            {"alphabet", "length", "bits", "floor_bits", "narrowed_by", "reason"},
        )


if __name__ == "__main__":
    unittest.main()
