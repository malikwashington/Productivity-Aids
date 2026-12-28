"""ground_rules.require: the input rules no single capability owned (empty, NaN, repeats, lone strings, clocks)."""
import unittest

import _libpath  # noqa: F401
from ground_rules import require as r
from ground_rules.errors import DuplicateName, EmptyInput, InputError, LoneString, NonFinite

NAN, INF = float("nan"), float("inf")


class TestNonEmpty(unittest.TestCase):
    def test_require_nonempty(self):
        self.assertEqual(r.require_nonempty(iter([1, 2]), what="xs"), (1, 2))
        for empty in ([], (), iter([])):
            with self.subTest(empty=empty), self.assertRaises(EmptyInput):
                r.require_nonempty(empty, what="xs")
        with self.assertRaises(LoneString):
            r.require_nonempty("ab", what="xs")


class TestFinite(unittest.TestCase):
    def test_require_finite_rejects_nan_inf_bool_str(self):
        for bad in (NAN, INF, -INF, True, False, "5", None, b"5", [1], 10 ** 400):
            with self.subTest(bad=bad), self.assertRaises(NonFinite):
                r.require_finite(bad, what="limit")

    def test_require_finite_returns_a_float(self):
        self.assertEqual(r.require_finite(3, what="n"), 3.0)
        self.assertIsInstance(r.require_finite(3, what="n"), float)
        self.assertEqual(r.require_finite(-0.5, what="n"), -0.5)

    def test_require_finite_or_none(self):
        self.assertIsNone(r.require_finite_or_none(None, what="n"))
        self.assertEqual(r.require_finite_or_none(2, what="n"), 2.0)
        with self.assertRaises(NonFinite):
            r.require_finite_or_none(NAN, what="n")

    def test_the_message_names_the_argument(self):
        with self.assertRaises(NonFinite) as caught:
            r.require_finite(NAN, what="threshold")
        self.assertIn("threshold", str(caught.exception))


class TestCount(unittest.TestCase):
    def test_require_count_floor_one_rejects_zero(self):
        """b1 D4's root: a floor of zero lets an empty population through."""
        with self.assertRaises(InputError):
            r.require_count(0, what="floor", minimum=1)
        self.assertEqual(r.require_count(1, what="floor", minimum=1), 1)

    def test_require_count_rejects_non_integers(self):
        for bad in (True, 1.0, "1", None, NAN, -1):
            with self.subTest(bad=bad), self.assertRaises(InputError):
                r.require_count(bad, what="n")
        self.assertEqual(r.require_count(0, what="n"), 0)


class TestSequence(unittest.TestCase):
    def test_require_sequence_not_str_rejects_str_bytes_mapping(self):
        for bad, cls in (("abc", LoneString), (b"abc", LoneString), (bytearray(b"ab"), LoneString),
                         ({"a": 1}, InputError), (None, InputError), (5, InputError), (NAN, InputError)):
            with self.subTest(bad=bad), self.assertRaises(cls):
                r.require_sequence_not_str(bad, what="names")

    def test_require_sequence_not_str_materialises_once(self):
        self.assertEqual(r.require_sequence_not_str((x for x in "ab"), what="xs"), ("a", "b"))
        self.assertEqual(r.require_sequence_not_str([], what="xs"), ())


class TestUniqueNames(unittest.TestCase):
    def test_require_unique_names_lists_every_repeat_in_first_seen_order(self):
        with self.assertRaises(DuplicateName) as caught:
            r.require_unique_names(["b", "a", "c", "a", "b", "b"], what="rules")
        self.assertEqual(caught.exception.names, ("b", "a"))
        self.assertIn("rules", str(caught.exception))

    def test_require_unique_names_casefold(self):
        """b1 D22's root: a case-insensitive guard must see Admin and admin as one name."""
        self.assertEqual(r.require_unique_names(["Admin", "admin"], what="users"), ("Admin", "admin"))
        with self.assertRaises(DuplicateName) as caught:
            r.require_unique_names(["Admin", "admin"], what="users", fold=str.casefold)
        self.assertEqual(caught.exception.names, ("admin",))

    def test_require_unique_names_uses_name_of(self):
        items = [("a", 1), ("b", 2)]
        self.assertEqual(r.require_unique_names(items, what="rows", name_of=lambda p: p[0]), tuple(items))
        with self.assertRaises(DuplicateName):
            r.require_unique_names(items + [("a", 3)], what="rows", name_of=lambda p: p[0])

    def test_a_name_of_that_breaks_is_input_error(self):
        with self.assertRaises(InputError):
            r.require_unique_names([1, 2], what="rows", name_of=lambda item: item.name)
        with self.assertRaises(InputError):
            r.require_unique_names([1, 2], what="rows", name_of=lambda item: item)


class TestNames(unittest.TestCase):
    def test_require_names_rejects_blank_and_empty(self):
        for bad, cls in (([], EmptyInput), (["a", ""], InputError), (["a", "  "], InputError),
                         (["a", None], InputError), (["a", 1], InputError), ("ab", LoneString),
                         (["a", "a"], DuplicateName)):
            with self.subTest(bad=bad), self.assertRaises(cls):
                r.require_names(bad, what="names")

    def test_require_names_allow_empty(self):
        self.assertEqual(r.require_names([], what="names", allow_empty=True), ())
        self.assertEqual(r.require_names(["b", "a"], what="names"), ("b", "a"))


class TestTimeFault(unittest.TestCase):
    def test_time_fault_missing_nonfinite_future(self):
        now = 1_000_000.0
        self.assertIsNone(r.time_fault(now - 10, now=now))
        self.assertIsNone(r.time_fault(now, now=now))
        self.assertEqual(r.time_fault(None, now=now), "missing")
        for bad in (NAN, INF, -INF, True, "5"):
            with self.subTest(bad=bad):
                self.assertEqual(r.time_fault(bad, now=now), "non-finite")
        self.assertEqual(r.time_fault(now + 1, now=now), "future")
        self.assertIsNone(r.time_fault(now + 1, now=now, tolerance=5))

    def test_a_bad_now_is_the_callers_input_error(self):
        for bad in (NAN, None, "now"):
            with self.subTest(bad=bad), self.assertRaises(InputError):
                r.time_fault(1.0, now=bad)
        with self.assertRaises(InputError):
            r.time_fault(1.0, now=2.0, tolerance=-1)


if __name__ == "__main__":
    unittest.main()
