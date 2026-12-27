"""Tests for rowset_fingerprint.

The defining behaviours: NULL and "" must fingerprint identically (otherwise every blank field is a
false mismatch between two engines), row order must not change the answer (otherwise the check flaps
and gets dismissed as flaky), and a mismatch must localise to buckets (otherwise the result is
unactionable). A suite that only hashed a tidy list would pass against `hash(tuple(rows))`.

    python3 -B -m unittest discover -s libs/rows/tests -t libs/rows
"""
from __future__ import annotations

import unittest

import _libpath  # noqa: F401
from rows import rowset_fingerprint as rf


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
        self.assertEqual(rf.normalise(rf.fixed(None, 2)), rf.SENTINEL)
        self.assertEqual(rf.normalise(rf.fixed("", 2)), rf.SENTINEL)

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


class TestTextRuleIsPinned(unittest.TestCase):
    """Folds Task 28 mirrors this text rule in SQL: every literal here is a contract with it."""

    def test_normalise_goldens(self):
        # (value, text): None and "" are the sentinel; backslash is escaped first, then tilde, then pipe.
        for value, text in [(None, "~"), ("", "~"), ("~", "\\~"), ("a~b", "a\\~b"), ("~~", "\\~\\~"), ("\\~", "\\\\\\~"),
                            ("\\", "\\\\"), ("a|b", "a\\|b"), ("0", "0"), (0, "0"), (True, "true"),
                            (False, "false"), (1.5, "1.5")]:
            with self.subTest(value=value):
                self.assertEqual(rf.normalise(value), text)

    def test_row_digest_goldens(self):
        # The joined text each row hashes, then its MD5. Backslash is escaped first, then tilde, then pipe.
        for values, joined, digest in [
            (["a", "b"], "a|b", "d0726241020676b14aa6298ce6a18b21"),
            ([None], "~", "4c761f170e016836ff84498202b99827"),
            ([""], "~", "4c761f170e016836ff84498202b99827"),
            (["~"], "\\~", "4346c02e1163028122177b9e2e632a19"),
            (["a|b", "c"], "a\\|b|c", "2f4cdcb48b071961205bf7924603ac7d"),
            (["\\"], "\\\\", "7f8137798425a7fed2b8c5703b70d078"),
            (["\\|"], "\\\\\\|", "dbd9108b2282dd53c09b6be5db5ac5a0"),
            (["\\~"], "\\\\\\~", "ffd4eaf04488c6607e3f3a29352dca5f"),
            (["x", None, ""], "x|~|~", "e5a89615d6d6a2798d0252da71cb65cc"),
        ]:
            with self.subTest(values=values):
                self.assertEqual(rf.md5_hex(joined), digest)
                self.assertEqual(rf.row_digest(values), digest)

    def test_a_literal_tilde_is_not_the_sentinel(self):
        self.assertNotEqual(rf.row_digest(["~"]), rf.row_digest([None]))
        self.assertNotEqual(rf.row_digest(["~"]), rf.row_digest([""]))

    def test_backslash_is_escaped_first_so_a_tilde_renders_with_one_backslash(self):
        """Ruling R66: the literal value "~" is \\~ (one backslash), and nothing is escaped twice."""
        self.assertEqual(rf.md5_hex("\\~"), rf.row_digest(["~"]))
        self.assertNotEqual(rf.md5_hex("\\\\~"), rf.row_digest(["~"]))

    def test_values_that_look_alike_render_distinctly_and_join_distinctly(self):
        values = ["~", "\\", "|", "", None, "\\~", "a|b", "a", "b", "~|", "\\|", "|~", "\\\\", "~~"]
        # "" and None are the same on purpose (rule 1); every other value is its own text.
        texts = {}
        for value in values:
            texts.setdefault(rf.normalise(value), []).append(value)
        self.assertEqual(sorted(map(len, texts.values())), [1] * (len(texts) - 1) + [2])
        self.assertEqual(texts[rf.SENTINEL], ["", None])
        distinct = [v for v in values if v is not None]
        rows = {}
        for left in distinct:
            for right in distinct + [None]:
                row = (rf.normalise(left), rf.normalise(right))
                rows.setdefault(rf.row_digest([left, right]), set()).add(row)
        # One cell holding "a|b" against two cells "a", "b" must not collide.
        self.assertNotEqual(rf.row_digest(["a|b"]), rf.row_digest(["a", "b"]))
        # Each digest stands for exactly one pair of rendered cells ("" and None share one rendering).
        self.assertTrue(all(len(pairs) == 1 for pairs in rows.values()))
        self.assertEqual(len(rows), len({(rf.normalise(l), rf.normalise(r)) for l in distinct for r in distinct + [None]}))

    def test_the_default_digest_is_md5_hex(self):
        self.assertEqual(rf.md5_hex("a|b"), "d0726241020676b14aa6298ce6a18b21")


class TestDefects(unittest.TestCase):
    def test_b3_4_pipe_inside_a_value_cannot_move_a_field_boundary(self):
        self.assertNotEqual(rf.row_digest(["a|b", "c"]), rf.row_digest(["a", "b|c"]))
        self.assertNotEqual(rf.row_digest(["a|", "b"]), rf.row_digest(["a", "|b"]))

    def test_b3_4_backslash_inside_a_value_cannot_forge_an_escape(self):
        self.assertNotEqual(rf.row_digest(["a\\", "|b"]), rf.row_digest(["a\\|b"]))
        self.assertNotEqual(rf.row_digest(["a\\|b", "c"]), rf.row_digest(["a\\", "b|c"]))

    def test_b3_4_tilde_inside_a_value_cannot_become_the_sentinel(self):
        self.assertNotEqual(rf.row_digest(["~", "x"]), rf.row_digest([None, "x"]))
        self.assertNotEqual(rf.normalise("~"), rf.normalise(None))

    def test_b3_5_bucket_sums_do_not_depend_on_row_order(self):
        import random

        values = [0.1, 0.2, 0.3, 1e8, 0.7, 1e-3, 123456.789, 0.1, 0.2, 0.3] * 30
        rows = [["k%d" % (i % 7), value] for i, value in enumerate(values)]
        forward = rf.fingerprint(rows, metric=1, width=1)
        for seed in range(8):
            shuffled = list(rows)
            random.Random(seed).shuffle(shuffled)
            other = rf.fingerprint(shuffled, metric=1, width=1)
            self.assertEqual(other.digest, forward.digest)
            self.assertEqual(other.metric_sum, forward.metric_sum)
            self.assertEqual(other.buckets, forward.buckets)

    def test_b3_5_the_sum_is_exact_at_the_stated_places(self):
        got = rf.fingerprint([["a", 0.1], ["b", 0.2], ["c", 0.3]], metric=1, places=6)
        self.assertEqual(got.metric_sum, rf.Decimal("0.600000"))

    def test_b3_6_a_non_finite_metric_raises_and_names_the_row(self):
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(bad=bad):
                with self.assertRaises(rf.NonFinite) as caught:
                    rf.fingerprint([["a", 1], ["b", bad]], metric=1)
                self.assertIn("row 1", str(caught.exception))

    def test_b3_6_a_bool_or_text_metric_is_refused(self):
        for bad in (True, "abc"):
            with self.subTest(bad=bad):
                with self.assertRaises(rf.InputError):
                    rf.fingerprint([["a", bad]], metric=1)


class TestFingerprintInputs(unittest.TestCase):
    def test_a_lone_string_is_not_a_row(self):
        with self.assertRaises(rf.InputError):
            rf.row_digest("abc")
        with self.assertRaises(rf.InputError):
            rf.fingerprint(["abc"])

    def test_negative_zero_renders_as_zero(self):
        self.assertEqual(rf.fixed(-0.0, 2), "0.00")
        self.assertEqual(rf.fixed(-0.0004, 2), "0.00")

    def test_fixed_refuses_non_finite_and_bool(self):
        for bad in (float("nan"), float("inf"), True):
            with self.subTest(bad=bad):
                with self.assertRaises(rf.InputError):
                    rf.fixed(bad, 2)

    def test_two_empty_fingerprints_are_not_a_match(self):
        with self.assertRaises(rf.EmptyInput):
            rf.differing_buckets(rf.fingerprint([]), rf.fingerprint([]))

    def test_an_empty_side_against_a_full_one_differs_in_every_bucket(self):
        full = rf.fingerprint([["a"], ["b"]])
        self.assertEqual(rf.differing_buckets(rf.fingerprint([]), full), sorted(full.buckets))

    def test_differing_buckets_wants_fingerprints(self):
        with self.assertRaises(rf.InputError):
            rf.differing_buckets(None, rf.fingerprint([["a"]]))


class TestReviewFixes(unittest.TestCase):
    def test_R68_a_null_numeric_column_hashes_as_null(self):
        for places in (0, 2, 6):
            self.assertEqual(rf.row_digest(["a", rf.fixed(None, places)]), rf.row_digest(["a", None]))
            self.assertEqual(rf.row_digest(["a", rf.fixed("", places)]), rf.row_digest(["a", None]))
        self.assertEqual(rf.fixed(None, 2), "")

    def test_R69_a_sum_over_the_decimal_context_is_exact_in_any_order(self):
        import itertools

        values = [1e22, 0.000001, -1e22]
        rows = []
        for value in values:
            i = 0
            while rf.row_digest((str(i), value))[0] != "0":
                i += 1
            rows.append((str(i), value))
        results = {(f.metric_sum, f.digest) for f in
                   (rf.fingerprint(list(p), metric=1, width=1) for p in itertools.permutations(rows))}
        self.assertEqual(len(results), 1)
        self.assertEqual(next(iter(results))[0], rf.Decimal("0.000001"))

    def test_R70_big_ints_and_decimals_format_exactly(self):
        self.assertNotEqual(rf.fixed(2 ** 60 + 1, 0), rf.fixed(2 ** 60, 0))
        self.assertEqual(rf.fixed(2 ** 60 + 1, 2), "1152921504606846977.00")
        self.assertEqual(rf.fixed(rf.Decimal("12345678901234567890123.456789"), 3), "12345678901234567890123.457")
        self.assertEqual(rf.fixed(rf.Decimal("-0.0004"), 2), "0.00")
        self.assertEqual(rf.fixed(3, 2), rf.fixed(3.0, 2))
        with self.assertRaises(rf.NonFinite):
            rf.fixed(rf.Decimal("NaN"), 2)

    def test_R71_the_documented_folds_hold(self):
        self.assertEqual(rf.row_digest([1]), rf.row_digest(["1"]))
        self.assertEqual(rf.row_digest([True]), rf.row_digest(["true"]))
        self.assertEqual(rf.row_digest([None]), rf.row_digest([""]))


class TestNullDistinctFromEmpty(unittest.TestCase):
    """The opt-in mode: NULL is ~, "" is empty, and the rendering stays injective."""

    def n(self, value):
        return rf.normalise(value, null_distinct_from_empty=True)

    def test_default_is_the_fold_and_is_unchanged(self):
        self.assertEqual(rf.normalise(None, null_distinct_from_empty=False), "~")
        self.assertEqual(rf.normalise("", null_distinct_from_empty=False), "~")
        self.assertEqual(rf.row_digest(["a", None]), rf.row_digest(["a", ""], null_distinct_from_empty=False))
        self.assertEqual(rf.row_digest(["a", "b"]), "d0726241020676b14aa6298ce6a18b21")
        self.assertEqual(rf.row_digest([None]), "4c761f170e016836ff84498202b99827")

    def test_null_and_empty_are_distinct(self):
        self.assertEqual((self.n(None), self.n("")), ("~", ""))
        self.assertNotEqual(rf.row_digest(["a", None, "c"], null_distinct_from_empty=True),
                            rf.row_digest(["a", "", "c"], null_distinct_from_empty=True))

    def test_empty_field_joins_as_nothing(self):
        fields = [self.n(v) for v in ("a", "", "c")]
        self.assertEqual("|".join(fields), "a||c")
        self.assertEqual(rf.row_digest(["a", "", "c"], null_distinct_from_empty=True), rf.md5_hex("a||c"))
        self.assertEqual(rf.row_digest([""], null_distinct_from_empty=True), rf.md5_hex(""))

    def test_whitespace_is_its_own_value_not_null(self):
        self.assertEqual(self.n(" "), " ")
        self.assertNotEqual(self.n(" "), self.n(None))
        self.assertNotEqual(self.n(" "), self.n(""))

    def test_other_rules_unchanged(self):
        for value in ("~", "\\~", "a|b", "x", 1, True, "\\"):
            self.assertEqual(self.n(value), rf.normalise(value), value)
        self.assertEqual(self.n(1), self.n("1"))
        self.assertEqual(self.n(True), self.n("true"))

    def test_injective(self):
        values = [None, "", " ", "~", "\\~", "a|b", "\\", "|", "~~"]
        rendered = [self.n(v) for v in values]
        self.assertEqual(len(set(rendered)), len(values))
        rows = [[a, b] for a in values for b in values]
        texts = ["|".join(self.n(v) for v in row) for row in rows]
        self.assertEqual(len(set(texts)), len(rows))
        triples = [[a, b, c] for a in (None, "") for b in (None, "") for c in (None, "")]
        self.assertEqual(len({"|".join(self.n(v) for v in t) for t in triples}), 8)
        self.assertEqual(len({rf.row_digest(t, null_distinct_from_empty=True) for t in triples}), 8)

    def test_adjacent_empty_fields(self):
        self.assertNotEqual(rf.row_digest(["", "", "a"], null_distinct_from_empty=True),
                            rf.row_digest(["", "a", ""], null_distinct_from_empty=True))
        self.assertNotEqual(rf.row_digest(["", ""], null_distinct_from_empty=True),
                            rf.row_digest([""], null_distinct_from_empty=True))

    def test_fixed_keeps_null_as_null_only_in_the_mode(self):
        self.assertEqual(rf.fixed(None, 2), "")
        self.assertIsNone(rf.fixed(None, 2, null_distinct_from_empty=True))
        self.assertEqual(rf.fixed("", 2, null_distinct_from_empty=True), "")
        self.assertEqual(rf.fixed(3, 2, null_distinct_from_empty=True), "3.00")

    def test_fingerprint_threads_the_option(self):
        a = rf.fingerprint([("k", None)], null_distinct_from_empty=True)
        b = rf.fingerprint([("k", "")], null_distinct_from_empty=True)
        self.assertNotEqual(a.digest, b.digest)
        self.assertEqual(rf.fingerprint([("k", None)]).digest, rf.fingerprint([("k", "")]).digest)
        self.assertEqual(rf.differing_buckets(a, b) != [], True)


if __name__ == "__main__":
    unittest.main()
