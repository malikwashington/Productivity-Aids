import csv
import io
import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
import recon  # noqa: E402

SRC_ROWS = [
    (1, "Ann", 5.0, "2026-01-01 10:00:00"),
    (2, "Bob", 7.25, "2026-01-01 11:00:00"),
    (3, "Cy", 1.1, "2026-01-02 09:00:00"),
    (4, "Di", 2.0, "2026-01-03 09:00:00"),
    (5, "Ed", 3.0, "2026-01-03 10:00:00"),
]
# target: cosmetic differences only on day 1, value change on day 2, missing + extra row on day 3
TGT_ROWS = [
    (1, "Ann  ", 5.00, "2026-01-01T10:00:00"),
    (2, " Bob", 7.250, "2026-01-01 11:00:00"),
    (3, "Cy", 1.2, "2026-01-02 09:00:00"),
    (4, "Di", 2.0, "2026-01-03 09:00:00"),
    (6, "Fay", 3.0, "2026-01-03 10:00:00"),
]


def db(path, rows, amount_col):
    conn = sqlite3.connect(str(path))
    conn.execute(f"CREATE TABLE orders (order_id INTEGER, customer_name TEXT, {amount_col} REAL, ordered_at TEXT)")
    conn.executemany("INSERT INTO orders VALUES (?,?,?,?)", rows)
    conn.commit()
    conn.close()


def quiet(*args):
    buf = io.StringIO()
    with redirect_stdout(buf), redirect_stderr(buf):
        code = recon.main(list(args))
    return code, buf.getvalue()


class ReconTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        db(self.tmp / "src.db", SRC_ROWS, "amount")
        db(self.tmp / "tgt.db", TGT_ROWS, "order_amount")
        self.cfg = {
            "source": {"table": "orders"},
            "target": {"table": "orders", "map": {"amount": "order_amount"}},
            "key": ["order_id"],
            "columns": [{"name": "order_id", "type": "int"}, {"name": "customer_name", "type": "string"},
                        {"name": "amount", "type": "decimal", "scale": 2}, {"name": "ordered_at", "type": "timestamp"}],
            "measures": ["amount"],
            "bucket": {"by": "date", "column": "ordered_at"},
        }

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_cfg(self, **over):
        cfg = dict(self.cfg, **over)
        path = self.tmp / "recon.json"
        path.write_text(json.dumps(cfg), encoding="utf-8")
        return path

    def run_recon(self, *extra, **over):
        out = self.tmp / "diffs.csv"
        code, text = quiet("run", "--config", str(self.write_cfg(**over)), "--source-sqlite", str(self.tmp / "src.db"),
                           "--target-sqlite", str(self.tmp / "tgt.db"), "--out", str(out), *extra)
        with out.open(encoding="utf-8-sig") as fh:
            rows = list(csv.DictReader(fh))
        return code, rows, text

    def test_header_matches_reference_compare(self):
        _, _, _ = self.run_recon()
        with (self.tmp / "diffs.csv").open(encoding="utf-8-sig") as fh:
            header = next(csv.reader(fh))
        # the seven documented columns in their order, then key_format last
        self.assertEqual(header, ["kind", "key", "column", "actual", "reference", "classification", "note", "key_format"])
        self.assertEqual(header, recon.FIELDS)

    def test_date_buckets_find_only_real_differences(self):
        code, rows, text = self.run_recon()
        self.assertEqual(code, 1, text)
        buckets = {r["key"] for r in rows if r["kind"].startswith("bucket_")}
        self.assertEqual(buckets, {"2026-01-02", "2026-01-03"}, text)        # day 1 is cosmetic only
        kinds = {(r["kind"], r["key"], r["column"]) for r in rows if not r["kind"].startswith("bucket_")}
        self.assertEqual(kinds, {("value", "3", "amount"), ("key_only_in_actual", "6", ""),
                                 ("key_only_in_reference", "5", "")})
        value = next(r for r in rows if r["kind"] == "value")
        self.assertEqual((value["actual"], value["reference"]), ("1.20", "1.10"))

    def test_hash_buckets(self):
        code, rows, _ = self.run_recon(bucket={"by": "hash", "buckets": 4})
        self.assertEqual(code, 1)
        detail = {(r["kind"], r["key"]) for r in rows if not r["kind"].startswith("bucket_")}
        self.assertEqual(detail, {("value", "3"), ("key_only_in_actual", "6"), ("key_only_in_reference", "5")})

    def test_identical_is_clean(self):
        db(self.tmp / "same.db", SRC_ROWS, "amount")
        out = self.tmp / "d.csv"
        cfg = dict(self.cfg)
        cfg["target"] = {"table": "orders"}
        p = self.tmp / "c.json"; p.write_text(json.dumps(cfg))
        code, _ = quiet("run", "--config", str(p), "--source-sqlite", str(self.tmp / "src.db"),
                        "--target-sqlite", str(self.tmp / "same.db"), "--out", str(out))
        self.assertEqual(code, 0)

    def test_row_content_change_caught_by_hash(self):
        rows = list(SRC_ROWS)
        rows[0] = (1, "Anne", 5.0, "2026-01-01 10:00:00")      # count and sum unchanged
        db(self.tmp / "h.db", rows, "amount")
        cfg = dict(self.cfg); cfg["target"] = {"table": "orders"}
        p = self.tmp / "c.json"; p.write_text(json.dumps(cfg))
        out = self.tmp / "d.csv"
        code, _ = quiet("run", "--config", str(p), "--source-sqlite", str(self.tmp / "src.db"),
                        "--target-sqlite", str(self.tmp / "h.db"), "--out", str(out))
        with out.open(encoding="utf-8-sig") as fh:
            got = {(r["kind"], r["column"]) for r in csv.DictReader(fh)}
        self.assertEqual(got, {("bucket_hash", ""), ("value", "customer_name")})
        self.assertEqual(code, 1)

    def test_classified_carry_forward(self):
        _, rows, _ = self.run_recon()
        for r in rows:
            r["classification"], r["note"] = "timing", "late load"
        prev = self.tmp / "prev.csv"
        with prev.open("w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=recon.FIELDS); w.writeheader(); w.writerows(rows)
        code, rows2, _ = self.run_recon("--classified", str(prev))
        self.assertEqual(code, 0)
        self.assertTrue(all(r["classification"] == "timing" for r in rows2))

    def _write_prev(self, rows, name="prev.csv"):
        prev = self.tmp / name
        with prev.open("w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=recon.FIELDS); w.writeheader(); w.writerows(rows)
        return prev

    def test_tag_does_not_survive_value_change(self):
        _, rows, _ = self.run_recon()
        for r in rows:
            r["classification"], r["note"] = "timing", "late load"
        prev = self._write_prev(rows)
        # the amount on key 3 changes again: the old tag must not cover the new value
        changed = [(3, "Cy", 1.3, "2026-01-02 09:00:00") if r[0] == 3 else r for r in TGT_ROWS]
        (self.tmp / "tgt.db").unlink()
        db(self.tmp / "tgt.db", changed, "order_amount")
        code, rows2, text = self.run_recon("--classified", str(prev))
        self.assertEqual(code, 1, text)
        value = next(r for r in rows2 if r["kind"] == "value")
        self.assertEqual(value["actual"], "1.30")
        self.assertEqual(value["classification"], "")
        self.assertIn("[INFO] 4 earlier classification(s) not carried over", text)

    def test_stale_tag_does_not_survive_a_value_change(self):
        # Regression test: this already held before the one-owner move (recon's copy already keyed on both values).
        prev = self._write_prev([
            {"kind": "value", "key": "3", "column": "amount", "actual": "1.2", "reference": "1.1",
             "classification": "timing", "note": "late load"}])
        tags = recon.read_classified(prev)
        self.assertIn(("value", "3", "amount", "1.2", "1.1"), tags)
        self.assertNotIn(("value", "3", "amount", "1.3", "1.1"), tags)
        diffs = [{"kind": "value", "key": "3", "column": "amount", "actual": "1.3", "reference": "1.1"}]
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
            recon.finish(diffs, self.tmp / "o.csv", prev, 1, 1, 1)
        self.assertEqual(diffs[0]["classification"], "")
        self.assertIn("1 earlier classification(s) not carried over", err.getvalue())

    def test_unknown_label_is_exit_2(self):
        prev = self._write_prev([
            {"kind": "value", "key": "3", "column": "amount", "actual": "1.2", "reference": "1.1",
             "classification": "bogus"}])
        # the reader raises the owner's input error, which exits 2; a bare SystemExit("...") exits 1
        with self.assertRaises(recon.InputError) as cm:
            recon.read_classified(prev)
        self.assertIn("line 2: 'bogus'", str(cm.exception))

    def test_read_classified_has_one_owner(self):
        self.assertIn("reference_compare.py", recon.read_classified.__code__.co_filename)

    def test_unknown_classification_is_error(self):
        _, rows, _ = self.run_recon()
        for r in rows:
            r["classification"] = "bogus"
        prev = self._write_prev(rows)
        code, _, text = self.run_recon("--classified", str(prev))
        self.assertEqual(code, 2)
        self.assertIn("unknown classification", text)

    def test_drill_cap(self):
        code, rows, _ = self.run_recon(drill_cap=1)
        self.assertIn("drill_capped", {r["kind"] for r in rows})

    def test_compile_all_dialects_offline(self):
        for d in ("sqlite", "postgres", "snowflake", "databricks", "redshift", "oracle", "sqlserver"):
            out = self.tmp / d
            code, text = quiet("compile", "--config", str(self.write_cfg(dialect=d)), "--out", str(out))
            self.assertEqual(code, 0, f"{d}: {text}")
            self.assertTrue((out / "source_buckets.sql").is_file())
            self.assertIn("<mismatched buckets>", (out / "target_drill_template.sql").read_text())
        self.assertIn("HASHBYTES", (self.tmp / "sqlserver" / "source_buckets.sql").read_text())
        self.assertIn("STANDARD_HASH", (self.tmp / "oracle" / "source_buckets.sql").read_text())

    def test_compile_with_hash_buckets(self):
        # M1: the drill template's placeholder was passed through int() for hash buckets (exit 2)
        out = self.tmp / "hash"
        code, text = quiet("compile", "--config", str(self.write_cfg(bucket={"by": "hash", "buckets": 4})),
                           "--out", str(out))
        self.assertEqual(code, 0, text)
        drill = (out / "source_drill_template.sql").read_text()
        self.assertIn("IN (<mismatched buckets>)", drill)
        self.assertNotIn("<bucket>", drill)

    def test_compare_offline_bucket_csvs(self):
        cfgp = self.write_cfg()
        sides = recon.make_sides(recon.load_config(cfgp))
        for name, dbname in (("source", "src.db"), ("target", "tgt.db")):
            conn = recon.sqlite_connect(self.tmp / dbname)
            rows = recon.query(conn, sides[name].buckets_sql(), sides[name].d)
            conn.close()
            with (self.tmp / f"{name}.csv").open("w", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
        code, text = quiet("compare", "--config", str(cfgp), "--source-buckets", str(self.tmp / "source.csv"),
                           "--target-buckets", str(self.tmp / "target.csv"), "--out", str(self.tmp / "o.csv"))
        self.assertEqual(code, 1)
        self.assertIn("2026-01-02", text)

    def test_bad_config_exit_2(self):
        code, _ = quiet("compile", "--config", str(self.write_cfg(measures=["customer_name"])), "--out", str(self.tmp / "x"))
        self.assertEqual(code, 2)
        code, _ = quiet("compile", "--config", str(self.write_cfg(source={"table": "o; drop"})), "--out", str(self.tmp / "x"))
        self.assertEqual(code, 2)

    def test_readonly_fallback(self):
        saved = dict(recon._GUARD)
        recon._GUARD.update(loaded=True, mod=None)
        try:
            self.assertEqual(recon.readonly_check("SELECT 1"), "builtin")
            with self.assertRaises(ValueError):
                recon.readonly_check("SELECT 1; DROP TABLE t")
        finally:
            recon._GUARD.clear(); recon._GUARD.update(saved)


class CrossToolTest(unittest.TestCase):
    """reference-compare and recon share one key format: a tag made in either carries to the other. A key with an
    empty part is left out: reference-compare writes it as an empty field and recon as "~", as at 15a6e0f (audit
    d844713 row 3), so such a tag does not cross tools."""

    KEYS = ["a|b", "c\\d", "e~f", "x" * 501]
    CFG = {"columns": [{"name": "id"}, {"name": "name"}], "key": ["id"]}

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.act = self.tmp / "actual.csv"
        self.ref = self.tmp / "reference.csv"
        self.write_inputs(self.KEYS)

    def write_inputs(self, keys):
        for path, value in ((self.act, "Alpha"), (self.ref, "Gamma")):
            with path.open("w", encoding="utf-8", newline="") as fh:
                csv.writer(fh).writerows([["id", "name"]] + [[k, value] for k in keys])

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def reference_compare(self, out, *extra):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return recon._reference_compare.main(["--actual", str(self.act), "--reference", str(self.ref),
                                                  "--keys", "id", "--out", str(out), *extra])

    def recon_finish(self, out, classified=None, keys=None):
        rows = [{"c0": k, "c1": None} for k in (keys or self.KEYS)]
        diffs = recon.compare_rows([dict(r, c1="Gamma") for r in rows], [dict(r, c1="Alpha") for r in rows],
                                   self.CFG)
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            code = recon.finish(diffs, out, classified, 1, 1, 1)
        return code, err.getvalue()

    def tag(self, path):
        with path.open(encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            header, rows = reader.fieldnames, list(reader)
        for r in rows:
            r["classification"], r["note"] = "timing", "checked"
        with path.open("w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=header)
            w.writeheader()
            w.writerows(rows)
        return rows

    def test_long_key_classified_in_reference_compare_carries_to_recon(self):
        # 596144b F3: reference-compare shortened a 501-character key and recon kept it whole
        long_key = "x" * 501
        self.write_inputs([long_key])
        out = self.tmp / "rc.csv"
        self.assertEqual(self.reference_compare(out, "--max-diffs", "1"), 1)
        self.tag(out)
        self.assertEqual(self.recon_finish(self.tmp / "recon.csv", out, keys=[long_key]), (0, ""))

    def test_reference_compare_to_recon(self):
        out = self.tmp / "rc.csv"
        self.assertEqual(self.reference_compare(out), 1)
        rows = self.tag(out)
        self.assertEqual(len(rows), len(self.KEYS))
        code, err = self.recon_finish(self.tmp / "recon.csv", out)
        self.assertEqual((code, err), (0, ""))

    def test_recon_to_reference_compare(self):
        out = self.tmp / "recon.csv"
        self.assertEqual(self.recon_finish(out)[0], 1)
        rows = self.tag(out)
        self.assertEqual({r["key_format"] for r in rows}, {"2"})
        self.assertEqual(self.reference_compare(self.tmp / "rc.csv", "--classified", str(out)), 0)

    def test_one_tag_never_approves_two_recon_differences(self):
        diff = {"kind": "value", "key": "3", "column": "amount", "actual": "1.2", "reference": "1.1"}
        prev = self.tmp / "prev.csv"
        with prev.open("w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=recon.FIELDS)
            w.writeheader()
            w.writerow(dict(diff, key_format="2", classification="timing", note="checked"))
        diffs = [dict(diff), dict(diff)]
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            code = recon.finish(diffs, self.tmp / "o.csv", prev, 1, 1, 1)
        self.assertEqual(code, 1)
        self.assertEqual([d["classification"] for d in diffs], ["", ""])
        self.assertIn("each matches more than one current difference", err.getvalue())


OLD_FIELDS = ["kind", "key", "column", "actual", "reference", "classification", "note"]


class OldReconFileTest(unittest.TestCase):
    """A recon diffs file from before key_format holds the rows lib's text as its keys; its tags are matched on
    that text, never on reference-compare's plain "|" join, so an old tag cannot move to another difference."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_recon(self, key_cols, rows, classified=None, **over):
        """rows: (key values..., source name, target name); returns (exit, diffs CSV rows, stderr)."""
        names = key_cols + ["name"]
        for side, col in (("src", -2), ("tgt", -1)):
            raw = sqlite3.connect(str(self.tmp / f"{side}.db"))
            raw.execute("DROP TABLE IF EXISTS t")
            raw.execute(f"CREATE TABLE t ({', '.join(names)})")
            raw.executemany(f"INSERT INTO t VALUES ({', '.join('?' * len(names))})",
                            [tuple(r[:len(key_cols)]) + (r[col],) for r in rows])
            raw.commit()
            raw.close()
        cfg = {"source": {"table": "t"}, "target": {"table": "t"}, "key": key_cols,
               "columns": [{"name": n, "type": "string"} for n in names], "bucket": {"by": "hash", "buckets": 2}, **over}
        path = self.tmp / "c.json"
        path.write_text(json.dumps(cfg), encoding="utf-8")
        out = self.tmp / "diffs.csv"
        extra = ["--classified", str(classified)] if classified else []
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            code = recon.main(["run", "--config", str(path), "--source-sqlite", str(self.tmp / "src.db"),
                               "--target-sqlite", str(self.tmp / "tgt.db"), "--out", str(out), *extra])
        with out.open(encoding="utf-8-sig", newline="") as fh:
            return code, list(csv.DictReader(fh)), err.getvalue()

    def old_file(self, rows):
        """An old recon file: seven columns, every row tagged, note = the row's key."""
        path = self.tmp / "old.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=OLD_FIELDS, extrasaction="ignore")
            w.writeheader()
            w.writerows(dict(r, classification="timing", note=r["key"]) for r in rows)
        return path

    def bucket_rows(self, rows):
        return [r for r in rows if r["kind"].startswith("bucket_")]

    def test_old_null_key_tag_does_not_approve_a_literal_tilde_key(self):
        code, now, _ = self.run_recon(["id"], [("~", "Gamma", "Alpha")])
        old = self.old_file(self.bucket_rows(now) + [
            {"kind": "value", "key": "~", "column": "name", "actual": "Alpha", "reference": "Gamma"}])
        code, rows, _ = self.run_recon(["id"], [("~", "Gamma", "Alpha")], old)
        self.assertEqual(code, 1)
        value = [r for r in rows if r["kind"] == "value"]
        self.assertEqual([(r["key"], r["classification"]) for r in value], [("\\~", "")])

    def test_old_composite_key_tag_does_not_approve_another_composite(self):
        data = [("a\\", "b|c", "Gamma", "Alpha")]
        _, now, _ = self.run_recon(["a", "b"], data)
        old = self.old_file(self.bucket_rows(now) + [
            {"kind": "value", "key": "a\\|b|c", "column": "name", "actual": "Alpha", "reference": "Gamma"}])
        code, rows, _ = self.run_recon(["a", "b"], data, old)
        self.assertEqual(code, 1)
        value = [r for r in rows if r["kind"] == "value"]
        self.assertEqual([(r["key"], r["classification"]) for r in value], [("a\\\\|b\\|c", "")])

    def test_old_recon_file_carries_each_tag_to_the_same_difference(self):
        data = [(None, "Gamma", "Alpha"), ("a|b", "Gamma", "Alpha"), ("c\\d", "Gamma", "Alpha"),
                ("e~f", "Gamma", "Alpha")]
        _, now, _ = self.run_recon(["id"], data)
        # what recon wrote before key_format: the rows lib's text of the key
        old_keys = {"~": None, "a\\|b": "a|b", "c\\\\d": "c\\d", "e\\~f": "e~f"}
        self.assertEqual({r["key"] for r in now if r["kind"] == "value"}, set(old_keys))
        old = self.old_file(now)
        code, rows, err = self.run_recon(["id"], data, old)
        self.assertEqual((code, err), (0, ""))
        for r in rows:
            self.assertEqual((r["classification"], r["note"]), ("timing", r["key"]))


class ReconCoverageTest(unittest.TestCase):
    """Gaps found while verifying the shared diffs format, each pinned or marked open."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def finish(self, diffs, old_rows):
        prev = self.tmp / "old.csv"
        with prev.open("w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=OLD_FIELDS)
            w.writeheader()
            w.writerows(old_rows)
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            code = recon.finish(diffs, self.tmp / "o.csv", prev, 1, 1, 1)
        return code, err.getvalue()

    def test_null_empty_and_tilde_key_parts_stay_distinct(self):
        """Pins the ruling: a NULL key part is a bare "~", '' an empty field (with null_distinct_from_empty; by
        default NULL and '' fold to "~", R71) and a literal "~" is escaped, as in the rows lib's text."""
        cfg = {"key": ["a"], "columns": [{"name": "a"}, {"name": "v"}], "null_distinct_from_empty": True}
        src = [{"c0": None, "c1": "1"}, {"c0": "", "c1": "1"}, {"c0": "~", "c1": "1"}]
        diffs = recon.compare_rows(src, [], cfg)
        self.assertEqual(sorted(recon.join_key(d["_parts"]) for d in diffs), ["", "\\~", "~"])
        cfg["null_distinct_from_empty"] = False
        diffs = recon.compare_rows(src[:2], [], cfg)
        self.assertEqual(sorted((d["kind"], recon.join_key(d["_parts"])) for d in diffs),
                         [("duplicate_key_in_reference", "~"), ("key_only_in_reference", "~")])   # one folded key

    def test_old_reference_compare_file_is_read_in_recon_format(self):
        """Pins the ruling: a file without key_format is read in recon's own old format, since its origin cannot
        be known; reference-compare's plain "a|b" is not recon's text for ("a|b",), so the tag is not carried."""
        cfg = {"key": ["id"], "columns": [{"name": "id"}, {"name": "v"}]}
        diffs = recon.compare_rows([{"c0": "a|b", "c1": "1"}], [{"c0": "a|b", "c1": "2"}], cfg)
        code, err = self.finish(diffs, [{"kind": "value", "key": "a|b", "column": "v", "actual": "2",
                                         "reference": "1", "classification": "timing"}])
        self.assertEqual(code, 1)
        self.assertIn("1 earlier classification(s) not carried over", err)

    def test_old_tag_matching_two_current_differences_is_carried_to_neither(self):
        """The uniqueness rule holds for old recon rows too: one classification never approves two differences."""
        diff = {"kind": "value", "key": "3", "column": "amount", "actual": "1.2", "reference": "1.1"}
        diffs = [dict(diff), dict(diff)]
        code, err = self.finish(diffs, [dict(diff, classification="timing")])
        self.assertEqual(code, 1)
        self.assertEqual([d["classification"] for d in diffs], ["", ""])
        self.assertIn("each matches more than one current difference", err)

    def test_bucket_keys_are_written_as_they_are(self):
        """Regression (audit d844713 row 15): 15a6e0f wrote a bucket id, and the drill_capped bucket list, exactly
        as they were; the branch escaped "\\", "|" and "~" in them. Written as is again, and a tagged file of
        them carries over."""
        def diffs():
            return [{"kind": "bucket_only_in_actual", "key": "a|b~c\\d"},
                    {"kind": "drill_capped", "key": "a|b~c\\d,e", "note": "actual side has more than 2 rows"}]
        out = self.tmp / "o.csv"
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(recon.finish(diffs(), out, None, 1, 1, 1), 1)
        with out.open(encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual([r["key"] for r in rows], ["a|b~c\\d", "a|b~c\\d,e"])
        with out.open("w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=recon.FIELDS)
            w.writeheader()
            w.writerows(dict(r, classification="timing") for r in rows)
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            code = recon.finish(diffs(), self.tmp / "o2.csv", out, 1, 1, 1)
        self.assertEqual((code, err.getvalue()), (0, ""))

    @unittest.expectedFailure
    def test_bool_key_part_is_written_as_the_lib_renders_it(self):
        """Open: compare_rows builds a key part with str(), so a bool is "True" where the rows lib renders "true";
        recon's query() turns every value into text first, so only a direct caller passing a bool is affected."""
        cfg = {"key": ["a"], "columns": [{"name": "a"}, {"name": "v"}]}
        diffs = recon.compare_rows([{"c0": True, "c1": "1"}], [], cfg)
        self.assertEqual(recon.join_key(diffs[0]["_parts"]), "true")


class ParkedReconGapTest(OldReconFileTest):
    """Gaps found by the last re-review, parked at the round cap and routed to the final review's fix wave."""

    def tag_all(self, rows):
        path = self.tmp / "tagged.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(dict(r, classification="timing", note="checked") for r in rows)
        return path

    def test_fully_classified_file_with_both_sides_drill_capped_exits_0(self):
        """With both sides over drill_cap recon writes one drill_capped row whose note names both sides, so
        every row has an identity unique in the file and a fully classified file exits 0. (This test once
        counted two drill_capped rows; that count was incidental, from the old output: the requirement is
        that a fully classified file exits 0, and two rows with one identity made that impossible.)"""
        data = [(str(i), "Gamma", "Alpha") for i in range(10)]
        code, rows, _ = self.run_recon(["id"], data, drill_cap=2)
        self.assertEqual(code, 1)
        self.assertEqual(sum(r["kind"] == "drill_capped" for r in rows), 1)
        code, _, err = self.run_recon(["id"], data, self.tag_all(rows), drill_cap=2)
        self.assertEqual((code, err), (0, ""))

    def test_the_drill_capped_row_names_each_capped_side(self):
        """One drill_capped row at most: its note names both sides when both are capped, else the one."""
        both = [(str(i), "Gamma", "Alpha") for i in range(10)]
        _, rows, _ = self.run_recon(["id"], both, drill_cap=2)
        notes = [r["note"] for r in rows if r["kind"] == "drill_capped"]
        self.assertEqual(len(notes), 1)
        self.assertIn("reference and actual sides have more than 2 rows", notes[0])

    def two_capped_rows_file(self, tags, key_format):
        """A diffs file as recon wrote it before the one-row rule: both sides capped gave two drill_capped rows
        with one identity (only the note differed). tags: the classification of each of the two rows."""
        data = [(str(i), "Gamma", "Alpha") for i in range(10)]
        code, rows, _ = self.run_recon(["id"], data, drill_cap=2)
        capped = next(r for r in rows if r["kind"] == "drill_capped")
        others = [dict(r, classification="timing", note="checked") for r in rows if r["kind"] != "drill_capped"]
        two = [dict(capped, note=f"{side} side has more than 2 rows", classification=tag)
               for side, tag in zip(("reference", "actual"), tags)]
        path = self.tmp / "old.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(dict(r, key_format=key_format) if key_format == "" else r for r in others + two)
        return data, path

    def test_an_old_file_with_both_capped_rows_tagged_alike_still_exits_0(self):
        for key_format in ("2", ""):
            with self.subTest(key_format=key_format):
                data, path = self.two_capped_rows_file(("timing", "timing"), key_format)
                code, rows, _ = self.run_recon(["id"], data, path, drill_cap=2)
                self.assertEqual(code, 0)
                self.assertEqual([r["classification"] for r in rows if r["kind"] == "drill_capped"], ["timing"])

    def test_an_old_file_with_both_capped_rows_tagged_differently_exits_0(self):
        """Regression (audit d844713 row 6): both rows are classified, only differently; 15a6e0f carried the last
        row's tag and exited 0, and does again."""
        for key_format in ("2", ""):
            with self.subTest(key_format=key_format):
                data, path = self.two_capped_rows_file(("timing", "logic"), key_format)
                code, rows, err = self.run_recon(["id"], data, path, drill_cap=2)
                self.assertEqual(code, 0)
                self.assertEqual([r["classification"] for r in rows if r["kind"] == "drill_capped"], ["logic"])

    def test_an_old_file_with_only_one_capped_row_tagged_exits_0(self):
        """Regression (audit d844713 row 6, fix round 1): today's one drill_capped row against an old file's two
        rows of it, one tagged. 15a6e0f carried the tag and exited 0; it does again."""
        for key_format in ("2", ""):
            for tags in (("timing", ""), ("", "timing")):
                with self.subTest(key_format=key_format, tags=tags):
                    data, path = self.two_capped_rows_file(tags, key_format)
                    code, rows, err = self.run_recon(["id"], data, path, drill_cap=2)
                    self.assertEqual(code, 0)
                    self.assertEqual([r["classification"] for r in rows if r["kind"] == "drill_capped"],
                                     ["timing"])

    @unittest.expectedFailure
    def test_old_reference_compare_file_never_tags_a_different_difference(self):
        """Open (pre-existing at 15a6e0f): recon reads a file without key_format as its own old format, so an old
        reference-compare row made for the key backslash-pipe lands on the current key "|" (also "\\~" on "~",
        "a\\|b" on "a|b"). Such files should be re-classified, not fed across tools; routed to the final review's
        fix wave."""
        data = [("|", "Gamma", "Alpha"), ("~", "Gamma", "Alpha"), ("a|b", "Gamma", "Alpha")]
        _, now, _ = self.run_recon(["id"], data)
        old = self.tmp / "old_rc.csv"
        # reference-compare before key_format: the plain "|" join, here of the keys "\|", "\~" and "a\|b"
        old.write_text("kind,key,column,actual,reference,classification,note\r\n"
                       "value,\\|,name,Alpha,Gamma,timing,made for \\|\r\n"
                       "value,\\~,name,Alpha,Gamma,timing,made for \\~\r\n"
                       "value,a\\|b,name,Alpha,Gamma,timing,made for a\\|b\r\n", encoding="utf-8")
        _, rows, _ = self.run_recon(["id"], data, old)
        landed = [(r["key"], r["note"]) for r in rows if r["kind"] == "value" and r["classification"]]
        self.assertEqual(landed, [])


if __name__ == "__main__":
    unittest.main()
