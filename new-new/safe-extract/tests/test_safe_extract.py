"""Offline tests for safe_extract.py. Fake data only."""
import contextlib
import csv
import hashlib
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import safe_extract as se  # noqa: E402

KEY_ENV = "SAFE_EXTRACT_TEST_KEY"

ROWS = [
    # region, category, member_count, avg_amount, contact_email, member_ref
    ["East", "A", "3", "10.5", "a@example.com", "M-000101"],
    ["East", "B", "40", "11.0", "b@example.com", "M-000102"],
    ["East", "C", "50", "12.0", "c@example.com", "M-000103"],
    ["East", "Total", "93", "11.6", "", ""],
    ["West", "A", "20", "9.0", "d@example.com", "M-000104"],
    ["West", "B", "30", "9.5", "e@example.com", "M-000105"],
    ["West", "C", "25", "8.0", "f@example.com", "M-000106"],
    ["West", "Total", "75", "8.8", "", ""],
    ["Total", "A", "23", "9.2", "", ""],
    ["Total", "B", "70", "10.1", "", ""],
    ["Total", "C", "75", "10.2", "", ""],
    ["Total", "Total", "168", "10.3", "", ""],
]
HEADER = ["region", "category", "member_count", "avg_amount", "contact_email", "member_ref"]


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = se.main(argv)
    return code, out.getvalue() + err.getvalue()


def read(path):
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def hidden_once(rows, k_marker="<11"):
    """Every total relationship must hide 0 or >= 2 cells, else subtraction recovers one."""
    bad = []
    grid = {(r["region"], r["category"]): r["member_count"] for r in rows}
    regions = sorted({r for r, _ in grid})
    cats = sorted({c for _, c in grid})
    for reg in regions:
        cells = [grid[(reg, c)] for c in cats if (reg, c) in grid]
        if sum(v == k_marker for v in cells) == 1:
            bad.append(("row", reg))
    for cat in cats:
        cells = [grid[(r, cat)] for r in regions if (r, cat) in grid]
        if sum(v == k_marker for v in cells) == 1:
            bad.append(("col", cat))
    return bad


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.input = self.d / "result.csv"
        self.write_input(ROWS)
        self.cfg = json.loads((HERE / "safe-extract.example.json").read_text(encoding="utf-8"))
        self.cfg["key_env"] = KEY_ENV
        self.cfg.pop("classes_object")
        self.cfg_path = self.d / "safe-extract.json"
        self.save()
        self.out = self.d / "share.csv"
        os.environ[KEY_ENV] = "unit-test-key-not-a-secret-0123"

    def tearDown(self):
        os.environ.pop(KEY_ENV, None)
        self.tmp.cleanup()

    def write_input(self, rows, header=HEADER):
        with open(self.input, "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(header)
            w.writerows(rows)

    def save(self):
        self.cfg_path.write_text(json.dumps(self.cfg), encoding="utf-8")

    def args(self, *extra):
        return ["--config", str(self.cfg_path), "--input", str(self.input), "--out", str(self.out),
                "--by", "data-owner", *extra]


class PassTests(Base):
    def test_clean_run_writes_masked_suppressed_extract_and_manifest(self):
        q = self.d / "q.sql"
        q.write_text("SELECT region, category, member_count FROM v WHERE x = 1", encoding="utf-8")
        code, text = run(self.args("--query", str(q)))
        self.assertEqual(code, 0, text)
        rows = read(self.out)
        east_a = rows[0]
        self.assertEqual(east_a["member_count"], "<11")
        self.assertTrue(east_a["contact_email"].startswith("PERSON_IDENTIFIER_"))
        self.assertEqual(east_a["member_ref"], "****0101")
        self.assertEqual(east_a["avg_amount"], "", "group of 3 < min_group_size 5")
        self.assertEqual(rows[1]["avg_amount"], "11.0")
        self.assertEqual(hidden_once(rows), [])
        m = json.loads((self.d / "share.csv.manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(m["file_sha256"], hashlib.sha256(self.out.read_bytes()).hexdigest())
        self.assertEqual(m["query_sha256"], hashlib.sha256(q.read_bytes()).hexdigest())
        self.assertEqual(m["row_count"], 12)
        self.assertEqual(m["who"], "data-owner")
        self.assertEqual(m["classes"], {"contact_email": ["person_identifier"]})
        self.assertGreaterEqual(m["counts"]["suppressed_complementary"], 1)
        self.assertNotIn(os.environ[KEY_ENV], json.dumps(m))
        self.assertNotIn("a@example.com", self.out.read_text(encoding="utf-8"))

    def test_trim_pass(self):
        rows = [list(r) for r in ROWS]
        rows[1][0] = "  East\u200b "
        rows[1][1] = "B\x07"
        self.write_input(rows)
        code, text = run(self.args())
        self.assertEqual(code, 0, text)
        out = read(self.out)
        self.assertEqual((out[1]["region"], out[1]["category"]), ("East", "B"))

    def test_drop_column_need_not_be_allowlisted(self):
        self.write_input([r + ["internal"] for r in ROWS], HEADER + ["internal_note"])
        code, text = run(self.args())
        self.assertEqual(code, 0, text)
        self.assertNotIn("internal_note", read(self.out)[0])

    def test_sqlite_query(self):
        db = self.d / "data.sqlite"
        con = sqlite3.connect(db)
        con.execute(f"CREATE TABLE v ({', '.join(HEADER)})")
        con.executemany(f"INSERT INTO v VALUES ({', '.join('?' * len(HEADER))})", ROWS)
        con.commit()
        con.close()
        q = self.d / "q.sql"
        q.write_text(f"SELECT {', '.join(HEADER)} FROM v", encoding="utf-8")
        code, text = run(["--config", str(self.cfg_path), "--db", str(db), "--query", str(q),
                          "--out", str(self.out)])
        self.assertEqual(code, 0, text)
        self.assertEqual(len(read(self.out)), 12)


class SuppressionTests(unittest.TestCase):
    def test_complementary_one_dimension(self):
        header = ["g", "label", "n"]
        rows = [["X", "a", "3"], ["X", "b", "40"], ["X", "c", "50"], ["X", "Total", "93"]]
        hidden, _ = se.suppress(header, rows, {"k": 11, "count_columns": ["n"],
                                               "group_totals": {"group_by": ["g"], "label_column": "label"}})
        self.assertEqual(hidden[(0, "n")], "primary")
        self.assertEqual(hidden[(1, "n")], "complementary", "smallest shown detail is hidden too")
        self.assertNotIn((3, "n"), hidden)

    def test_single_detail_hides_total(self):
        header = ["g", "label", "n"]
        rows = [["X", "a", "4"], ["X", "Total", "4"]]
        hidden, _ = se.suppress(header, rows, {"k": 11, "count_columns": ["n"],
                                               "group_totals": {"group_by": ["g"], "label_column": "label"}})
        self.assertIn((1, "n"), hidden)

    def test_row_totals(self):
        header = ["n_a", "n_b", "n_c", "n_total"]
        rows = [["5", "30", "40", "75"], ["20", "30", "40", "90"]]
        hidden, _ = se.suppress(header, rows, {"k": 11, "count_columns": header,
                                               "row_totals": {"total_column": "n_total",
                                                              "parts": ["n_a", "n_b", "n_c"]}})
        self.assertEqual(set(hidden), {(0, "n_a"), (0, "n_b")})

    def test_zero_not_suppressed_by_default(self):
        hidden, _ = se.suppress(["n"], [["0"], ["2"]], {"k": 5, "count_columns": ["n"]})
        self.assertEqual(set(hidden), {(1, "n")})
        hidden, _ = se.suppress(["n"], [["0"]], {"k": 5, "count_columns": ["n"], "suppress_zero": True})
        self.assertEqual(set(hidden), {(0, "n")})

    def test_non_numeric_count_is_bad_input(self):
        with self.assertRaises(se.ConfigError):
            se.suppress(["n"], [["many"]], {"k": 5, "count_columns": ["n"]})


class RefusalTests(Base):
    def assertRefused(self, code, text, phrase):
        self.assertEqual(code, 1, text)
        self.assertIn(phrase, text)
        self.assertFalse(self.out.exists())
        self.assertFalse((self.d / "share.csv.manifest.json").exists())

    def test_column_outside_allowlist(self):
        self.write_input([r + ["x"] for r in ROWS], HEADER + ["secret_col"])
        code, text = run(self.args())
        self.assertRefused(code, text, "column secret_col is not allowed")

    def test_classified_without_action(self):
        classes = self.d / "column_classes.csv"
        classes.write_text("object,column,data_classes\nc.s.v,member_ref,person_identifier\n"
                           "c.s.v,region,person_attribute\n", encoding="utf-8")
        code, text = run(self.args("--classes", str(classes)))
        self.assertRefused(code, text, "column region (person_attribute) has no drop/mask action")

    def test_row_cap(self):
        self.cfg["max_rows"] = 5
        self.save()
        code, text = run(self.args())
        self.assertRefused(code, text, "exceeds max_rows 5")

    def test_min_group_size_fail_mode(self):
        self.cfg["min_group_size"]["action"] = "fail"
        self.save()
        code, text = run(self.args())
        self.assertRefused(code, text, "group(s) smaller than 5")

    def test_failure_leaves_previous_output_untouched(self):
        self.out.write_text("previous", encoding="utf-8")
        self.cfg["max_rows"] = 1
        self.save()
        code, _ = run(self.args())
        self.assertEqual(code, 1)
        self.assertEqual(self.out.read_text(encoding="utf-8"), "previous")

    def test_missing_key_fails_closed(self):
        os.environ.pop(KEY_ENV)
        code, text = run(self.args())
        self.assertEqual(code, 2)
        self.assertIn(KEY_ENV, text)
        self.assertFalse(self.out.exists())

    def test_no_allowlist_is_bad_config(self):
        del self.cfg["allowed_columns"]
        self.save()
        self.assertEqual(run(self.args())[0], 2)

    def test_unknown_action_is_bad_config(self):
        self.cfg["column_actions"]["member_ref"] = "scramble"
        self.save()
        self.assertEqual(run(self.args())[0], 2)


class RegistryTests(Base):
    def registry(self, status="certified", runnable=True):
        reg = {"reports": [{"id": "RPT-900", "status": status, "runnable": runnable,
                            "blocked_reason": "awaiting sign-off",
                            "columns": [{"name": c, "type": "STRING"} for c in HEADER]}]}
        p = self.d / "reports.json"
        p.write_text(json.dumps(reg), encoding="utf-8")
        return p

    def test_registry_allowlist(self):
        del self.cfg["allowed_columns"]
        self.save()
        code, text = run(self.args("--registry", str(self.registry()), "--report", "RPT-900"))
        self.assertEqual(code, 0, text)
        m = json.loads((self.d / "share.csv.manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(m["allowlist"]["report"], "RPT-900")

    def test_registry_rejects_unlisted_column(self):
        self.write_input([r + ["x"] for r in ROWS], HEADER + ["extra"])
        code, text = run(self.args("--registry", str(self.registry()), "--report", "RPT-900"))
        self.assertEqual(code, 1)
        self.assertIn("column extra is not allowed", text)

    def test_blocked_report_refused(self):
        code, text = run(self.args("--registry", str(self.registry("blocked", False)), "--report", "RPT-900"))
        self.assertEqual(code, 1)
        self.assertIn("awaiting sign-off", text)
        self.assertFalse(self.out.exists())

    def test_unknown_report_is_bad_input(self):
        self.assertEqual(run(self.args("--registry", str(self.registry()), "--report", "RPT-404"))[0], 2)


if __name__ == "__main__":
    unittest.main()
