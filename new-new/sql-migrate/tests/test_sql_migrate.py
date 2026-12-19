"""Offline tests for sql_migrate.py: sqlite reference adapter, and the cli adapter driven by a fake CLI."""
import contextlib
import io
import json
import shutil
import sqlite3
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import sql_migrate as sm  # noqa: E402

FAKE_CLI = textwrap.dedent("""
    import sqlite3, sys
    script, db = sys.argv[1], sys.argv[2]
    text = open(script, encoding="utf-8").read()
    if "FAIL_ME" in text:
        sys.stderr.write("simulated engine error\\n")
        sys.exit(3)
    con = sqlite3.connect(db)
    con.executescript(text)
    con.commit()
    con.close()
""")


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = sm.main([str(a) for a in argv])
    return code, out.getvalue() + err.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.mig = self.tmp / "migrations"
        self.mig.mkdir()
        self.db = self.tmp / "t.db"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, name, text):
        (self.mig / name).write_text(textwrap.dedent(text), encoding="utf-8")

    def history(self):
        con = sqlite3.connect(self.db)
        try:
            return con.execute("SELECT version, type, script, success, note, checksum FROM schema_history "
                               "ORDER BY installed_rank").fetchall()
        finally:
            con.close()

    def tables(self):
        con = sqlite3.connect(self.db)
        try:
            return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            con.close()

    def basic(self):
        self.write("V0001__create_account.sql", "CREATE TABLE account (id INTEGER PRIMARY KEY, name TEXT);\n")
        self.write("V0002__seed.sql", "-- a comment; with a semicolon\nINSERT INTO account VALUES (1, 'a;b');\n"
                                      "INSERT INTO account VALUES (2, 'it''s');\n")


class TestHelpers(unittest.TestCase):
    def test_checksum_ignores_formatting_and_comments(self):
        a = "select a,\n  b from t; -- note"
        b = "/* header */ select a, b    from t"
        self.assertEqual(sm.checksum(a), sm.checksum(b))
        self.assertNotEqual(sm.checksum(a), sm.checksum("select a, c from t"))
        self.assertNotEqual(sm.checksum("select '--x'"), sm.checksum("select ''"))

    def test_split_respects_literals_comments_dollar_and_go(self):
        sql = "insert into t values ('a;b'); -- x;y\ncreate function f() as $$ begin; end $$; select 1"
        self.assertEqual(len(sm.split_statements(sql, "postgres")), 3)
        self.assertEqual(len(sm.split_statements("select 1\nGO\nselect 2\ngo\n", "sqlserver")), 2)
        self.assertEqual(sm.split_statements("-- only a comment;\n", "sqlite"), [])

    def test_version_order_is_numeric(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            for n in ("V10__c.sql", "V2__b.sql", "V1_1__a2.sql", "V1__a.sql"):
                (tmp / n).write_text("select 1", encoding="utf-8")
            files = sm.discover(tmp)
            self.assertEqual([m.vstr for m in files["V"]], ["1", "1.1", "2", "10"])
            self.assertEqual(files["V"][0].description, "a")
        finally:
            shutil.rmtree(tmp)


class TestVerify(Base):
    def test_clean(self):
        self.basic()
        code, out = run("verify", "--migrations", self.mig)
        self.assertEqual(code, 0, out)
        self.assertIn("checksum and order checks skipped", out)

    def test_duplicate_and_gap(self):
        self.basic()
        self.write("V0002__other.sql", "select 1")
        self.write("V0005__later.sql", "select 1")
        code, out = run("verify", "--migrations", self.mig)
        self.assertEqual(code, 1)
        self.assertIn("duplicate", out)
        self.assertIn("no migration for version 3", out)

    def test_risk_high_needs_undo(self):
        self.basic()
        self.write("V0003__drop_col.sql", "-- risk: high\nALTER TABLE account DROP COLUMN name;")
        code, out = run("verify", "--migrations", self.mig)
        self.assertEqual(code, 1)
        self.assertIn("risk_no_undo", out)
        self.write("U0003__drop_col.sql", "ALTER TABLE account ADD COLUMN name TEXT;")
        self.assertEqual(run("verify", "--migrations", self.mig)[0], 0)

    def test_history_json_changed_and_out_of_order(self):
        self.basic()
        self.write("V0003__x.sql", "select 3")
        hist = [
            {"installed_rank": 1, "version": "1", "type": "V", "script": "V0001__create_account.sql",
             "checksum": "0" * 64, "success": 1},
            {"installed_rank": 2, "version": "3", "type": "V", "script": "V0003__x.sql",
             "checksum": sm.checksum("select 3"), "success": 1},
        ]
        hj = self.tmp / "h.json"
        hj.write_text(json.dumps({"history": hist}), encoding="utf-8")
        code, out = run("verify", "--migrations", self.mig, "--history-json", hj)
        self.assertEqual(code, 1)
        self.assertIn("changed", out)
        self.assertIn("out_of_order", out)
        self.assertIn("V0002__seed.sql is pending", out)

    def test_databricks_lint_warns(self):
        self.write("V0001__t.sql", "CREATE TABLE a (id INT); CREATE TABLE IF NOT EXISTS b (id INT); DROP VIEW v;")
        code, out = run("verify", "--migrations", self.mig, "--dialect", "databricks")
        self.assertEqual(code, 0)
        self.assertEqual(out.count("WARN"), 2, out)

    def test_bad_input(self):
        self.assertEqual(run("verify", "--migrations", self.tmp / "nope")[0], 2)
        self.assertEqual(run("verify", "--migrations", self.mig, "--dialect", "nosuch")[0], 2)


class TestSqliteApply(Base):
    def test_preview_writes_nothing_then_apply(self):
        self.basic()
        code, out = run("apply", "--migrations", self.mig, "--sqlite", self.db)
        self.assertEqual(code, 0, out)
        self.assertIn("PREVIEW", out)
        self.assertNotIn("schema_history", self.tables())
        code, out = run("apply", "--migrations", self.mig, "--sqlite", self.db, "--apply", "--by", "tester")
        self.assertEqual(code, 0, out)
        self.assertEqual([r[0] for r in self.history()], ["1", "2"])
        con = sqlite3.connect(self.db)
        self.assertEqual(con.execute("select name from account order by id").fetchall(), [("a;b",), ("it's",)])
        con.close()
        code, out = run("plan", "--migrations", self.mig, "--sqlite", self.db)
        self.assertIn("Nothing pending", out)
        self.assertEqual(run("verify", "--migrations", self.mig, "--sqlite", self.db)[0], 0)

    def test_failure_rolls_back_then_repair(self):
        self.basic()
        run("apply", "--migrations", self.mig, "--sqlite", self.db, "--apply")
        self.write("V0003__bad.sql", "CREATE TABLE half (id INT);\nINSERT INTO no_such_table VALUES (1);\n")
        code, out = run("apply", "--migrations", self.mig, "--sqlite", self.db, "--apply")
        self.assertEqual(code, 1, out)
        self.assertNotIn("half", self.tables())          # DDL rolled back with the failure
        self.assertEqual(self.history()[-1][3], 0)
        code, out = run("verify", "--migrations", self.mig, "--sqlite", self.db)
        self.assertEqual(code, 1)
        self.assertIn("failed", out)
        self.assertEqual(run("repair", "--migrations", self.mig, "--sqlite", self.db, "--apply")[0], 2)  # no --by
        code, out = run("repair", "--migrations", self.mig, "--sqlite", self.db, "--apply",
                        "--by", "tester", "--reason", "bad table name")
        self.assertEqual(code, 0, out)
        self.write("V0003__bad.sql", "CREATE TABLE half (id INT);\n")
        code, out = run("apply", "--migrations", self.mig, "--sqlite", self.db, "--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("half", self.tables())

    def test_changed_checksum_blocks_apply_and_repair_rerecords(self):
        self.basic()
        run("apply", "--migrations", self.mig, "--sqlite", self.db, "--apply")
        self.write("V0001__create_account.sql", "CREATE TABLE account (id INTEGER PRIMARY KEY, name TEXT, x INT);")
        self.write("V0003__more.sql", "select 1;")
        code, out = run("apply", "--migrations", self.mig, "--sqlite", self.db, "--apply")
        self.assertEqual(code, 1)
        self.assertIn("REFUSED", out)
        code, out = run("repair", "--migrations", self.mig, "--sqlite", self.db, "--apply",
                        "--by", "tester", "--reason", "column added by hotfix")
        self.assertIn("RECHECKSUM", out)
        row = self.history()[0]
        self.assertIn("repaired by tester", row[4])
        self.assertEqual(row[5], sm.checksum((self.mig / "V0001__create_account.sql").read_text()))
        self.assertEqual(run("apply", "--migrations", self.mig, "--sqlite", self.db, "--apply")[0], 0)

    def test_repeatable_reapplies_on_change(self):
        self.basic()
        self.write("R__views.sql", "DROP VIEW IF EXISTS v_account; CREATE VIEW v_account AS SELECT id FROM account;")
        run("apply", "--migrations", self.mig, "--sqlite", self.db, "--apply")
        code, out = run("plan", "--migrations", self.mig, "--sqlite", self.db)
        self.assertIn("Nothing pending", out)
        self.write("R__views.sql", "DROP VIEW IF EXISTS v_account; CREATE VIEW v_account AS SELECT id, name FROM account;")
        code, out = run("apply", "--migrations", self.mig, "--sqlite", self.db, "--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual([r[1] for r in self.history()], ["V", "V", "R", "R"])

    def test_protected_target_needs_confirm(self):
        self.basic()
        cfg = self.tmp / "cfg.json"
        cfg.write_text(json.dumps({"migrations_dir": "migrations", "targets": {
            "prod": {"adapter": "sqlite", "database": "t.db", "protected": True}}}), encoding="utf-8")
        self.assertEqual(run("apply", "--config", cfg, "--target", "prod", "--apply")[0], 2)
        self.assertEqual(run("apply", "--config", cfg, "--target", "prod", "--apply", "--confirm", "dev")[0], 2)
        self.assertEqual(run("apply", "--config", cfg, "--target", "prod", "--apply", "--confirm", "prod")[0], 0)
        self.assertEqual(len(self.history()), 2)

    def test_baseline_skips_older(self):
        self.basic()
        self.write("V0003__new.sql", "CREATE TABLE fresh (id INT);")
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE account (id INTEGER PRIMARY KEY, name TEXT)")
        con.close()
        code, out = run("baseline", "--migrations", self.mig, "--sqlite", self.db, "--version", "2", "--apply")
        self.assertEqual(code, 0, out)
        code, out = run("apply", "--migrations", self.mig, "--sqlite", self.db, "--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("SKIPPED", out)
        self.assertEqual([r[1] for r in self.history()], ["B", "V"])
        self.assertEqual(run("baseline", "--migrations", self.mig, "--sqlite", self.db, "--version", "2")[0], 2)


def _non_transactional_sqlite(self, path, table):
    sm.DbapiAdapter.__init__(self, sm.sqlite3.connect(str(path), isolation_level=None), "qmark", table, "sqlite",
                             sm.load_vendor("sqlite"))
    self.transactional = False


class TestHistoryWriteFailure(Base):
    """Statements committed (no transactional DDL) but the history insert fails."""

    def apply_with_failing_insert(self):
        self.write("V0001__create.sql", "CREATE TABLE account (id INTEGER PRIMARY KEY);\n")

        def boom(self_, cur, row):
            raise sqlite3.OperationalError("disk I/O error")

        with mock.patch.object(sm.SqliteAdapter, "__init__", _non_transactional_sqlite), \
                mock.patch.object(sm.DbapiAdapter, "_insert", boom):
            return run("apply", "--migrations", self.mig, "--sqlite", self.db, "--apply")

    def test_unrecorded_apply_exits_3_and_says_so(self):
        code, out = self.apply_with_failing_insert()
        self.assertEqual(code, 3, out)
        self.assertIn("APPLIED BUT UNRECORDED: 1 - run 'sql_migrate.py mark-applied --version 1 --apply' "
                      "after checking the schema", out)
        self.assertIn("account", self.tables())

    def test_history_failure_message_names_history_not_statement(self):
        code, out = self.apply_with_failing_insert()
        self.assertNotIn("statement 2 of 1", out)
        self.assertNotIn("statement", out.replace("statement(s)", ""))
        self.assertIn("history", out)
        self.assertIn("disk I/O error", out)

    def test_unrecorded_repeatable_names_file_and_says_reapply(self):
        self.write("R__views.sql", "CREATE TABLE v (id INT);\n")

        def boom(self_, cur, row):
            raise sqlite3.OperationalError("disk I/O error")

        with mock.patch.object(sm.SqliteAdapter, "__init__", _non_transactional_sqlite), \
                mock.patch.object(sm.DbapiAdapter, "_insert", boom):
            code, out = run("apply", "--migrations", self.mig, "--sqlite", self.db, "--apply")
        self.assertEqual(code, 3, out)
        self.assertIn("APPLIED BUT UNRECORDED: R__views.sql", out)
        self.assertIn("apply again", out)
        self.assertNotIn("None", out)
        self.assertNotIn("mark-applied", out)

    def test_non_numeric_version_exits_2(self):
        self.write("V0001__one.sql", "CREATE TABLE a (id INT);\n")
        for cmd in ("mark-applied", "baseline"):
            code, out = run(cmd, "--migrations", self.mig, "--sqlite", self.db, "--version", "None", "--apply")
            self.assertEqual(code, 2, out)
            self.assertIn("not a version number", out)

    def test_statement_failure_still_exits_1(self):
        self.write("V0001__bad.sql", "INSERT INTO no_such_table VALUES (1);\n")
        code, out = run("apply", "--migrations", self.mig, "--sqlite", self.db, "--apply")
        self.assertEqual(code, 1, out)
        self.assertIn("statement 1 of 1", out)
        self.assertNotIn("UNRECORDED", out)

    def test_transactional_history_failure_rolls_back_and_exits_1(self):
        self.write("V0001__create.sql", "CREATE TABLE account (id INTEGER PRIMARY KEY);\n")

        def boom(self_, cur, row):
            raise sqlite3.OperationalError("disk I/O error")

        with mock.patch.object(sm.DbapiAdapter, "_insert", boom):
            code, out = run("apply", "--migrations", self.mig, "--sqlite", self.db, "--apply")
        self.assertEqual(code, 1, out)
        self.assertNotIn("account", self.tables())
        self.assertIn("history", out)
        self.assertNotIn("UNRECORDED", out)
        self.assertIn("nothing was applied", out)
        self.assertNotIn("run repair", out)

    def test_partial_apply_without_history_row_exits_3(self):
        self.write("V0001__two.sql", "CREATE TABLE a (id INT);\nINSERT INTO no_such_table VALUES (1);\n")

        def boom(self_, cur, row):
            raise sqlite3.OperationalError("disk I/O error")

        with mock.patch.object(sm.SqliteAdapter, "__init__", _non_transactional_sqlite), \
                mock.patch.object(sm.DbapiAdapter, "_insert", boom):
            code, out = run("apply", "--migrations", self.mig, "--sqlite", self.db, "--apply")
        self.assertEqual(code, 3, out)
        self.assertIn("NO HISTORY ROW", out)
        self.assertIn("1 statement(s) already committed", out)
        self.assertIn("check the schema", out)

    def test_mark_applied_repairs_unrecorded_state(self):
        self.write("V0001__one.sql", "CREATE TABLE a (id INT);\n")
        self.assertEqual(run("apply", "--migrations", self.mig, "--sqlite", self.db, "--apply")[0], 0)
        self.write("V0002__two.sql", "CREATE TABLE b (id INT);\n")
        real_insert = sm.DbapiAdapter._insert

        def boom(self_, cur, row):
            raise sqlite3.OperationalError("disk I/O error")

        with mock.patch.object(sm.SqliteAdapter, "__init__", _non_transactional_sqlite), \
                mock.patch.object(sm.DbapiAdapter, "_insert", boom):
            code, out = run("apply", "--migrations", self.mig, "--sqlite", self.db, "--apply")
        self.assertEqual(code, 3, out)
        self.assertIn("run 'sql_migrate.py mark-applied --version 2 --apply' after checking the schema", out)
        args = ("mark-applied", "--migrations", self.mig, "--sqlite", self.db, "--version", "2")
        code, out = run(*args)                                    # preview writes nothing
        self.assertEqual(code, 0, out)
        self.assertIn("PREVIEW", out)
        self.assertEqual(len(self.history()), 1)
        code, out = run(*args, "--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual([r[0] for r in self.history()], ["1", "2"])
        self.assertEqual(run("verify", "--migrations", self.mig, "--sqlite", self.db)[0], 0)
        code, out = run("apply", "--migrations", self.mig, "--sqlite", self.db, "--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("Nothing pending", out)
        self.assertEqual(run(*args, "--apply")[0], 2)             # already recorded
        self.assertEqual(run("mark-applied", "--migrations", self.mig, "--sqlite", self.db,
                             "--version", "9", "--apply")[0], 2)  # no such file


class TestCliAdapter(Base):
    def config(self):
        fake = self.tmp / "fake_cli.py"
        fake.write_text(FAKE_CLI, encoding="utf-8")
        ledger = self.tmp / "ledger.json"
        cfg = self.tmp / "cfg.json"
        cfg.write_text(json.dumps({"migrations_dir": "migrations", "targets": {"box": {
            "adapter": "cli", "dialect": "sqlite", "history_json": "ledger.json",
            "argv": [sys.executable, str(fake), "{file}", "{db}"], "vars": {"db": str(self.db)}}}}),
            encoding="utf-8")
        return cfg, ledger

    def test_cli_needs_ledger_then_applies(self):
        self.basic()
        cfg, ledger = self.config()
        self.assertEqual(run("apply", "--config", cfg, "--target", "box", "--apply")[0], 2)   # no ledger: fail closed
        ledger.write_text("[]", encoding="utf-8")
        code, out = run("apply", "--config", cfg, "--target", "box", "--apply", "--by", "tester")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(json.loads(ledger.read_text())), 2)
        self.assertEqual([r[0] for r in self.history()], ["1", "2"])      # history also written in the database
        self.write("V0003__boom.sql", "select 1; -- FAIL_ME\n")
        code, out = run("apply", "--config", cfg, "--target", "box", "--apply")
        self.assertEqual(code, 1, out)
        self.assertIn("simulated engine error", out)
        self.assertEqual(json.loads(ledger.read_text())[-1]["success"], 0)
        self.assertEqual(run("verify", "--config", cfg, "--target", "box")[0], 1)

    def test_cli_adapter_ledger_not_written_on_history_failure(self):
        self.basic()
        cfg, ledger = self.config()
        ledger.write_text("[]", encoding="utf-8")
        # FAIL_ME is in the file name too, so the failed-row insert script also fails: the database
        # gets no history row, and the ledger must not claim one
        self.write("V0003__FAIL_ME.sql", "select 1; -- FAIL_ME\n")
        (self.mig / "V0001__create_account.sql").unlink()
        (self.mig / "V0002__seed.sql").unlink()
        code, out = run("apply", "--config", cfg, "--target", "box", "--apply")
        self.assertEqual(code, 1, out)
        self.assertEqual(json.loads(ledger.read_text()), [])

    def test_cli_without_transactional_ddl_separates_history_failure(self):
        self.write("V0001__one.sql", "CREATE TABLE a (id INT);\n")
        fake = self.tmp / "fake_cli_nohist.py"
        fake.write_text(FAKE_CLI.replace('if "FAIL_ME" in text:', 'if "INSERT INTO schema_history" in text:'),
                        encoding="utf-8")
        ledger = self.tmp / "ledger.json"
        ledger.write_text("[]", encoding="utf-8")
        cfg = self.tmp / "cfg.json"
        cfg.write_text(json.dumps({"migrations_dir": "migrations", "targets": {"box": {
            "adapter": "cli", "dialect": "sqlite", "history_json": "ledger.json",
            "argv": [sys.executable, str(fake), "{file}", "{db}"], "vars": {"db": str(self.db)}}}}),
            encoding="utf-8")

        def init(self_, target, table, dialect, vendor, ledger_):
            orig_init(self_, target, table, dialect, vendor, ledger_)
            self_.transactional = False

        orig_init = sm.CliAdapter.__init__
        with mock.patch.object(sm.CliAdapter, "__init__", init):
            code, out = run("apply", "--config", cfg, "--target", "box", "--apply")
        self.assertEqual(code, 3, out)
        self.assertIn("APPLIED BUT UNRECORDED: 1 - run 'sql_migrate.py mark-applied --version 1 --apply'", out)
        self.assertIn("a", self.tables())
        self.assertEqual(json.loads(ledger.read_text()), [])


if __name__ == "__main__":
    unittest.main()
