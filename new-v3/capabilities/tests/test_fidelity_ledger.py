import unittest

from fidelity_ledger import (
    ALTERED,
    DROPPED,
    KEPT,
    MISCOUNT,
    MISSING_UNIT,
    UNDECLARED_UNIT,
    Outcome,
    record,
    require_fidelity,
    verify,
)

VOCABULARY = ("outside-window", "unparseable", "truncated-field")

OUTCOMES = [
    Outcome("u-1", KEPT),
    Outcome("u-2", KEPT),
    Outcome("u-3", DROPPED, "outside-window"),
    Outcome("u-4", DROPPED, "unparseable"),
    Outcome("u-5", ALTERED, "truncated-field"),
]


def ledger():
    return record(OUTCOMES, vocabulary=VOCABULARY)


class ADropCarriesItsReason(unittest.TestCase):
    def test_a_drop_without_a_reason_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            record([Outcome("u-1", DROPPED)], vocabulary=VOCABULARY)
        self.assertIn("indistinguishable from a bug", str(caught.exception))

    def test_a_reason_outside_the_vocabulary_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            record([Outcome("u-1", DROPPED, "it looked odd")], vocabulary=VOCABULARY)
        self.assertIn("not in the declared vocabulary", str(caught.exception))

    def test_an_empty_vocabulary_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            record(OUTCOMES, vocabulary=())
        self.assertIn("cannot be counted", str(caught.exception))

    def test_reasons_are_counted(self):
        self.assertEqual(
            ledger().reasons,
            {"outside-window": 1, "unparseable": 1, "truncated-field": 1},
        )

    def test_a_kept_unit_carrying_a_reason_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            record([Outcome("u-1", KEPT, "outside-window")], vocabulary=VOCABULARY)
        self.assertIn("belongs to a drop", str(caught.exception))


class AnAlterationIsNotADrop(unittest.TestCase):
    def test_an_altered_unit_is_expected_in_the_output(self):
        # The defining property: a record that survived with a field truncated is
        # present in every count and wrong in a way no count shows.
        book = ledger()
        self.assertEqual(book.total_in, 5)
        self.assertEqual(book.total_out, 3)
        self.assertIn("u-5", book.altered)
        self.assertNotIn("u-5", book.dropped)

    def test_the_description_separates_the_three_dispositions(self):
        line = ledger().describe()
        self.assertIn("2 kept", line)
        self.assertIn("1 altered", line)
        self.assertIn("2 dropped", line)


class TheLedgerIsRecountedNotTrusted(unittest.TestCase):
    def test_a_matching_output_verifies(self):
        report = verify(ledger(), observed_units=["u-1", "u-2", "u-5"])
        self.assertTrue(report.ok)
        self.assertEqual(report.recounted_out, 3)

    def test_a_unit_the_ledger_says_survived_and_is_absent_is_a_defect(self):
        report = verify(ledger(), observed_units=["u-1", "u-2"])
        kinds = [d.kind for d in report.defects]
        self.assertIn(MISCOUNT, kinds)
        self.assertIn(MISSING_UNIT, kinds)
        self.assertEqual(
            next(d.subject for d in report.defects if d.kind == MISSING_UNIT), "u-5"
        )

    def test_a_unit_in_the_output_the_ledger_never_mentions_is_a_defect(self):
        report = verify(ledger(), observed_units=["u-1", "u-2", "u-5", "u-9"])
        details = {d.subject: d.detail for d in report.defects if d.kind == UNDECLARED_UNIT}
        self.assertIn("u-9", details)
        self.assertIn("not accounted for by the ledger at all", details["u-9"])

    def test_a_dropped_unit_present_in_the_output_is_a_defect(self):
        report = verify(ledger(), observed_units=["u-1", "u-2", "u-5", "u-3"])
        detail = next(d.detail for d in report.defects if d.subject == "u-3")
        self.assertIn("was dropped and it is in the output", detail)

    def test_the_total_is_recomputed_from_the_output(self):
        report = verify(ledger(), observed_units=["u-1"])
        miscount = next(d for d in report.defects if d.kind == MISCOUNT)
        self.assertIn("expects 3", miscount.detail)
        self.assertIn("1 were observed", miscount.detail)


class OutcomeValidation(unittest.TestCase):
    def test_a_repeated_unit_is_refused(self):
        with self.assertRaises(ValueError):
            record([Outcome("u-1", KEPT), Outcome("u-1", KEPT)], vocabulary=VOCABULARY)

    def test_an_unknown_disposition_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            record([Outcome("u-1", "maybe")], vocabulary=VOCABULARY)
        self.assertIn("maybe", str(caught.exception))

    def test_an_empty_outcome_set_builds_an_empty_ledger(self):
        book = record([], vocabulary=VOCABULARY)
        self.assertEqual((book.total_in, book.total_out), (0, 0))
        self.assertIn("no drops", book.describe())


class RequireFidelity(unittest.TestCase):
    def test_raises_with_the_ledger_description_in_the_message(self):
        with self.assertRaises(ValueError) as caught:
            require_fidelity(ledger(), observed_units=["u-1"])
        message = str(caught.exception)
        self.assertIn("5 in, 3 out", message)
        self.assertIn("outside-window: 1", message)

    def test_a_faithful_output_does_not_raise(self):
        self.assertTrue(
            require_fidelity(ledger(), observed_units=["u-1", "u-2", "u-5"]).ok
        )


if __name__ == "__main__":
    unittest.main()
