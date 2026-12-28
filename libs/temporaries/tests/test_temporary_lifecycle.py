"""Tests for temporary_lifecycle.

The defining behaviours: a closed ticket with the thing still in place is fatal (it now reads as
governed), and a retired key still set is fatal only when set OFF — because off cannot be honoured, so
the operator believes something is disabled that is running. A suite checking only expiry would pass
against the lint that already existed and still let both through.

    python3 -B -m unittest discover -s libs/temporaries/tests -t libs/temporaries
"""
from __future__ import annotations

import datetime as dt
import unittest

import _libpath  # noqa: F401
from ground_rules.errors import InputError
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS

from temporaries import temporary_lifecycle as tl  # noqa: E402

TODAY = dt.date(2026, 12, 23)


def kinds(findings):
    return {finding.kind for finding in findings}


def of_kind(findings, kind):
    return [finding for finding in findings if finding.kind == kind]


class TestTicketCoupling(unittest.TestCase):
    def test_a_closed_ticket_with_the_thing_still_present_is_fatal(self):
        """The defining behaviour: it is now justified by a closed row, and reads as governed."""
        got = tl.audit(
            {"flag_a": tl.Temporary(owner="team", expires="2027-01-01", ticket="T-1")},
            today=TODAY,
            tickets_closed={"T-1": True},
        )
        found = of_kind(got, tl.TICKET_CLOSED)
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0].fatal)
        self.assertIn("reads as governed", found[0].detail)

    def test_an_open_ticket_is_fine(self):
        got = tl.audit(
            {"flag_a": tl.Temporary(owner="team", expires="2027-01-01", ticket="T-1")},
            today=TODAY,
            tickets_closed={"T-1": False},
        )
        self.assertNotIn(tl.TICKET_CLOSED, kinds(got))

    def test_no_ticket_is_not_a_ticket_finding(self):
        got = tl.audit({"f": tl.Temporary(owner="team", expires="2027-01-01")}, today=TODAY)
        self.assertNotIn(tl.TICKET_CLOSED, kinds(got))


class TestRetirementAsymmetry(unittest.TestCase):
    def test_a_retired_key_still_set_off_is_fatal(self):
        """The defining behaviour: off cannot be honoured, so something runs that reads as disabled."""
        got = tl.audit({}, today=TODAY, configured={"old": False}, retired={"old": "new"})
        found = of_kind(got, tl.RETIRED_STILL_SET)
        self.assertTrue(found[0].fatal)
        self.assertIn("cannot be honoured", found[0].detail)

    def test_a_retired_key_still_set_on_is_only_a_warning(self):
        """Usually already the behaviour."""
        got = tl.audit({}, today=TODAY, configured={"old": True}, retired={"old": "new"})
        found = of_kind(got, tl.RETIRED_STILL_SET)
        self.assertFalse(found[0].fatal)
        self.assertIn("already the behaviour", found[0].detail)

    def test_the_successor_is_named(self):
        got = tl.audit({}, today=TODAY, configured={"old": True}, retired={"old": "unconditional"})
        self.assertIn("unconditional", of_kind(got, tl.RETIRED_STILL_SET)[0].detail)


class TestExpiry(unittest.TestCase):
    def test_an_overdue_item_is_fatal_with_the_day_count(self):
        got = tl.audit({"f": tl.Temporary(owner="team", expires="2026-12-01")}, today=TODAY)
        found = of_kind(got, tl.EXPIRED)
        self.assertTrue(found[0].fatal)
        self.assertIn("22 day(s)", found[0].detail)

    def test_an_item_due_soon_warns(self):
        got = tl.audit({"f": tl.Temporary(owner="team", expires="2026-12-30")}, today=TODAY)
        found = of_kind(got, tl.EXPIRING)
        self.assertFalse(found[0].fatal)

    def test_an_item_due_far_out_is_silent(self):
        got = tl.audit({"f": tl.Temporary(owner="team", expires="2027-06-01")}, today=TODAY)
        self.assertEqual(got, [])

    def test_no_expiry_is_fatal(self):
        """Without one, 'overdue' cannot be expressed at all."""
        got = tl.audit({"f": tl.Temporary(owner="team")}, today=TODAY)
        self.assertTrue(of_kind(got, tl.NO_EXPIRY)[0].fatal)

    def test_a_malformed_expiry_is_fatal_and_not_a_crash(self):
        got = tl.audit({"f": tl.Temporary(owner="team", expires="soon")}, today=TODAY)
        self.assertTrue(of_kind(got, tl.BAD_EXPIRY)[0].fatal)

    def test_only_yyyy_mm_dd_is_an_expiry_on_every_python(self):
        """I1(b): 3.11+ fromisoformat also reads 20270101 and week dates; 3.9 does not."""
        for odd in ("20270101", "2027-W01-1", "2027-001", "2027-01-01T00:00"):
            got = tl.audit({"f": tl.Temporary(owner="team", expires=odd)}, today=TODAY)
            self.assertEqual(kinds(got), {tl.BAD_EXPIRY}, odd)
        self.assertFalse(tl.audit({"f": tl.Temporary(owner="team", expires=" 2027-06-01 ")}, today=TODAY))

    def test_expiring_today_is_not_yet_expired(self):
        got = tl.audit({"f": tl.Temporary(owner="team", expires="2026-12-23")}, today=TODAY)
        self.assertIn(tl.EXPIRING, kinds(got))
        self.assertNotIn(tl.EXPIRED, kinds(got))

    def test_the_warn_window_is_configurable(self):
        spec = {"f": tl.Temporary(owner="team", expires="2027-01-20")}
        self.assertEqual(tl.audit(spec, today=TODAY), [])
        self.assertIn(tl.EXPIRING, kinds(tl.audit(spec, today=TODAY, warn_days=40)))

    def test_a_negative_warn_window_is_refused(self):
        with self.assertRaises(ValueError):
            tl.audit({}, today=TODAY, warn_days=-1)


class TestOwner(unittest.TestCase):
    def test_no_owner_is_fatal(self):
        """A list of overdue items with no names gets triaged as a batch and stays there."""
        got = tl.audit({"f": tl.Temporary(owner="", expires="2027-01-01")}, today=TODAY)
        self.assertTrue(of_kind(got, tl.NO_OWNER)[0].fatal)

    def test_whitespace_is_not_an_owner(self):
        got = tl.audit({"f": tl.Temporary(owner="   ", expires="2027-01-01")}, today=TODAY)
        self.assertIn(tl.NO_OWNER, kinds(got))


class TestUndeclared(unittest.TestCase):
    def test_a_configured_key_that_was_never_declared_is_fatal(self):
        got = tl.audit({}, today=TODAY, configured={"mystery": True})
        self.assertTrue(of_kind(got, tl.UNDEFINED)[0].fatal)

    def test_a_declared_and_configured_key_is_fine(self):
        got = tl.audit(
            {"f": tl.Temporary(owner="team", expires="2027-06-01")},
            today=TODAY,
            configured={"f": True},
        )
        self.assertEqual(got, [])


class TestReporting(unittest.TestCase):
    def test_findings_are_returned_not_raised(self):
        self.assertIsInstance(tl.audit({"f": tl.Temporary()}, today=TODAY), list)

    def test_fatal_only_filters(self):
        got = tl.audit(
            {
                "bad": tl.Temporary(owner="", expires="2026-01-01"),
                "soon": tl.Temporary(owner="team", expires="2026-12-30"),
            },
            today=TODAY,
        )
        self.assertTrue(all(finding.fatal for finding in tl.fatal_only(got)))
        self.assertLess(len(tl.fatal_only(got)), len(got))

    def test_describe_is_readable(self):
        got = tl.audit({"f": tl.Temporary(owner="team", expires="2026-12-01")}, today=TODAY)
        self.assertTrue(of_kind(got, tl.EXPIRED)[0].describe().startswith("FATAL expired: f"))

    def test_an_empty_input_is_clean(self):
        self.assertEqual(tl.audit({}, today=TODAY), [])

    def test_every_kind_is_declared(self):
        self.assertEqual(len(set(tl.KINDS)), 8)


class TestVerdict(unittest.TestCase):
    def test_nothing_checked_is_inconclusive_never_a_pass(self):
        findings = tl.audit({}, today=TODAY)
        self.assertEqual(findings, [])
        self.assertEqual(tl.verdict(findings, checked=0), INCONCLUSIVE)

    def test_a_clean_audit_of_something_passes(self):
        spec = {"a": tl.Temporary("me", "2027-06-01")}
        self.assertEqual(tl.verdict(tl.audit(spec, today=TODAY), checked=1), PASS)

    def test_a_fatal_finding_fails_and_a_warning_alone_passes(self):
        expired = {"a": tl.Temporary("me", "2026-01-01")}
        self.assertEqual(tl.verdict(tl.audit(expired, today=TODAY), checked=1), FAIL)
        expiring = {"a": tl.Temporary("me", "2026-12-30")}
        self.assertEqual(tl.verdict(tl.audit(expiring, today=TODAY), checked=1), PASS)

    def test_a_finding_carries_its_own_verdict(self):
        self.assertEqual(tl.Finding(tl.EXPIRING, "k", False).verdict, PASS)
        self.assertEqual(tl.Finding(tl.EXPIRED, "k", True).verdict, FAIL)

    def test_bad_input_is_refused(self):
        spec = {"a": tl.Temporary("me", "2027-06-01")}
        for bad in ("2026-12-23", dt.datetime(2026, 12, 23), None):
            with self.assertRaises(InputError):
                tl.audit(spec, today=bad)
        with self.assertRaises(InputError):
            tl.audit(["a"], today=TODAY)
        with self.assertRaises(InputError):
            tl.audit({"a": "2027-06-01"}, today=TODAY)
        with self.assertRaises(InputError):
            tl.audit(spec, today=TODAY, warn_days=True)


if __name__ == "__main__":
    unittest.main()
