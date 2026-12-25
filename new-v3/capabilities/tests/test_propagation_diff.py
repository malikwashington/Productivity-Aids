import unittest

from propagation_diff import (
    ADDED,
    MODIFIED,
    STALE_CURRENCY,
    UNANSWERED_REFERENCE,
    UNINDEXED,
    Change,
    assert_propagated,
    inspect,
)


class StaleCurrency(unittest.TestCase):
    def test_content_changed_and_the_date_did_not(self):
        change = Change(
            "docs/reference.md", MODIFIED, currency_before="2024-01-05", currency_after="2024-01-05"
        )
        report = inspect([change])
        finding = report.of_kind(STALE_CURRENCY)[0]
        self.assertIn("2024-01-05", finding.detail)
        self.assertIn("claims to have said this since", finding.detail)

    def test_a_moved_date_is_clean(self):
        change = Change(
            "docs/reference.md", MODIFIED, currency_before="2024-01-05", currency_after="2026-12-23"
        )
        self.assertTrue(inspect([change]).ok)

    def test_a_file_that_carries_no_currency_date_is_not_demanded_to_have_one(self):
        self.assertTrue(inspect([Change("src/app.py", MODIFIED)]).ok)

    def test_an_added_file_is_not_checked_for_a_stalled_date(self):
        change = Change("new.md", ADDED, currency_before="2024-01-05", currency_after="2024-01-05")
        self.assertEqual(inspect([change]).of_kind(STALE_CURRENCY), ())


class Indexing(unittest.TestCase):
    def test_an_added_file_whose_index_was_not_touched_is_unindexed(self):
        change = Change("docs/new.md", ADDED, indexed_by="docs/INDEX.md")
        finding = inspect([change]).of_kind(UNINDEXED)[0]
        self.assertIn("cannot tell this from the file not existing", finding.detail)

    def test_touching_the_index_in_the_same_change_clears_it(self):
        change = Change("docs/new.md", ADDED, indexed_by="docs/INDEX.md")
        self.assertTrue(inspect([change], indexes_touched=("docs/INDEX.md",)).ok)

    def test_a_file_that_declares_no_index_is_not_checked(self):
        self.assertTrue(inspect([Change("docs/new.md", ADDED)]).ok)

    def test_a_modified_file_is_not_expected_to_touch_its_index(self):
        change = Change("docs/old.md", MODIFIED, indexed_by="docs/INDEX.md")
        self.assertEqual(inspect([change]).of_kind(UNINDEXED), ())


class ReferenceAnswering(unittest.TestCase):
    def test_a_new_reference_with_no_answer_is_one_way(self):
        change = Change("a.md", MODIFIED, references=("b.md",))
        finding = inspect([change]).of_kind(UNANSWERED_REFERENCE)[0]
        self.assertIn("one direction only", finding.detail)

    def test_both_sides_referencing_in_the_same_change_is_clean(self):
        changes = [
            Change("a.md", MODIFIED, references=("b.md",)),
            Change("b.md", MODIFIED, references=("a.md",)),
        ]
        self.assertTrue(inspect(changes).ok)

    def test_an_already_answered_reference_is_not_reported(self):
        change = Change("a.md", MODIFIED, references=("b.md",))
        report = inspect([change], existing_back_references=(("b.md", "a.md"),))
        self.assertTrue(report.ok)


class ScopeIsTheChange(unittest.TestCase):
    def test_only_the_supplied_changes_are_inspected(self):
        # The defining property: a whole-tree sweep reports hundreds of
        # pre-existing instances and gets muted; this reports what this change
        # introduced.
        report = inspect([Change("a.md", MODIFIED)])
        self.assertEqual(report.changes_inspected, 1)
        self.assertTrue(report.ok)

    def test_an_empty_change_set_is_clean(self):
        self.assertTrue(inspect([]).ok)

    def test_an_unknown_change_kind_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            inspect([Change("a.md", "renamed")])
        self.assertIn("renamed", str(caught.exception))


class AllThreeTogether(unittest.TestCase):
    def test_the_classes_are_reported_separately(self):
        changes = [
            Change("a.md", MODIFIED, currency_before="2024-01-01", currency_after="2024-01-01"),
            Change("b.md", ADDED, indexed_by="INDEX.md"),
            Change("c.md", MODIFIED, references=("d.md",)),
        ]
        report = inspect(changes)
        self.assertEqual(len(report.of_kind(STALE_CURRENCY)), 1)
        self.assertEqual(len(report.of_kind(UNINDEXED)), 1)
        self.assertEqual(len(report.of_kind(UNANSWERED_REFERENCE)), 1)


class AssertPropagated(unittest.TestCase):
    def test_raises_naming_the_path_and_the_count(self):
        with self.assertRaises(ValueError) as caught:
            assert_propagated([Change("docs/new.md", ADDED, indexed_by="INDEX.md")])
        message = str(caught.exception)
        self.assertIn("docs/new.md", message)
        self.assertIn("1 companion edit(s)", message)

    def test_a_fully_propagated_change_does_not_raise(self):
        assert_propagated(
            [Change("docs/new.md", ADDED, indexed_by="INDEX.md")],
            indexes_touched=("INDEX.md",),
        )


if __name__ == "__main__":
    unittest.main()
