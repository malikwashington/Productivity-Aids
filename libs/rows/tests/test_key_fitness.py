import unittest

import _libpath  # noqa: F401
from ground_rules.errors import DuplicateName, InputError, LoneString, Unsatisfied
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS
from rows.key_fitness import (
    DUPLICATE_KEY,
    MISSING_KEY_COLUMN,
    NULL_KEY_PART,
    VERDICT_OF,
    assert_fit,
    check,
)

STATEMENT = "load_target.sql:MERGE ON t.region = s.region AND t.period = s.period"


def rows(*pairs):
    return [{"region": region, "period": period, "v": index} for index, (region, period) in enumerate(pairs)]


class UniquenessIsCheckedOnTheInput(unittest.TestCase):
    def test_a_unique_key_is_fit(self):
        report = check(
            rows(("a", 1), ("a", 2), ("b", 1)),
            key_columns=("region", "period"),
            declared_by=STATEMENT,
        )
        self.assertTrue(report.ok)
        self.assertEqual((report.rows, report.distinct_keys), (3, 3))

    def test_a_duplicated_key_is_reported_with_its_value(self):
        # The defining property: by the time it shows in the output the losing
        # rows are gone and the output is internally consistent.
        report = check(
            rows(("a", 1), ("a", 1), ("b", 1)),
            key_columns=("region", "period"),
            declared_by=STATEMENT,
        )
        defect = report.of_kind(DUPLICATE_KEY)[0]
        self.assertEqual(defect.key_value, ("a", 1))
        self.assertEqual(defect.occurrences, 2)
        self.assertIn("non-deterministic", defect.detail)

    def test_a_single_column_key_works(self):
        report = check(
            rows(("a", 1), ("a", 2)), key_columns=("region",), declared_by=STATEMENT
        )
        self.assertFalse(report.ok)

    def test_b2_D23_an_empty_input_is_undersampled_not_fit(self):
        report = check([], key_columns=("region",), declared_by=STATEMENT)
        self.assertFalse(report.ok)
        self.assertEqual(report.verdict, INCONCLUSIVE)
        self.assertEqual(report.rows, 0)


class TheValuesAreNamed(unittest.TestCase):
    def test_several_duplicates_are_listed_most_frequent_first(self):
        data = rows(("a", 1), ("a", 1), ("a", 1), ("b", 2), ("b", 2))
        report = check(data, key_columns=("region", "period"), declared_by=STATEMENT)
        duplicates = [d for d in report.defects if d.kind == DUPLICATE_KEY]
        self.assertEqual(duplicates[0].occurrences, 3)
        self.assertEqual(duplicates[1].occurrences, 2)

    def test_the_sample_is_limited_and_the_remainder_is_counted(self):
        data = []
        for index in range(20):
            data.extend([{"region": "r%d" % index, "period": 1}] * 2)
        report = check(
            data, key_columns=("region", "period"), declared_by=STATEMENT, sample_limit=5
        )
        listed = [d for d in report.defects if d.kind == DUPLICATE_KEY]
        self.assertEqual(len(listed), 6)  # five values plus the remainder line
        self.assertIn("15 further duplicate", listed[-1].detail)

    def test_a_sample_limit_below_one_is_refused(self):
        with self.assertRaises(ValueError):
            check(rows(("a", 1)), key_columns=("region",), declared_by=STATEMENT, sample_limit=0)


class TheKeyIsBoundToItsStatement(unittest.TestCase):
    def test_an_unbound_key_is_refused(self):
        # A key discovered by profiling stops being checked by the very change
        # that breaks it.
        with self.assertRaises(ValueError) as caught:
            check(rows(("a", 1)), key_columns=("region",), declared_by="")
        self.assertIn("profiled out of the data", str(caught.exception))

    def test_the_statement_travels_with_the_report(self):
        report = check(rows(("a", 1)), key_columns=("region",), declared_by=STATEMENT)
        self.assertEqual(report.declared_by, STATEMENT)
        self.assertIn(STATEMENT, report.describe())

    def test_an_empty_key_is_refused(self):
        with self.assertRaises(ValueError):
            check(rows(("a", 1)), key_columns=(), declared_by=STATEMENT)


class MissingAndNullKeyParts(unittest.TestCase):
    def test_a_key_column_the_input_does_not_carry_is_reported_once(self):
        data = [{"region": "a"}, {"region": "b"}]
        report = check(data, key_columns=("region", "period"), declared_by=STATEMENT)
        missing = [d for d in report.defects if d.kind == MISSING_KEY_COLUMN]
        self.assertEqual(len(missing), 1)
        self.assertIn("cannot match anything", missing[0].detail)

    def test_a_null_key_part_is_reported_once_per_column(self):
        data = [{"region": None, "period": 1}, {"region": None, "period": 2}]
        report = check(data, key_columns=("region", "period"), declared_by=STATEMENT)
        nulls = [d for d in report.defects if d.kind == NULL_KEY_PART]
        self.assertEqual(len(nulls), 1)
        self.assertIn("a null never matches", nulls[0].detail)

    def test_rows_missing_a_key_column_are_not_counted_as_duplicates(self):
        data = [{"region": "a"}, {"region": "a"}]
        report = check(data, key_columns=("region", "period"), declared_by=STATEMENT)
        self.assertEqual([d.kind for d in report.defects], [MISSING_KEY_COLUMN])


class NothingIsDeduplicated(unittest.TestCase):
    def test_the_input_is_returned_untouched(self):
        data = rows(("a", 1), ("a", 1))
        check(data, key_columns=("region", "period"), declared_by=STATEMENT)
        self.assertEqual(len(data), 2)


class AssertFit(unittest.TestCase):
    def test_raises_with_the_statement_and_the_duplicate(self):
        with self.assertRaises(Unsatisfied) as caught:
            assert_fit(
                rows(("a", 1), ("a", 1)),
                key_columns=("region", "period"),
                declared_by=STATEMENT,
            )
        message = str(caught.exception)
        self.assertIn(STATEMENT, message)
        self.assertIn("appears 2 times", message)

    def test_a_fit_key_does_not_raise(self):
        assert_fit(
            rows(("a", 1), ("b", 1)), key_columns=("region", "period"), declared_by=STATEMENT
        )


class Verdict(unittest.TestCase):
    def test_a_fit_key_passes(self):
        report = check(rows(("a", 1), ("b", 1)), key_columns=("region", "period"), declared_by=STATEMENT)
        self.assertEqual(report.verdict, PASS)
        self.assertTrue(report.ok)

    def test_a_duplicate_fails(self):
        report = check(rows(("a", 1), ("a", 1)), key_columns=("region", "period"), declared_by=STATEMENT)
        self.assertEqual(report.verdict, FAIL)

    def test_every_defect_kind_maps_to_fail(self):
        self.assertEqual(VERDICT_OF, {DUPLICATE_KEY: FAIL, MISSING_KEY_COLUMN: FAIL, NULL_KEY_PART: FAIL})

    def test_assert_fit_on_nothing_is_unsatisfied_and_inconclusive(self):
        with self.assertRaises(Unsatisfied) as caught:
            assert_fit([], key_columns=("region",), declared_by=STATEMENT)
        self.assertEqual(caught.exception.verdict, INCONCLUSIVE)

    def test_assert_fit_carries_the_report(self):
        with self.assertRaises(Unsatisfied) as caught:
            assert_fit(rows(("a", 1), ("a", 1)), key_columns=("region", "period"), declared_by=STATEMENT)
        self.assertEqual(caught.exception.verdict, FAIL)
        self.assertEqual(caught.exception.result.distinct_keys, 1)


class KeysAreEncodedNotRendered(unittest.TestCase):
    def test_b2_D23_one_and_true_are_different_keys(self):
        data = [{"id": 1}, {"id": True}]
        report = check(data, key_columns=("id",), declared_by=STATEMENT)
        self.assertEqual(report.verdict, PASS)
        self.assertEqual(report.distinct_keys, 2)

    def test_b2_D23_none_and_empty_string_are_different_keys(self):
        report = check([{"id": ""}, {"id": None}], key_columns=("id",), declared_by=STATEMENT)
        self.assertEqual(report.distinct_keys, 2)

    def test_b2_D23_one_and_one_point_zero_are_different_keys(self):
        report = check([{"id": 1}, {"id": 1.0}], key_columns=("id",), declared_by=STATEMENT)
        self.assertEqual(report.distinct_keys, 2)

    def test_b2_D23_an_unhashable_part_is_counted_not_crashed_on(self):
        data = [{"id": [1, 2]}, {"id": [1, 2]}, {"id": [3]}]
        report = check(data, key_columns=("id",), declared_by=STATEMENT)
        self.assertEqual(report.verdict, FAIL)
        self.assertEqual(report.of_kind(DUPLICATE_KEY)[0].occurrences, 2)
        self.assertEqual(report.distinct_keys, 2)

    def test_b2_D23_values_with_one_repr_stay_distinct_when_their_types_differ(self):
        class Odd:
            def __init__(self, tag):
                self.tag = tag

            def __repr__(self):
                return "same"

        class Other(Odd):
            pass

        report = check([{"id": Odd(1)}, {"id": Other(2)}], key_columns=("id",), declared_by=STATEMENT)
        self.assertEqual(report.distinct_keys, 2)

    def test_b2_D23_a_part_whose_repr_raises_is_not_a_crash(self):
        class Broken:
            def __repr__(self):
                raise RuntimeError("no repr")

        report = check([{"id": Broken()}, {"id": Broken()}], key_columns=("id",), declared_by=STATEMENT)
        self.assertEqual(report.distinct_keys, 2)

    def test_two_columns_cannot_be_shifted_into_each_other(self):
        data = [{"a": "x|y", "b": "z"}, {"a": "x", "b": "y|z"}, {"a": "x", "b": "y", "c": 1}]
        report = check(data, key_columns=("a", "b"), declared_by=STATEMENT)
        self.assertEqual(report.verdict, PASS)


class InputsAreChecked(unittest.TestCase):
    def test_a_lone_string_is_not_the_rows(self):
        with self.assertRaises(LoneString):
            check("abc", key_columns=("a",), declared_by=STATEMENT)

    def test_a_lone_string_is_not_the_key_columns(self):
        with self.assertRaises(InputError):
            check([{"region": 1}], key_columns="region", declared_by=STATEMENT)

    def test_a_repeated_key_column_is_refused(self):
        with self.assertRaises(DuplicateName):
            check([{"region": 1}], key_columns=("region", "region"), declared_by=STATEMENT)

    def test_a_row_that_is_not_a_mapping_is_refused(self):
        with self.assertRaises(InputError):
            check([("a", 1)], key_columns=("region",), declared_by=STATEMENT)

    def test_a_blank_statement_is_refused(self):
        for bad in ("", "  ", None, 3):
            with self.subTest(bad=bad):
                with self.assertRaises(InputError):
                    check([{"region": 1}], key_columns=("region",), declared_by=bad)

    def test_a_non_integer_sample_limit_is_refused(self):
        for bad in (float("nan"), True, "5", 2.5):
            with self.subTest(bad=bad):
                with self.assertRaises(InputError):
                    check([{"region": 1}], key_columns=("region",), declared_by=STATEMENT, sample_limit=bad)


if __name__ == "__main__":
    unittest.main()
