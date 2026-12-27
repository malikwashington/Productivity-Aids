"""Tests for blind_scanner.

The defining behaviour: the canary is checked FIRST, so a blind scanner reports blindness rather than a
clean artifact. The two failures send someone to completely different places, and the blind one
invalidates every previous green run as well as this one.

    python3 -B -m unittest discover -s libs/testgate/tests -t libs/testgate
"""
from __future__ import annotations

import unittest

import _libpath  # noqa: F401
from testgate import blind_scanner as bs
from ground_rules.errors import InputError, LoneString, Unsatisfied
from ground_rules.verdict import FAIL, INCONCLUSIVE

HIT = bs.Found(where="dist/app.js", line=12, excerpt="API_KEY=...")
CANARY = bs.Found(where="dist/_canary.js", line=1, excerpt="API_KEY=canary")


class TestBlindnessIsCheckedFirst(unittest.TestCase):
    def test_a_scan_that_misses_the_canary_reports_blind(self):
        """The defining behaviour."""
        with self.assertRaises(bs.Blind):
            bs.assert_absent([], [])

    def test_blind_takes_precedence_over_present(self):
        """Otherwise the report sends someone to fix the artifact when the scanner is broken."""
        with self.assertRaises(bs.Blind):
            bs.assert_absent([HIT], [])

    def test_the_blind_message_lists_what_to_check(self):
        with self.assertRaises(bs.Blind) as caught:
            bs.verify(canary_hits=[])
        text = str(caught.exception)
        for hint in ("root", "extension", "pattern", "before or after the build"):
            self.assertIn(hint, text)

    def test_it_is_unsatisfied_and_inconclusive_so_it_reads_as_a_broken_check(self):
        self.assertTrue(issubclass(bs.Blind, Unsatisfied))
        with self.assertRaises(bs.Blind) as caught:
            bs.verify(canary_hits=[])
        self.assertEqual(caught.exception.verdict, INCONCLUSIVE)

    def test_a_found_canary_satisfies_verify(self):
        self.assertIsNone(bs.verify(canary_hits=[CANARY]))


class TestPresentContent(unittest.TestCase):
    def test_forbidden_content_with_a_working_scanner_raises_present(self):
        with self.assertRaises(bs.Present) as caught:
            bs.assert_absent([HIT], [CANARY])
        self.assertEqual(caught.exception.hits, [HIT])

    def test_the_message_names_locations_not_contents(self):
        with self.assertRaises(bs.Present) as caught:
            bs.assert_absent([HIT], [CANARY])
        self.assertIn("dist/app.js:12", str(caught.exception))

    def test_many_hits_are_summarised(self):
        hits = [bs.Found(f"f{i}.js", i, "x") for i in range(10)]
        with self.assertRaises(bs.Present) as caught:
            bs.assert_absent(hits, [CANARY])
        self.assertIn("+7 more", str(caught.exception))

    def test_present_is_not_blind(self):
        self.assertFalse(issubclass(bs.Present, bs.Blind))


class TestCleanRun(unittest.TestCase):
    def test_clean_with_a_working_scanner_passes(self):
        self.assertIsNone(bs.assert_absent([], [CANARY]))


class TestFound(unittest.TestCase):
    def test_the_excerpt_is_truncated(self):
        """A scan report is not a place to reproduce a secret."""
        got = bs.Found.at("f.js", 1, "x" * 500)
        self.assertEqual(len(got.excerpt), 60)

    def test_the_width_is_adjustable(self):
        self.assertEqual(len(bs.Found.at("f.js", 1, "x" * 500, width=10).excerpt), 10)


class TestReport(unittest.TestCase):
    def test_a_clean_report_states_both_numbers(self):
        """'0 forbidden hits' says nothing; naming the canary says the scanner looked."""
        line = bs.report([], [CANARY])
        self.assertIn("0 forbidden hit(s)", line)
        self.assertIn("canary found", line)
        self.assertTrue(line.startswith("OK"))

    def test_a_blind_report_says_the_scan_proves_nothing(self):
        line = bs.report([], [])
        self.assertTrue(line.startswith("BLIND"))
        self.assertIn("proves nothing", line)

    def test_a_failing_report_leads_with_fail(self):
        self.assertTrue(bs.report([HIT], [CANARY]).startswith("FAIL"))


class TestInputsAndVerdicts(unittest.TestCase):
    def test_blind_is_inconclusive_and_present_is_a_failure(self):
        with self.assertRaises(bs.Blind) as blind:
            bs.assert_absent([], [])
        self.assertEqual(blind.exception.verdict, INCONCLUSIVE)
        with self.assertRaises(bs.Present) as present:
            bs.assert_absent([HIT], [CANARY])
        self.assertEqual(present.exception.verdict, FAIL)
        self.assertEqual(present.exception.result, [HIT])
        self.assertTrue(issubclass(bs.Present, Unsatisfied))

    def test_a_lone_string_is_not_a_list_of_canary_hits(self):
        # "canary" would iterate into six characters, and six truthy items would read as a canary found.
        for call in (lambda: bs.verify(canary_hits="canary"), lambda: bs.assert_absent([], "canary"),
                     lambda: bs.assert_absent("hit", [CANARY]), lambda: bs.report([], "canary")):
            with self.subTest(call=call):
                with self.assertRaises(LoneString):
                    call()

    def test_hits_must_be_found_records_in_a_sequence(self):
        for bad in (None, 5, {"a": 1}, ["dist/app.js:12"], [("dist/app.js", 12, "x")]):
            with self.subTest(bad=bad):
                with self.assertRaises(InputError):
                    bs.verify(canary_hits=bad)
                with self.assertRaises(InputError):
                    bs.assert_absent(bad, [CANARY])

    def test_a_generator_of_hits_is_read_once(self):
        self.assertIsNone(bs.verify(canary_hits=(hit for hit in [CANARY])))
        self.assertTrue(bs.report((h for h in [HIT]), (c for c in [CANARY])).startswith("FAIL"))


if __name__ == "__main__":
    unittest.main()
