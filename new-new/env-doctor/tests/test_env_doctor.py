import contextlib
import io
import json
import os
import ssl
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import env_doctor as ed  # noqa: E402

EXAMPLE = Path(__file__).resolve().parents[1] / "env-doctor.example.json"


def fake_runner(outputs):
    def run(argv, timeout=15):
        key = " ".join([os.path.basename(argv[0])] + list(argv[1:]))
        if key not in outputs:
            return SimpleNamespace(stdout="", stderr="", returncode=1)
        v = outputs[key]
        if isinstance(v, Exception):
            raise v
        return SimpleNamespace(stdout=v, stderr="", returncode=0)
    return run


def which_of(*names):
    return lambda n: ("/usr/bin/" + n) if n in names else None


def by_id(findings, fid):
    return next(f for f in findings if f["id"] == fid)


class Versions(unittest.TestCase):
    def test_parse_and_compare(self):
        self.assertEqual(ed.parse_version("Python 3.14.0"), (3, 14, 0))
        self.assertEqual(ed.parse_version('openjdk version "17.0.2" 2022'), (17, 0, 2))
        self.assertIsNone(ed.parse_version("no version"))
        self.assertTrue(ed.version_ok((3, 9), "3.9.0"))
        self.assertFalse(ed.version_ok((3, 8, 10), "3.9"))
        self.assertTrue(ed.version_ok((18, 0, 0), "18"))


class Tools(unittest.TestCase):
    def test_missing_old_ok_and_alternative(self):
        tools = [{"name": "python", "alternatives": ["python3"], "min": "3.9"},
                 {"name": "node", "min": "18"},
                 {"name": "docker", "alternatives": ["podman"], "min": "4"},
                 {"name": "npm", "min": "9", "severity": "warn"}]
        run = fake_runner({"python3 --version": "Python 3.11.4", "node --version": "v16.20.0",
                           "podman --version": "podman version 4.9.1"})
        f = ed.check_tools(tools, run, which_of("python3", "node", "podman"))
        self.assertEqual(by_id(f, "tool:python")["status"], "ok")
        node = by_id(f, "tool:node")
        self.assertEqual(node["status"], "blocker")
        self.assertIn("upgrade", node["fix"])
        self.assertEqual(by_id(f, "tool:docker")["status"], "ok")
        self.assertEqual(by_id(f, "tool:npm")["status"], "warn")  # missing, but only a warning

    def test_runs_resolved_path(self):
        seen = []
        resolved = str(Path(tempfile.gettempdir()) / "npm.cmd")

        def run(argv, timeout=15):
            seen.append(argv)
            return SimpleNamespace(stdout="10.1.0", stderr="", returncode=0)
        f = ed.check_tools([{"name": "npm", "min": "9"}], run, lambda n: resolved if n == "npm" else None)
        self.assertEqual(seen[0][0], resolved)  # .cmd shims must be run by full path on Windows
        self.assertEqual(f[0]["status"], "ok")

    def test_tool_that_fails_to_run(self):
        f = ed.check_tools([{"name": "java", "min": "17"}], fake_runner({"java --version": OSError()}), which_of("java"))
        self.assertEqual(f[0]["status"], "blocker")


class Proxy(unittest.TestCase):
    def test_no_proxy_is_ok(self):
        self.assertEqual(ed.check_proxy({})[0]["status"], "ok")

    def test_credentials_never_printed(self):
        env = {"https_proxy": "http://user:hunter2pass@proxy.example.com:8080"}
        f = ed.check_proxy(env)
        text = json.dumps(f)
        self.assertNotIn("hunter2pass", text)
        self.assertNotIn("user", by_id(f, "proxy:https_proxy")["detail"].replace("<credentials>", ""))
        self.assertEqual(by_id(f, "proxy:https_proxy")["status"], "warn")
        self.assertEqual(by_id(f, "proxy:no_proxy")["status"], "warn")
        self.assertEqual(by_id(f, "proxy:http_proxy")["status"], "warn")

    def test_good_proxy(self):
        env = {"HTTPS_PROXY": "http://proxy.example.com:8080", "HTTP_PROXY": "http://proxy.example.com:8080",
               "NO_PROXY": "localhost,127.0.0.1,.example.com"}
        f = ed.check_proxy(env)
        self.assertTrue(all(x["status"] == "ok" for x in f), f)

    def test_bad_proxy_value(self):
        f = ed.check_proxy({"HTTP_PROXY": "proxy:8080", "NO_PROXY": "localhost,127.0.0.1"})
        self.assertEqual(by_id(f, "proxy:http_proxy")["status"], "blocker")


class CaTrust(unittest.TestCase):
    def test_ca_vars(self):
        with tempfile.TemporaryDirectory() as d:
            pem = Path(d) / "ca.pem"
            pem.write_text("x")
            env = {"REQUESTS_CA_BUNDLE": str(pem), "NODE_EXTRA_CA_CERTS": str(Path(d) / "missing.pem")}
            run = fake_runner({"git config --get http.sslCAInfo": str(pem) + "\n"})
            f = ed.check_ca_vars(env, run, which_of("git"), True)
            self.assertEqual(by_id(f, "ca:REQUESTS_CA_BUNDLE")["status"], "ok")
            self.assertEqual(by_id(f, "ca:NODE_EXTRA_CA_CERTS")["status"], "blocker")
            self.assertEqual(by_id(f, "ca:SSL_CERT_FILE")["status"], "skip")
            self.assertEqual(by_id(f, "ca:git-http.sslCAInfo")["status"], "ok")
            self.assertNotIn(str(pem), json.dumps(f))  # paths of CA vars are not echoed either

    def test_required_but_nothing_set(self):
        f = ed.check_ca_vars({}, fake_runner({}), which_of(), True)
        self.assertEqual(by_id(f, "ca:any")["status"], "warn")

    def test_verify_offline_skips(self):
        called = []
        f = ed.check_ca_verify("https://internal.example.com/", {}, False, lambda *a: called.append(a))
        self.assertEqual(f["status"], "skip")
        self.assertEqual(called, [])

    def test_verify_online_paths(self):
        ok = ed.check_ca_verify("https://internal.example.com/", {}, True, lambda u, c: (200, {}))
        self.assertEqual(ok["status"], "ok")

        def untrusted(u, c):
            e = ssl.SSLCertVerificationError("bad")
            e.verify_message = "unable to get local issuer certificate"
            raise e
        bad = ed.check_ca_verify("https://internal.example.com/", {}, True, untrusted)
        self.assertEqual(bad["status"], "blocker")
        self.assertIn("corporate-ca", bad["fix"])

        def down(u, c):
            raise OSError("unreachable")
        self.assertEqual(ed.check_ca_verify("https://internal.example.com/", {}, True, down)["status"], "warn")

    def test_context_receives_bundle(self):
        seen = {}

        def opener(u, ctx):
            seen["ctx"] = ctx
            return 200, {}
        ed.check_ca_verify("https://internal.example.com/", {}, True, opener)
        self.assertIsInstance(seen["ctx"], ssl.SSLContext)
        self.assertEqual(seen["ctx"].verify_mode, ssl.CERT_REQUIRED)


class Network(unittest.TestCase):
    def test_indexes(self):
        urls = ["https://mirror.example.com/simple/"]
        self.assertEqual(ed.check_indexes(urls, {}, False, None)[0]["status"], "skip")
        self.assertEqual(ed.check_indexes(urls, {}, True, lambda u, c: (200, {}))[0]["status"], "ok")

        def boom(u, c):
            raise OSError()
        self.assertEqual(ed.check_indexes(urls, {}, True, boom)[0]["status"], "blocker")

    def test_clock(self):
        hdr = {"Date": "Wed, 16 Dec 2026 12:00:00 GMT"}
        server = 1797422400.0  # that instant
        op = lambda u, c: (200, hdr)  # noqa: E731
        self.assertEqual(ed.check_clock("https://t.example.com", True, op, 120, now=lambda: server + 30)["status"], "ok")
        skew = ed.check_clock("https://t.example.com", True, op, 120, now=lambda: server + 600)
        self.assertEqual(skew["status"], "blocker")
        self.assertIn("+600s", skew["detail"])
        self.assertEqual(ed.check_clock("https://t.example.com", False, op, 120)["status"], "skip")
        self.assertEqual(ed.check_clock("https://t.example.com", True, lambda u, c: (200, {}), 120)["status"], "warn")


class Local(unittest.TestCase):
    def test_long_paths(self):
        self.assertEqual(ed.check_long_paths("linux")["status"], "skip")
        self.assertEqual(ed.check_long_paths("win32", reader=lambda: 1)["status"], "ok")
        self.assertEqual(ed.check_long_paths("win32", reader=lambda: 0)["status"], "warn")

        def denied():
            raise OSError()
        self.assertEqual(ed.check_long_paths("win32", reader=denied)["status"], "warn")

    @unittest.skipUnless(sys.platform.startswith("win"), "winreg only on Windows")
    def test_long_paths_real_registry(self):
        self.assertIn(ed.check_long_paths()["status"], ("ok", "warn"))

    def test_write_and_disk(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(ed.check_write(Path(d))["status"], "ok")
            self.assertEqual(os.listdir(d), [])  # probe file cleaned up
            self.assertEqual(ed.check_write(Path(d) / "nope")["status"], "blocker")
            big = SimpleNamespace(free=50 * 1024 ** 3)
            small = SimpleNamespace(free=1 * 1024 ** 3)
            self.assertEqual(ed.check_disk(Path(d), 5, usage=lambda p: big)["status"], "ok")
            self.assertEqual(ed.check_disk(Path(d), 5, usage=lambda p: small)["status"], "blocker")

    def test_autocrlf(self):
        run = fake_runner({"git config --get core.autocrlf": "true\n"})
        self.assertEqual(ed.check_autocrlf("input", run, which_of("git"))["status"], "warn")
        self.assertEqual(ed.check_autocrlf("true", run, which_of("git"))["status"], "ok")
        self.assertEqual(ed.check_autocrlf("input", run, which_of())["status"], "skip")


class Preflight(unittest.TestCase):
    def test_emit_shape_and_roundtrip(self):
        cfg = ed.load_config(EXAMPLE)
        doc = ed.to_preflight(cfg["stacks"]["base"] + cfg["stacks"]["node"], cfg, Path("."))
        checks = doc["preflight"]["checks"]
        self.assertTrue(all(c["type"] in ed.PREFLIGHT_TYPES and "name" in c for c in checks))
        self.assertIn({"name": "node on PATH", "type": "commandExists", "command": "node"}, checks)
        self.assertIn({"name": "<APP_CONFIG_ENV_VAR> set", "type": "envVarSet", "var": "<APP_CONFIG_ENV_VAR>"}, checks)

    def test_consume(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "present.txt").write_text("x")
            doc = {"preflight": {"checks": [
                {"name": "file", "type": "pathExists", "path": "present.txt"},
                {"name": "gone", "type": "pathExists", "path": "absent.txt"},
                {"name": "git", "type": "commandExists", "command": "git"},
                {"name": "var", "type": "envVarSet", "var": "SECRET_THING"},
                {"name": "fresh", "type": "fileFreshness", "path": "present.txt", "maxAgeHours": 1},
                {"name": "cmd", "type": "command", "run": ["tool", "ok"]},
                {"name": "weird", "type": "teleport"}]}}
            env = {"SECRET_THING": "do-not-print-me"}
            f = ed.run_preflight(doc, Path(d), env, fake_runner({"tool ok": ""}), which_of("git"))
            st = {x["id"]: x["status"] for x in f}
            self.assertEqual(st["preflight:file"], "ok")
            self.assertEqual(st["preflight:gone"], "blocker")
            self.assertEqual(st["preflight:git"], "ok")
            self.assertEqual(st["preflight:var"], "ok")
            self.assertEqual(st["preflight:fresh"], "ok")
            self.assertEqual(st["preflight:cmd"], "ok")
            self.assertEqual(st["preflight:weird"], "blocker")
            self.assertNotIn("do-not-print-me", json.dumps(f))

    def test_empty_fails_closed(self):
        with self.assertRaises(ed.ConfigError):
            ed.run_preflight({"preflight": {"checks": []}}, Path("."), {}, None, None)


class Cli(unittest.TestCase):
    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = ed.main(argv)
        return rc, out.getvalue(), err.getvalue()

    def test_bad_config_exit_2(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.json"
            p.write_text("{not json")
            self.assertEqual(self.run_main(["--config", str(p)])[0], 2)
            p.write_text(json.dumps({"stacks": {"x": [{"name": "a", "min": "v1"}]}}))
            self.assertEqual(self.run_main(["--config", str(p)])[0], 2)
            p.write_text(json.dumps({"stacks": {}}))
            self.assertEqual(self.run_main(["--config", str(p), "--stack", "cobol"])[0], 2)

    def test_json_offline_and_exit_codes(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = {"stacks": {"base": [{"name": "python", "min": "3.0"}]}, "min_free_gb": 0}
            p = Path(d) / "c.json"
            p.write_text(json.dumps(cfg))
            pf = Path(d) / "pf.json"
            rc, out, _ = self.run_main(["--config", str(p), "--target-dir", d, "--json", "--emit-preflight", str(pf)])
            doc = json.loads(out)
            self.assertFalse(doc["online"])
            self.assertEqual(rc, 1 if doc["summary"]["blocker"] else 0)
            self.assertIn("preflight", json.loads(pf.read_text()))
            cfg["stacks"]["base"].append({"name": "definitely-not-a-real-tool-xyz"})
            p.write_text(json.dumps(cfg))
            rc, out, _ = self.run_main(["--config", str(p), "--target-dir", d])
            self.assertEqual(rc, 1)
            self.assertIn("fix:", out)

    def test_example_config_loads(self):
        cfg = ed.load_config(EXAMPLE)
        self.assertIn("python", cfg["stacks"])


if __name__ == "__main__":
    unittest.main()
