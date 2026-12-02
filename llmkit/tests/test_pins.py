import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest

from llmkit import pins

A = pins.digest({"total": 17})
B = pins.digest({"total": 18})


class PinsTest(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.table = os.path.join(self.dir, "golden", "pins.jsonl")
        self.log = os.path.join(self.dir, "golden", "pin_log.jsonl")

    def pin(self, rows, **kw):
        kw.setdefault("note", "first pin")
        return pins.pin(self.table, self.log, rows, **kw)

    def log_lines(self):
        with open(self.log, encoding="utf-8") as fh:
            return fh.read().splitlines()

    def test_digest_is_canonical(self):
        self.assertEqual(pins.digest({"a": 1, "b": [1, 2]}), pins.digest({"b": [1, 2], "a": 1}))
        self.assertNotEqual(pins.digest({"a": 1}), pins.digest({"a": 1.5}))
        self.assertEqual(pins.digest(b"abc"),
                         "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
        with self.assertRaises(ValueError):
            pins.digest(float("nan"))

    def test_pin_then_trusted_round_trip(self):
        entry = self.pin({"b": B, "a": {"digest": A, "words": 3}})
        self.assertEqual((entry["rows"], entry["added"], entry["changed"]), (2, 2, 0))
        got, sha = pins.trusted(self.table, self.log)
        self.assertEqual(sha, entry["table_sha256"])
        self.assertEqual(got["a"], {"key": "a", "digest": A, "words": 3})
        with open(self.table, encoding="utf-8") as fh:
            self.assertEqual([json.loads(line)["key"] for line in fh], ["a", "b"])
        self.assertIsNone(pins.check(got, "a", A))
        self.assertIn("pinned", pins.check(got, "a", B))
        self.assertEqual(pins.check(got, "zzz", A), "zzz: not pinned")
        self.assertIsNone(pins.check(got, "a", 3, field="words"))

    def test_iterable_rows_and_dict_digests(self):
        both = {"page": A, "reading": B}
        self.pin([{"key": "x", "digest": both}])
        got, _ = pins.trusted(self.table, self.log)
        self.assertIsNone(pins.check(got, "x", {"reading": B, "page": A}))
        self.assertIsNotNone(pins.check(got, "x", {"page": A, "reading": A}))

    def test_nothing_pinned_yet(self):
        self.assertEqual(pins.trusted(self.table, self.log), ({}, None))

    def test_hand_edited_table_is_refused(self):
        self.pin({"a": A})
        with open(self.table, encoding="utf-8") as fh:
            text = fh.read()
        with open(self.table, "w", encoding="utf-8") as fh:
            fh.write(text.replace(A, B))
        with self.assertRaisesRegex(pins.PinsNotTrusted, "changed without pin"):
            pins.trusted(self.table, self.log)

    def test_count_mismatch_is_refused(self):
        self.pin({"a": A, "b": B})
        lines = self.log_lines()
        last = json.loads(lines[-1])
        last["rows"] = 3
        with open(self.log, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines[:-1] + [json.dumps(last)]) + "\n")
        with self.assertRaisesRegex(pins.PinsNotTrusted, "records 3 rows, the table has 2"):
            pins.trusted(self.table, self.log)

    def test_unreadable_last_log_line_is_refused(self):
        self.pin({"a": A})
        with open(self.log, "a", encoding="utf-8") as fh:
            fh.write('{"when": "2026-01-01T00:00:00Z", "no')
        with self.assertRaisesRegex(pins.PinsNotTrusted, "last line of the pin log cannot be read"):
            pins.trusted(self.table, self.log)

    def test_incomplete_last_log_line_is_refused(self):
        self.pin({"a": A})
        with open(self.log, "a", encoding="utf-8") as fh:
            fh.write('{"note": "hand-written"}\n')
        with self.assertRaisesRegex(pins.PinsNotTrusted, "not a complete pin record"):
            pins.trusted(self.table, self.log)

    def test_deleted_table_is_refused_not_empty(self):
        self.pin({"a": A})
        os.remove(self.table)
        with self.assertRaisesRegex(pins.PinsNotTrusted, "missing"):
            pins.trusted(self.table, self.log)

    def test_table_without_log_is_refused(self):
        os.makedirs(os.path.dirname(self.table))
        with open(self.table, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"key": "a", "digest": A}) + "\n")
        with self.assertRaisesRegex(pins.PinsNotTrusted, "no pin log line"):
            pins.trusted(self.table, self.log)

    def test_duplicate_key_in_table_is_refused(self):
        with self.assertRaisesRegex(pins.PinsNotTrusted, "listed twice"):
            pins.parse_table('{"key": "a", "digest": "1"}\n{"key": "a", "digest": "2"}\n')

    def test_adding_is_free_changing_or_dropping_needs_replace(self):
        self.pin({"a": A})
        entry = self.pin({"a": A, "b": B}, note="add b")
        self.assertEqual((entry["added"], entry["changed"], entry["removed"]), (1, 0, 0))
        with self.assertRaisesRegex(pins.PinConflict, "1 pinned rows would change"):
            self.pin({"a": B, "b": B}, note="change a")
        with self.assertRaisesRegex(pins.PinConflict, "1 would be removed"):
            self.pin({"a": A}, note="drop b")
        self.assertEqual(len(self.log_lines()), 2)
        entry = self.pin({"a": B}, note="new expected output for a", replace=True)
        self.assertEqual((entry["changed"], entry["removed"]), (1, 1))
        got, _ = pins.trusted(self.table, self.log)
        self.assertEqual(set(got), {"a"})

    def test_untrusted_table_needs_replace(self):
        self.pin({"a": A})
        with open(self.table, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"key": "b", "digest": B}) + "\n")
        with self.assertRaises(pins.PinConflict):
            self.pin({"a": A, "b": B}, note="bless the edit")
        self.pin({"a": A, "b": B}, note="bless the edit", replace=True)
        self.assertEqual(len(pins.trusted(self.table, self.log)[0]), 2)

    def test_pin_needs_a_note_and_valid_rows(self):
        with self.assertRaises(ValueError):
            self.pin({"a": A}, note="  ")
        with self.assertRaises(ValueError):
            self.pin([{"key": "a", "digest": A}, {"key": "a", "digest": B}])
        with self.assertRaises(ValueError):
            self.pin([{"digest": A}])
        with self.assertRaises(ValueError):
            self.pin({"a": float("inf")})
        self.assertFalse(os.path.exists(self.table))

    def test_pin_after_torn_log_line_starts_a_fresh_line(self):
        # Regression: appending straight onto a line with no newline fused the new
        # record into it, so the pin that should repair the log was never trusted.
        self.pin({"a": A})
        with open(self.log, "a", encoding="utf-8") as fh:
            fh.write('{"when": "torn')
        self.pin({"a": A}, note="repair", replace=True)
        pins.trusted(self.table, self.log)
        self.assertEqual(json.loads(self.log_lines()[-1])["note"], "repair")
        self.assertEqual(pins.log_line_faults(self.log), ["line 2 is not a JSON object"])

    def test_git_state_is_read_before_the_table_is_written(self):
        if shutil.which("git") is None:
            self.skipTest("no git")
        import subprocess

        def git(*args):
            subprocess.run(["git", "-C", self.dir, "-c", "user.name=t", "-c", "user.email=t@t",
                            "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)
        git("init", "-q")
        self.pin({"a": A})
        git("add", "-A")
        git("commit", "-q", "-m", "pins")
        entry = self.pin({"a": A, "b": B}, note="add b")
        self.assertIs(entry["git"]["dirty"], False)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = pins.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_cli_verify(self):
        code, out, _ = self.run_cli("verify", self.table, self.log)
        self.assertEqual(code, 1)
        self.assertIn("there is no pin table", out)

        self.pin({"a": A})
        other = os.path.join(self.dir, "runs.jsonl")
        with open(other, "w", encoding="utf-8") as fh:
            fh.write('{"ok": 1}\n')
        code, out, _ = self.run_cli("verify", self.table, self.log, "--jsonl", other)
        self.assertEqual(code, 0, out)

        with open(other, "a", encoding="utf-8") as fh:
            fh.write('[1, 2]\n\n')
        code, out, _ = self.run_cli("verify", self.table, self.log, "--jsonl", other,
                                    "--jsonl", os.path.join(self.dir, "absent.jsonl"))
        self.assertEqual(code, 1)
        self.assertIn("line 2 is not a JSON object", out)
        self.assertIn("line 3 is not a JSON object", out)
        self.assertIn("the file is missing", out)

        with open(self.table, "a", encoding="utf-8") as fh:
            fh.write("\n")
        code, out, _ = self.run_cli("verify", self.table, self.log)
        self.assertEqual(code, 1)
        self.assertIn("changed without pin", out)

    def test_cli_show(self):
        self.pin({"a": A})
        code, out, err = self.run_cli("show", self.table, self.log)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {"key": "a", "digest": A})
        self.assertIn("1 rows", err)
        os.remove(self.table)
        code, _, err = self.run_cli("show", self.table, self.log)
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
