import unittest

from router_reachability import (
    CONTRADICTION,
    LIVE,
    MOVED,
    PLANNED,
    PROSE_STATUS,
    RETIRED,
    UNKNOWN_STATUS,
    UNRESOLVED,
    Entry,
    assert_reachable,
    check,
)

REAL = frozenset({"domains/alpha", "domains/beta"})


def resolves(target):
    return target in REAL


class Resolution(unittest.TestCase):
    def test_a_resolving_entry_is_clean(self):
        report = check([Entry("alpha", "domains/alpha", LIVE)], resolves=resolves)
        self.assertTrue(report.ok)
        self.assertEqual(report.resolved, 1)

    def test_an_entry_with_no_status_at_all_resolving_is_clean(self):
        self.assertTrue(check([Entry("alpha", "domains/alpha")], resolves=resolves).ok)

    def test_an_unresolved_entry_with_no_status_is_a_finding(self):
        report = check([Entry("gamma", "domains/gamma")], resolves=resolves)
        defect = report.of_kind(UNRESOLVED)[0]
        self.assertIn("as nothing to a machine", defect.detail)

    def test_a_live_status_does_not_excuse_a_missing_target(self):
        report = check([Entry("gamma", "domains/gamma", LIVE)], resolves=resolves)
        self.assertIn("does not excuse", report.of_kind(UNRESOLVED)[0].detail)


class StatusMustBeMachineReadable(unittest.TestCase):
    def test_a_prose_status_is_its_own_class(self):
        # The defining property: a status column written in prose makes the table
        # look maintained while carrying no enforceable claim.
        report = check(
            [Entry("gamma", "domains/gamma", "coming soon")], resolves=resolves
        )
        defect = report.of_kind(PROSE_STATUS)[0]
        self.assertIn("nobody can gate on", defect.detail)

    def test_a_single_word_token_outside_the_set_is_unknown_not_prose(self):
        report = check([Entry("gamma", "domains/gamma", "pending")], resolves=resolves)
        self.assertEqual(len(report.of_kind(UNKNOWN_STATUS)), 1)

    def test_a_typo_in_a_known_token_is_a_finding_rather_than_a_pass(self):
        report = check([Entry("gamma", "domains/gamma", "retied")], resolves=resolves)
        self.assertFalse(report.ok)
        self.assertEqual(report.excused, 0)

    def test_an_empty_status_cell_is_not_a_status(self):
        report = check([Entry("gamma", "domains/gamma", "   ")], resolves=resolves)
        self.assertEqual(len(report.of_kind(UNRESOLVED)), 1)


class ExcusingAMissingTarget(unittest.TestCase):
    def test_planned_excuses_a_target_that_does_not_exist_yet(self):
        report = check([Entry("gamma", "domains/gamma", PLANNED)], resolves=resolves)
        self.assertTrue(report.ok)
        self.assertEqual(report.excused, 1)

    def test_retired_excuses_a_target_that_is_gone(self):
        self.assertTrue(check([Entry("old", "domains/old", RETIRED)], resolves=resolves).ok)

    def test_the_vocabulary_can_be_replaced(self):
        statuses = {"shipped": False, "proposed": True}
        report = check(
            [Entry("gamma", "domains/gamma", "proposed")], resolves=resolves, statuses=statuses
        )
        self.assertTrue(report.ok)

    def test_an_empty_vocabulary_is_refused(self):
        with self.assertRaises(ValueError):
            check([Entry("a", "domains/alpha")], resolves=resolves, statuses={})


class Contradictions(unittest.TestCase):
    def test_a_resolving_target_declared_retired_is_a_contradiction(self):
        report = check([Entry("alpha", "domains/alpha", RETIRED)], resolves=resolves)
        defect = report.of_kind(CONTRADICTION)[0]
        self.assertIn("declared gone", defect.detail)

    def test_a_resolving_target_declared_planned_is_a_contradiction(self):
        report = check([Entry("alpha", "domains/alpha", PLANNED)], resolves=resolves)
        self.assertEqual(len(report.of_kind(CONTRADICTION)), 1)

    def test_moved_is_allowed_to_resolve_because_a_forwarding_entry_exists(self):
        report = check([Entry("alpha", "domains/alpha", MOVED)], resolves=resolves)
        self.assertTrue(report.ok)


class ResolutionIsInjected(unittest.TestCase):
    def test_the_predicate_is_what_knows_the_tree(self):
        seen = []

        def record(target):
            seen.append(target)
            return True

        check([Entry("a", "domains/anything")], resolves=record)
        self.assertEqual(seen, ["domains/anything"])


class AssertReachable(unittest.TestCase):
    def test_raises_with_the_counts_in_the_message(self):
        entries = [
            Entry("alpha", "domains/alpha", LIVE),
            Entry("gamma", "domains/gamma"),
            Entry("delta", "domains/delta", PLANNED),
        ]
        with self.assertRaises(ValueError) as caught:
            assert_reachable(entries, resolves=resolves)
        message = str(caught.exception)
        self.assertIn("1 resolved", message)
        self.assertIn("1 excused", message)
        self.assertIn("gamma", message)

    def test_a_clean_table_does_not_raise(self):
        assert_reachable([Entry("alpha", "domains/alpha", LIVE)], resolves=resolves)


if __name__ == "__main__":
    unittest.main()
