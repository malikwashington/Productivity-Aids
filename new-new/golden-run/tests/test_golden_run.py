import io
import json
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODULE = HERE.parent
sys.path.insert(0, str(MODULE))
import golden_run  # noqa: E402


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = golden_run.main(argv)
    return code, out.getvalue(), err.getvalue()


class GoldenRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        shutil.copytree(MODULE / "example", self.tmp / "example")
        cfg = json.loads((MODULE / "golden-run.example.json").read_text(encoding="utf-8"))
        cfg.pop("drift")
        self.cfg = self.tmp / "golden.json"
        self.cfg.write_text(json.dumps(cfg), encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_missing_golden_fails_then_bless_then_pass(self):
        code, out, _ = run(["run", "--config", str(self.cfg)])
        self.assertEqual(code, 1)
        self.assertIn("no golden", out)
        code, out, _ = run(["run", "--config", str(self.cfg), "--bless"])
        self.assertEqual(code, 0, out)
        self.assertIn("BLESSED", out)
        stdout = (self.tmp / "golden" / "greet-default" / "stdout.txt").read_text(encoding="utf-8")
        self.assertIn("run id <UUID>", stdout)
        self.assertIn("started <TS>", stdout)
        self.assertIn("digest <HEX>", stdout)
        self.assertIn("cwd <CWD>", stdout)
        report = self.tmp / "golden" / "greet-default" / "files" / "out" / "report.txt"
        self.assertIn("generated <TS>", report.read_text(encoding="utf-8"))
        # volatile output differs on every run, yet a second run passes
        code, out, _ = run(["run", "--config", str(self.cfg)])
        self.assertEqual(code, 0, out)
        self.assertEqual(out.count("PASS"), 3)

    def test_change_prints_unified_diff_and_junit(self):
        run(["run", "--config", str(self.cfg), "--bless"])
        cli = self.tmp / "example" / "sample_cli.py"
        cli.write_text(cli.read_text(encoding="utf-8").replace('"hello"', '"howdy"'), encoding="utf-8")
        junit = self.tmp / "junit.xml"
        code, out, _ = run(["run", "--config", str(self.cfg), "--junit", str(junit)])
        self.assertEqual(code, 1)
        self.assertIn("-hello, world", out)
        self.assertIn("+howdy, world", out)
        self.assertIn("--- golden/greet-default/stdout", out)
        xml = junit.read_text(encoding="utf-8")
        self.assertIn('failures="1"', xml)
        self.assertIn("<failure", xml)

    def test_expect_exit_and_filter(self):
        run(["run", "--config", str(self.cfg), "--bless"])
        code, out, _ = run(["run", "--config", str(self.cfg), "--filter", "refuses"])
        self.assertEqual(code, 0)
        self.assertIn("PASS     refuses", out)
        self.assertNotIn("greet-default", out)
        cfg = json.loads(self.cfg.read_text(encoding="utf-8"))
        cfg["cases"][2]["expect_exit"] = 0
        self.cfg.write_text(json.dumps(cfg), encoding="utf-8")
        code, out, _ = run(["run", "--config", str(self.cfg), "--filter", "refuses"])
        self.assertEqual(code, 1)
        self.assertIn("exit code 3, expected 0", out)

    def test_missing_output_file_is_a_failure(self):
        run(["run", "--config", str(self.cfg), "--bless"])
        cli = self.tmp / "example" / "sample_cli.py"
        cli.write_text(cli.read_text(encoding="utf-8").split("os.makedirs")[0], encoding="utf-8")
        code, out, _ = run(["run", "--config", str(self.cfg), "--filter", "greet-default"])
        self.assertEqual(code, 1)
        self.assertIn("<MISSING FILE>", out)

    def test_bad_config_exit_2(self):
        bad = self.tmp / "bad.json"
        bad.write_text(json.dumps({"cases": [{"name": "x", "cmd": "echo hi"}]}), encoding="utf-8")
        code, _, err = run(["run", "--config", str(bad)])
        self.assertEqual(code, 2)
        self.assertIn("argv", err)
        code, _, _ = run(["run", "--config", str(self.tmp / "nope.json")])
        self.assertEqual(code, 2)

    def test_normalizer_units(self):
        norm = golden_run.make_normalizer({"hex_min_len": 8, "replace": [["v\\d+\\.\\d+", "v<VER>"]]},
                                          [("<ROOT>", Path("C:/work/proj"))])
        text = norm("at C:\\work\\proj\\src\\a.py 2026-01-02T03:04:05Z id 0f1e2d3c4b v1.2\r\n")
        self.assertIn("<ROOT>/src/a.py", text)
        self.assertIn("<TS>", text)
        self.assertIn("<HEX>", text)
        self.assertIn("v<VER>", text)
        self.assertNotIn("\r", text)
        self.assertEqual(norm("count 123456789012"), "count 123456789012")  # digits only: not a hash
        off = golden_run.make_normalizer({"timestamps": False, "uuids": False, "hex": False, "paths": False}, [])
        self.assertEqual(off("2026-01-02 deadbeefdeadbeef"), "2026-01-02 deadbeefdeadbeef")


class DriftTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        for d in ("a", "b", "c"):
            (self.tmp / d).mkdir()
        (self.tmp / "a" / "helper.py").write_bytes(b"def f():\n    return 1\n")
        (self.tmp / "b" / "helper.py").write_bytes(b"def f():\r\n    return 1\r\n")  # CRLF copy: same
        (self.tmp / "c" / "helper.py").write_bytes(b"def f():\n    return 2\n")
        self.cfg = self.tmp / "golden.json"
        self.cfg.write_text(json.dumps({"drift": {"groups": [
            {"name": "helper", "files": ["a/helper.py", "b/helper.py", "c/helper.py"]}]}}), encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_drift_detect_and_apply(self):
        code, out, _ = run(["drift", "--config", str(self.cfg)])
        self.assertEqual(code, 1)
        self.assertIn("DRIFT", out)
        self.assertIn("c/helper.py", out)
        self.assertNotIn("b/helper.py", out)
        self.assertIn("+    return 2", out)
        code, out, _ = run(["drift", "--config", str(self.cfg), "--apply"])
        self.assertEqual(code, 0)
        code, out, _ = run(["drift", "--config", str(self.cfg)])
        self.assertEqual(code, 0)
        self.assertIn("OK", out)

    def test_missing_copy_is_drift(self):
        (self.tmp / "c" / "helper.py").unlink()
        code, out, _ = run(["drift", "--config", str(self.cfg)])
        self.assertEqual(code, 1)
        self.assertIn("missing", out)

    def test_no_groups_is_config_error(self):
        self.cfg.write_text("{}", encoding="utf-8")
        code, _, _ = run(["drift", "--config", str(self.cfg)])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
