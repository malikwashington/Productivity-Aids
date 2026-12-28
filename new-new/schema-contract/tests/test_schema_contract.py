"""Offline tests for schema_contract.py and its vendor converters."""
import contextlib
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "aws"))
sys.path.insert(0, str(ROOT / "databricks"))
import schema_contract as sc  # noqa: E402
import glue_to_contract  # noqa: E402
import delta_to_contract  # noqa: E402

SAMPLE = ("order_id,customer_code,amount,order_date,shipped_at,is_gift,zip\n"
          "1,C001,10.50,2026-01-01,2026-01-01T10:00:00Z,true,01234\n"
          "2,C002,7.25,2026-01-02,2026-01-02T11:30:00Z,false,98765\n"
          "3,C003,100.00,2026-01-03,,false,00501\n")


def run(fn, args):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return fn(args)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, name, text, encoding="utf-8"):
        p = self.dir / name
        p.write_bytes(text.encode(encoding))
        return p

    def contract(self, text=SAMPLE):
        self.put("sample.csv", text)
        out = self.dir / "c.json"
        self.assertEqual(run(sc.main, ["infer", "--csv", str(self.dir / "sample.csv"), "--out", str(out)]), 0)
        return out, json.loads(out.read_text(encoding="utf-8"))

    def verify(self, text, contract_path, encoding="utf-8", *extra):
        f = self.put("new.csv", text, encoding)
        report = self.dir / "r.json"
        rc = run(sc.main, ["verify", "--contract", str(contract_path), "--csv", str(f), "--out", str(report),
                           "--md", str(self.dir / "r.md"), *extra])
        return rc, {(x["kind"], x["column"]): x for x in json.loads(report.read_text())["findings"]}


class Infer(Base):
    def test_types(self):
        _, c = self.contract()
        cols = {x["name"]: x for x in c["columns"]}
        self.assertEqual(cols["order_id"]["type"], "int")
        self.assertEqual((cols["amount"]["type"], cols["amount"]["precision"], cols["amount"]["scale"]),
                         ("decimal", 5, 2))
        self.assertEqual((cols["order_date"]["type"], cols["order_date"]["format"]), ("date", "%Y-%m-%d"))
        self.assertEqual(cols["shipped_at"]["type"], "timestamp")
        self.assertTrue(cols["shipped_at"]["nullable"])
        self.assertFalse(cols["order_id"]["nullable"])
        self.assertEqual(cols["is_gift"]["type"], "bool")
        self.assertEqual(cols["zip"]["type"], "str")          # leading zeros keep it a string
        self.assertEqual(c["format"], {"encoding": "utf-8", "bom": False, "delimiter": ",", "header": True,
                                       "quotechar": '"'})
        self.assertEqual(c["row_count"]["sample"], 3)

    def test_bom_and_delimiter(self):
        self.put("s.csv", "\ufeffa;b\n1;x\n")
        out = self.dir / "c.json"
        run(sc.main, ["infer", "--csv", str(self.dir / "s.csv"), "--out", str(out)])
        c = json.loads(out.read_text())
        self.assertEqual((c["format"]["bom"], c["format"]["delimiter"]), (True, ";"))
        self.assertEqual(c["columns"][0]["name"], "a")

    def test_ambiguous_date(self):
        _, c = self.contract("d\n01/02/2026\n03/04/2026\n")
        self.assertEqual(c["columns"][0]["format"], "%d/%m/%Y")
        self.assertIn("%m/%d/%Y", c["columns"][0]["format_ambiguous"])


class Verify(Base):
    def test_same_file_is_clean(self):
        path, _ = self.contract()
        rc, found = self.verify(SAMPLE, path)
        self.assertEqual((rc, found), (0, {}))

    def test_breaking_changes(self):
        path, _ = self.contract()
        new = ("order_id,cust_code,amount,order_date,shipped_at,is_gift,zip,channel\n"
               "1,C001,1000.505,02/01/2026,2026-01-01T10:00:00Z,true,01234,web\n"
               ",C002,7,03/01/2026,,false,98765,web\n"
               "3,C003,1,04/01/2026,,false,00501,shop\n")
        rc, f = self.verify(new, path)
        self.assertEqual(rc, 1)
        self.assertIn("similarity", f[("renamed", "customer_code")]["detail"])
        self.assertEqual(f[("renamed", "customer_code")]["observed"], "cust_code")
        self.assertEqual(f[("new", "channel")]["severity"], "additive")
        self.assertEqual(f[("widened", "amount")]["severity"], "breaking")
        self.assertIn(("format_changed", "order_date"), f)
        self.assertIn(("null_in_required", "order_id"), f)
        self.assertNotIn(("missing", "customer_code"), f)

    def test_narrowed_is_additive_and_missing_is_breaking(self):
        path, _ = self.contract()
        rc, f = self.verify("order_id,customer_code,amount,order_date,shipped_at,is_gift\n"
                            "1,C1,10,2026-01-01,2026-01-01,true\n2,C2,7,2026-01-02,2026-01-02,false\n", path)
        self.assertEqual(rc, 1)
        self.assertEqual(f[("narrowed", "amount")]["severity"], "additive")
        self.assertEqual(f[("narrowed", "shipped_at")]["severity"], "additive")
        self.assertEqual(f[("missing", "zip")]["severity"], "breaking")

    def test_policy_override_and_row_band(self):
        path, c = self.contract()
        c["row_count"] = {"sample": 3, "min": 5, "max": 10}
        path.write_text(json.dumps(c))
        pol = self.put("pol.json", json.dumps({"row_count_out_of_band": "additive"}))
        rc, f = self.verify(SAMPLE, path, "utf-8", "--policy", str(pol))
        self.assertEqual(rc, 0)
        self.assertEqual(f[("row_count_out_of_band", "")]["severity"], "additive")

    def test_encoding_and_delimiter_changes(self):
        path, _ = self.contract("name,city\nAna,Lisboa\n")
        rc, f = self.verify("name;city\nJos\u00e9;M\u00e1laga\n", path, "cp1252")
        self.assertEqual(rc, 1)
        self.assertEqual(f[("encoding_changed", "")]["observed"], "cp1252")
        self.assertEqual(f[("delimiter_changed", "")]["observed"], ";")

    def test_reordered(self):
        path, _ = self.contract("a,b\n1,2\n")
        rc, f = self.verify("b,a\n2,1\n", path)
        self.assertEqual(rc, 0)
        self.assertIn(("reordered", ""), f)


class Manifest(Base):
    def setUp(self):
        super().setUp()
        self.land = self.dir / "landing"
        self.land.mkdir()

    def write_cfg(self, **over):
        cfg = {"landing_dir": "landing", "date_format": "%Y%m%d",
               "files": [{"name": "orders", "glob": "orders_{date}*.csv", "checksum": "sha256_sidecar",
                          "trailer_regex": r"^TRL\|(\d+)$", "header_rows": 1},
                         {"name": "rates", "glob": "rates_{date:%Y-%m-%d}.csv"}]}
        cfg.update(over)
        p = self.dir / "manifest.json"
        p.write_text(json.dumps(cfg))
        return p

    def land_file(self, name, text, good_sum=True):
        p = self.land / name
        with open(p, "w", encoding="utf-8", newline="") as fh:  # write_text(newline=) is 3.10+
            fh.write(text)
        digest = hashlib.sha256(p.read_bytes()).hexdigest() if good_sum else "0" * 64
        (self.land / (name + ".sha256")).write_text(f"{digest}  {name}\n")
        return p

    def manifest(self, cfg, *extra):
        out = self.dir / "m.json"
        rc = run(sc.main, ["manifest", "--config", str(cfg), "--date", "2026-12-18", "--out", str(out), *extra])
        return rc, json.loads(out.read_text())

    def test_complete(self):
        self.land_file("orders_20261218.csv", "id,amt\n1,2\n3,4\nTRL|2\n")
        (self.land / "rates_2026-12-18.csv").write_text("ccy,rate\nAAA,1\n")
        rc, rep = self.manifest(self.write_cfg())
        self.assertEqual(rc, 0, rep)
        self.assertEqual(rep["unexpected"], [])

    def test_missing_bad_and_quarantine(self):
        bad = self.land_file("orders_20261218.csv", "id,amt\n1,2\nTRL|5\n")
        (self.land / "stray.txt").write_text("x")
        cfg = self.write_cfg()
        rc, rep = self.manifest(cfg)
        self.assertEqual(rc, 1)
        status = {e["name"]: e for e in rep["expected"]}
        self.assertEqual(status["rates"]["status"], "missing")
        self.assertEqual(status["orders"]["status"], "bad")
        self.assertIn("trailer says 5 rows, file has 1", status["orders"]["files"][0]["problems"])
        self.assertEqual(rep["unexpected"], ["stray.txt"])
        self.assertTrue(bad.is_file())                      # preview: nothing moved
        rc, rep = self.manifest(cfg, "--apply")
        self.assertFalse(bad.exists())
        q = self.land / "quarantine" / "20261218"
        self.assertTrue((q / "orders_20261218.csv").is_file())
        self.assertTrue((q / "orders_20261218.csv.sha256").is_file())

    def test_checksum_zero_byte_and_contract(self):
        self.land_file("orders_20261218.csv", "id,amt\n1,2\nTRL|1\n", good_sum=False)
        (self.land / "rates_2026-12-18.csv").write_bytes(b"")
        rc, rep = self.manifest(self.write_cfg())
        probs = {e["name"]: e["files"][0]["problems"] for e in rep["expected"]}
        self.assertIn("checksum mismatch (sidecar)", probs["orders"])
        self.assertEqual(probs["rates"], ["zero-byte file"])
        # contract check runs with the trailer row excluded
        for f in self.land.iterdir():
            f.unlink()
        self.land_file("orders_20261218.csv", "id,amt\n1,2.5\n2,3.5\nTRL|2\n")
        contract = sc.new_contract("orders", [{"name": "id", "type": "int", "nullable": False},
                                              {"name": "amt", "type": "decimal", "precision": 5, "scale": 2}])
        (self.dir / "orders.contract.json").write_text(json.dumps(contract))
        cfg = self.write_cfg(files=[{"name": "orders", "glob": "orders_{date}*.csv", "checksum": "sha256_sidecar",
                                     "trailer_regex": r"^TRL\|(\d+)$", "contract": "orders.contract.json"}])
        rc, rep = self.manifest(cfg)
        self.assertEqual(rc, 0, rep)


class Vendors(Base):
    def test_glue(self):
        doc = {"Table": {"Name": "orders", "DatabaseName": "landing",
                         "Parameters": {"skip.header.line.count": "1"},
                         "StorageDescriptor": {"Columns": [{"Name": "order_id", "Type": "bigint"},
                                                           {"Name": "amount", "Type": "decimal(12,2)"},
                                                           {"Name": "code", "Type": "varchar(4)"},
                                                           {"Name": "tags", "Type": "array<string>"}],
                                               "SerdeInfo": {"Parameters": {"field.delim": "|"}}},
                         "PartitionKeys": [{"Name": "dt", "Type": "string"}]}}
        c = glue_to_contract.convert(doc)
        cols = {x["name"]: x for x in c["columns"]}
        self.assertEqual(c["format"]["delimiter"], "|")
        self.assertEqual((cols["amount"]["precision"], cols["amount"]["scale"]), (12, 2))
        self.assertEqual(cols["code"]["max_length"], 4)
        self.assertIn("complex", cols["tags"])
        self.assertEqual(c["partition_keys"][0]["name"], "dt")
        # the converted contract verifies a real file
        cpath = self.put("g.json", json.dumps(c))
        rc, f = self.verify("order_id|amount|code|tags\n1|10.50|ABCDE|x\n", cpath)
        self.assertEqual(rc, 1)
        self.assertIn(("widened", "code"), f)

    def test_delta_log(self):
        schema = {"type": "struct", "fields": [{"name": "id", "type": "long", "nullable": False, "metadata": {}},
                                               {"name": "ts", "type": "timestamp", "nullable": True, "metadata": {}},
                                               {"name": "m", "type": {"type": "map"}, "nullable": True}]}
        log = self.put("00000.json", json.dumps({"commitInfo": {}}) + "\n" +
                       json.dumps({"metaData": {"schemaString": json.dumps(schema)}}) + "\n")
        out = self.dir / "d.json"
        self.assertEqual(run(delta_to_contract.main, ["--schema-json", str(log), "--out", str(out),
                                                      "--name", "events"]), 0)
        c = json.loads(out.read_text())
        self.assertEqual([x["type"] for x in c["columns"]], ["int", "timestamp", "str"])
        self.assertFalse(c["columns"][0]["nullable"])


if __name__ == "__main__":
    unittest.main()
