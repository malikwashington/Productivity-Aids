"""Tests for suppression_hygiene.

The defining behaviour: a suppression that matched nothing is a defect, reported as one. It hides
nothing and tells the next reader the scanner is covering something it is not. A suite checking only
"the finding was suppressed" would pass against every waiver system that lets unused rules accumulate.

    python3 -B -m unittest discover -s libs/temporaries/tests -t libs/temporaries
"""
from __future__ import annotations

import datetime as dt
import unittest

import _libpath  # noqa: F401
from ground_rules.errors import InputError
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS

from temporaries import suppression_hygiene as sh  # noqa: E402

TODAY = dt.date(2026, 12, 23)
LATER = dt.date(2027, 6, 1)
EARLIER = dt.date(2026, 6, 1)


def rule(key="R-1", pattern="hardcoded", reason="accepted for the pilot", owner="team",
         expires=LATER):
    return sh.Suppression(key=key, pattern=pattern, reason=reason, owner=owner, expires=expires)


class TestUnusedIsADefect(unittest.TestCase):
    def test_a_rule_that_matched_nothing_is_reported(self):
        """The defining behaviour."""
        got = sh.apply([], [rule()], today=TODAY)
        self.assertEqual(len(got.problems), 1)
        self.assertIn("matched nothing", got.problems[0])

    def test_the_problem_names_the_owner(self):
        got = sh.apply([], [rule(owner="platform")], today=TODAY)
        self.assertIn("platform", got.problems[0])

    def test_the_problem_says_why_it_matters(self):
        got = sh.apply([], [rule()], today=TODAY)
        self.assertIn("covering something it is not", got.problems[0])

    def test_a_used_rule_is_not_reported(self):
        got = sh.apply([("R-1", "hardcoded secret")], [rule()], today=TODAY)
        self.assertEqual(got.problems, [])
        self.assertEqual(got.findings, [])
        self.assertTrue(got.ok)


class TestKeyedByIdentityNotLocation(unittest.TestCase):
    def test_a_rule_whose_key_no_longer_matches_shows_as_unused(self):
        """Rather than as a returning finding triaged from scratch."""
        got = sh.apply([("R-2", "hardcoded secret")], [rule(key="R-1")], today=TODAY)
        self.assertIn("matched nothing", got.problems[0])
        self.assertEqual(got.findings, ["R-2: hardcoded secret"])

    def test_the_pattern_is_a_plain_substring(self):
        """A glob would let one rule waive a namespace nobody reviewed."""
        got = sh.apply([("R-1", "hardcoded secret")], [rule(pattern="*")], today=TODAY)
        self.assertEqual(got.findings, ["R-1: hardcoded secret"])
        self.assertIn("matched nothing", got.problems[0])

    def test_a_non_matching_pattern_does_not_suppress(self):
        got = sh.apply([("R-1", "something else")], [rule(pattern="hardcoded")], today=TODAY)
        self.assertEqual(got.findings, ["R-1: something else"])


class TestExpiry(unittest.TestCase):
    def test_an_expired_rule_does_not_suppress(self):
        """A broken rule must not hide the finding; the finding comes back."""
        got = sh.apply([("R-1", "hardcoded secret")], [rule(expires=EARLIER)], today=TODAY)
        self.assertEqual(got.findings, ["R-1: hardcoded secret"])

    def test_an_expired_rule_is_reported_even_when_unused(self):
        """The tempting optimisation leaves it in the file forever."""
        got = sh.apply([], [rule(expires=EARLIER)], today=TODAY)
        self.assertIn("expired", got.problems[0])

    def test_a_rule_expiring_today_still_works(self):
        got = sh.apply([("R-1", "hardcoded secret")], [rule(expires=TODAY)], today=TODAY)
        self.assertEqual(got.findings, [])
        self.assertEqual(got.problems, [])


class TestReasonAndOwner(unittest.TestCase):
    def test_a_reasonless_rule_does_not_suppress(self):
        got = sh.apply([("R-1", "hardcoded secret")], [rule(reason="")], today=TODAY)
        self.assertEqual(got.findings, ["R-1: hardcoded secret"])

    def test_a_reasonless_rule_is_reported(self):
        got = sh.apply([], [rule(reason="   ")], today=TODAY)
        self.assertIn("no reason or no owner", got.problems[0])

    def test_an_ownerless_rule_is_reported(self):
        got = sh.apply([], [rule(owner="")], today=TODAY)
        self.assertIn("no reason or no owner", got.problems[0])

    def test_the_reason_problem_takes_precedence_over_unused(self):
        """One problem per rule, naming the most fundamental defect."""
        got = sh.apply([], [rule(reason="")], today=TODAY)
        self.assertEqual(len(got.problems), 1)


class TestResultShape(unittest.TestCase):
    def test_findings_and_problems_are_separate(self):
        """One is about the code, the other about the suppression file."""
        got = sh.apply([("R-2", "other")], [rule(key="R-1")], today=TODAY)
        self.assertEqual(got.findings, ["R-2: other"])
        self.assertEqual(len(got.problems), 1)

    def test_ok_requires_both_to_be_empty(self):
        self.assertFalse(sh.apply([], [], today=TODAY).ok)  # nothing examined is not a pass (R61)
        self.assertTrue(sh.apply([("R-1", "hardcoded x")], [rule()], today=TODAY).ok)
        self.assertFalse(sh.apply([("k", "t")], [], today=TODAY).ok)
        self.assertFalse(sh.apply([], [rule()], today=TODAY).ok)

    def test_used_keys_are_reported(self):
        got = sh.apply([("R-1", "hardcoded x")], [rule()], today=TODAY)
        self.assertEqual(got.used, {"R-1"})

    def test_problems_are_sorted_by_key(self):
        got = sh.apply([], [rule(key="R-9"), rule(key="R-1")], today=TODAY)
        self.assertIn("R-1", got.problems[0])

    def test_several_findings_under_one_rule_mark_it_used_once(self):
        got = sh.apply(
            [("R-1", "hardcoded a"), ("R-1", "hardcoded b")], [rule()], today=TODAY
        )
        self.assertEqual(got.findings, [])
        self.assertEqual(got.used, {"R-1"})

    def test_no_rules_passes_every_finding_through(self):
        got = sh.apply([("R-1", "x"), ("R-2", "y")], [], today=TODAY)
        self.assertEqual(len(got.findings), 2)
        self.assertEqual(got.problems, [])


class DefectsB3_11(unittest.TestCase):
    """b3 11: "matched nothing" is judged per rule, not per key."""

    def test_b3_11_a_dead_rule_sharing_a_key_with_a_live_one_is_reported(self):
        live = rule(key="R-1", pattern="hardcoded")
        dead = rule(key="R-1", pattern="never-appears")
        got = sh.apply([("R-1", "hardcoded secret")], [live, dead], today=TODAY)
        self.assertEqual(got.findings, [])
        self.assertEqual(len(got.problems), 1)
        self.assertIn("matched nothing", got.problems[0])

    def test_b3_11_the_order_of_the_rules_does_not_hide_the_dead_one(self):
        live = rule(key="R-1", pattern="hardcoded")
        dead = rule(key="R-1", pattern="never-appears")
        for rules in ([live, dead], [dead, live]):
            got = sh.apply([("R-1", "hardcoded secret")], rules, today=TODAY)
            self.assertEqual(len(got.problems), 1, rules)

    def test_b3_11_two_live_rules_on_one_key_are_both_clean(self):
        a = rule(key="R-1", pattern="hardcoded")
        b = rule(key="R-1", pattern="plaintext")
        got = sh.apply([("R-1", "hardcoded x"), ("R-1", "plaintext y")], [a, b], today=TODAY)
        self.assertEqual((got.findings, got.problems), ([], []))
        self.assertEqual(got.used, {"R-1"})

    def test_b3_11_a_second_rule_that_only_repeats_the_first_is_dead(self):
        a = rule(key="R-1", pattern="hardcoded")
        b = rule(key="R-1", pattern="hard")
        got = sh.apply([("R-1", "hardcoded x")], [a, b], today=TODAY)
        self.assertEqual(len(got.problems), 1)


class Hardening(unittest.TestCase):
    def test_nothing_to_judge_is_inconclusive_not_ok(self):
        got = sh.apply([], [], today=TODAY)
        self.assertEqual(got.verdict, INCONCLUSIVE)
        self.assertFalse(got.ok)

    def test_findings_alone_fail_and_a_used_rule_passes(self):
        self.assertEqual(sh.apply([("k", "t")], [], today=TODAY).verdict, FAIL)
        self.assertEqual(sh.apply([("R-1", "hardcoded x")], [rule()], today=TODAY).verdict, PASS)

    def test_expiry_and_owner_come_from_the_lifecycle_audit(self):
        """An expired rule and an ownerless rule are the lifecycle's own fatal kinds."""
        got = sh.apply([], [rule(key="A", expires=EARLIER), rule(key="B", owner="")], today=TODAY)
        self.assertIn("expired 2026-06-01", got.problems[0])
        self.assertIn("no reason or no owner", got.problems[1])

    def test_a_rule_due_within_the_warning_window_is_not_a_problem(self):
        soon = dt.date(2026, 12, 25)
        got = sh.apply([("R-1", "hardcoded x")], [rule(expires=soon)], today=TODAY)
        self.assertEqual(got.problems, [])

    def test_bad_input_is_refused(self):
        for bad in ("R-1", [("R-1", "x", "y")], [None]):
            with self.assertRaises(InputError):
                sh.apply(bad, [rule()], today=TODAY)
        with self.assertRaises(InputError):
            sh.apply([], "R-1", today=TODAY)
        with self.assertRaises(InputError):
            sh.apply([], [rule(expires="2027-06-01")], today=TODAY)
        with self.assertRaises(InputError):
            sh.apply([], [rule()], today="2026-12-23")


if __name__ == "__main__":
    unittest.main()
