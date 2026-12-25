import unittest

from history_sweep import (
    CLEAN,
    FOUND,
    INCOMPLETE,
    Finding,
    Unreadable,
    adjudicate,
    report_lines,
    require_clean,
)

REVISIONS = ["rev-1", "rev-2", "rev-3", "rev-4"]


class AnIncompleteSweepIsNotClean(unittest.TestCase):
    def test_an_unscanned_revision_makes_the_sweep_incomplete(self):
        # The defining property: zero findings over 40% of history is the output
        # everybody quotes.
        verdict = adjudicate([], declared_revisions=REVISIONS, scanned_revisions=["rev-1", "rev-2"])
        self.assertEqual(verdict.status, INCOMPLETE)
        self.assertIn("never scanned", verdict.reason)
        self.assertFalse(verdict.ok)

    def test_an_unreadable_object_is_a_finding_about_the_scan(self):
        verdict = adjudicate(
            [],
            declared_revisions=REVISIONS,
            scanned_revisions=REVISIONS,
            unreadable=[Unreadable("rev-2", "blob-abc", "could not decode")],
        )
        self.assertEqual(verdict.status, INCOMPLETE)
        self.assertIn("a hole is a finding about the scan", verdict.reason)

    def test_incompleteness_outranks_a_clean_result(self):
        verdict = adjudicate(
            [], declared_revisions=REVISIONS, scanned_revisions=["rev-1"]
        )
        self.assertNotEqual(verdict.status, CLEAN)

    def test_incompleteness_is_reported_even_alongside_findings(self):
        verdict = adjudicate(
            [Finding("rev-1", "config/env", "credential-shaped-name")],
            declared_revisions=REVISIONS,
            scanned_revisions=["rev-1"],
        )
        self.assertEqual(verdict.status, INCOMPLETE)
        self.assertEqual(len(verdict.findings), 1)


class CoverageUsesTheDeclaredDenominator(unittest.TestCase):
    def test_coverage_is_over_the_declared_range(self):
        verdict = adjudicate(
            [], declared_revisions=REVISIONS, scanned_revisions=["rev-1", "rev-2"]
        )
        self.assertEqual(verdict.declared, 4)
        self.assertEqual(verdict.covered, 2)
        self.assertEqual(verdict.coverage, 0.5)

    def test_a_scan_outside_its_declared_range_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            adjudicate(
                [], declared_revisions=["rev-1"], scanned_revisions=["rev-1", "rev-9"]
            )
        self.assertIn("coverage figure means nothing", str(caught.exception))

    def test_an_undeclared_range_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            adjudicate([], declared_revisions=[], scanned_revisions=[])
        self.assertIn("cannot report coverage", str(caught.exception))

    def test_full_coverage_reports_one(self):
        verdict = adjudicate([], declared_revisions=REVISIONS, scanned_revisions=REVISIONS)
        self.assertEqual(verdict.coverage, 1.0)


class Outcomes(unittest.TestCase):
    def test_a_complete_sweep_with_nothing_found_is_clean(self):
        verdict = adjudicate([], declared_revisions=REVISIONS, scanned_revisions=REVISIONS)
        self.assertEqual(verdict.status, CLEAN)
        self.assertTrue(verdict.ok)

    def test_a_complete_sweep_with_findings_reports_the_kinds(self):
        verdict = adjudicate(
            [
                Finding("rev-1", "config/env", "credential-shaped-name"),
                Finding("rev-3", "certs/server.pem", "private-key"),
            ],
            declared_revisions=REVISIONS,
            scanned_revisions=REVISIONS,
        )
        self.assertEqual(verdict.status, FOUND)
        self.assertIn("credential-shaped-name", verdict.reason)
        self.assertIn("private-key", verdict.reason)


class OutputIsPrintable(unittest.TestCase):
    def test_a_finding_has_no_field_for_a_matched_value(self):
        # There is nowhere to put the secret, so there is nothing to leak into a
        # ticket or a report.
        self.assertEqual(set(Finding._fields), {"revision", "path", "kind"})

    def test_report_lines_carry_path_and_kind_only(self):
        verdict = adjudicate(
            [Finding("rev-1", "config/env", "credential-shaped-name")],
            declared_revisions=REVISIONS,
            scanned_revisions=REVISIONS,
        )
        lines = report_lines(verdict)
        self.assertEqual(lines, ("rev-1: config/env (credential-shaped-name)",))

    def test_unreadable_objects_appear_in_the_lines(self):
        verdict = adjudicate(
            [],
            declared_revisions=REVISIONS,
            scanned_revisions=REVISIONS,
            unreadable=[Unreadable("rev-2", "blob-abc", "could not decode")],
        )
        self.assertIn("blob-abc", report_lines(verdict)[0])

    def test_describe_carries_every_count(self):
        verdict = adjudicate(
            [Finding("rev-1", "p", "k")],
            declared_revisions=REVISIONS,
            scanned_revisions=REVISIONS,
        )
        line = verdict.describe()
        self.assertIn("4 of 4 revision(s)", line)
        self.assertIn("1 finding(s)", line)
        self.assertIn("0 unreadable", line)


class RequireClean(unittest.TestCase):
    def test_raises_on_an_incomplete_sweep(self):
        with self.assertRaises(ValueError) as caught:
            require_clean(
                adjudicate([], declared_revisions=REVISIONS, scanned_revisions=["rev-1"])
            )
        self.assertIn(INCOMPLETE, str(caught.exception))

    def test_raises_on_findings(self):
        with self.assertRaises(ValueError) as caught:
            require_clean(
                adjudicate(
                    [Finding("rev-1", "config/env", "credential-shaped-name")],
                    declared_revisions=REVISIONS,
                    scanned_revisions=REVISIONS,
                )
            )
        self.assertIn("config/env", str(caught.exception))

    def test_a_clean_sweep_does_not_raise(self):
        require_clean(
            adjudicate([], declared_revisions=REVISIONS, scanned_revisions=REVISIONS)
        )


if __name__ == "__main__":
    unittest.main()
