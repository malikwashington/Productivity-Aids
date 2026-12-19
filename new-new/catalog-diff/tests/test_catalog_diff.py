import csv
import io
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import catalog_diff as cd  # noqa: E402

A, B = HERE / "fixtures" / "env_a", HERE / "fixtures" / "env_b"


def run(*args):
    buf = io.StringIO()
    with redirect_stdout(buf), redirect_stderr(buf):
        code = cd.main(list(args))
    return code, buf.getvalue()


class CatalogDiffTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def diffs(self, *extra):
        out = self.tmp / "d.csv"
        code, text = run("--a", str(A), "--b", str(B), "--out-csv", str(out), "--out-md", str(self.tmp / "d.md"), *extra)
        with out.open(encoding="utf-8-sig") as fh:
            return code, list(csv.DictReader(fh)), text

    def test_rewrite_removes_env_noise(self):
        code, rows, _ = self.diffs("--rewrite", "_dev=_prod")
        self.assertEqual(code, 1)
        kinds = sorted(r["kind"] for r in rows)
        self.assertEqual(kinds, sorted(["object_only_in_a", "column_only_in_a", "column_nullability_changed",
                                        "column_type_changed", "definition_changed", "privilege_only_in_a"]))

    def test_without_rewrite_everything_is_one_sided(self):
        _, rows, _ = self.diffs()
        self.assertTrue(all(r["kind"] in ("object_only_in_a", "object_only_in_b", "definition_only_in_a",
                                          "definition_only_in_b", "privilege_only_in_a", "privilege_only_in_b")
                            for r in rows))

    def test_reformat_and_comment_is_not_definition_drift(self):
        a = cd.normalise_sql("SELECT a -- note\n FROM t;")
        b = cd.normalise_sql("SELECT a  FROM t")
        self.assertEqual(a, b)
        self.assertNotEqual(cd.normalise_sql("SELECT '--x' FROM t"), cd.normalise_sql("SELECT '' FROM t"))

    def test_privilege_delta_is_segregation(self):
        _, rows, _ = self.diffs("--rewrite", "_dev=_prod")
        priv = [r for r in rows if r["category"] == "privilege"]
        self.assertEqual(len(priv), 1)
        self.assertEqual(priv[0]["object"], "sales_prod.customer")
        self.assertIn("segregation", (self.tmp / "d.md").read_text(encoding="utf-8"))

    def test_identical_is_clean(self):
        out = self.tmp / "same.csv"
        code, _ = run("--a", str(A), "--b", str(A), "--out-csv", str(out), "--out-md", str(self.tmp / "s.md"))
        self.assertEqual(code, 0)

    def test_ignore_kind(self):
        _, rows, _ = self.diffs("--rewrite", "_dev=_prod", "--ignore", "column_type_changed")
        self.assertNotIn("column_type_changed", [r["kind"] for r in rows])

    def test_draft_migration_next_version(self):
        mig = self.tmp / "migrations"
        mig.mkdir()
        (mig / "V0007__existing.sql").write_text("select 1;", encoding="utf-8")
        self.diffs("--rewrite", "_dev=_prod", "--draft-migration", str(mig))
        out = mig / "V0008__catalog_diff_added_columns.sql"
        self.assertTrue(out.is_file())
        text = out.read_text(encoding="utf-8")
        self.assertIn("ALTER TABLE sales_prod.orders ADD COLUMN channel character varying(20);", text)
        self.assertIn("added as NULL", text)

    def test_bad_input_exit_2(self):
        code, _ = run("--a", str(self.tmp / "nope"), "--b", str(B))
        self.assertEqual(code, 2)
        code, _ = run("--a", str(A), "--b", str(B), "--ignore", "bogus")
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
