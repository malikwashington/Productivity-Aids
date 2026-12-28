"""new-v3/v3_ledger.py: the check that no v3 test is lost while the capabilities move into libs.

Each test builds a small tree with its own registry.json: a v3-capabilities module holding the tests
not yet moved, and registered modules holding the moved ones. Deleted with the ledger in
consolidation Task 26.
"""
import contextlib
import importlib.util
import io
import json
import shutil
import tempfile
import textwrap
import unittest
from pathlib import Path

import _libpath

HERE = Path(__file__).resolve().parent
_SPEC = importlib.util.spec_from_file_location(
    "v3_ledger", _libpath.resolve("v3-capabilities", start=HERE).parent / "v3_ledger.py")
ledger = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(ledger)

PASSING = "import unittest\n\n\nclass T(unittest.TestCase):\n%s"


def _tests(names, failing=()):
    body = "".join("    def %s(self):\n        self.assertTrue(%s)\n\n" % (n, n not in failing) for n in names)
    return PASSING % body


class LedgerTree:
    """A temporary repo: registry.json, v3 tests, and registered modules holding moved tests."""

    def __init__(self):
        self.root = Path(tempfile.mkdtemp(prefix="v3-ledger-"))
        self.modules = {}
        self.add_module("v3-capabilities", "v3/capabilities")
        self.ledger = self.root / "ledger.tsv"

    def close(self):
        shutil.rmtree(str(self.root), ignore_errors=True)

    def add_module(self, name, path, test_files=None):
        folder = self.root / path
        (folder / "tests").mkdir(parents=True, exist_ok=True)
        for file_name, text in (test_files or {}).items():
            (folder / "tests" / file_name).write_text(text, encoding="utf-8")
        self.modules[name] = {"path": path, "exports": {}, "depends_on": [], "optional_depends_on": []}
        (self.root / "registry.json").write_text(json.dumps({"version": 1, "modules": self.modules}),
                                                 encoding="utf-8")

    def write_v3(self, file_name, text):
        (self.root / "v3/capabilities/tests" / file_name).write_text(text, encoding="utf-8")

    def write_rows(self, rows):
        header = "\t".join(ledger.COLUMNS) + "\n"
        self.ledger.write_text(header + "".join("\t".join(r) + "\n" for r in rows), encoding="utf-8")

    def check(self, total=None, final=False):
        return ledger.check(self.root, self.ledger, final=final, total=total if total is not None else ledger.TOTAL)

    def cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = ledger.main(["--root", str(self.root), "--ledger", str(self.ledger)] + list(args))
        return code, out.getvalue()


def row(old_id, status="pending", lib="", new_id="", note=""):
    return (old_id, ledger.capability_of(old_id), lib, new_id, status, note)


class TestLedgerCheck(unittest.TestCase):
    def setUp(self):
        self.tree = LedgerTree()
        self.addCleanup(self.tree.close)
        # Two v3 tests stay; test_b moved into a lib.
        self.tree.write_v3("test_cap.py", _tests(["test_a", "test_c"]))
        self.tree.add_module("good-lib", "libs/good-lib", {"test_cap.py": _tests(["test_b"])})
        self.rows = [row("test_cap.T.test_a"), row("test_cap.T.test_c"),
                     row("test_cap.T.test_b", "moved", "good-lib", "test_cap.T.test_b")]

    def test_a_consistent_ledger_passes(self):
        self.tree.write_rows(self.rows)
        code, lines = self.tree.check(total=3)
        self.assertEqual(code, 0, lines)

    def test_missing_moved_test_fails(self):
        """Review Focus 3: an old id that is neither still in new-v3 nor has a new id is a lost test."""
        self.tree.write_v3("test_cap.py", _tests(["test_a"]))  # test_c vanished, its row still pending
        self.tree.write_rows(self.rows)
        code, lines = self.tree.check(total=3)
        self.assertEqual(code, 1)
        self.assertTrue(any("test_cap.T.test_c" in line and "rule 1" in line for line in lines), lines)

    def test_a_moved_id_missing_from_every_module_fails(self):
        self.tree.write_rows(self.rows[:2] + [row("test_cap.T.test_b", "moved", "good-lib", "test_cap.T.test_gone")])
        code, lines = self.tree.check(total=3)
        self.assertEqual(code, 1)
        self.assertTrue(any("test_gone" in line for line in lines), lines)

    def test_total_must_be_2735(self):
        self.tree.write_rows(self.rows)
        code, lines = self.tree.check()
        self.assertEqual(code, 1)
        self.assertTrue(any("2735" in line and "rule 2" in line for line in lines), lines)
        self.assertEqual(ledger.TOTAL, 2735)

    def test_duplicate_new_id_fails(self):
        self.tree.add_module("good-lib", "libs/good-lib", {"test_cap.py": _tests(["test_b", "test_c"])})
        self.tree.write_v3("test_cap.py", _tests(["test_a"]))
        rows = [row("test_cap.T.test_a"), row("test_cap.T.test_c", "moved", "good-lib", "test_cap.T.test_b"),
                self.rows[2]]
        self.tree.write_rows(rows)
        code, lines = self.tree.check(total=3)
        self.assertEqual(code, 1)
        self.assertTrue(any("appears twice" in line for line in lines), lines)

    def test_deleted_needs_decision_note(self):
        self.tree.write_v3("test_cap.py", _tests(["test_a"]))
        for note, expected in (("", 1), ("capability removed", 1), ("decision by Malik 2026-12-25, spec section 7 Q2", 0)):
            with self.subTest(note=note):
                self.tree.write_rows(self.rows[:1] + [row("test_cap.T.test_c", "deleted", note=note), self.rows[2]])
                code, lines = self.tree.check(total=3)
                self.assertEqual(code, expected, lines)

    def test_failing_new_id_fails(self):
        self.tree.add_module("good-lib", "libs/good-lib", {"test_cap.py": _tests(["test_b"], failing=["test_b"])})
        self.tree.write_rows(self.rows)
        code, lines = self.tree.check(total=3)
        self.assertEqual(code, 1)
        self.assertTrue(any("rule 3" in line and "test_b" in line for line in lines), lines)

    def test_malformed_ledger_exits_2(self):
        for text in ("not a header\n", "", "\t".join(ledger.COLUMNS) + "\nonly\ttwo\n",
                     "\t".join(ledger.COLUMNS) + "\nx\tc\t\t\tlost\t\n"):
            with self.subTest(text=text):
                self.tree.ledger.write_text(text, encoding="utf-8")
                code, _ = self.tree.cli("check")
                self.assertEqual(code, 2)

    def test_new_id_found_in_any_registered_module(self):
        """Pre-flight Ruling P3: a test moved into a module outside libs/ is found through registry.json."""
        self.tree.add_module("sql-lint", "new-new/sql-lint", {"test_merge.py": _tests(["test_b"])})
        self.tree.add_module("good-lib", "libs/good-lib", {})
        rows = self.rows[:2] + [row("test_cap.T.test_b", "rewritten", "sql-lint", "test_merge.T.test_b", "F31")]
        self.tree.write_rows(rows)
        self.assertEqual(self.tree.check(total=3)[0], 0)
        # The lib column is stale: the checker still finds the module that holds the id now.
        self.tree.write_rows(self.rows[:2] + [row("test_cap.T.test_b", "rewritten", "good-lib", "test_merge.T.test_b")])
        code, lines = self.tree.check(total=3)
        self.assertEqual(code, 0, lines)
        self.assertTrue(any("sql-lint" in line for line in lines), lines)

    def test_a_moved_test_left_behind_in_v3_fails(self):
        self.tree.write_v3("test_cap.py", _tests(["test_a", "test_b", "test_c"]))
        self.tree.write_rows(self.rows)
        code, lines = self.tree.check(total=3)
        self.assertEqual(code, 1)
        self.assertTrue(any("still in new-v3" in line for line in lines), lines)

    def test_final_requires_no_pending(self):
        self.tree.write_rows(self.rows)
        self.assertEqual(self.tree.check(total=3, final=True)[0], 1)


class TestLedgerBuildAndSet(unittest.TestCase):
    def setUp(self):
        self.tree = LedgerTree()
        self.addCleanup(self.tree.close)
        self.tree.write_v3("test_cap.py", _tests(["test_a", "test_b"]))
        self.tree.write_v3("test_capabilities.py", textwrap.dedent("""\
            import unittest


            class TestWorst(unittest.TestCase):
                def test_w(self):
                    pass


            class TestArtifactEvidence(unittest.TestCase):
                def test_e(self):
                    pass
            """))

    def test_build_writes_every_test_pending_and_refuses_to_overwrite(self):
        code, out = self.tree.cli("build")
        self.assertEqual(code, 0, out)
        rows = ledger.read_ledger(self.tree.ledger)
        self.assertEqual([r.old_id for r in rows], ["test_cap.T.test_a", "test_cap.T.test_b",
                                                    "test_capabilities.TestArtifactEvidence.test_e",
                                                    "test_capabilities.TestWorst.test_w"])
        self.assertEqual({r.status for r in rows}, {"pending"})
        self.assertEqual([r.capability for r in rows], ["cap", "cap", "artifact_evidence", "verdict_rollup"])
        self.assertEqual(self.tree.cli("build")[0], 2)

    def test_set_finds_the_holder_and_from_map_batches(self):
        self.tree.cli("build")
        self.tree.add_module("good-lib", "libs/good-lib", {"test_cap.py": _tests(["test_a", "test_b"])})
        self.tree.write_v3("test_cap.py", _tests(["test_zz"]))
        code, out = self.tree.cli("set", "--old-id", "test_cap.T.test_a", "--new-id", "test_cap.T.test_a",
                                  "--status", "moved")
        self.assertEqual(code, 0, out)
        mapping = self.tree.root / "map.tsv"
        mapping.write_text("old_id\tnew_id\tstatus\tnote\ntest_cap.T.test_b\ttest_cap.T.test_b\tinverted\tb1 D3\n",
                           encoding="utf-8")
        self.assertEqual(self.tree.cli("set", "--from-map", str(mapping))[0], 0)
        by_id = {r.old_id: r for r in ledger.read_ledger(self.tree.ledger)}
        self.assertEqual((by_id["test_cap.T.test_a"].lib, by_id["test_cap.T.test_a"].status), ("good-lib", "moved"))
        self.assertEqual((by_id["test_cap.T.test_b"].status, by_id["test_cap.T.test_b"].note), ("inverted", "b1 D3"))
        self.assertEqual(self.tree.cli("set", "--old-id", "test_cap.T.nope", "--new-id", "x", "--status", "moved")[0], 2)


if __name__ == "__main__":
    unittest.main()
