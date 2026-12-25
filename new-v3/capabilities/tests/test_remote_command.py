"""Tests for remote_command.

The defining behaviours: allow-listing happens before quoting (quoting alone permits `--flag` and
absolute paths elsewhere), a payload containing the heredoc delimiter is refused rather than
truncating the quoting, and the destructive precondition runs on the far side in one script. A suite
testing only `shlex.quote` would pass against the implementation that has the documented bypasses.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import remote_command as rc  # noqa: E402

PATTERNS = rc.Patterns(
    {
        "host": r"[a-z0-9][a-z0-9.-]{0,252}[a-z0-9]",
        "user": r"[a-z_][a-z0-9_-]{0,31}",
        "abs_path": r"/[A-Za-z0-9._/-]{1,4000}",
        "job_id": r"[1-9][0-9]{0,11}",
        "image": r"[a-z0-9./-]+:[A-Za-z0-9._-]+",
    }
)


class TestAllowListBeforeQuoting(unittest.TestCase):
    def test_an_option_looking_value_is_refused_not_merely_quoted(self):
        """The defining behaviour: quoting makes `--rf` safe syntax and still a hostile argument."""
        with self.assertRaises(rc.Rejected):
            PATTERNS.check("user", "--rf")

    def test_traversal_is_refused_even_when_the_pattern_would_match(self):
        """A dot is legal in nearly every identifier shape; traversal is legal in nearly none."""
        with self.assertRaises(rc.Rejected) as caught:
            PATTERNS.check("abs_path", "/var/data/../../etc/passwd")  # path-lint: allow traversal string under test
        self.assertIn("traversal", str(caught.exception))

    def test_a_shell_metacharacter_is_refused(self):
        for hostile in ("a;rm -rf /", "a$(id)", "a`id`", "a|b", "a\nb"):
            with self.assertRaises(rc.Rejected):
                PATTERNS.check("user", hostile)

    def test_patterns_are_anchored(self):
        """An unanchored pattern would match a valid prefix of a hostile value."""
        with self.assertRaises(rc.Rejected):
            PATTERNS.check("job_id", "123; rm -rf /")

    def test_an_empty_value_is_refused(self):
        with self.assertRaises(rc.Rejected):
            PATTERNS.check("user", "")

    def test_a_valid_value_passes_and_is_returned(self):
        self.assertEqual(PATTERNS.check("job_id", "4711"), "4711")
        self.assertEqual(PATTERNS.check("host", "login.example.com"), "login.example.com")

    def test_quote_applies_both_steps(self):
        self.assertEqual(PATTERNS.quote("abs_path", "/var/data"), "/var/data")
        with self.assertRaises(rc.Rejected):
            PATTERNS.quote("abs_path", "/var/$(id)")

    def test_an_undeclared_kind_raises_rather_than_passing_through(self):
        """An unknown kind is exactly when a permissive default costs the most."""
        with self.assertRaises(KeyError) as caught:
            PATTERNS.check("hostname", "example.com")
        self.assertIn("no allow-list declared", str(caught.exception))

    def test_the_error_names_the_kind_but_not_the_value(self):
        try:
            PATTERNS.check("user", "$(curl evil.example.com)")
        except rc.Rejected as exc:
            self.assertEqual(exc.kind, "user")
            self.assertNotIn("curl", str(exc))
        else:  # pragma: no cover
            self.fail("not rejected")

    def test_an_empty_pattern_set_is_refused(self):
        with self.assertRaises(ValueError):
            rc.Patterns({})

    def test_traversal_rejection_can_be_turned_off_for_a_kind_set_that_needs_dots(self):
        loose = rc.Patterns({"version": r"[0-9.]+"}, reject_traversal=False)
        self.assertEqual(loose.check("version", "1..2"), "1..2")


class TestHeredoc(unittest.TestCase):
    def test_a_payload_containing_the_delimiter_is_refused(self):
        """The defining behaviour: that string ends the quoting and spills the rest into the command."""
        with self.assertRaises(rc.Rejected) as caught:
            rc.heredoc("MYAPP_EOF", "echo hi\nMYAPP_EOF\nrm -rf /\n")
        self.assertIn("end the quoting early", str(caught.exception))

    def test_the_delimiter_is_single_quoted_so_nothing_expands(self):
        got = rc.heredoc("MYAPP_EOF", "echo $HOME `id` $(whoami)")
        self.assertIn("<<'MYAPP_EOF'", got)
        self.assertIn("echo $HOME `id` $(whoami)", got)

    def test_the_payload_is_carried_verbatim(self):
        got = rc.heredoc("MYAPP_EOF", "line one\nline two")
        self.assertIn("line one\nline two\n", got)

    def test_it_ends_with_the_delimiter_on_its_own_line(self):
        self.assertTrue(rc.heredoc("MYAPP_EOF", "x").endswith("\nMYAPP_EOF\n"))

    def test_trailing_newlines_are_normalised(self):
        self.assertEqual(rc.heredoc("E", "x\n\n\n"), rc.heredoc("E", "x"))

    def test_a_punctuated_delimiter_is_refused(self):
        """It may not terminate the heredoc at all."""
        for bad in ("EOF!", "my-eof", "1EOF", ""):
            with self.assertRaises(rc.Rejected):
                rc.heredoc(bad, "x")

    def test_an_empty_payload_is_allowed(self):
        self.assertEqual(rc.heredoc("E", ""), "<<'E'\n\nE\n")


class TestGuardedAction(unittest.TestCase):
    def test_the_precondition_and_the_action_are_one_remote_script(self):
        """The defining behaviour: two round trips is a time-of-check-to-time-of-use race."""
        got = rc.guarded("myapp-*", "scancel 4711")
        self.assertIn('case "$name" in myapp-*)', got)
        self.assertIn("scancel 4711", got)
        self.assertIn("esac", got)

    def test_a_refusal_exits_with_a_distinguishable_status(self):
        got = rc.guarded("myapp-*", "rm /tmp/x", otherwise_exit=3)
        self.assertIn("exit 3", got)

    def test_the_refusal_message_is_quoted(self):
        got = rc.guarded("myapp-*", "x", message="not ours; refusing")
        self.assertIn("'not ours; refusing'", got)

    def test_success_and_ordinary_failure_statuses_are_refused(self):
        """A refusal must be tellable from success and from the command simply failing."""
        for bad in (0, 1):
            with self.assertRaises(ValueError):
                rc.guarded("myapp-*", "x", otherwise_exit=bad)


class TestAssemblyEndToEnd(unittest.TestCase):
    def test_a_realistic_script_carries_no_unquoted_request_data(self):
        script = (
            "set -euo pipefail\n"
            + f"mkdir -p {PATTERNS.quote('abs_path', '/var/app/logs')}\n"
            + "submit "
            + PATTERNS.quote("image", "registry.example.com/app:1.2.3")
            + " "
            + rc.heredoc("MYAPP_SCRIPT_EOF", "#!/bin/sh\necho $PLACEHOLDER\n")
        )
        # A value made only of safe characters needs no added quotes; what matters is that it
        # cleared the allow-list and that nothing in the payload was expanded.
        self.assertIn("submit registry.example.com/app:1.2.3 ", script)
        self.assertIn("<<'MYAPP_SCRIPT_EOF'", script)
        self.assertIn("echo $PLACEHOLDER", script)

    def test_a_value_needing_quotes_gets_them(self):
        patterns = rc.Patterns({"label": r"[A-Za-z0-9 ]+"})
        self.assertEqual(patterns.quote("label", "two words"), "'two words'")

    def test_a_hostile_image_stops_the_build(self):
        with self.assertRaises(rc.Rejected):
            PATTERNS.quote("image", "registry.example.com/app:1.2.3; rm -rf /")


if __name__ == "__main__":
    unittest.main()
