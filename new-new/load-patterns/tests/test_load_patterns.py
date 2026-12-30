"""Executes the sqlite rendering of every pattern and proves replays converge and SCD2 history is right."""
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import load_patterns as lp  # noqa: E402
from _kitpath import resolve  # noqa: E402


def q(db, sql):
    con = sqlite3.connect(db)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def ex(db, sql):
    con = sqlite3.connect(db)
    try:
        con.executescript(sql)
    finally:
        con.close()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "t.sqlite")

    def tearDown(self):
        self.tmp.cleanup()

    def audit(self):
        return q(self.db, "SELECT rows_read, rows_inserted, rows_updated, rows_deleted, rows_rejected "
                          "FROM load_audit ORDER BY rowid")


MERGE = {"pattern": "merge", "source": "src", "target": "tgt", "keys": ["id"],
         "columns": ["id", "name", "amount", "updated_at"], "order_column": "updated_at"}


class MergeTest(Base):
    def test_dedupe_replay_and_null_key(self):
        ex(self.db, """CREATE TABLE src(id, name, amount, updated_at);
            CREATE TABLE tgt(id PRIMARY KEY, name, amount, updated_at);
            INSERT INTO src VALUES (1,'a',10,'2026-01-01 00:00:00'),(1,'a2',11,'2026-01-02 00:00:00'),
                                   (2,'b',NULL,'2026-01-01 00:00:00'),(NULL,'x',1,'2026-01-01 00:00:00');""")
        lp.run_sqlite(self.db, MERGE, "r1")
        first = q(self.db, "SELECT * FROM tgt ORDER BY id")
        self.assertEqual(first, [(1, "a2", 11, "2026-01-02 00:00:00"), (2, "b", None, "2026-01-01 00:00:00")])
        lp.run_sqlite(self.db, MERGE, "r2")
        self.assertEqual(q(self.db, "SELECT * FROM tgt ORDER BY id"), first)
        self.assertEqual(self.audit(), [(4, 2, 0, 0, 1), (4, 0, 0, 0, 1)])
        ex(self.db, "UPDATE src SET amount = 5 WHERE id = 2;")  # NULL -> 5 must be seen as a change
        lp.run_sqlite(self.db, MERGE, "r3")
        self.assertEqual(q(self.db, "SELECT amount FROM tgt WHERE id = 2"), [(5,)])
        self.assertEqual(self.audit()[-1], (4, 0, 1, 0, 1))

    def test_unique_check_passes(self):
        ex(self.db, "CREATE TABLE src(id, name, amount, updated_at); CREATE TABLE tgt(id PRIMARY KEY, name, amount, updated_at);"
                    "INSERT INTO src VALUES (1,'a',1,'2026-01-01 00:00:00');")
        lp.run_sqlite(self.db, MERGE, "r1")
        checks = lp.make(MERGE, "sqlite", "x").checks()
        self.assertTrue(all(not rows for _, rows in lp.run_checks(self.db, checks)))


class IncrementalTest(Base):
    SPEC = dict(MERGE, pattern="incremental", watermark={"column": "updated_at", "lookback": "1d"})

    def test_watermark_lookback_and_replay(self):
        ex(self.db, """CREATE TABLE src(id, name, amount, updated_at);
            CREATE TABLE tgt(id PRIMARY KEY, name, amount, updated_at);
            INSERT INTO src VALUES (1,'a',1,'2026-01-01 00:00:00'),(2,'b',2,'2026-01-05 00:00:00');""")
        lp.run_sqlite(self.db, self.SPEC, "r1")
        self.assertEqual(q(self.db, "SELECT watermark_value FROM load_watermark"), [("2026-01-05 00:00:00",)])
        # late arrival inside the 1-day lookback is picked up; one outside it is not
        ex(self.db, "INSERT INTO src VALUES (3,'c',3,'2026-01-04 12:00:00'),(4,'d',4,'2026-01-02 00:00:00');")
        lp.run_sqlite(self.db, self.SPEC, "r2")
        self.assertEqual([r[0] for r in q(self.db, "SELECT id FROM tgt ORDER BY id")], [1, 2, 3])
        state = q(self.db, "SELECT * FROM tgt ORDER BY id")
        lp.run_sqlite(self.db, self.SPEC, "r3")
        self.assertEqual(q(self.db, "SELECT * FROM tgt ORDER BY id"), state)
        self.assertEqual(q(self.db, "SELECT watermark_value FROM load_watermark"), [("2026-01-05 00:00:00",)])
        self.assertEqual(self.audit()[-1][1:3], (0, 0))


class CdcTest(Base):
    SPEC = {"pattern": "cdc", "source": "chg", "target": "tgt", "keys": ["id"],
            "columns": ["id", "name", "seq"], "cdc": {"op_column": "op", "seq_column": "seq"}}

    def test_latest_event_wins_and_replay(self):
        ex(self.db, """CREATE TABLE chg(id, name, op, seq);
            CREATE TABLE tgt(id PRIMARY KEY, name, seq);
            INSERT INTO tgt VALUES (9,'gone',1),(8,'keep',1);
            INSERT INTO chg VALUES (1,'v1','I',10),(1,'v2','U',12),(1,'v1b','U',11),
                                   (2,'x','I',10),(2,'x','D',13),(9,NULL,'D',5);""")
        lp.run_sqlite(self.db, self.SPEC, "r1")
        final = q(self.db, "SELECT * FROM tgt ORDER BY id")
        self.assertEqual(final, [(1, "v2", 12), (8, "keep", 1)])
        lp.run_sqlite(self.db, self.SPEC, "r2")
        self.assertEqual(q(self.db, "SELECT * FROM tgt ORDER BY id"), final)
        self.assertEqual(self.audit(), [(6, 1, 0, 1, 0), (6, 0, 0, 0, 0)])

    def test_older_event_never_overwrites_newer(self):
        ex(self.db, """CREATE TABLE chg(id, name, op, seq);
            CREATE TABLE tgt(id PRIMARY KEY, name, seq);
            INSERT INTO tgt VALUES (1,'new',20);
            INSERT INTO chg VALUES (1,'old','U',15),(1,NULL,'D',16);""")
        lp.run_sqlite(self.db, self.SPEC, "r1")
        self.assertEqual(q(self.db, "SELECT * FROM tgt"), [(1, "new", 20)])


class Scd2Test(Base):
    SPEC = {"pattern": "scd2", "source": "src", "target": "dim", "keys": ["id"],
            "columns": ["id", "segment", "note", "updated_at"], "order_column": "updated_at",
            "scd2": {"tracked": ["segment"]}}

    def batch(self, rows, rid):
        ex(self.db, "DELETE FROM src;" + "".join(
            f"INSERT INTO src VALUES ({i},{('NULL' if s is None else repr(s))},'n','{t}');" for i, s, t in rows))
        lp.run_sqlite(self.db, self.SPEC, rid)

    def history(self):
        return q(self.db, "SELECT id, segment, valid_from, valid_to, is_current FROM dim ORDER BY id, valid_from")

    def test_history_replay_and_stale(self):
        ex(self.db, """CREATE TABLE src(id, segment, note, updated_at);
            CREATE TABLE dim(id, segment, note, updated_at, row_hash, valid_from, valid_to, is_current);""")
        self.batch([(1, "A", "2026-01-01 00:00:00"), (2, "B", "2026-01-01 00:00:00")], "r1")
        self.batch([(1, "C", "2026-02-01 00:00:00"), (2, "B", "2026-02-01 00:00:00")], "r2")
        expected = [(1, "A", "2026-01-01 00:00:00", "2026-02-01 00:00:00", 0),
                    (1, "C", "2026-02-01 00:00:00", "9999-12-31 00:00:00", 1),
                    (2, "B", "2026-01-01 00:00:00", "9999-12-31 00:00:00", 1)]
        self.assertEqual(self.history(), expected)
        self.batch([(1, "C", "2026-02-01 00:00:00"), (2, "B", "2026-02-01 00:00:00")], "r2-replay")
        self.assertEqual(self.history(), expected)
        self.batch([(1, "A", "2026-01-01 00:00:00")], "r1-stale-replay")
        self.assertEqual(self.history(), expected)
        self.batch([(1, None, "2026-03-01 00:00:00"), (3, "Z", "2026-03-01 00:00:00")], "r3")
        h = self.history()
        self.assertEqual(h[1][3], "2026-03-01 00:00:00")
        self.assertIn((1, None, "2026-03-01 00:00:00", "9999-12-31 00:00:00", 1), h)
        self.assertIn((3, "Z", "2026-03-01 00:00:00", "9999-12-31 00:00:00", 1), h)
        a = self.audit()
        self.assertEqual([r[1:3] for r in a], [(2, 0), (1, 1), (0, 0), (0, 0), (2, 1)])
        checks = lp.make(self.SPEC, "sqlite", "x").checks()
        self.assertEqual({c["id"] for c in checks} >= {"dim_scd2_no_overlap", "dim_scd2_one_current"}, True)
        self.assertTrue(all(not rows for _, rows in lp.run_checks(self.db, checks)))
        ex(self.db, "UPDATE dim SET valid_to = '2026-12-01 00:00:00' WHERE id = 1 AND valid_from = '2026-01-01 00:00:00';")
        bad = dict(lp.run_checks(self.db, checks))
        self.assertTrue(bad["dim_scd2_no_overlap"])


class FullRefreshTest(Base):
    def test_swap_and_replace(self):
        for method in ("swap", "replace"):
            with self.subTest(method=method):
                db = str(Path(self.tmp.name) / f"{method}.sqlite")
                ex(db, "CREATE TABLE src(id, name); INSERT INTO src VALUES (1,'a'),(2,'b'),(2,'b');")
                spec = {"pattern": "full_refresh", "source": "src", "target": "tgt", "columns": ["id", "name"],
                        "full_refresh": {"method": method}}
                if method == "replace":
                    ex(db, "CREATE TABLE tgt(id, name); INSERT INTO tgt VALUES (99,'old');")
                lp.run_sqlite(db, spec, "r1")
                lp.run_sqlite(db, spec, "r2")
                self.assertEqual(q(db, "SELECT * FROM tgt ORDER BY id"), [(1, "a"), (2, "b"), (2, "b")])
                self.assertEqual(q(db, "SELECT name FROM sqlite_master WHERE name LIKE 'tgt__%'"), [])
                keyed = dict(spec, keys=["id"], order_column="name")
                lp.run_sqlite(db, keyed, "r3")
                self.assertEqual(q(db, "SELECT * FROM tgt ORDER BY id"), [(1, "a"), (2, "b")])


class VendorRenderTest(unittest.TestCase):
    def spec(self, pattern, **kw):
        s = json.loads((ROOT / "load-patterns.example.json").read_text(encoding="utf-8"))
        s.update(pattern=pattern, **kw)
        if pattern == "cdc":
            s["columns"] = s["columns"] + ["seq"]
        return s

    def test_every_dialect_renders_every_pattern(self):
        for d in ("ansi", "sqlite", "postgres", "redshift", "snowflake", "databricks"):
            for p in lp.PATTERNS:
                fr = {"redshift": "replace", "databricks": "overwrite"}.get(d, "swap")
                sql = lp.render(self.spec(p, full_refresh={"method": fr}), d, "r")
                self.assertIn(f"dialect={d}", sql)

    def test_dialect_specifics(self):
        self.assertIn("ON CONFLICT", lp.render(self.spec("merge"), "postgres", "r"))
        self.assertIn("MERGE INTO", lp.render(self.spec("merge"), "snowflake", "r"))
        self.assertIn("MERGE INTO", lp.render(self.spec("cdc"), "ansi", "r"))
        rs = lp.render(self.spec("full_refresh", full_refresh={"method": "replace"}), "redshift", "r")
        body = "\n".join(l for l in rs.splitlines() if not l.startswith("--"))
        self.assertNotIn("TRUNCATE", body)
        self.assertIn("DELETE FROM dw.dim_customer;", body)
        self.assertIn("TRUNCATE commits implicitly", rs)
        db = lp.render(self.spec("scd2"), "databricks", "r")
        self.assertEqual(db.count("MERGE INTO"), 1)
        self.assertNotIn("BEGIN;", db)
        sf = lp.render(self.spec("full_refresh"), "snowflake", "r")
        self.assertIn("SWAP WITH", sf)
        self.assertLess(sf.index("CREATE OR REPLACE TABLE"), sf.index("SWAP WITH"))

    def test_ddl_runs_in_sqlite(self):
        con = sqlite3.connect(":memory:")
        try:
            con.executescript(lp.Sqlite.ddl())
            self.assertEqual(len(con.execute("PRAGMA table_info(load_audit)").fetchall()), 11)
        finally:
            con.close()


class SiblingLintTest(unittest.TestCase):
    """If the sql-lint module is registered, every rendering must lint clean with its vendor pack."""

    def test_renderings_lint_clean(self):
        lint_dir = resolve("sql-lint", start=ROOT, optional=True, fallback="skipping the lint test")
        if lint_dir is None or not (lint_dir / "sql_lint.py").exists():
            self.skipTest("sql-lint not found through the registry")
        import importlib.util
        spec = importlib.util.spec_from_file_location("sql_lint_sibling", lint_dir / "sql_lint.py")
        sl = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sl)
        base = json.loads((ROOT / "load-patterns.example.json").read_text(encoding="utf-8"))
        for d in ("ansi", "sqlite", "postgres", "redshift", "snowflake", "databricks"):
            ctx = sl.Ctx(sl.load_config(None, [d] if d in sl.PACKS else []))
            for p in lp.PATTERNS:
                s = dict(base, pattern=p, columns=base["columns"] + (["seq"] if p == "cdc" else []))
                for m in {"redshift": ["replace"], "databricks": ["overwrite"], "snowflake": ["swap"]}.get(d, ["swap", "replace"]):
                    s["full_refresh"] = {"method": m}
                    findings, _ = sl.lint_text(lp.render(s, d, "r"), f"{d}_{p}_{m}", ctx)
                    self.assertEqual(findings, [], f"{d} {p} {m}")


class CliTest(unittest.TestCase):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = lp.main(list(args))
        return rc, out.getvalue(), err.getvalue()

    def test_bad_spec_exit_2(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "s.json"
            p.write_text(json.dumps({"pattern": "merge", "source": "a; drop", "target": "b", "columns": ["x"]}))
            self.assertEqual(self.run_cli("render", "--spec", str(p))[0], 2)

    def test_run_previews_without_apply(self):
        with tempfile.TemporaryDirectory() as t:
            p, db = Path(t) / "s.json", Path(t) / "x.sqlite"
            p.write_text(json.dumps(MERGE))
            rc, out, _ = self.run_cli("run", "--spec", str(p), "--db", str(db))
            self.assertEqual(rc, 0)
            self.assertIn("preview only", out)
            self.assertFalse(db.exists())

    def test_checks_json(self):
        rc, out, _ = self.run_cli("checks", "--spec", str(ROOT / "load-patterns.example.json"))
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out)["checks"])


if __name__ == "__main__":
    unittest.main()
