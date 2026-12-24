import unittest

from fitness_envelope import (
    ABSENT,
    COVERED,
    NO_CLAIM,
    coverage,
    envelope,
    error_classes,
)


class AnUnreadableResponseIsARow(unittest.TestCase):
    def test_a_parse_failure_becomes_a_no_claim_row(self):
        # The defining property: otherwise it is indistinguishable from a subject
        # with no data and from one never looked at.
        row = envelope("s-1", error=ValueError("unexpected token"), raw="{broken")
        self.assertEqual(row.coverage, NO_CLAIM)
        self.assertFalse(row.claims_anything)
        self.assertEqual(row.error_type, "ValueError")
        self.assertIn("unexpected token", row.error_message)

    def test_the_no_claim_value_is_not_a_null(self):
        row = envelope("s-1", error=ValueError("x"))
        self.assertIsNotNone(row.coverage)
        self.assertNotEqual(row.coverage, "")

    def test_a_covered_row_carries_its_payload(self):
        row = envelope("s-1", payload={"value": 3}, raw='{"value": 3}')
        self.assertEqual(row.coverage, COVERED)
        self.assertEqual(row.payload, {"value": 3})

    def test_a_genuine_absence_is_its_own_value(self):
        row = envelope("s-1", absent=True, raw="[]")
        self.assertEqual(row.coverage, ABSENT)
        self.assertTrue(row.claims_anything)

    def test_a_row_with_no_statement_at_all_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            envelope("s-1")
        self.assertIn("say which of the three it is", str(caught.exception))

    def test_both_a_payload_and_an_error_is_refused(self):
        with self.assertRaises(ValueError):
            envelope("s-1", payload={}, error=ValueError("x"))

    def test_an_unnamed_subject_is_refused(self):
        with self.assertRaises(ValueError):
            envelope("", payload={})


class TheRawEnvelopeIsCapped(unittest.TestCase):
    def test_a_long_envelope_is_truncated_with_its_true_length(self):
        row = envelope("s-1", error=ValueError("x"), raw="y" * 2000, cap=100)
        self.assertEqual(row.raw_length, 2000)
        self.assertIn("100 of 2000 characters", row.raw_excerpt)

    def test_a_short_envelope_is_kept_whole(self):
        row = envelope("s-1", error=ValueError("x"), raw="{broken")
        self.assertEqual(row.raw_excerpt, "{broken")

    def test_a_cap_below_one_is_refused(self):
        with self.assertRaises(ValueError):
            envelope("s-1", error=ValueError("x"), raw="y", cap=0)


class CoverageCountsThreeThings(unittest.TestCase):
    def test_no_claim_never_joins_the_absent_count(self):
        # A report saying "30 covered, 200,000 none" is only truthful if none
        # means none.
        rows = [
            envelope("a", payload={}),
            envelope("b", absent=True),
            envelope("c", error=ValueError("x")),
        ]
        counts = coverage(rows)
        self.assertEqual((counts.covered, counts.absent, counts.no_claim), (1, 1, 1))
        self.assertEqual(counts.total, 3)

    def test_a_run_with_unreadable_rows_is_not_honest_about_absence(self):
        rows = [envelope("a", absent=True), envelope("b", error=ValueError("x"))]
        counts = coverage(rows)
        self.assertFalse(counts.honest)
        self.assertIn("different answers", counts.describe())

    def test_a_run_with_no_unreadable_rows_is_honest(self):
        rows = [envelope("a", payload={}), envelope("b", absent=True)]
        self.assertTrue(coverage(rows).honest)

    def test_an_unrecognised_coverage_value_is_refused(self):
        rows = [envelope("a", payload={})._replace(coverage="maybe")]
        with self.assertRaises(ValueError):
            coverage(rows)

    def test_an_empty_row_set_counts_zero_of_everything(self):
        counts = coverage([])
        self.assertEqual(counts.total, 0)
        self.assertTrue(counts.honest)


class ErrorsAreGroupedByType(unittest.TestCase):
    def test_one_bug_across_many_rows_is_one_group(self):
        rows = [envelope("s-%d" % n, error=ValueError("same")) for n in range(5)]
        self.assertEqual(error_classes(rows), {"ValueError": 5})

    def test_different_errors_stay_distinguishable(self):
        rows = [
            envelope("a", error=ValueError("x")),
            envelope("b", error=KeyError("y")),
            envelope("c", error=ValueError("z")),
        ]
        self.assertEqual(error_classes(rows), {"ValueError": 2, "KeyError": 1})

    def test_covered_rows_contribute_no_error_class(self):
        self.assertEqual(error_classes([envelope("a", payload={})]), {})


if __name__ == "__main__":
    unittest.main()
