import unittest

from path_budget import fits, minimum_budget, shorten

LONG = "a-very-long-generated-record-name-that-will-not-fit-anywhere-sensible"


class ANameThatFitsIsUnchanged(unittest.TestCase):
    def test_a_short_name_is_returned_as_is(self):
        self.assertEqual(shorten("short", budget=40), "short")

    def test_a_name_at_exactly_the_budget_is_unchanged(self):
        self.assertEqual(shorten("abcde", budget=5), "abcde")

    def test_the_extension_is_included_in_the_measurement(self):
        self.assertEqual(shorten("abc", budget=8, extension=".json"), "abc.json")
        self.assertTrue(fits("abc", budget=8, extension=".json"))
        self.assertFalse(fits("abcd", budget=8, extension=".json"))

    def test_a_budget_one_short_of_the_name_plus_extension_does_not_fit(self):
        # 'abc.json' is eight characters; a budget of seven cannot hold it, and
        # there is no room for a distinct shortened form either.
        with self.assertRaises(ValueError):
            shorten("abc", budget=7, extension=".json")

    def test_an_extension_already_present_is_not_doubled(self):
        self.assertEqual(shorten("abc.json", budget=20, extension=".json"), "abc.json")


class ShorteningKeepsNamesDistinct(unittest.TestCase):
    def test_a_long_name_is_reduced_within_the_budget(self):
        result = shorten(LONG, budget=40)
        self.assertLessEqual(len(result), 40)

    def test_two_long_names_sharing_a_prefix_do_not_collide(self):
        # The defining property: plain truncation makes these one name, and the
        # second write silently wins.
        one = LONG + "-variant-one"
        two = LONG + "-variant-two"
        self.assertNotEqual(shorten(one, budget=40), shorten(two, budget=40))

    def test_the_digest_covers_the_whole_original(self):
        self.assertNotEqual(shorten(LONG + "x", budget=40), shorten(LONG + "y", budget=40))

    def test_the_result_keeps_a_readable_head(self):
        self.assertTrue(shorten(LONG, budget=40).startswith("a-very-long"))

    def test_the_extension_survives_shortening(self):
        result = shorten(LONG, budget=40, extension=".json")
        self.assertTrue(result.endswith(".json"))
        self.assertLessEqual(len(result), 40)

    def test_shortening_is_deterministic(self):
        self.assertEqual(shorten(LONG, budget=40), shorten(LONG, budget=40))


class NeverClamp(unittest.TestCase):
    def test_a_budget_too_small_raises_rather_than_using_a_minimum(self):
        # The error here is immediate and local; the collision a clamp creates is
        # neither.
        with self.assertRaises(ValueError) as caught:
            shorten(LONG, budget=10)
        message = str(caught.exception)
        self.assertIn("Raising rather than clamping", message)
        self.assertIn("collision", message)

    def test_the_error_names_the_budget_that_would_be_needed(self):
        with self.assertRaises(ValueError) as caught:
            shorten(LONG, budget=10, keep=12, digest_length=12)
        self.assertIn("25 characters are needed", str(caught.exception))

    def test_the_minimum_budget_is_computable_in_advance(self):
        self.assertEqual(minimum_budget(keep=12, digest_length=12), 25)
        self.assertEqual(minimum_budget(keep=12, digest_length=12, extension=".json"), 30)

    def test_a_name_just_at_the_minimum_shortens(self):
        required = minimum_budget(keep=12, digest_length=12)
        result = shorten(LONG, budget=required)
        # At or under: a trailing separator is trimmed from the head, so the
        # result can come in a character short of the budget.
        self.assertLessEqual(len(result), required)
        self.assertGreaterEqual(len(result), required - 1)


class Sanitisation(unittest.TestCase):
    def test_unsafe_characters_are_replaced(self):
        self.assertEqual(shorten("a b/c:d", budget=40), "a_b_c_d")

    def test_a_name_of_only_unsafe_characters_becomes_a_placeholder(self):
        self.assertEqual(shorten("///", budget=40), "unnamed")

    def test_an_empty_name_is_refused(self):
        with self.assertRaises(ValueError):
            shorten("", budget=40)

    def test_a_zero_budget_is_refused(self):
        with self.assertRaises(ValueError):
            shorten("abc", budget=0)


class ParameterValidation(unittest.TestCase):
    def test_a_digest_shorter_than_eight_characters_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            minimum_budget(digest_length=4)
        self.assertIn("worth the loss of the original", str(caught.exception))

    def test_a_head_of_zero_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            minimum_budget(keep=0)
        self.assertIn("recognisable", str(caught.exception))

    def test_a_longer_digest_is_allowed(self):
        result = shorten(LONG, budget=60, digest_length=32)
        self.assertLessEqual(len(result), 60)


if __name__ == "__main__":
    unittest.main()
