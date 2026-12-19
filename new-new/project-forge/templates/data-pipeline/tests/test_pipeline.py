"""End-to-end pipeline test for {{name}}: offline, sqlite, synthetic data, a temp folder.

raw (synth-data) -> contract check (schema-contract) -> migrations (sql-migrate) -> layer views
-> data quality (dq-assert) -> one consumer query. Nothing is written inside the repository.

Run: python -m unittest discover -s tests -v   (or: python ci.py --stage test)
"""
import json
from contextlib import closing
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "tests" / "fixtures" / "synth-spec.json"


def run(*argv):
    p = subprocess.run([sys.executable, *map(str, argv)], cwd=str(ROOT), capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


class Pipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name)
        cls.db = cls.out / "pipeline.sqlite"
        rc, log = run("tools/synth_data.py", "generate", "--spec", SPEC, "--format", "sqlite", "--out", cls.db)
        assert rc == 0, log
        rc, log = run("tools/sql_migrate.py", "apply", "--sqlite", cls.db, "--migrations", "migrations", "--apply")
        assert rc == 0, log

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_raw_feed_matches_its_contract(self):
        rc, log = run("tools/synth_data.py", "generate", "--spec", SPEC, "--format", "csv", "--out", self.out / "raw")
        self.assertEqual(rc, 0, log)
        rc, log = run("tools/schema_contract.py", "verify", "--contract",
                      "contracts/raw_orders.contract.json", "--csv", self.out / "raw" / "raw_orders.csv")
        self.assertEqual(rc, 0, log)

    def test_migrations_are_recorded(self):
        with closing(sqlite3.connect(str(self.db))) as con:
            versions = [r[0] for r in con.execute("SELECT version FROM schema_history ORDER BY installed_rank")]
        self.assertEqual([str(v) for v in versions], ["1", "2"])

    def test_data_quality_suite_passes(self):
        rc, log = run("tools/dq_assert.py", "run", "--suite", "dq/suite.json", "--sqlite", self.db,
                      "--out", self.out / "dq")
        self.assertEqual(rc, 0, log)
        results = json.loads((self.out / "dq" / "results.json").read_text(encoding="utf-8"))
        self.assertTrue(results)

    def test_serve_query_is_tenant_scoped(self):
        sql = (ROOT / "sql" / "serve" / "orders_by_segment.sql").read_text(encoding="utf-8")
        with closing(sqlite3.connect(str(self.db))) as con:
            tenants = [r[0] for r in con.execute("SELECT DISTINCT tenant_key FROM raw_orders ORDER BY 1")]
            self.assertGreaterEqual(len(tenants), 2)
            totals = {t: sum(r[1] for r in con.execute(sql, {"tenant_key": t})) for t in tenants}
            all_orders = con.execute("SELECT COUNT(*) FROM raw_orders").fetchone()[0]
        self.assertEqual(sum(totals.values()), all_orders)


if __name__ == "__main__":
    unittest.main()
