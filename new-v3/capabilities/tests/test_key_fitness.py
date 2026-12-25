import unittest

from key_fitness import (
    DUPLICATE_KEY,
    MISSING_KEY_COLUMN,
    NULL_KEY_PART,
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

    def test_an_empty_input_is_trivially_fit(self):
        report = check([], key_columns=("region",), declared_by=STATEMENT)
        self.assertTrue(report.ok)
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
        with self.assertRaises(ValueError) as caught:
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


if __name__ == "__main__":
    unittest.main()
