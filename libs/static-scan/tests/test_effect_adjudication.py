import unittest

import _libpath  # noqa: F401
from ground_rules.errors import EmptyInput as EmptyInputError, InputError
from static_scan.effect_adjudication import ALLOW, ASK, DENY, adjudicate

EFFECTS = {
    "report.py": "read",
    "load.py": "write",
    "drop.py": "irreversible",
}


class KeyedOnTheExecutableNotTheWrapper(unittest.TestCase):
    def test_the_same_script_through_a_different_launcher_is_still_caught(self):
        # The defining property: the effect table is keyed on the executable, so
        # every launcher that reaches it is covered, not one wrapper name.
        for command in (
            "python3 drop.py",
            "/usr/bin/python3 /opt/tools/drop.py",
            "uv run ./scripts/drop.py",
            "bash -lc 2>/dev/null; /opt/drop.py",
        ):
            with self.subTest(command=command):
                self.assertEqual(adjudicate(command, EFFECTS)[0], DENY)

    def test_an_absolute_path_is_reduced_to_its_basename(self):
        verdict, reason = adjudicate("/a/b/c/load.py", EFFECTS)
        self.assertEqual(verdict, ASK)
        self.assertIn("load.py", reason)

    def test_an_unknown_script_is_allowed(self):
        self.assertEqual(adjudicate("/usr/bin/python3 other.py", EFFECTS), (ALLOW, "no effectful artifact named"))


class WorstVerdictWins(unittest.TestCase):
    def test_a_write_in_any_segment_raises_the_verdict_to_ask(self):
        self.assertEqual(adjudicate("report.py && load.py", EFFECTS)[0], ASK)

    def test_an_irreversible_segment_denies_the_whole_chain(self):
        self.assertEqual(adjudicate("report.py && drop.py && report.py", EFFECTS)[0], DENY)

    def test_a_read_only_chain_is_allowed(self):
        self.assertEqual(adjudicate("report.py | report.py", EFFECTS)[0], ALLOW)


class Indirection(unittest.TestCase):
    def test_a_payload_in_a_file_is_its_own_deny_class(self):
        verdict, reason = adjudicate("load.py -f payload.sql", EFFECTS)
        self.assertEqual(verdict, DENY)
        self.assertIn("indirected", reason)

    def test_a_heredoc_denies(self):
        self.assertEqual(adjudicate("load.py <<EOF", EFFECTS)[0], DENY)

    def test_a_command_substitution_denies(self):
        self.assertEqual(adjudicate("load.py $(cat f)", EFFECTS)[0], DENY)

    def test_indirection_without_an_effectful_script_is_not_this_gate_s_business(self):
        self.assertEqual(adjudicate("cat $(find . -name x)", EFFECTS)[0], ALLOW)


class Inspectors(unittest.TestCase):
    def test_an_inspector_may_name_an_effectful_script_as_data(self):
        self.assertEqual(
            adjudicate("/bin/cat drop.py", EFFECTS, inspectors=("cat",))[0], ALLOW
        )

    def test_an_inspector_in_one_segment_does_not_excuse_another(self):
        verdict, _ = adjudicate("cat drop.py && drop.py", EFFECTS, inspectors=("cat",))
        self.assertEqual(verdict, DENY)


class ModePinning(unittest.TestCase):
    MODES = {"load.py": {"append": 3, "replace": 4}}

    def test_an_exact_argument_count_is_required(self):
        verdict, _ = adjudicate("load.py append target", EFFECTS, modes=self.MODES)
        self.assertEqual(verdict, ASK)

    def test_a_wrong_count_denies_because_an_unexpected_shape_is_unverified(self):
        verdict, reason = adjudicate(
            "load.py append target extra", EFFECTS, modes=self.MODES
        )
        self.assertEqual(verdict, DENY)
        self.assertIn("exactly 3", reason)

    def test_an_unrecognised_mode_denies(self):
        verdict, reason = adjudicate("load.py purge x", EFFECTS, modes=self.MODES)
        self.assertEqual(verdict, DENY)
        self.assertIn("unrecognised mode", reason)

    def test_a_missing_mode_denies(self):
        self.assertEqual(adjudicate("load.py", EFFECTS, modes=self.MODES)[0], DENY)


class RefusesWhatItCannotRead(unittest.TestCase):
    def test_an_unparseable_segment_denies(self):
        verdict, reason = adjudicate('load.py "unterminated', EFFECTS)
        self.assertEqual(verdict, DENY)
        self.assertIn("unparseable", reason)

    def test_an_unknown_effect_name_denies_rather_than_passing(self):
        verdict, reason = adjudicate("maybe.py", {"maybe.py": "probably-fine"})
        self.assertEqual(verdict, DENY)
        self.assertIn("unknown", reason)


class EmptyInput(unittest.TestCase):
    def test_an_empty_command_raises_empty_input(self):
        # Inverted (b1 D15, spec 2.14): nothing was adjudicated, so nothing may be allowed.
        with self.assertRaises(EmptyInputError):
            adjudicate("", EFFECTS)
        with self.assertRaises(InputError):
            adjudicate(None, EFFECTS)

    def test_separators_only_raises_empty_input(self):
        # Inverted (b1 D15): a command that holds no command is empty too.
        with self.assertRaises(EmptyInputError):
            adjudicate(" ; && || ", EFFECTS)


INSPECT = ("cat", "echo", "grep")


class EveryCommandInTheSegmentIsAdjudicated(unittest.TestCase):
    """b1 D15: an inspector head hid whatever else the segment ran."""

    def verdict(self, command):
        return adjudicate(command, EFFECTS, inspectors=INSPECT)[0]

    def test_b1_D15_a_background_command_after_an_inspector_is_adjudicated(self):
        self.assertEqual(self.verdict("cat notes.txt & drop.py"), DENY)
        self.assertEqual(self.verdict("grep x f & load.py"), ASK)

    def test_b1_D15_a_command_substitution_after_an_inspector_is_adjudicated(self):
        self.assertEqual(self.verdict("echo $(drop.py)"), DENY)
        self.assertEqual(self.verdict("echo $(load.py)"), ASK)

    def test_b1_D15_a_backtick_after_an_inspector_is_adjudicated(self):
        self.assertEqual(self.verdict("echo `drop.py`"), DENY)

    def test_b1_D15_a_process_substitution_after_an_inspector_is_adjudicated(self):
        self.assertEqual(self.verdict("cat <(drop.py)"), DENY)
        self.assertEqual(self.verdict("cat >(load.py)"), ASK)

    def test_b1_D15_a_substitution_inside_double_quotes_is_adjudicated(self):
        self.assertEqual(self.verdict('echo "run: $(drop.py)"'), DENY)

    def test_b1_D15_a_substitution_inside_single_quotes_is_only_text(self):
        self.assertEqual(self.verdict("echo '$(drop.py)'"), ALLOW)

    def test_b1_D15_substitutions_nest(self):
        self.assertEqual(self.verdict("echo $(echo $(echo `drop.py`))"), DENY)

    def test_b1_D15_a_substitution_names_its_own_commands(self):
        self.assertEqual(self.verdict("echo $(ls | load.py && report.py)"), ASK)
        self.assertEqual(self.verdict("echo $(ls)"), ALLOW)

    def test_b1_D15_a_background_command_alone_is_split_from_the_one_before(self):
        self.assertEqual(adjudicate("sleep 1 & drop.py", EFFECTS)[0], DENY)

    def test_b1_D15_a_redirection_ampersand_is_not_a_background_command(self):
        self.assertEqual(adjudicate("report.py 2>&1", EFFECTS)[0], ALLOW)
        self.assertEqual(adjudicate("report.py &> out.txt", EFFECTS)[0], ALLOW)
        self.assertEqual(adjudicate("report.py && drop.py", EFFECTS)[0], DENY)

    def test_b1_D15_unparseable_text_is_denied(self):
        for command in ("echo $(drop.py", "echo `drop.py", "echo 'unclosed", 'echo "unclosed',
                        "cat <(report.py", "echo $(echo 'a)"):
            with self.subTest(command=command):
                self.assertEqual(adjudicate(command, EFFECTS, inspectors=INSPECT)[0], DENY)

    def test_b1_D15_substitutions_nested_beyond_the_limit_are_denied(self):
        command = "echo " + "$(echo " * 40 + "x" + ")" * 40
        self.assertEqual(adjudicate(command, EFFECTS, inspectors=INSPECT)[0], DENY)

    def test_b1_D15_an_inspector_with_nothing_else_is_still_skipped(self):
        self.assertEqual(self.verdict("cat drop.py"), ALLOW)

    def test_b1_D15_a_command_with_no_effects_declared_is_refused(self):
        with self.assertRaises(EmptyInputError):
            adjudicate("ls", {})

    def test_b1_D15_a_lone_string_of_inspectors_is_refused(self):
        with self.assertRaises(InputError):
            adjudicate("ls", EFFECTS, inspectors="cat")


if __name__ == "__main__":
    unittest.main()
