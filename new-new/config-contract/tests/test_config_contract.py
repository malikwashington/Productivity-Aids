"""Offline, deterministic tests for config_contract.py and the generated loaders."""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

HERE = Path(__file__).resolve().parent
MOD = HERE.parent
sys.path.insert(0, str(MOD))
import config_contract as cc  # noqa: E402

SECRET_VALUE = "hunter2-literal-Abc123xyz"  # a literal that must never be printed


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.contract = json.loads((MOD / "config-contract.example.json").read_text(encoding="utf-8"))
        self.contract["layers_dir"] = "layers"
        (self.tmp / "layers").mkdir()
        for f in ("base.json", "dev.json", "prod.json"):
            shutil.copy(MOD / "example" / "config" / f, self.tmp / "layers" / f)

    def write_contract(self):
        p = self.tmp / "config.json"
        p.write_text(json.dumps(self.contract), encoding="utf-8")
        return p

    def layer(self, name, data):
        (self.tmp / "layers" / name).write_text(json.dumps(data), encoding="utf-8")

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = cc.main(list(argv))
        return rc, out.getvalue(), err.getvalue()

    def check(self, env, environ=None):
        return cc.check(cc.load_contract(self.write_contract()), env, environ or {})

    def problems(self, r):
        return [(e["key"], e["problem"]) for e in r["errors"]]


class TestLayering(Base):
    def test_example_clean_in_dev_and_prod(self):
        self.assertEqual(self.check("dev")["errors"], [])
        self.assertEqual(self.check("prod")["errors"], [])

    def test_order_default_base_env_local_environ(self):
        self.layer("local.json", {"db": {"host": "localhost"}})
        r = self.check("dev", {"APP_HTTP_TIMEOUT": "5s"})
        self.assertEqual(r["sources"]["storage.root"], "default")
        self.assertEqual(r["sources"]["service.name"], "base.json")
        self.assertEqual(r["sources"]["log.level"], "dev.json")
        self.assertEqual(r["sources"]["db.host"], "local.json")
        self.assertEqual(r["sources"]["http.timeout"], "env:APP_HTTP_TIMEOUT")
        self.assertEqual(r["values"]["db.host"], "localhost")

    def test_deep_merge_keeps_siblings(self):
        merged = cc.deep_merge({"db": {"host": "a", "port": 1}}, {"db": {"host": "b"}})
        self.assertEqual(merged, {"db": {"host": "b", "port": 1}})

    def test_explain_cli_redacts_literal_secret_from_env(self):
        p = self.write_contract()
        os.environ["APP_DB_PASSWORD"] = SECRET_VALUE
        try:
            rc, out, _ = self.run_cli("check", "--config", str(p), "--env", "dev", "--explain")
        finally:
            del os.environ["APP_DB_PASSWORD"]
        self.assertEqual(rc, 0)
        self.assertIn("<redacted>", out)
        self.assertNotIn(SECRET_VALUE, out)


class TestCheck(Base):
    def test_all_errors_at_once_and_no_values_printed(self):
        self.layer("dev.json", {"db": {"host": "", "port": "not-a-port", "password": SECRET_VALUE},
                                "log": {"level": "trace"}, "api": {"base_url": "nota url"},
                                "http": {"timeout": "soon"}, "feature": {"audit_trail": "maybe"},
                                "typo_key": 1})
        p = self.write_contract()
        rc, out, _ = self.run_cli("check", "--config", str(p), "--env", "dev")
        self.assertEqual(rc, 1)
        keys = {k for k, _ in self.problems(self.check("dev"))}
        self.assertTrue({"db.host", "db.port", "db.password", "log.level", "api.base_url",
                         "http.timeout", "feature.audit_trail", "typo_key"} <= keys, keys)
        for v in (SECRET_VALUE, "not-a-port", "trace", "nota url", "soon", "maybe"):
            self.assertNotIn(v, out)

    def test_secret_literal_refused_ref_accepted(self):
        self.layer("dev.json", {"db": {"host": "h", "password": "plain-text-pass"},
                                "api": {"base_url": "https://api.example.com"}})
        self.assertIn(("db.password", "secret holds a literal; use a secret://<tenant>/<env>/<name> reference"),
                      self.problems(self.check("dev")))

    def test_credential_shaped_value_on_non_secret_key(self):
        self.layer("local.json", {"api": {"base_url": "https://user:pw12345@api.example.com/v1"}})
        msgs = [m for k, m in self.problems(self.check("dev")) if k == "api.base_url"]
        self.assertTrue(any("looks like a credential" in m for m in msgs), msgs)

    def test_secretish_name_must_be_declared_secret(self):
        self.contract["keys"].append({"name": "api.token", "type": "str", "default": "abc"})
        self.assertIn("api.token", [k for k, _ in self.problems(self.check("dev"))])

    def test_segregation_tripwire_prod_value_in_dev(self):
        self.layer("local.json", {"db": {"host": "db.prod.example.com"}})
        msgs = self.problems(self.check("dev"))
        self.assertTrue(any(k == "db.host" and m.startswith("segregation") for k, m in msgs), msgs)

    def test_segregation_prod_secret_ref_in_dev(self):
        self.layer("local.json", {"db": {"password": "secret://tenant-a/prod/db-password"}})
        self.assertTrue(any(k == "db.password" and "segregation" in m for k, m in self.problems(self.check("dev"))))

    def test_prod_markers_ignored_in_prod(self):
        self.assertEqual(self.check("prod")["errors"], [])

    def test_local_json_refused_in_prod(self):
        self.layer("local.json", {})
        self.assertTrue(any("local.json" in m for _, m in self.problems(self.check("prod"))))

    def test_per_env_override(self):
        self.layer("prod.json", {"log": {"level": "debug"}, "db": {"host": "h", "password": "secret://a/prod/p"},
                                 "api": {"base_url": "https://api.example.com"}})
        self.assertIn(("log.level", "not one of the 3 allowed values"), self.problems(self.check("prod")))
        self.assertEqual(self.check("prod")["values"]["feature.audit_trail"], True)

    def test_coercion(self):
        spec = {"type": "duration"}
        self.assertEqual(cc.coerce(spec, "5m"), (300, None))
        self.assertEqual(cc.coerce({"type": "bool"}, "Yes"), (True, None))
        self.assertEqual(cc.coerce({"type": "int"}, "42"), (42, None))
        self.assertIsNotNone(cc.coerce({"type": "int"}, True)[1])
        self.assertIsNotNone(cc.coerce({"type": "url"}, "example.com")[1])

    def test_bad_contract_exits_2(self):
        self.contract["keys"][0]["type"] = "money"
        rc, _, err = self.run_cli("check", "--config", str(self.write_contract()), "--env", "dev")
        self.assertEqual(rc, 2)
        self.assertIn("unknown type", err)

    def test_unknown_env_exits_2(self):
        rc, _, _ = self.run_cli("check", "--config", str(self.write_contract()), "--env", "staging")
        self.assertEqual(rc, 2)


class TestDotenv(Base):
    def test_parse_and_load_no_overwrite(self):
        f = self.tmp / ".env"
        f.write_text('# c\nexport A=1\nB="two words"\nC=x # trailing\nD=\'lit #\'\nA=dup\n', encoding="utf-8")
        env = {"A": "keep"}
        applied = cc.load_env(f, environ=env)
        self.assertEqual(env, {"A": "keep", "B": "two words", "C": "x", "D": "lit #"})
        self.assertNotIn("A", applied)
        cc.load_env(f, override=True, environ=env)
        self.assertEqual(env["A"], "dup")
        self.assertEqual(cc.load_env(self.tmp / "missing.env", environ=env), {})

    def test_env_diff(self):
        ex = "A=\nB=1\nC=\nC=\n"
        actual = cc.parse_dotenv("A=x\nB=\nB=\nZ=" + SECRET_VALUE + "\n")
        f, rc = cc.env_diff(ex, actual, "", strict=False)
        kinds = {(k, key) for k, key, _ in f}
        self.assertEqual(kinds, {("duplicate", "C"), ("duplicate", "B"), ("missing", "C"), ("empty", "B"), ("extra", "Z")})
        self.assertEqual(rc, 1)
        self.assertEqual(cc.env_diff("A=\n", cc.parse_dotenv("A=1\nZ=2\n"), "", strict=False)[1], 0)
        self.assertEqual(cc.env_diff("A=\n", cc.parse_dotenv("A=1\nZ=2\n"), "", strict=True)[1], 1)

    def test_env_diff_cli_never_prints_values(self):
        (self.tmp / ".env.example").write_text("APP_A=\n", encoding="utf-8")
        (self.tmp / ".env").write_text(f"APP_A={SECRET_VALUE}\nAPP_B={SECRET_VALUE}\n", encoding="utf-8")
        rc, out, _ = self.run_cli("env-diff", "--example", str(self.tmp / ".env.example"), "--env-file", str(self.tmp / ".env"))
        self.assertEqual(rc, 0)
        self.assertIn("EXTRA", out)
        self.assertNotIn(SECRET_VALUE, out)


class TestGenerators(Base):
    def test_example_doc_preflight(self):
        c = cc.load_contract(self.write_contract())
        ex = cc.gen_env_example(c)
        self.assertIn("APP_DB_PASSWORD=\n", ex)
        self.assertIn("APP_DB_PORT=5432", ex)
        self.assertEqual([k for k, _, _ in cc.parse_dotenv(ex)], [cc.env_var(c, k["name"]) for k in c["keys"]])
        doc = cc.gen_doc(c)
        self.assertEqual(doc.count("\n| `"), len(c["keys"]))
        pf = cc.gen_preflight(c, "prod")
        self.assertEqual({x["type"] for x in pf["preflight"]["checks"]}, {"envVarSet"})
        self.assertEqual([x["var"] for x in pf["preflight"]["checks"]], ["APP_DB_HOST", "APP_DB_PASSWORD", "APP_API_BASE_URL"])

    def test_render_refs_only_and_refuses_on_error(self):
        c = cc.load_contract(self.write_contract())
        out = cc.gen_render(c, "prod")
        self.assertIn("APP_DB_PASSWORD=secret://tenant-a/prod/db-password", out)
        self.assertIn("APP_FEATURE_AUDIT_TRAIL=true", out)
        self.layer("dev.json", {"db": {"password": SECRET_VALUE}})
        with self.assertRaises(cc.ConfigError):
            cc.gen_render(cc.load_contract(self.write_contract()), "dev")

    def test_all_loader_templates_render_without_placeholders(self):
        c = cc.load_contract(self.write_contract())
        for lang in cc.LANG_FILES:
            text = cc.gen_loader(c, lang)
            self.assertNotIn("@@", text, lang)
            self.assertIn("APP_DB_HOST", text, lang)


class TestPythonLoaderRuns(Base):
    def _render(self):
        c = cc.load_contract(self.write_contract())
        p = self.tmp / "config_loader.py"
        p.write_text(cc.gen_loader(c, "python"), encoding="utf-8")
        return p

    def _env(self, **extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith("APP_")}
        env.update(extra)
        return env

    def test_python_loader_ok_and_typed(self):
        p = self._render()
        env = self._env(APP_DB_HOST="h", APP_DB_PASSWORD=SECRET_VALUE, APP_API_BASE_URL="https://api.example.com")
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import config_loader as c; d = c.load(); "
                "print(d['db.port'] + 1, d['http.timeout'], d['feature.audit_trail'], repr(d['db.password']))")
        r = subprocess.run([sys.executable, "-c", code, str(self.tmp)], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "5433 30 False Secret(<redacted>)")
        r = subprocess.run([sys.executable, str(p)], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_python_loader_fails_fast_with_all_problems(self):
        p = self._render()
        env = self._env(APP_DB_PORT="x", APP_LOG_LEVEL="trace", APP_DB_PASSWORD="")
        r = subprocess.run([sys.executable, str(p)], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 1)
        for v in ("APP_DB_HOST: required", "APP_DB_PASSWORD: required", "APP_API_BASE_URL: required",
                  "APP_DB_PORT: not a valid int", "APP_LOG_LEVEL: not an allowed value"):
            self.assertIn(v, r.stderr)
        self.assertNotIn("trace", r.stderr)

    @unittest.skipUnless(shutil.which("node"), "node not on PATH")
    def test_node_loader_parity(self):
        c = cc.load_contract(self.write_contract())
        (self.tmp / "configLoader.js").write_text(cc.gen_loader(c, "node"), encoding="utf-8")
        env = self._env(APP_DB_HOST="h", APP_DB_PASSWORD=SECRET_VALUE, APP_API_BASE_URL="https://api.example.com")
        r = subprocess.run(["node", str(self.tmp / "configLoader.js")], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = subprocess.run(["node", str(self.tmp / "configLoader.js")], env=self._env(APP_DB_PORT="x"),
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 1)
        self.assertIn("APP_DB_PORT: not a valid int", r.stderr)


if __name__ == "__main__":
    unittest.main()
