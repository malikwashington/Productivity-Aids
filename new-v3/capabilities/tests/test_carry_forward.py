"""Tests for carry_forward.

The defining behaviour: a prior blocking finding survives unless positively disproved. The three
NEEDS_HUMAN cases are the point — a file not read this run, and a quote that vanished without anyone
touching the file, are both absences, and absence is not disproof. A suite checking only "quote gone →
fixed" would pass against the stateless re-assessment that loses the finding entirely.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import carry_forward as cf  # noqa: E402

QUOTE = "except Exception: pass"
FINDING = cf.Finding(id="F-1", severity="HIGH", file="src/app.py", quote=QUOTE)


def only(outcomes):
    return outcomes[0]


class TestAbsenceIsNotDisproof(unittest.TestCase):
    def test_a_file_not_read_this_run_needs_a_human(self):
        """The defining behaviour: a file outside this run's scope says nothing about the finding."""
        got = only(cf.carry_forward([FINDING], current_text={}, touched={}))
        self.assertEqual(got.state, cf.NEEDS_HUMAN)
        self.assertIn("absence is not disproof", got.reason)

    def test_a_vanished_quote_in_an_untouched_file_needs_a_human(self):
        """The quote was wrong, the file moved, or the extraction changed. None is a fix."""
        got = only(
            cf.carry_forward(
                [FINDING],
                current_text={"src/app.py": "something else entirely"},
                touched={"src/app.py": False},
            )
        )
        self.assertEqual(got.state, cf.NEEDS_HUMAN)
        self.assertIn("never touched", got.reason)

    def test_needs_human_counts_as_open(self):
        got = only(cf.carry_forward([FINDING], current_text={}, touched={}))
        self.assertTrue(got.open)

    def test_a_file_read_and_empty_is_not_the_same_as_unread(self):
        """Read-and-empty can yield FIXED; unread cannot."""
        unread = only(cf.carry_forward([FINDING], current_text={}, touched={"src/app.py": True}))
        empty = only(
            cf.carry_forward([FINDING], current_text={"src/app.py": ""}, touched={"src/app.py": True})
        )
        self.assertEqual(unread.state, cf.NEEDS_HUMAN)
        self.assertEqual(empty.state, cf.FIXED)


class TestStillPresent(unittest.TestCase):
    def test_the_quote_on_disk_means_still_present(self):
        got = only(
            cf.carry_forward(
                [FINDING],
                current_text={"src/app.py": f"def f():\n    {QUOTE}\n"},
                touched={"src/app.py": True},
            )
        )
        self.assertEqual(got.state, cf.STILL_PRESENT)
        self.assertTrue(got.open)

    def test_being_touched_does_not_clear_a_quote_that_is_still_there(self):
        """Editing the file is not fixing the problem."""
        got = only(
            cf.carry_forward(
                [FINDING],
                current_text={"src/app.py": f"# refactored\n{QUOTE}\n"},
                touched={"src/app.py": True},
            )
        )
        self.assertEqual(got.state, cf.STILL_PRESENT)


class TestFixed(unittest.TestCase):
    def test_a_gone_quote_in_a_touched_file_is_fixed(self):
        got = only(
            cf.carry_forward(
                [FINDING],
                current_text={"src/app.py": "except ValueError:\n    log.exception('x')\n"},
                touched={"src/app.py": True},
            )
        )
        self.assertEqual(got.state, cf.FIXED)
        self.assertFalse(got.open)


class TestSeverityDoesNotDecay(unittest.TestCase):
    def test_a_surviving_finding_keeps_its_original_severity(self):
        """Re-scoring downward on a later run with less evidence is how blocking becomes nothing."""
        critical = FINDING._replace(severity="CRITICAL")
        got = only(cf.carry_forward([critical], current_text={}, touched={}))
        self.assertEqual(got.severity, "CRITICAL")

    def test_severity_is_matched_case_insensitively(self):
        lower = FINDING._replace(severity="high")
        got = only(cf.carry_forward([lower], current_text={}, touched={}))
        self.assertEqual(got.state, cf.NEEDS_HUMAN)


class TestBlockingBar(unittest.TestCase):
    def test_a_finding_below_the_bar_is_reported_not_dropped(self):
        """So the report can say how many were out of scope."""
        low = FINDING._replace(severity="LOW")
        got = only(cf.carry_forward([low], current_text={}, touched={}))
        self.assertEqual(got.state, cf.NOT_CARRIED)
        self.assertFalse(got.open)

    def test_the_bar_is_configurable(self):
        medium = FINDING._replace(severity="MEDIUM")
        got = only(
            cf.carry_forward(
                [medium], current_text={}, touched={}, blocking=("critical", "high", "medium")
            )
        )
        self.assertEqual(got.state, cf.NEEDS_HUMAN)


class TestUnresolved(unittest.TestCase):
    def test_it_returns_only_the_open_findings(self):
        prior = [
            cf.Finding("still", "HIGH", "a.py", "bad"),
            cf.Finding("gone", "HIGH", "b.py", "bad"),
            cf.Finding("unread", "HIGH", "c.py", "bad"),
            cf.Finding("low", "LOW", "a.py", "bad"),
        ]
        outcomes = cf.carry_forward(
            prior,
            current_text={"a.py": "bad things", "b.py": "all better"},
            touched={"b.py": True},
        )
        open_ids = [outcome.id for outcome in cf.unresolved(outcomes)]
        self.assertEqual(sorted(open_ids), ["still", "unread"])

    def test_a_fully_cleared_prior_verdict_is_empty(self):
        outcomes = cf.carry_forward(
            [FINDING], current_text={"src/app.py": "clean"}, touched={"src/app.py": True}
        )
        self.assertEqual(cf.unresolved(outcomes), [])

    def test_an_empty_prior_verdict_is_fine(self):
        self.assertEqual(cf.carry_forward([], current_text={}, touched={}), [])


class TestQuoteIsRequired(unittest.TestCase):
    def test_a_finding_with_no_quote_raises(self):
        """Silently returning needs-human would hide a defect in the assessment."""
        for empty in ("", "   "):
            with self.assertRaises(ValueError) as caught:
                cf.carry_forward([FINDING._replace(quote=empty)], current_text={}, touched={})
            self.assertIn("carries no quote", str(caught.exception))


class TestStateVocabulary(unittest.TestCase):
    def test_the_four_states_are_distinct(self):
        self.assertEqual(
            len({cf.STILL_PRESENT, cf.FIXED, cf.NEEDS_HUMAN, cf.NOT_CARRIED}), 4
        )


if __name__ == "__main__":
    unittest.main()
