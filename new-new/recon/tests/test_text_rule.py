r"""recon's SQL builds the row text of rows.rowset_fingerprint, character for character (F4).

The SQLite tests run the generated SQL and compare it with the lib. SQLite cannot run the vendor
dialects, so their SQL for one field is pinned as text instead.
"""
import io
import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
import recon  # noqa: E402  (puts the rows lib on sys.path through the registry)
from rows import rowset_fingerprint as rf  # noqa: E402

COLUMNS = [{"name": "s", "type": "string"}, {"name": "i", "type": "int"},
           {"name": "d", "type": "decimal", "scale": 2}, {"name": "dt", "type": "date"}]

# (s, i, d, dt) as stored in SQLite. The string column holds the awkward text; "true" is how a
# boolean reaches SQLite, which has no boolean type.
ROWS = [
    ("~", 1, 2.5, "2026-01-02"),
    ("\\", None, None, None),
    ("|", -5, 3, "2026-12-31"),
    ("", 0, "", ""),
    (None, None, -0.001, None),
    ("\\~", 7, "7.10", "2026-01-02"),
    ("a|b", 123456789012345678, 123456789012345678, None),
    ("ab\\", 2, 1.25, None),
    ("\\|", 3, 0.5, None),
    ("~~", 4, 10, None),
    ("true", 5, 99.99, None),
    (1, 6, -1.5, None),
    ("plain", 8, 0, None),
]


def expected_values(row):
    """The values recon's types render, before the text rule: what the lib is handed."""
    s, i, d, dt = row
    return [s.strip() if isinstance(s, str) else s, i, rf.fixed(d, 2), dt]


def sqlite_side(columns=COLUMNS):
    cfg = {"source": {"table": "t"}, "target": {"table": "t"}, "key": [columns[0]["name"]],
           "columns": columns, "bucket": {"by": "hash", "buckets": 4}}
    return recon.Side(cfg, cfg["source"], recon.load_dialect("sqlite"))


def table(rows, names=("s", "i", "d", "dt")):
    tmp = Path(tempfile.mkdtemp())
    path = tmp / "t.db"
    raw = sqlite3.connect(str(path))
    raw.execute("CREATE TABLE t (%s)" % ", ".join(names))
    raw.executemany("INSERT INTO t VALUES (%s)" % ", ".join("?" * len(names)), rows)
    raw.commit()
    raw.close()
    conn = recon.sqlite_connect(path)
    return tmp, conn


class SqliteParity(unittest.TestCase):
    def setUp(self):
        self.tmp, self.conn = table(ROWS)
        self.side = sqlite_side()

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_sql_row_text_equals_lib_normalise(self):
        text = self.side.row_text()
        got = self.conn.execute("SELECT %s FROM t ORDER BY rowid" % text).fetchall()
        for row, (sql_text,) in zip(ROWS, got):
            want = rf.SEPARATOR.join(rf.normalise(v) for v in expected_values(row))
            self.assertEqual(sql_text, want, row)

    def test_sql_row_hash_equals_rowset_fingerprint(self):
        sql = "SELECT %s FROM t ORDER BY rowid" % self.side.row_hash()
        got = [h for (h,) in self.conn.execute(sql).fetchall()]
        self.assertEqual(got, [rf.row_digest(expected_values(r)) for r in ROWS])
        self.assertEqual(len(set(got)), len(ROWS))

    def test_bucket_hash_sum_is_built_from_the_lib_digest(self):
        rows = recon.query(self.conn, self.side.buckets_sql(), self.side.d)
        total = sum(int(r["row_hash_sum"]) for r in rows)
        self.assertEqual(total, sum(int(rf.row_digest(expected_values(r))[:8], 16) for r in ROWS))

    def test_null_numeric_hashes_as_the_sentinel(self):
        got = self.conn.execute("SELECT %s FROM t WHERE rowid = 2" % self.side.row_text()).fetchone()[0]
        self.assertEqual(got, "\\\\|~|~|~")
        self.assertEqual(rf.normalise(rf.fixed(None, 2)), rf.SENTINEL)


class Folds(unittest.TestCase):
    """The folds the lib's contract makes, and the collisions its escaping prevents."""

    def digests(self, rows):
        names = ("a", "b")
        tmp, conn = table(rows, names)
        try:
            side = sqlite_side([{"name": n, "type": "string"} for n in names])
            return [h for (h,) in conn.execute("SELECT %s FROM t ORDER BY rowid" % side.row_hash())]
        finally:
            conn.close()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_pipe_inside_value_no_longer_collides(self):
        a, b = self.digests([("a|b", "c"), ("a", "b|c")])
        self.assertNotEqual(a, b)
        self.assertEqual([a, b], [rf.row_digest(["a|b", "c"]), rf.row_digest(["a", "b|c"])])

    def test_tilde_is_not_null_but_empty_is(self):
        tilde, null, empty = self.digests([("~", "x"), (None, "x"), ("", "x")])
        self.assertNotEqual(tilde, null)
        self.assertEqual(null, empty)
        self.assertEqual(null, rf.row_digest([None, "x"]))

    def test_backslash_cannot_move_a_boundary(self):
        a, b = self.digests([("a\\", "|b"), ("a\\|", "b")])
        self.assertNotEqual(a, b)

    def test_contract_folds_hold(self):
        one_int, one_text, true_text = self.digests([(1, "x"), ("1", "x"), ("true", "x")])
        self.assertEqual(one_int, one_text)
        self.assertEqual(one_int, rf.row_digest([1, "x"]))
        self.assertEqual(true_text, rf.row_digest([True, "x"]))


class KnownDivergence(unittest.TestCase):
    def test_sqlite_rounds_an_exact_tie_away_from_zero_where_fixed_rounds_to_even(self):
        # Documented in the README: only a value with more decimals than `scale` is rounded.
        tmp, conn = table([(None, None, 0.125, None)])
        try:
            got = conn.execute("SELECT %s FROM t" % sqlite_side().value(COLUMNS[2])).fetchone()[0]
        finally:
            conn.close()
            shutil.rmtree(tmp, ignore_errors=True)
        self.assertEqual((got, rf.fixed(0.125, 2), rf.fixed(Decimal("0.125"), 2)), ("0.13", "0.12", "0.12"))


# The field SQL for a string column "s", per vendor dialect. SQLite cannot run these, so the text
# is pinned: the REPLACE order is the lib's (backslash, then tilde, then pipe), and the backslash is
# written as a character code so no engine's string-literal escaping can change it.
PINNED = {
    "postgres": "COALESCE(NULLIF(REPLACE(REPLACE(REPLACE(TRIM(CAST(\"s\" AS TEXT)), CHR(92), CHR(92) || CHR(92)), "
                "'~', CHR(92) || '~'), '|', CHR(92) || '|'), ''), '~')",
    "redshift": "COALESCE(NULLIF(REPLACE(REPLACE(REPLACE(TRIM(CAST(\"s\" AS VARCHAR(65535))), CHR(92), "
                "CHR(92) || CHR(92)), '~', CHR(92) || '~'), '|', CHR(92) || '|'), ''), '~')",
    "snowflake": "COALESCE(NULLIF(REPLACE(REPLACE(REPLACE(TRIM(CAST(\"s\" AS VARCHAR)), CHR(92), CHR(92) || CHR(92)), "
                 "'~', CHR(92) || '~'), '|', CHR(92) || '|'), ''), '~')",
    "databricks": "COALESCE(NULLIF(REPLACE(REPLACE(REPLACE(TRIM(CAST(`s` AS STRING)), CHR(92), CHR(92) || CHR(92)), "
                  "'~', CHR(92) || '~'), '|', CHR(92) || '|'), ''), '~')",
    "oracle": "COALESCE(NULLIF(REPLACE(REPLACE(REPLACE(TRIM(TO_CHAR(\"s\")), CHR(92), CHR(92) || CHR(92)), "
              "'~', CHR(92) || '~'), '|', CHR(92) || '|'), ''), '~')",
    "sqlserver": "COALESCE(NULLIF(REPLACE(REPLACE(REPLACE(LTRIM(RTRIM(CAST(\"s\" AS NVARCHAR(4000)))), CHAR(92), "
                 "CONCAT(CHAR(92), CHAR(92))), '~', CONCAT(CHAR(92), '~')), '|', CONCAT(CHAR(92), '|')), ''), '~')",
}


class VendorDialects(unittest.TestCase):
    def side(self, dialect):
        cfg = {"source": {"table": "t"}, "target": {"table": "t"}, "key": ["s"],
               "columns": [{"name": "s", "type": "string"}, {"name": "n", "type": "decimal", "scale": 0}],
               "bucket": {"by": "hash", "buckets": 4}}
        return recon.Side(cfg, cfg["source"], recon.load_dialect(dialect))

    def test_field_sql_is_pinned_for_every_vendor_dialect(self):
        self.assertEqual(set(PINNED), set(json.loads((ROOT / "module.json").read_text())["vendors"]) - {"sqlite"})
        for dialect, want in PINNED.items():
            self.assertEqual(self.side(dialect).field({"name": "s", "type": "string"}), want, dialect)

    def test_fields_join_with_the_lib_separator(self):
        self.assertIn(" || '|' || ", self.side("postgres").row_text())
        self.assertIn(", '|', ", self.side("sqlserver").row_text())

    def test_scale_zero_decimal_has_no_trailing_point(self):
        # fixed(5, 0) is "5", not "5."
        for dialect in ("oracle", "snowflake"):
            self.assertNotIn("0.'", self.side(dialect).value({"name": "n", "type": "decimal", "scale": 0}), dialect)


class DialectRefusal(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.saved = recon.HERE
        recon.HERE = self.tmp

    def tearDown(self):
        recon.HERE = self.saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def dialect(self, body):
        (self.tmp / "custom").mkdir()
        (self.tmp / "custom" / "dialect.json").write_text(json.dumps(body), encoding="utf-8")

    def test_dialect_without_a_backslash_cannot_express_the_rule(self):
        self.dialect({"quote": "\"", "concat": "op"})
        with self.assertRaises(SystemExit) as cm:
            recon.load_dialect("custom")
        self.assertIn("\"backslash\"", str(cm.exception))

    def test_old_null_key_is_a_hard_break(self):
        self.dialect({"quote": "\"", "concat": "op", "backslash": "CHR(92)", "null": "COALESCE({expr}, '')"})
        with self.assertRaises(SystemExit) as cm:
            recon.load_dialect("custom")
        self.assertIn("\"null\"", str(cm.exception))
        self.assertIn("\"backslash\"", str(cm.exception))

    def test_refusal_exits_2(self):
        self.dialect({"quote": "\"", "concat": "op"})
        cfg = {"dialect": "custom", "source": {"table": "t"}, "target": {"table": "t"}, "key": ["s"],
               "columns": [{"name": "s"}], "bucket": {"by": "hash", "buckets": 4}}
        path = self.tmp / "c.json"
        path.write_text(json.dumps(cfg), encoding="utf-8")
        with redirect_stderr(io.StringIO()) as err:
            code = recon.main(["compile", "--config", str(path), "--out", str(self.tmp / "out")])
        self.assertEqual(code, 2)
        self.assertIn("cannot express the rows text rule", err.getvalue())


class DrillKeys(unittest.TestCase):
    def test_composite_keys_with_a_pipe_stay_distinct(self):
        cfg = {"key": ["a", "b"], "columns": [{"name": "a"}, {"name": "b"}, {"name": "v"}]}
        src = [{"c0": "a|b", "c1": "c", "c2": "1"}, {"c0": "a", "c1": "b|c", "c2": "1"}]
        diffs = recon.compare_rows(src, list(src), cfg)
        self.assertEqual(diffs, [])

    def test_drill_key_is_the_lib_text(self):
        cfg = {"key": ["a", "b"], "columns": [{"name": "a"}, {"name": "b"}]}
        diffs = recon.compare_rows([{"c0": "a|b", "c1": ""}], [], cfg)
        self.assertEqual(diffs, [{"kind": "key_only_in_reference", "key": "a\\|b|~"}])


if __name__ == "__main__":
    unittest.main()
