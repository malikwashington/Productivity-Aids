"""Seam j: (1) every load pattern load-patterns renders, in every warehouse dialect, passes sql-lint
with that dialect's pack, and so does its watermark/audit DDL; (2) the draft migration that
catalog-diff --draft-migration writes into a migrations folder is accepted by sql-migrate verify."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parents[2]
LOAD = KIT / "load-patterns" / "load_patterns.py"
SPEC = KIT / "load-patterns" / "load-patterns.example.json"
LINT = KIT / "sql-lint" / "sql_lint.py"
DIFF = KIT / "catalog-diff" / "catalog_diff.py"
FIX = KIT / "catalog-diff" / "tests" / "fixtures"
MIGRATE = KIT / "sql-migrate" / "sql_migrate.py"
FIRST = KIT / "sql-migrate" / "templates" / "V0001__init.sql"
PATTERNS = ("full_refresh", "incremental", "merge", "cdc", "scd2")
DIALECTS = ("ansi", "postgres", "redshift", "snowflake", "databricks")


def run(*argv):
    return subprocess.run([sys.executable, "-B", *map(str, argv)], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def lint(self, path, dialect):
        return run(LINT, path, *([] if dialect == "ansi" else ["--pack", dialect]))


@unittest.skipUnless(LOAD.is_file() and LINT.is_file(), "load-patterns or sql-lint missing")
class LoadPatternsLint(Base):
    def test_every_pattern_and_dialect_lints_clean(self):
        base = json.loads(SPEC.read_text(encoding="utf-8"))
        for pattern in PATTERNS:
            for dialect in DIALECTS:
                with self.subTest(pattern=pattern, dialect=dialect):
                    spec = dict(base, pattern=pattern)
                    if pattern == "full_refresh" and dialect == "redshift":
                        spec["full_refresh"] = {"method": "replace"}   # redshift has no swap
                    sp = self.tmp / f"{pattern}.json"
                    sp.write_text(json.dumps(spec), encoding="utf-8")
                    out = self.tmp / f"{pattern}_{dialect}.sql"
                    r = run(LOAD, "render", "--spec", sp, "--dialect", dialect, "--run-id", "r1", "--out", out)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    r = self.lint(out, dialect)
                    self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_ddl_lints_clean(self):
        for dialect in DIALECTS:
            with self.subTest(dialect=dialect):
                r = run(LOAD, "ddl", "--dialect", dialect)
                self.assertEqual(r.returncode, 0, r.stderr)
                out = self.tmp / f"ddl_{dialect}.sql"
                out.write_text(r.stdout, encoding="utf-8")
                r = self.lint(out, dialect)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


@unittest.skipUnless(DIFF.is_file() and MIGRATE.is_file() and FIX.is_dir() and FIRST.is_file(),
                     "catalog-diff or sql-migrate missing")
class DraftMigrationVerifies(Base):
    def test_sql_migrate_accepts_the_draft(self):
        mig = self.tmp / "migrations"
        mig.mkdir()
        (mig / FIRST.name).write_text(FIRST.read_text(encoding="utf-8").replace("{{project_name}}", "demo"),
                                      encoding="utf-8")
        r = run(DIFF, "--a", FIX / "env_a", "--b", FIX / "env_b", "--rewrite", "_dev=_prod",
                "--out-csv", self.tmp / "d.csv", "--out-md", self.tmp / "d.md", "--draft-migration", mig)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)      # 1 = differences found
        drafts = sorted(mig.glob("V0002__*.sql"))
        self.assertEqual(len(drafts), 1, sorted(p.name for p in mig.iterdir()))
        self.assertIn("ADD COLUMN", drafts[0].read_text(encoding="utf-8"))
        r = run(MIGRATE, "verify", "--migrations", mig)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("0 error(s)", r.stdout)


if __name__ == "__main__":
    unittest.main()
