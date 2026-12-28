"""verify's file comparison: goldens recorded from the code before it moved to artifacts generated_artifact."""
import argparse
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import knowledge_pack as kp  # noqa: E402

CONFIG = {
    "pack": "demo", "description": "d", "data_dir": "data",
    "page_sets": [{
        "name": "views", "index_heading": "Views", "dir": "views", "source": "views.csv",
        "id_column": "view", "title": "{view}",
        "sections": [{"heading": "Columns", "source": "columns.csv", "match": "view", "count_as": "columns",
                      "columns": [{"field": "column", "header": "Column"}]}],
    }],
}


class Fixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        (self.root / "data").mkdir()
        self.write_csv("views.csv", "view,package,status\nalpha,p,live\nbeta,p,live\n")
        self.write_csv("columns.csv", "view,column\nalpha,id\nbeta,id\n")
        (self.root / "pack.json").write_text(json.dumps(CONFIG), encoding="utf-8")
        self.out = self.root / "out"

    def write_csv(self, name, text):
        (self.root / "data" / name).write_text(text, encoding="utf-8")

    def cli(self, *args):
        proc = subprocess.run(
            [sys.executable, "-B", str(HERE.parent / "knowledge_pack.py"), *args,
             "--config", str(self.root / "pack.json"), "--out-dir", str(self.out)],
            capture_output=True, text=True, encoding="utf-8")
        return proc.returncode, proc.stdout, proc.stderr

    def verify_in_process(self):
        args = argparse.Namespace(config=str(self.root / "pack.json"), data_dir=None, out_dir=str(self.out))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = kp.cmd_verify(args)
        return code, buf.getvalue()


class VerifyKeepsItsOutput(Fixture):
    def test_stale_file_reported_as_before(self):
        self.assertEqual(self.cli("build")[0], 0)
        (self.out / "views" / "alpha.md").write_text("changed by hand\n", encoding="utf-8")
        (self.out / "views" / "beta.md").unlink()
        (self.out / "views" / "sub").mkdir()
        marker = kp.GENERATED_MARKER
        (self.out / "views" / "sub" / "old.md").write_text(marker + "\ngone\n", encoding="utf-8")
        (self.out / "views-x.md").write_text(marker + "\ngone\n", encoding="utf-8")
        (self.out / "zold.md").write_text(marker + "\ngone\n", encoding="utf-8")
        (self.out / "plain.md").write_text("hand-written, no marker\n", encoding="utf-8")
        code, out, err = self.cli("verify")
        self.assertEqual((code, err), (1, ""))
        # alpha lost its marker, so it is hand-written and not checked; beta is missing; the orphans come
        # in Path order (views/sub before views-x.md before zold.md), which is not string order
        self.assertEqual(out, (
            "hand-written (not checked): views/alpha.md\n"
            "MISSING   views/beta.md\n"
            "ORPHAN    views/sub/old.md  generated, but no longer in the CSVs\n"
            "ORPHAN    views-x.md  generated, but no longer in the CSVs\n"
            "ORPHAN    zold.md  generated, but no longer in the CSVs\n"
            "\n4 difference(s); re-run build.\n"))

    def test_marked_page_with_changed_body_is_stale(self):
        self.cli("build")
        path = self.out / "views" / "alpha.md"
        path.write_text(path.read_text(encoding="utf-8") + "extra line\n", encoding="utf-8")
        code, out, _ = self.cli("verify")
        self.assertEqual(code, 1)
        self.assertEqual(out, "STALE     views/alpha.md  does not match the CSVs\n"
                              "\n1 difference(s); re-run build.\n")

    def test_notes_block_is_not_drift(self):
        self.cli("build")
        path = self.out / "views" / "alpha.md"
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("\n\n" + kp.NOTES_PLACEHOLDER + "\n\n", "\nmy own note\n", 1), encoding="utf-8")
        self.assertEqual(self.cli("verify")[0], 0)

    def test_crlf_checkout_is_not_stale(self):
        # Passes on the code before the change too (read_text folds CRLF); kept as a regression test.
        self.cli("build")
        for path in self.out.rglob("*.md"):
            path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
        code, out, _ = self.cli("verify")
        self.assertEqual(code, 0, out)
        self.assertTrue(out.startswith("clean: 3 file(s) match the CSVs"))

    def test_empty_tables_still_verify_clean(self):
        # Empty input stays exit 0 here: INDEX.md is always generated, so there is always one file to
        # compare. Kept as before; whether an empty pack should pass is Malik's open question.
        self.write_csv("views.csv", "view,package,status\n")
        self.write_csv("columns.csv", "view,column\n")
        self.assertEqual(self.cli("build")[0], 0)
        code, out, _ = self.cli("verify")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("clean: 1 file(s) match the CSVs"), out)


class VerifyUsesTheLib(Fixture):
    def test_verdict_comes_from_generated_artifact(self):
        # A tree that is clean by every other measure fails when the owner says one file is stale,
        # so the pack cannot be comparing on its own.
        self.cli("build")
        real = kp._generated_artifact()
        seen = {}

        def compare(rendered, present, **kw):
            seen["rendered"], seen["present"] = sorted(rendered), sorted(present)
            got = real.compare(rendered, present, **kw)
            return got._replace(stale=["views/alpha.md"])

        fake = mock.Mock(compare=compare)
        with mock.patch.object(kp, "_generated_artifact", return_value=fake):
            code, out = self.verify_in_process()
        self.assertEqual(code, 1)
        self.assertIn("STALE     views/alpha.md  does not match the CSVs", out)
        self.assertEqual(seen["rendered"], ["INDEX.md", "views/alpha.md", "views/beta.md"])
        self.assertEqual(seen["present"], ["INDEX.md", "views/alpha.md", "views/beta.md"])

    def test_missing_lib_exits_2(self):
        self.cli("build")
        with mock.patch.object(kp, "_generated_artifact", side_effect=LookupError("artifacts not found")):
            with contextlib.redirect_stderr(io.StringIO()) as err:
                with mock.patch.object(sys, "stdout", io.TextIOWrapper(io.BytesIO(), encoding="utf-8")):
                    code = kp.main(["verify", "--config", str(self.root / "pack.json"),
                                    "--out-dir", str(self.out)])
        self.assertEqual(code, 2)
        self.assertIn("artifacts not found", err.getvalue())


if __name__ == "__main__":
    unittest.main()
