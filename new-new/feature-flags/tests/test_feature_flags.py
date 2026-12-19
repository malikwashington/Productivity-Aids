"""Offline, deterministic tests for flags.py, flags_lint.py and (if node is present) js/flags.js parity."""
import datetime as dt
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

HERE = Path(__file__).resolve().parent
MOD = HERE.parent
FIX = HERE / "fixtures"
sys.path.insert(0, str(MOD))

import flags  # noqa: E402
import flags_lint  # noqa: E402

NODE = shutil.which("node")


def run(fn, argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = fn(argv)
    return code, out.getvalue(), err.getvalue()


class TestBucket(unittest.TestCase):
    def test_stable_and_in_range(self):
        self.assertEqual(flags.bucket("f", "s"), flags.bucket("f", "s"))
        for i in range(500):
            self.assertTrue(0 <= flags.bucket("x", f"u{i}") < 10000)

    def test_distribution_roughly_uniform(self):
        hits = sum(flags.bucket("dist", f"user-{i}") < 2500 for i in range(4000))
        self.assertTrue(850 < hits < 1150, hits)

    def test_raising_percent_only_adds_subjects(self):
        doc = lambda p: {"flags": {"f": {"owner": "o", "rollout_percent": p}}}
        subjects = [f"s{i}" for i in range(300)]
        on10 = {s for s in subjects if flags.Flags(doc(10)).enabled("f", s)}
        on30 = {s for s in subjects if flags.Flags(doc(30)).enabled("f", s)}
        self.assertTrue(on10 <= on30)
        self.assertTrue(len(on30) > len(on10))


class TestEvaluate(unittest.TestCase):
    def setUp(self):
        self.prod = flags.Flags.load(str(FIX / "flags.json"), env="prod")
        self.dev = flags.Flags.load(str(FIX / "flags.json"), env="dev")
        self.base = flags.Flags.load(str(FIX / "flags.json"))

    def test_undefined_fails_closed(self):
        r = self.prod.evaluate("does-not-exist", "u")
        self.assertFalse(r["on"])
        self.assertEqual(r["reason"], "undefined")

    def test_kill_switch_beats_default_and_allowlist(self):
        self.assertEqual(self.prod.evaluate("killed", "u")["reason"], "killed")
        self.assertTrue(self.base.enabled("killed", "u"))

    def test_deny_then_allow_then_rollout(self):
        self.assertEqual(self.prod.evaluate("new-checkout", "blocked")["reason"], "denylist")
        self.assertTrue(self.prod.enabled("new-checkout", "vip"))
        self.assertEqual(self.prod.evaluate("new-checkout", "u1")["reason"], "rollout-miss")
        self.assertEqual(self.dev.evaluate("new-checkout", "u1")["reason"], "rollout")

    def test_base_rollout_matches_bucket(self):
        for i in range(100):
            s = f"user-{i}"
            self.assertEqual(self.base.enabled("new-checkout", s), flags.bucket("new-checkout", s) < 2500)

    def test_no_subject_uses_default(self):
        self.assertEqual(self.base.evaluate("new-checkout")["reason"], "default")
        self.assertTrue(self.base.enabled("old-banner"))

    def test_validation_errors(self):
        bad = [
            {"flags": {"a": {"rollout_percent": 101}}},
            {"flags": {"a": {"rollout_percent": True}}},
            {"flags": {"a": {"default": "yes"}}},
            {"flags": {"a": {"allowlist": "x"}}},
            {"flags": {"a": {"surprise": 1}}},
            {"flags": {"a": {"env": {"prod": {"owner": "x"}}}}},
            {"flags": {"Bad Name": {}}},
            {"nope": {}},
        ]
        for doc in bad:
            with self.assertRaises(flags.FlagConfigError, msg=doc):
                flags.Flags(doc)

    def test_cli_exit_codes(self):
        f = str(FIX / "flags.json")
        self.assertEqual(run(flags.main, ["eval", "--flags", f, "--env", "prod", "--flag", "new-checkout",
                                          "--subject", "vip"])[0], 0)
        self.assertEqual(run(flags.main, ["eval", "--flags", f, "--env", "prod", "--flag", "killed"])[0], 1)
        code, out, _ = run(flags.main, ["eval", "--flags", f, "--flag", "old-banner", "--json"])
        self.assertEqual(json.loads(out)["reason"], "default")
        self.assertEqual(run(flags.main, ["eval", "--flags", str(FIX / "missing.json"), "--flag", "x"])[0], 2)
        code, out, _ = run(flags.main, ["list", "--flags", f, "--env", "prod", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(len(json.loads(out)), 5)

    def test_example_file_is_valid(self):
        flags.Flags.load(str(MOD / "feature-flags.example.json"), env="prod")


class TestLint(unittest.TestCase):
    TODAY = "2026-12-25"

    def lint(self, *extra):
        return run(flags_lint.main, ["--flags", str(FIX / "flags.json"), "--src", str(FIX / "src"),
                                     "--today", self.TODAY, "--json", *extra])

    def test_findings(self):
        code, out, _ = self.lint()
        self.assertEqual(code, 1)
        res = json.loads(out)
        got = {(f["kind"], f["flag"]) for f in res["findings"]}
        self.assertEqual(got, {("expired", "old-banner"), ("no-owner", "orphan"),
                               ("unreferenced", "orphan"), ("undefined", "new-chekout")})
        self.assertEqual([(w["kind"], w["flag"]) for w in res["warnings"]], [("expiring", "soon")])

    def test_clean_project_exits_zero_and_strict_warnings(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "flags.json").write_text(json.dumps({"flags": {"a": {"owner": "o", "expires": "2027-01-01"}}}))
            (p / "src").mkdir()
            (p / "src" / "m.py").write_text('if flag("a"):\n    pass\n')
            args = ["--flags", str(p / "flags.json"), "--src", str(p / "src"), "--today", self.TODAY]
            self.assertEqual(run(flags_lint.main, args)[0], 0)
            self.assertEqual(run(flags_lint.main, args + ["--strict"])[0], 1)
            self.assertEqual(run(flags_lint.main, args + ["--today", "2027-02-01"])[0], 1)

    def test_missing_expiry(self):
        doc = {"flags": {"a": {"owner": "o"}}}
        refs = {"a": ["x:1"]}
        today = dt.date(2026, 12, 25)
        self.assertEqual([f["kind"] for f in flags_lint.lint(doc, refs, today)["findings"]], ["no-expiry"])
        self.assertEqual(flags_lint.lint(doc, refs, today, require_expiry=False)["findings"], [])

    def test_custom_pattern_and_ext(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "t.tpl").write_text("{{ feature:alpha }}\n")
            refs = flags_lint.scan_refs([str(p)], __import__("re").compile(r"feature:(\w+)"), {".tpl"})
            self.assertEqual(list(refs), ["alpha"])

    def test_bad_input(self):
        self.assertEqual(self.lint("--pattern", "(")[0], 2)
        self.assertEqual(self.lint("--pattern", "flag")[0], 2)
        self.assertEqual(run(flags_lint.main, ["--flags", str(FIX / "flags.json"), "--src", "nope-dir"])[0], 2)

    def test_invalid_flags_file_is_a_finding(self):
        res = flags_lint.lint({"flags": {"a": {"rollout_percent": 500}}}, {}, dt.date(2026, 1, 1))
        self.assertEqual(res["findings"][0]["kind"], "invalid")


@unittest.skipUnless(NODE, "node not on PATH")
class TestJsParity(unittest.TestCase):
    JS = MOD / "js" / "flags.js"

    def node(self, code):
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_bucket_parity(self):
        pairs = [[f"flag-{i % 7}", f"subject-{i}"] for i in range(300)] + [["f", "ünïcode-é"], ["a.b_c-d", ""]]
        code = (f"const f=require({json.dumps(str(self.JS))});"
                f"console.log(JSON.stringify({json.dumps(pairs)}.map(([a,b])=>f.bucket(a,b))))")
        self.assertEqual(self.node(code), [flags.bucket(a, b) for a, b in pairs])

    def test_decision_parity(self):
        fx = str(FIX / "flags.json")
        names = ["new-checkout", "old-banner", "orphan", "soon", "killed", "undefined-one"]
        subjects = ["vip", "blocked", None] + [f"u{i}" for i in range(60)]
        envs = [None, "dev", "prod"]
        code = (f"const {{Flags}}=require({json.dumps(str(self.JS))});const out=[];"
                f"for(const e of {json.dumps(envs)}){{const ff=Flags.load({json.dumps(fx)},e);"
                f"for(const n of {json.dumps(names)})for(const s of {json.dumps(subjects)}){{"
                f"const r=ff.evaluate(n,s===null?undefined:s);out.push([r.on,r.reason,r.bucket]);}}}}"
                f"console.log(JSON.stringify(out))")
        expected = []
        for e in envs:
            ff = flags.Flags.load(fx, env=e)
            for n in names:
                for s in subjects:
                    r = ff.evaluate(n, s)
                    expected.append([r["on"], r["reason"], r["bucket"]])
        self.assertEqual(self.node(code), expected)

    def test_node_test_file(self):
        r = subprocess.run([NODE, str(MOD / "js" / "flags.test.js")], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
