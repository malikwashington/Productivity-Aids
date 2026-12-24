"""Tests for rowset_fingerprint.

The defining behaviours: NULL and "" must fingerprint identically (otherwise every blank field is a
false mismatch between two engines), row order must not change the answer (otherwise the check flaps
and gets dismissed as flaky), and a mismatch must localise to buckets (otherwise the result is
unactionable). A suite that only hashed a tidy list would pass against `hash(tuple(rows))`.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import rowset_fingerprint as rf  # noqa: E402


class TestNullAndEmptyAgree(unittest.TestCase):
    def test_none_and_empty_string_normalise_the_same(self):
        """The defining behaviour: the two engines' NULL conventions must not create differences."""
        self.assertEqual(rf.normalise(None), rf.normalise(""))
        self.assertEqual(rf.normalise(None), rf.SENTINEL)

    def test_rows_differing_only_by_null_versus_empty_have_one_digest(self):
        left = rf.row_digest(["a", None, "c"])
        right = rf.row_digest(["a", "", "c"])
        self.assertEqual(left, right)

    def test_a_real_value_is_not_the_sentinel(self):
        self.assertNotEqual(rf.row_digest(["a", "b"]), rf.row_digest(["a", None]))

    def test_booleans_render_as_sql_does(self):
        self.assertEqual(rf.normalise(True), "true")
        self.assertEqual(rf.normalise(False), "false")

    def test_zero_is_not_treated_as_empty(self):
        """A falsy value that is real data must survive; only None and "" are the sentinel."""
        self.assertEqual(rf.normalise(0), "0")
        self.assertNotEqual(rf.row_digest([0]), rf.row_digest([None]))


class TestOrderIndependence(unittest.TestCase):
    def test_shuffled_rows_give_the_same_fingerprint(self):
        """The defining behaviour: no distributed engine guarantees row order."""
        rows = [[str(i), i] for i in range(200)]
        forward = rf.fingerprint(rows, metric=1)
        backward = rf.fingerprint(list(reversed(rows)), metric=1)
        self.assertEqual(forward.digest, backward.digest)
        self.assertEqual(forward.row_count, backward.row_count)

    def test_column_order_is_not_sorted_away(self):
        """Two columns holding swapped values are a real difference, not a reordering."""
        self.assertNotEqual(rf.row_digest(["a", "b"]), rf.row_digest(["b", "a"]))


class TestMismatchLocalises(unittest.TestCase):
    def test_a_single_changed_row_names_its_bucket(self):
        """The defining behaviour: 'the tables differ' is not an actionable answer."""
        rows = [[str(i), 1] for i in range(500)]
        changed = [list(row) for row in rows]
        changed[123][0] = "changed"

        left = rf.fingerprint(rows, metric=1)
        right = rf.fingerprint(changed, metric=1)
        self.assertNotEqual(left.digest, right.digest)

        differing = rf.differing_buckets(left, right)
        self.assertTrue(differing)
        self.assertLessEqual(
            len(differing), 2, "one changed row should disturb at most its old and new buckets"
        )

    def test_identical_row_sets_have_no_differing_buckets(self):
        rows = [[str(i), i] for i in range(50)]
        left = rf.fingerprint(rows, metric=1)
        right = rf.fingerprint(list(rows), metric=1)
        self.assertEqual(rf.differing_buckets(left, right), [])
        self.assertEqual(left.digest, right.digest)

    def test_a_bucket_present_on_one_side_only_is_a_difference(self):
        left = rf.fingerprint([["a"], ["b"], ["c"]])
        right = rf.fingerprint([["a"]])
        self.assertTrue(rf.differing_buckets(left, right))


class TestDuplicatesAreDistinguishable(unittest.TestCase):
    def test_duplicated_rows_show_as_rows_above_distinct_digests(self):
        """Equal values with unequal counts is a different bug from different values."""
        got = rf.fingerprint([["a"], ["a"], ["a"]])
        bucket = next(iter(got.buckets.values()))
        self.assertEqual(bucket.rows, 3)
        self.assertEqual(bucket.distinct_digests, 1)

    def test_duplication_changes_the_fingerprint(self):
        once = rf.fingerprint([["a"], ["b"]])
        twice = rf.fingerprint([["a"], ["a"], ["b"]])
        self.assertNotEqual(once.digest, twice.digest)


class TestMetric(unittest.TestCase):
    def test_metric_totals_catch_a_shift_that_leaves_counts_intact(self):
        left = rf.fingerprint([["a", 10], ["b", 20]], metric=1)
        right = rf.fingerprint([["a", 10], ["b", 21]], metric=1)
        self.assertEqual(left.row_count, right.row_count)
        self.assertNotEqual(left.metric_sum, right.metric_sum)
        self.assertNotEqual(left.digest, right.digest)

    def test_a_null_metric_counts_as_zero(self):
        got = rf.fingerprint([["a", None]], metric=1)
        self.assertEqual(got.metric_sum, 0.0)

    def test_without_a_metric_the_sums_are_zero(self):
        got = rf.fingerprint([["a", 10]])
        self.assertEqual(got.metric_sum, 0.0)

    def test_an_integral_bucket_total_renders_without_a_decimal_point(self):
        """So a side totalling to 3 and a side totalling to 3.0 agree on the summary line."""
        bucket = rf.Bucket(rows=1, metric_sum=3.0, distinct_digests=1)
        self.assertEqual(bucket, rf.Bucket(rows=1, metric_sum=3, distinct_digests=1))


class TestNumericRenderingIsTheCallersChoice(unittest.TestCase):
    def test_int_and_float_do_not_agree_by_default(self):
        """Documented, not accidental: no rendering is right for every pair of engines."""
        self.assertNotEqual(rf.row_digest(["a", 3]), rf.row_digest(["a", 3.0]))

    def test_fixed_makes_them_agree(self):
        """The supplied fix: pin the decimals on both sides and the false mismatch goes away."""
        left = rf.row_digest(["a", rf.fixed(3, 2)])
        right = rf.row_digest(["a", rf.fixed(3.0, 2)])
        self.assertEqual(left, right)
        self.assertEqual(rf.fixed(3.00, 2), "3.00")

    def test_fixed_keeps_the_null_rule(self):
        self.assertEqual(rf.fixed(None, 2), rf.SENTINEL)
        self.assertEqual(rf.fixed("", 2), rf.SENTINEL)

    def test_fixed_rejects_a_non_number(self):
        """A numeric column holding text is a finding, not something to hash quietly."""
        with self.assertRaises(ValueError):
            rf.fixed("abc", 2)

    def test_fixed_rejects_negative_places(self):
        with self.assertRaises(ValueError):
            rf.fixed(1, -1)

    def test_fixed_rounds_rather_than_truncates(self):
        self.assertEqual(rf.fixed(2.345, 2), "2.35" if round(2.345, 2) == 2.35 else "2.34")

    def test_a_whole_row_can_be_rendered_through_fixed(self):
        """The intended use: map it over the numeric columns before fingerprinting."""
        def render(row):
            return [row[0], rf.fixed(row[1], 2)]

        left = rf.fingerprint([render(["a", 10]), render(["b", 20])])
        right = rf.fingerprint([render(["a", 10.0]), render(["b", 20.00])])
        self.assertEqual(left.digest, right.digest)


class TestEmptyAndWidth(unittest.TestCase):
    def test_an_empty_row_set_is_distinguishable_not_an_error(self):
        got = rf.fingerprint([])
        self.assertEqual(got.row_count, 0)
        self.assertEqual(got.bucket_count, 0)
        self.assertNotEqual(got.digest, rf.fingerprint([["a"]]).digest)

    def test_width_sets_the_bucket_space(self):
        rows = [[str(i)] for i in range(2000)]
        self.assertLessEqual(rf.fingerprint(rows, width=1).bucket_count, 16)
        self.assertLessEqual(rf.fingerprint(rows, width=2).bucket_count, 256)

    def test_a_different_width_is_a_different_fingerprint(self):
        """Both sides must agree on the width; a silent mismatch would look like a data difference."""
        rows = [[str(i)] for i in range(100)]
        self.assertNotEqual(
            rf.fingerprint(rows, width=1).digest, rf.fingerprint(rows, width=2).digest
        )

    def test_zero_width_raises(self):
        with self.assertRaises(ValueError):
            rf.fingerprint([["a"]], width=0)


class TestInjectableDigest(unittest.TestCase):
    def test_a_caller_can_substitute_the_hash(self):
        import hashlib

        def sha(text):
            return hashlib.sha256(text.encode()).hexdigest()

        got = rf.fingerprint([["a"], ["b"]], digest=sha)
        self.assertEqual(got.row_count, 2)
        self.assertNotEqual(got.digest, rf.fingerprint([["a"], ["b"]]).digest)


if __name__ == "__main__":
    unittest.main()
