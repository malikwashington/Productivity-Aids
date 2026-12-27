import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _libpath  # noqa: F401
from ground_rules.errors import EmptyInput, InputError
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS, UNREADABLE
from static_scan.gate_command import (
    MALFORMED_FILE,
    UNREADABLE_FILE,
    GateMayNotRun,
    Malformed,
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

    def test_a_registration_that_is_not_json_raises_rather_than_yielding_nothing(self):
        # Inverted (b1 D25): "no commands" and "could not read" must not look alike.
        with self.assertRaises(Malformed):
            harvest_commands("{not json", source="reg.json")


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
            found = check_registration_tree(root).findings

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
            found = check_registration_tree(root, read_text=reader).findings

        self.assertEqual(seen, ["reg.json"])
        self.assertIn("no-op", reasons(found))


class AssertLive(unittest.TestCase):
    def test_raises_and_names_the_label(self):
        with self.assertRaises(GateMayNotRun) as caught:
            assert_live({"pre-commit": '/usr/bin/python3 "/opt/c.py" || true'})
        self.assertIn("pre-commit", str(caught.exception))

    def test_a_clean_registration_does_not_raise(self):
        assert_live({"pre-commit": '/usr/bin/python3 "/opt/c.py"'})


class UnreadableAndMalformedFilesAreFindings(unittest.TestCase):
    """b1 D25: a file the walk could not read or parse was skipped, so a dead registration read clean."""

    def tree(self, files, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, text in files.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                if isinstance(text, bytes):
                    (root / name).write_bytes(text)
                else:
                    (root / name).write_text(text, encoding="utf-8")
            return check_registration_tree(root, **kwargs)

    def test_b1_D25_a_file_that_is_not_json_is_a_finding(self):
        report = self.tree({"bad.json": "{not json", "ok.json": json.dumps({"command": "/bin/a"})})
        self.assertEqual([f.kind for f in report.findings], [MALFORMED_FILE])
        self.assertEqual(report.findings[0].label, "bad.json")
        self.assertEqual(report.verdict, UNREADABLE)

    def test_b1_D25_an_undecodable_file_is_a_finding(self):
        report = self.tree({"bin.json": b"\xff\xfe\x00{"})
        self.assertEqual([f.kind for f in report.findings], [UNREADABLE_FILE])
        self.assertEqual(report.verdict, UNREADABLE)

    def test_b1_D25_a_reader_that_cannot_read_is_a_finding(self):
        def reader(path):
            raise PermissionError(13, "Permission denied")

        report = self.tree({"reg.json": "{}"}, read_text=reader)
        self.assertEqual([f.kind for f in report.findings], [UNREADABLE_FILE])
        self.assertIn("Permission denied", report.findings[0].reason)

    def test_b1_D25_a_reader_that_returns_bytes_is_a_malformed_finding(self):
        report = self.tree({"reg.json": "{}"}, read_text=lambda path: b"{}")
        self.assertEqual([f.kind for f in report.findings], [MALFORMED_FILE])

    def test_b1_D25_a_directory_that_cannot_be_listed_is_a_finding(self):
        def walk(top, onerror=None, **kwargs):
            onerror(PermissionError(13, "Permission denied", str(Path(top) / "locked")))
            return iter([(top, [], [])])

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("static_scan.gate_command.os.walk", walk):
                report = check_registration_tree(Path(tmp))
        self.assertEqual([f.kind for f in report.findings], [UNREADABLE_FILE])
        self.assertEqual(report.findings[0].label, "locked")
        self.assertNotIn(tmp, report.findings[0].reason)

    def test_b1_D25_a_registration_that_is_not_a_file_is_a_finding(self):
        def walk(top, onerror=None, **kwargs):
            return iter([(top, [], ["ghost.json", "notes.txt"])])

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("static_scan.gate_command.os.walk", walk):
                report = check_registration_tree(Path(tmp))
        self.assertEqual([(f.kind, f.label) for f in report.findings], [(UNREADABLE_FILE, "ghost.json")])

    def test_b1_D25_a_finding_beats_an_unreadable_file_in_the_verdict(self):
        report = self.tree({"bad.json": "{", "dead.json": json.dumps({"command": "/bin/a || true"})})
        self.assertEqual(report.verdict, FAIL)

    def test_b1_D25_labels_are_relative_to_the_root(self):
        report = self.tree({"sub/reg.json": json.dumps({"hooks": [{"command": "python3 x.py"}]})})
        self.assertTrue(all(f.label.startswith("sub/reg.json:") for f in report.findings))
        self.assertTrue(report.findings)

    def test_b1_D25_a_nested_registration_is_found(self):
        report = self.tree({"a/b/c/reg.json": json.dumps({"command": "/bin/a"})})
        self.assertEqual((report.files_read, report.commands_checked, report.verdict), (1, 1, PASS))


class NothingCheckedIsNotClean(unittest.TestCase):
    def test_a_root_with_no_registration_file_is_inconclusive(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = check_registration_tree(Path(tmp))
        self.assertEqual(report.verdict, INCONCLUSIVE)
        self.assertFalse(report.ok)

    def test_a_registration_file_with_no_command_is_inconclusive(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "reg.json").write_text("{}", encoding="utf-8")
            report = check_registration_tree(Path(tmp))
        self.assertEqual((report.files_read, report.commands_checked, report.verdict), (1, 0, INCONCLUSIVE))

    def test_a_root_that_is_not_a_directory_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(InputError):
                check_registration_tree(Path(tmp) / "missing")
        with self.assertRaises(InputError):
            check_registration_tree(["not", "a", "path"])

    def test_no_entries_is_refused_not_clean(self):
        with self.assertRaises(EmptyInput):
            check_commands({})
        with self.assertRaises(EmptyInput):
            assert_live({})

    def test_an_entry_that_is_not_a_command_is_refused(self):
        with self.assertRaises(InputError):
            check_commands({"gate": None})


class NonStringCommandsAreMalformed(unittest.TestCase):
    def test_b1_D25_a_list_form_command_makes_the_file_malformed(self):
        doc = json.dumps({"hooks": [{"command": ["python3", "x.py"]}, {"command": "/bin/a"}]})
        with self.assertRaises(Malformed):
            harvest_commands(doc, source="reg.json")
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "reg.json").write_text(doc, encoding="utf-8")
            report = check_registration_tree(Path(tmp))
        self.assertEqual([f.kind for f in report.findings], [MALFORMED_FILE])
        self.assertEqual(report.verdict, UNREADABLE)

    def test_b1_D25_a_number_or_null_command_is_malformed_but_a_mapping_is_searched(self):
        for value in (5, None, True):
            with self.subTest(value=value):
                with self.assertRaises(Malformed):
                    harvest_commands(json.dumps({"run": value}), source="r")
        pairs = harvest_commands(json.dumps({"run": {"command": "/bin/a"}}), source="r")
        self.assertEqual(len(pairs), 1)


if __name__ == "__main__":
    unittest.main()
