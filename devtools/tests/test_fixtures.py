import contextlib
import io
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from devtools import fixtures

SCHEMA = """
CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE orders (id INTEGER PRIMARY KEY AUTOINCREMENT, customer_id INTEGER, total REAL);
CREATE TABLE notes (body TEXT);
CREATE TABLE audit (what TEXT);
CREATE TABLE pairs (a TEXT, b TEXT, PRIMARY KEY (a, b)) WITHOUT ROWID;
CREATE TABLE sized (w INTEGER, area INTEGER GENERATED ALWAYS AS (w * w) VIRTUAL);
CREATE INDEX orders_by_customer ON orders (customer_id);
CREATE VIEW big_orders AS SELECT * FROM orders WHERE total > 100;
CREATE TRIGGER orders_audit AFTER INSERT ON orders BEGIN INSERT INTO audit VALUES ('order'); END;
CREATE VIRTUAL TABLE notes_fts USING fts5(body, content='notes', content_rowid='rowid');
"""


class SubsetSqliteTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.src = self.dir / "src.sqlite"
        with closing(sqlite3.connect(self.src)) as db, db:
            db.executescript(SCHEMA)
            db.executemany("INSERT INTO customers VALUES (?, ?)", [(1, "a"), (2, "b"), (3, "c")])
            db.executemany("INSERT INTO orders VALUES (?, ?, ?)",
                           [(10, 1, 50.0), (11, 2, 150.0), (12, 3, 500.0)])
            db.execute("DELETE FROM audit")
            db.executemany("INSERT INTO notes (rowid, body) VALUES (?, ?)",
                           [(5, "lithium supply"), (9, "cobalt risk")])
            db.execute("INSERT INTO notes_fts (notes_fts) VALUES ('rebuild')")
            db.execute("INSERT INTO pairs VALUES ('x', 'y')")
            db.execute("INSERT INTO sized (w) VALUES (3)")
        self.dst = self.dir / "out" / "fixture.sqlite"

    def query(self, sql, path=None):
        with closing(sqlite3.connect(path or self.dst)) as db:
            return db.execute(sql).fetchall()

    def test_schema_is_copied_and_only_selected_rows(self):
        counts = fixtures.subset_sqlite(self.src, self.dst, {
            "orders": ("id IN (?, ?)", (10, 11)),
            "customers": "id IN (SELECT customer_id FROM orders WHERE id IN (10, 11))",
        })
        self.assertEqual(counts, {"orders": 2, "customers": 2})
        source_schema = self.query("SELECT type, name, sql FROM sqlite_master ORDER BY name", self.src)
        self.assertEqual(self.query("SELECT type, name, sql FROM sqlite_master ORDER BY name"), source_schema)
        self.assertEqual(self.query("SELECT id FROM customers ORDER BY id"), [(1,), (2,)])
        self.assertEqual(self.query("SELECT id FROM big_orders"), [(11,)])
        self.assertEqual(self.query("SELECT count(*) FROM notes"), [(0,)])

    def test_triggers_do_not_fire_during_the_copy_but_exist_after(self):
        fixtures.subset_sqlite(self.src, self.dst, {"orders": "1"})
        self.assertEqual(self.query("SELECT count(*) FROM audit"), [(0,)])
        with closing(sqlite3.connect(self.dst)) as db, db:
            db.execute("INSERT INTO orders (customer_id, total) VALUES (1, 1.0)")
        self.assertEqual(self.query("SELECT count(*) FROM audit"), [(1,)])

    def test_rowids_virtual_tables_and_special_tables_survive(self):
        fixtures.subset_sqlite(self.src, self.dst, {
            "notes": "rowid = 9", "notes_fts": "rowid = 9", "pairs": "1", "sized": "1"})
        self.assertEqual(self.query("SELECT rowid, body FROM notes"), [(9, "cobalt risk")])
        self.assertEqual(self.query("SELECT rowid FROM notes_fts WHERE notes_fts MATCH 'cobalt'"), [(9,)])
        self.assertEqual(self.query("SELECT a, b FROM pairs"), [("x", "y")])
        self.assertEqual(self.query("SELECT w, area FROM sized"), [(3, 9)])

    def test_unknown_table_is_refused_and_nothing_is_written(self):
        with self.assertRaisesRegex(ValueError, "ordres"):
            fixtures.subset_sqlite(self.src, self.dst, {"ordres": "1"})
        self.assertFalse(self.dst.exists())

    def test_failure_keeps_the_old_file_and_leaves_no_staging_file(self):
        self.dst.parent.mkdir()
        self.dst.write_bytes(b"old")
        with self.assertRaises(sqlite3.OperationalError):
            fixtures.subset_sqlite(self.src, self.dst, {"orders": "no_such_column = 1"})
        self.assertEqual(self.dst.read_bytes(), b"old")
        self.assertEqual(os.listdir(self.dst.parent), ["fixture.sqlite"])

    def test_source_is_not_modified(self):
        before = self.src.read_bytes()
        fixtures.subset_sqlite(self.src, self.dst, {"orders": "1"})
        self.assertEqual(self.src.read_bytes(), before)

    def test_without_table_list_shadow_tables_are_found_by_name(self):
        with closing(sqlite3.connect(self.src)) as db:
            real = fixtures._shadow_tables(db)

            class Old:
                def execute(self, sql, *args):
                    if "table_list" in sql:
                        raise sqlite3.OperationalError("unknown pragma")
                    return db.execute(sql, *args)
            self.assertEqual(fixtures._shadow_tables(Old()), real)
        self.assertIn("notes_fts_data", real)


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        (self.dir / "pages").mkdir()
        (self.dir / "pages" / "a.htm").write_bytes(b"<p>a</p>")
        (self.dir / "b.json").write_text("{}\n", encoding="utf-8")

    def test_directory_manifest_lists_every_file_but_itself(self):
        out = fixtures.write_manifest(self.dir)
        self.assertEqual(out, self.dir / "MANIFEST.json")
        entries = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(sorted(entries), ["b.json", "pages/a.htm"])
        self.assertEqual(entries["b.json"]["size"], 3)
        self.assertEqual(entries["b.json"]["sha256"], fixtures.file_sha256(self.dir / "b.json"))
        self.assertEqual(fixtures.verify_manifest(out, check_extra=True), [])

    def test_rewriting_gives_the_same_bytes(self):
        first = fixtures.write_manifest(self.dir).read_bytes()
        self.assertEqual(fixtures.write_manifest(self.dir).read_bytes(), first)

    def test_changes_are_reported(self):
        out = fixtures.write_manifest(self.dir, exclude=["b.json"])
        (self.dir / "pages" / "a.htm").write_bytes(b"<p>b</p>")
        (self.dir / "new.txt").write_text("x", encoding="utf-8")
        self.assertEqual(fixtures.verify_manifest(out), ["changed pages/a.htm (sha256)"])
        self.assertEqual(fixtures.verify_manifest(out, check_extra=True, exclude=["b.json"]),
                         ["changed pages/a.htm (sha256)", "unlisted new.txt"])
        (self.dir / "pages" / "a.htm").write_bytes(b"<p>longer</p>")
        (self.dir / "b.json").unlink()
        self.assertEqual(fixtures.verify_manifest(out), ["changed pages/a.htm (size)"])

    def test_missing_file_is_reported(self):
        out = fixtures.write_manifest(self.dir)
        (self.dir / "b.json").unlink()
        self.assertEqual(fixtures.verify_manifest(out), ["missing b.json"])

    def test_file_list_manifest_is_relative_to_its_folder(self):
        out = fixtures.write_manifest([self.dir / "pages" / "a.htm"], self.dir / "pages.manifest.json")
        self.assertEqual(list(json.loads(out.read_text(encoding="utf-8"))), ["pages/a.htm"])
        with self.assertRaises(ValueError):
            fixtures.write_manifest([self.dir / "b.json"], self.dir / "pages" / "m.json")
        with self.assertRaises(ValueError):
            fixtures.write_manifest([self.dir / "b.json"])

    def test_cli_verify_exit_codes(self):
        fixtures.write_manifest(self.dir)
        manifest = str(self.dir / "MANIFEST.json")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(fixtures.main(["verify", manifest]), 0)
        (self.dir / "b.json").write_text("[]\n", encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(fixtures.main(["verify", manifest]), 1)
        self.assertEqual(out.getvalue(), "changed b.json (sha256)\n")

    def test_cli_subset(self):
        src = self.dir / "s.sqlite"
        with closing(sqlite3.connect(src)) as db, db:
            db.execute("CREATE TABLE t (x)")
            db.executemany("INSERT INTO t VALUES (?)", [(1,), (2,)])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = fixtures.main(["subset", str(src), str(self.dir / "d.sqlite"), "--where", "t=x = 2"])
        self.assertEqual((code, out.getvalue()), (0, "t: 1 rows\n"))
        with mock.patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
            fixtures.main(["subset", str(src), str(self.dir / "d.sqlite"), "--where", "t"])


if __name__ == "__main__":
    unittest.main()
