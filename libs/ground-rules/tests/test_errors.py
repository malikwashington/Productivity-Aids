"""ground_rules.errors: which exceptions mean bad input (exit 2) and which mean a failed requirement (exit 1)."""
import unittest

import _libpath  # noqa: F401
from ground_rules import errors, verdict


class TestBases(unittest.TestCase):
    def test_unsatisfied_is_not_value_error(self):
        """A CLI maps ValueError to exit 2, so a ValueError-based verdict turns a FAIL into bad input."""
        self.assertFalse(issubclass(errors.Unsatisfied, ValueError))
        self.assertTrue(issubclass(errors.Unsatisfied, Exception))

    def test_input_errors_are_value_errors(self):
        for cls in (errors.InputError, errors.EmptyInput, errors.NonFinite, errors.DuplicateName,
                    errors.LoneString, errors.NotCanonical):
            with self.subTest(cls=cls.__name__):
                self.assertTrue(issubclass(cls, errors.InputError))
                self.assertTrue(issubclass(cls, ValueError))

    def test_unsatisfied_defaults_to_fail_and_carries_a_result(self):
        plain = errors.Unsatisfied("no")
        self.assertEqual(plain.verdict, verdict.FAIL)
        self.assertIsNone(plain.result)
        held = errors.Unsatisfied("not settled", verdict=verdict.INCONCLUSIVE, result={"n": 0})
        self.assertEqual((held.verdict, held.result, str(held)), ("inconclusive", {"n": 0}, "not settled"))

    def test_unsatisfied_cannot_carry_pass(self):
        """An exception that says the world is not as required cannot also say it passed."""
        for bad in (verdict.PASS, "ok", None):
            with self.subTest(bad=bad), self.assertRaises(errors.InputError):
                errors.Unsatisfied("x", verdict=bad)

    def test_duplicate_name_keeps_its_names(self):
        exc = errors.DuplicateName("repeated: a, b", names=["a", "b"])
        self.assertEqual(exc.names, ("a", "b"))


if __name__ == "__main__":
    unittest.main()
