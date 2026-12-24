import json
import tempfile
import unittest
from pathlib import Path

from gate_command import (
    assert_live,
    check_commands,
    check_registration_tree,
    harvest_commands,
)


def reasons(findings):
    return " | ".join(f.reason for f in findings)


class UnquotedInterpolation(unittest.TestCase):
    def test_an_unquoted_interpolated_path_is_flagged(self):
        found = check_commands({"gate": "python3 $ROOT/scripts/check.py"})
        self.assertIn("unquoted", reasons(found))

    def test_quoting_the_interpolation_clears_that_finding(self):
        found = check_commands({"gate": '"$ROOT/scripts/check.py"'})
        self.assertNotIn("unquoted", reasons(found))

    def test_braced_form_is_caught_too(self):
        found = check_commands({"gate": '"/usr/bin/python3" ${ROOT}/check.py'})
        self.assertIn("unquoted", reasons(found))


class BareInterpreter(unittest.TestCase):
    def test_a_bare_interpreter_name_is_flagged(self):
        found = check_commands({"gate": 'python3 "/opt/check.py"'})
        self.assertIn("bare name", reasons(found))

    def test_an_absolute_interpreter_path_is_not_flagged(self):
        found = check_commands({"gate": '/usr/bin/python3 "/opt/check.py"'})
        self.assertEqual(found, [])

    def test_a_bare_interpreter_after_a_separator_is_flagged(self):
        found = check_commands({"gate": '/bin/echo hi && node "/opt/check.js"'})
        self.assertIn("bare name", reasons(found))


class TolerantTail(unittest.TestCase):
    def test_a_tail_that_swallows_failure_is_flagged(self):
        found = check_commands({"gate": '/usr/bin/python3 "/opt/check.py" || true'})
        self.assertIn("tolerant tail", reasons(found))

    def test_exit_zero_tail_is_flagged(self):
        found = check_commands({"gate": '/usr/bin/python3 "/opt/check.py" || exit 0'})
        self.assertIn("tolerant tail", reasons(found))

    def test_a_tolerant_tail_in_the_middle_is_not_the_final_status(self):
        found = check_commands(
            {"gate": '/bin/warmup || true && /usr/bin/python3 "/opt/check.py"'}
        )
        self.assertNotIn("tolerant tail", reasons(found))


class Quoting(unittest.TestCase):
    def test_unbalanced_quoting_is_flagged(self):
        found = check_commands({"gate": '/usr/bin/python3 "/opt/check.py'})
        self.assertIn("unbalanced quoting", reasons(found))


class EmptyAndNoop(unittest.TestCase):
    def test_an_empty_command_is_flagged_once(self):
        found = check_commands({"gate": "   "})
        self.assertEqual(len(found), 1)
        self.assertIn("empty command", found[0].reason)

    def test_a_noop_body_is_flagged(self):
        found = check_commands({"gate": "true"})
        self.assertIn("no-op", reasons(found))


class NothingIsExecuted(unittest.TestCase):
    def test_a_command_naming_a_missing_file_still_lints_clean(self):
        # The defining property: this machine is not the machine that will run
        # the gate, so the path is never resolved and a non-existent file is not
        # a finding here.
        found = check_commands({"gate": '/usr/bin/python3 "/nowhere/at/all/check.py"'})
        self.assertEqual(found, [])


class Harvesting(unittest.TestCase):
    def test_commands_are_pulled_from_nested_documents(self):
        text = json.dumps(
            {"hooks": {"pre": [{"command": "/bin/a"}, {"cmd": "/bin/b"}]}, "other": 3}
        )
        pairs = harvest_commands(text, source="reg.json")
        self.assertEqual(
            sorted(command for _, command in pairs), ["/bin/a", "/bin/b"]
        )
        self.assertTrue(all(label.startswith("reg.json:") for label, _ in pairs))

    def test_undecodable_registration_yields_nothing_rather_than_raising(self):
        self.assertEqual(harvest_commands("{not json", source="reg.json"), [])


class TreeWalk(unittest.TestCase):
    def test_the_root_is_explicit_and_only_registration_suffixes_are_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.json").write_text(
                json.dumps({"command": "python3 $ROOT/x.py"}), encoding="utf-8"
            )
            (root / "b.txt").write_text(
                json.dumps({"command": "python3 $ROOT/y.py"}), encoding="utf-8"
            )
            found = check_registration_tree(root)

        # Two findings from a.json (unquoted interpolation, bare interpreter);
        # b.txt is not a registration file and is never read.
        self.assertEqual(len(found), 2)
        self.assertTrue(all("a.json" in f.label for f in found))

    def test_a_reader_can_be_injected(self):
        seen = []

        def reader(path):
            seen.append(path.name)
            return json.dumps({"command": "true"})

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "reg.json").write_text("{}", encoding="utf-8")
            found = check_registration_tree(root, read_text=reader)

        self.assertEqual(seen, ["reg.json"])
        self.assertIn("no-op", reasons(found))


class AssertLive(unittest.TestCase):
    def test_raises_and_names_the_label(self):
        with self.assertRaises(ValueError) as caught:
            assert_live({"pre-commit": '/usr/bin/python3 "/opt/c.py" || true'})
        self.assertIn("pre-commit", str(caught.exception))

    def test_a_clean_registration_does_not_raise(self):
        assert_live({"pre-commit": '/usr/bin/python3 "/opt/c.py"'})


if __name__ == "__main__":
    unittest.main()
