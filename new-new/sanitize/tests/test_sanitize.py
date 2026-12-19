"""Offline, deterministic tests for sanitize.py and its sql/ dialects."""
import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import sanitize as S  # noqa: E402
from sql import get_dialect  # noqa: E402

KEY = "unit-test-key-0123456789abcdef"


def read_csv(path):
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def clean(value, rules, column="c", cfg=None):
    cfg = dict(cfg or {})
    cfg.setdefault("columns", {})[column] = rules
    counts = S.defaultdict(lambda: S.defaultdict(S.Counter))
    row, rejects, flags = S.clean_row({column: value}, S.Ruleset(cfg), counts)
    return row[column], rejects, flags


class Transforms(unittest.TestCase):
    def test_trim_collapse_and_nbsp(self):
        self.assertEqual(clean("  a \u00a0  b\t c  ", [])[0], "a b c")

    def test_zero_width_and_control_removed(self):
        self.assertEqual(clean("\u200bab\u200dc\ufeff\x07", [])[0], "abc")

    def test_nfc(self):
        self.assertEqual(clean("Cafe\u0301", [])[0], "Caf\u00e9")

    def test_mojibake_repaired(self):
        self.assertEqual(S.fix_mojibake("CafÃ©"), "Café")
        self.assertEqual(S.fix_mojibake("donâ€™t"), "don\u2019t")

    def test_double_mojibake_repaired(self):
        once = "Café".encode("utf-8").decode("cp1252")
        twice = once.encode("utf-8").decode("cp1252")
        self.assertEqual(S.fix_mojibake(twice), "Café")

    def test_real_text_not_repaired(self):
        for text in ("Café", "naïve façade", "plain ascii", "Ã alone"):
            self.assertEqual(S.fix_mojibake(text), text)

    def test_null_tokens(self):
        for tok in ("N/A", "null", " - ", "", "NONE"):
            self.assertEqual(clean(tok, [])[0], "")

    def test_custom_null_output(self):
        self.assertEqual(clean("n/a", [], cfg={"null_output": "\\N"})[0], "\\N")

    def test_case(self):
        self.assertEqual(clean("us", [{"rule": "case", "mode": "upper"}])[0], "US")
        self.assertEqual(clean("ANNE marie", [{"rule": "case", "mode": "title"}])[0], "Anne Marie")


class Dates(unittest.TestCase):
    FMTS = ["%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y"]

    def test_iso_passthrough(self):
        self.assertEqual(clean("2026-01-15", [{"rule": "date", "formats": self.FMTS}])[0], "2026-01-15")

    def test_unambiguous_day_first(self):
        self.assertEqual(clean("13/02/2026", [{"rule": "date", "formats": self.FMTS}])[0], "2026-02-13")

    def test_ambiguous_is_flagged_not_guessed(self):
        v, rejects, flags = clean("01/02/2026", [{"rule": "date", "formats": self.FMTS}])
        self.assertEqual(v, "01/02/2026")
        self.assertEqual(rejects, [])
        self.assertEqual(flags[0][0], "date")

    def test_same_day_both_ways_is_not_ambiguous(self):
        self.assertEqual(clean("03/03/2026", [{"rule": "date", "formats": self.FMTS}])[0], "2026-03-03")

    def test_declared_format_resolves(self):
        v, rejects, flags = clean("01/02/2026", [{"rule": "date", "formats": ["%m/%d/%Y"]}])
        self.assertEqual((v, rejects, flags), ("2026-01-02", [], []))

    def test_ambiguous_can_reject(self):
        _, rejects, flags = clean("01/02/2026", [{"rule": "date", "formats": self.FMTS,
                                                  "on_ambiguous": "reject"}])
        self.assertEqual(len(rejects), 1)
        self.assertEqual(flags, [])

    def test_bad_date_rejected(self):
        _, rejects, _ = clean("2026-02-30", [{"rule": "date", "formats": self.FMTS}])
        self.assertEqual(rejects[0][0], "date")

    def test_datetime(self):
        self.assertEqual(clean("2026-01-15 08:30", [{"rule": "date", "formats": ["%Y-%m-%d %H:%M"]}])[0],
                         "2026-01-15T08:30:00")


class Numbers(unittest.TestCase):
    def n(self, v, **rule):
        return S.parse_number(v, rule)

    def test_shapes(self):
        self.assertEqual(self.n("1,234.50"), "1234.50")
        self.assertEqual(self.n("(1,234)"), "-1234")
        self.assertEqual(self.n("$1,234.5"), "1234.5")
        self.assertEqual(self.n("-€12"), "-12")
        self.assertEqual(self.n("USD 99"), "99")
        self.assertEqual(self.n("1234-"), "-1234")
        self.assertEqual(self.n("12.5%"), "0.125")
        self.assertEqual(self.n("12.5%", percent="number"), "12.5")
        self.assertEqual(self.n("1.234,56", thousands=".", decimal=","), "1234.56")

    def test_not_numbers(self):
        for v in ("1,23,4", "abc", "1.2.3", "", "12e5x"):
            self.assertIsNone(self.n(v), v)

    def test_number_on_key_column_is_config_error(self):
        with self.assertRaises(S.ConfigError):
            S.Ruleset({"key_columns": ["id"], "columns": {"id": [{"rule": "number"}]}})


class Validation(unittest.TestCase):
    def test_boolean(self):
        self.assertEqual(clean("Yes", [{"rule": "boolean"}])[0], "true")
        self.assertEqual(clean("N", [{"rule": "boolean", "output": ["Y", "N"]}])[0], "N")
        self.assertEqual(len(clean("maybe", [{"rule": "boolean"}])[1]), 1)

    def test_key_preserves_and_pads(self):
        self.assertEqual(clean("00123", [], column="id", cfg={"key_columns": ["id"]})[0], "00123")
        self.assertEqual(clean("123", [{"rule": "key", "width": 6}])[0], "000123")

    def test_key_numeric_coercion_caught(self):
        self.assertEqual(len(clean("123.0", [{"rule": "key"}])[1]), 1)
        self.assertEqual(len(clean("1.23E+5", [{"rule": "key"}])[1]), 1)

    def test_max_length_and_truncate(self):
        self.assertEqual(len(clean("abcdef", [{"rule": "max_length", "max": 3}])[1]), 1)
        self.assertEqual(clean("abcdef", [{"rule": "max_length", "max": 3, "on_fail": "truncate"}])[0], "abc")

    def test_regex_and_on_fail_modes(self):
        rule = {"rule": "regex", "pattern": "[A-Z]{2}"}
        self.assertEqual(clean("US", [rule])[1], [])
        self.assertEqual(len(clean("USA", [rule])[1]), 1)
        self.assertEqual(clean("USA", [dict(rule, on_fail="null")])[0], "")
        self.assertEqual(len(clean("USA", [dict(rule, on_fail="flag")])[2]), 1)

    def test_required(self):
        self.assertEqual(len(clean("N/A", [{"rule": "required"}])[1]), 1)

    def test_bad_config(self):
        for cfg in ({"columns": {"a": [{"rule": "nope"}]}},
                    {"columns": {"a": [{"rule": "date"}]}},
                    {"columns": {"a": [{"rule": "regex", "pattern": "("}]}},
                    {"columns": {"a": [{"rule": "trim", "on_fail": "explode"}]}}):
            with self.assertRaises(S.ConfigError):
                S.Ruleset(cfg)


class Encoding(unittest.TestCase):
    def test_detection(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.csv"
            for data, enc in ((b"\xef\xbb\xbfa\n\xc3\xa9\n", "utf-8-sig"), (b"a\n\xc3\xa9\n", "utf-8"),
                              (b"a\n\xe9\x81\n", "cp1252"), ("a\né\n".encode("utf-16"), "utf-16")):
                p.write_bytes(data)
                text, got = S.read_text(p)
                self.assertEqual(got, enc)
                self.assertIn("a", text)


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.rules = self.d / "rules.json"
        self.rules.write_text(json.dumps({
            "key_env": "SANITIZE_TEST_KEY",
            "key_columns": ["account_id"],
            "columns": {
                "account_id": [{"rule": "required"}],
                "order_date": [{"rule": "date", "formats": ["%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y"]}],
                "amount": [{"rule": "number"}],
                "email": [{"rule": "regex", "pattern": r"[^@\s]+@[^@\s]+\.[a-z]{2,}"}],
            }}), encoding="utf-8")
        self.inp = self.d / "in.csv"
        rows = [["account_id", "order_date", "amount", "email"],
                ["00123", "2026-01-15", "$1,234.50", "a.person@example.com"],
                ["00456", "01/02/2026", "(10)", "b.person@example.com"],
                ["00789", "2026-01-16", "12", "not-an-email"],
                ["N/A", "2026-01-17", "5", "c.person@example.com"]]
        with open(self.inp, "w", encoding="cp1252", newline="") as fh:
            csv.writer(fh).writerows(rows)
        self.classes = self.d / "column_classes.csv"
        self.classes.write_text("object,column,data_classes,severity,matched_on,gated,gate,finding,definition\n"
                                "s.t,email,person_identifier,high,name:email,false,,unmasked,\n", encoding="utf-8")
        os.environ["SANITIZE_TEST_KEY"] = KEY

    def tearDown(self):
        os.environ.pop("SANITIZE_TEST_KEY", None)
        self.tmp.cleanup()

    def run_cli(self, *extra):
        return S.main(["run", "--input", str(self.inp), "--rules", str(self.rules),
                       "--out", str(self.d / "out.csv"), "--classes", str(self.classes), *extra])

    def test_full_run(self):
        self.assertEqual(self.run_cli("--max-reject-rate", "0.6"), 0)
        out = read_csv(self.d / "out.csv")
        self.assertEqual([r["account_id"] for r in out], ["00123", "00456"])
        self.assertEqual(out[0]["amount"], "1234.50")
        self.assertEqual(out[1]["amount"], "-10")
        self.assertEqual(out[1]["order_date"], "01/02/2026")       # ambiguous: left, flagged
        q = read_csv(self.d / "quarantine.csv")
        self.assertEqual({(r["rule"], r["column"]) for r in q}, {("regex", "email"), ("required", "account_id")})
        email_row = [r for r in q if r["column"] == "email"][0]
        self.assertEqual(email_row["value"], "")                      # classified -> never the raw value
        self.assertNotIn("not-an-email", (self.d / "quarantine.csv").read_text(encoding="utf-8"))
        self.assertEqual(len(email_row["value_hash"]), 16)
        flags = read_csv(self.d / "flags.csv")
        self.assertEqual(flags[0]["reason"].split(";")[0][:9], "day/month")
        audit = json.loads((self.d / "sanitize_audit.json").read_text(encoding="utf-8"))
        self.assertEqual(audit["input"]["encoding"], "utf-8")
        self.assertEqual(audit["rows_rejected"], 2)
        self.assertEqual(audit["counts"]["email"]["regex"]["rejected"], 1)
        self.assertEqual(audit["output"]["sha256"], S.sha256_file(self.d / "out.csv"))
        self.assertIn("hmac", audit["value_hash"])
        self.assertNotIn(KEY, json.dumps(audit))

    def test_reject_rate_breach_exits_1(self):
        self.assertEqual(self.run_cli("--max-reject-rate", "0.1"), 1)

    def test_missing_key_fails_closed(self):
        os.environ.pop("SANITIZE_TEST_KEY")
        self.assertEqual(self.run_cli(), 2)
        self.assertFalse((self.d / "out.csv").exists())

    def test_rules_for_unknown_column_exit_2(self):
        cfg = json.loads(self.rules.read_text(encoding="utf-8"))
        cfg["columns"]["ghost"] = [{"rule": "trim"}]
        self.rules.write_text(json.dumps(cfg), encoding="utf-8")
        self.assertEqual(self.run_cli(), 2)

    def test_cli_subprocess(self):
        env = dict(os.environ)
        r = subprocess.run([sys.executable, str(HERE / "sanitize.py"), "run", "--input", str(self.inp),
                            "--rules", str(self.rules), "--out", str(self.d / "o2.csv")],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)


class SqlDialects(unittest.TestCase):
    CFG = {"columns": {"d": [{"rule": "date", "formats": ["%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y"]}],
                       "n": [{"rule": "number"}],
                       "k": [{"rule": "key", "width": 6}]}}

    def sql(self, dialect, cols=("t", "d", "n", "k")):
        return get_dialect(dialect).select_sql("raw.src", list(cols), S.Ruleset(json.loads(json.dumps(self.CFG))))

    def test_postgres(self):
        s = self.sql("postgres")
        self.assertIn("TRIM(REGEXP_REPLACE(t, '\\s+', ' ', 'g')) AS t", s)
        self.assertIn("CASE WHEN UPPER(TRIM(t)) IN ('', '#N/A', '-', 'N/A', 'NA', 'NIL', 'NONE', 'NULL') THEN NULL ELSE t END AS t", s)
        self.assertIn("sanitize_try_date(d, 'YYYY-MM-DD')", s)
        self.assertIn("sanitize_try_date(d, 'DD/MM/YYYY')", s)
        self.assertIn("sanitize_try_date(d, 'MM/DD/YYYY')", s)
        self.assertIn("(d ~ '^(?:[0-9]{1,2}[/][0-9]{1,2}[/][0-9]{4})$')", s)
        self.assertIn("'date:d:ambiguous'", s)
        self.assertIn("CREATE OR REPLACE FUNCTION sanitize_try_date", s)
        self.assertIn("EXCEPTION WHEN others THEN", s)
        self.assertIn("NORMALIZE(t, NFC)", s)
        self.assertIn("LPAD(k, 6, '0')", s)
        self.assertIn("NOT APPLIED in-warehouse: mojibake", s)
        self.assertIn("AS _sanitize_reject", s)
        self.assertIn("FROM raw.src", s)

    def test_snowflake(self):
        s = self.sql("snowflake")
        self.assertIn("TRIM(REGEXP_REPLACE(t, '\\\\s+', ' ', 1, 0, 'c')) AS t", s)
        self.assertIn("CASE WHEN UPPER(TRIM(t)) IN (''", s)
        self.assertIn("TRY_TO_DATE(d, 'DD/MM/YYYY')", s)
        self.assertIn("TRY_TO_DECIMAL(", s)
        self.assertIn("ARRAY_CONSTRUCT_COMPACT(", s)
        self.assertIn("TRANSLATE(t, CHR(1) || CHR(2)", s)
        self.assertIn("nfc (snowflake has no NORMALIZE", s)

    def test_databricks(self):
        s = self.sql("databricks")
        self.assertIn("TRIM(REGEXP_REPLACE(`t`, '\\\\s+', ' ')) AS `t`", s)
        self.assertIn("CASE WHEN UPPER(TRIM(`t`)) IN (''", s)
        self.assertIn("TRY_TO_TIMESTAMP(`d`, 'd/M/yyyy')", s)
        self.assertIn("TRY_CAST(", s)
        self.assertIn("CAST(`t` AS STRING)", s)

    def test_databricks_quote_escaping(self):
        d = get_dialect("databricks")
        self.assertEqual(d.lit("it's"), "'it\\'s'")
        self.assertEqual(get_dialect("postgres").lit("it's"), "'it''s'")

    def test_size_stays_linear(self):
        cols = [f"c{i}" for i in range(30)]
        s = get_dialect("postgres").select_sql("raw.src", cols, S.Ruleset({"columns": {}}))
        self.assertLess(len(s), 40000)

    def test_identifier_injection_refused(self):
        with self.assertRaises(ValueError):
            self.sql("postgres", cols=("t; DROP TABLE x",))
        with self.assertRaises(ValueError):
            get_dialect("postgres").select_sql("raw.src; --", ["t"], S.Ruleset({"columns": {}}))

    def test_sql_cli(self):
        with tempfile.TemporaryDirectory() as d:
            rules = Path(d) / "r.json"
            rules.write_text(json.dumps(self.CFG), encoding="utf-8")
            out = Path(d) / "o.sql"
            self.assertEqual(S.main(["sql", "--rules", str(rules), "--dialect", "snowflake",
                                     "--table", "raw.src", "--columns", "d,n", "--out", str(out)]), 0)
            self.assertIn("TRY_TO_DATE", out.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
