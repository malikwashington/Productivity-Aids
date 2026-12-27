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

    # Golden lines recorded from ac55867, before flags_lint moved to temporary_lifecycle.
    GOLDEN_FIXTURE = [
        "expired       old-banner                       expired 2026-01-01 (358d ago); remove flag and dead branch",
        "no-owner      orphan                           set owner to a team or role",
        "unreferenced  orphan                           defined but never referenced in scanned code",
        "undefined     new-chekout                      referenced at {src}/ui.js:3; evaluates off",
        "warn:expiring soon                             expires 2027-01-05 (in 11d)",
        "flags_lint: 5 flag(s), 5 referenced name(s), 4 finding(s), 1 warning(s)",
    ]
    GOLDEN_ODD = [
        "no-expiry     a                                expires ' 2027-01-01' is not YYYY-MM-DD",
        "unreferenced  a                                defined but never referenced in scanned code",
        "no-owner      b                                set owner to a team or role",
        "no-expiry     b                                expires '  ' is not YYYY-MM-DD",
        "unreferenced  b                                defined but never referenced in scanned code",
        "no-expiry     c                                expires '2027-13-40' is not YYYY-MM-DD",
        "unreferenced  c                                defined but never referenced in scanned code",
        "no-expiry     d                                expires '20270101' is not YYYY-MM-DD",
        "unreferenced  d                                defined but never referenced in scanned code",
        "unreferenced  e                                defined but never referenced in scanned code",
        "warn:expiring e                                expires 2026-12-25 (in 0d)",
        "flags_lint: 5 flag(s), 0 referenced name(s), 10 finding(s), 1 warning(s)",
    ]
    # Re-recorded for I1(b) (final review): flag d, "expires": 20270101, was an expiring warning on
    # 3.11+ only, because fromisoformat there reads basic-format dates; on 3.9 it was no-expiry. Only
    # YYYY-MM-DD is a date now, on every interpreter.

    def test_finding_lines_unchanged(self):
        src = str(FIX / "src")
        code, out, _ = run(flags_lint.main, ["--flags", str(FIX / "flags.json"), "--src", src, "--today", self.TODAY])
        self.assertEqual(code, 1)
        self.assertEqual(out.splitlines(), [l.format(src=src) for l in self.GOLDEN_FIXTURE])

    def test_odd_expiry_and_owner_values_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            doc = {"flags": {"a": {"owner": "o", "expires": " 2027-01-01"}, "b": {"owner": " ", "expires": "  "},
                             "c": {"owner": "o", "expires": "2027-13-40"}, "d": {"owner": "o", "expires": 20270101},
                             "e": {"owner": "o", "expires": "2026-12-25"}}}
            (p / "f.json").write_text(json.dumps(doc))
            (p / "src").mkdir()
            args = ["--flags", str(p / "f.json"), "--src", str(p / "src"), "--today", self.TODAY]
            for extra in ([], ["--no-require-expiry"]):
                code, out, _ = run(flags_lint.main, args + extra)
                self.assertEqual(code, 1)
                self.assertEqual(out.splitlines(), self.GOLDEN_ODD)

    def test_negative_warn_days_never_warns(self):
        doc = {"flags": {"a": {"owner": "o", "expires": "2026-12-25"}}}
        res = flags_lint.lint(doc, {"a": ["x:1"]}, dt.date(2026, 12, 25), warn_days=-1)
        self.assertEqual(res, {"findings": [], "warnings": []})

    def test_empty_flags_file_exits_zero_with_a_note(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "f.json").write_text('{"flags": {}}')
            (p / "src").mkdir()
            code, out, err = run(flags_lint.main, ["--flags", str(p / "f.json"), "--src", str(p / "src"), "--today", self.TODAY])
            self.assertEqual(code, 0)
            self.assertEqual(out, "flags_lint: 0 flag(s), 0 referenced name(s), 0 finding(s), 0 warning(s)\n")
            self.assertIn("nothing to lint", err)
            (p / "f.json").write_text('{}')
            self.assertEqual(run(flags_lint.main, ["--flags", str(p / "f.json"), "--src", str(p / "src")])[0], 1)

    def test_uses_temporary_lifecycle(self):
        tl = flags_lint._lifecycle()
        self.assertEqual(tl.__name__, "temporaries.temporary_lifecycle")
        seen = []
        real = tl.audit

        def spy(defined, **kw):
            seen.append((dict(defined), kw))
            return [tl.Finding(tl.NO_OWNER, "a", True, "stubbed")]

        tl.audit = spy
        try:
            res = flags_lint.lint({"flags": {"a": {"owner": "o", "expires": "2027-06-01"}}}, {"a": ["x:1"]},
                                  dt.date(2026, 12, 25))
        finally:
            tl.audit = real
        self.assertEqual([f["kind"] for f in res["findings"]], ["no-owner"])
        self.assertEqual(seen[0][0], {"a": tl.Temporary("o", "2027-06-01")})
        self.assertEqual(seen[0][1]["today"], dt.date(2026, 12, 25))

    def test_missing_temporaries_exits_two(self):
        real = flags_lint._LIB.pop("lifecycle", None)
        real_resolve = flags_lint.resolve

        def gone(name, *a, **kw):
            raise LookupError("unknown module '%s'" % name)

        flags_lint.resolve = gone
        try:
            code, _, err = self.lint()
        finally:
            flags_lint.resolve = real_resolve
            if real is not None:
                flags_lint._LIB["lifecycle"] = real
        self.assertEqual(code, 2)
        self.assertIn("temporaries", err)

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
