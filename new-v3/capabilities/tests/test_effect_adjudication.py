import unittest

from effect_adjudication import ALLOW, ASK, DENY, adjudicate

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
    def test_an_empty_command_allows(self):
        self.assertEqual(adjudicate("", EFFECTS)[0], ALLOW)
        self.assertEqual(adjudicate(None, EFFECTS)[0], ALLOW)

    def test_separators_only_allows(self):
        self.assertEqual(adjudicate(" ; && || ", EFFECTS)[0], ALLOW)


if __name__ == "__main__":
    unittest.main()
