"""Offline tests for smoke_probe.py: a local http.server on 127.0.0.1 in a thread."""
import contextlib
import io
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import smoke_probe as sp  # noqa: E402

TOKEN = "t0ken-not-for-print"
STATE = {"flaky": 0}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj=None, raw=None, headers=None):
        body = raw if raw is not None else json.dumps(obj).encode()
        self.send_response(code)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        p = self.path
        if p == "/health":
            self._send(200, {"status": "ok", "checks": [{"name": "db", "ok": True}], "build": "1.4.2"})
        elif p == "/version":
            self._send(200, {"digest": "sha256:abc123", "version": "1.4.2"})
        elif p == "/slow":
            time.sleep(0.3)
            self._send(200, {"status": "ok"})
        elif p == "/flaky":
            STATE["flaky"] += 1
            self._send(503 if STATE["flaky"] < 3 else 200, {"n": STATE["flaky"]})
        elif p == "/auth":
            ok = self.headers.get("Authorization") == "Bearer " + TOKEN
            self._send(200 if ok else 401, {"auth": ok})
        elif p == "/redirect":
            self._send(302, raw=b"", headers={"Location": "/health"})
        elif p == "/text":
            self._send(200, raw=b"service ready v1.4.2")
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        data = json.loads(self.rfile.read(n) or b"{}")
        self._send(201, {"echo": data})


def closed_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class SmokeProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.srv.server_address[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        # never route the loopback test server through a proxy
        os.environ["NO_PROXY"] = "127.0.0.1,localhost"
        os.environ["no_proxy"] = "127.0.0.1,localhost"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        STATE["flaky"] = 0

    def tearDown(self):
        self.tmp.cleanup()

    def cfg(self, probes, **defaults):
        d = {"retries": 0, "backoff_s": 0.01, "max_ms": 2000, "timeout_s": 3}
        d.update(defaults)
        path = self.dir / "probes.json"
        path.write_text(json.dumps({"defaults": d, "probes": probes}))
        return str(path)

    def main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = sp.main(argv)
        return rc, out.getvalue() + err.getvalue()

    # ---- JSONPath-lite / asserts
    def test_json_path(self):
        doc = {"a": {"b": [{"c": 1}]}, "x-y": 2}
        self.assertEqual(sp.json_path(doc, "$.a.b[0].c"), 1)
        self.assertEqual(sp.json_path(doc, "$['x-y']"), 2)
        self.assertIs(sp.json_path(doc, "$.a.b[5]"), sp._MISSING)
        with self.assertRaises(sp.ConfigError):
            sp.json_path(doc, "a.b")

    def test_asserts(self):
        body = json.dumps({"status": "ok", "n": 3})
        self.assertEqual(sp.check_asserts([{"path": "$.status", "equals": "ok"},
                                           {"path": "$.n", "regex": r"^\d$"},
                                           {"path": "$.gone", "exists": False},
                                           {"regex": "status"}], body), [])
        fails = sp.check_asserts([{"path": "$.status", "equals": "down"}, {"path": "$.gone"}], body)
        self.assertEqual(len(fails), 2)

    # ---- run
    def test_run_all_pass_with_json_and_junit(self):
        cfg = self.cfg([
            {"name": "health", "url": self.base + "/health",
             "asserts": [{"path": "$.status", "equals": "ok"}, {"path": "$.checks[0].ok", "equals": True}]},
            {"name": "text", "url": self.base + "/text", "asserts": [{"regex": r"ready v\d"}]},
            {"name": "post", "url": self.base + "/echo", "json_body": {"k": 1}, "expect_status": 201,
             "asserts": [{"path": "$.echo.k", "equals": 1}]},
            {"name": "port", "type": "tcp", "host": "127.0.0.1", "port": self.port},
            {"name": "cmd", "type": "command", "argv": [sys.executable, "-c", "print('alive')"],
             "stdout_regex": "alive"},
            {"name": "version", "type": "version", "url": self.base + "/version",
             "expect_digest": "sha256:abc123"},
        ])
        j, x = str(self.dir / "r.json"), str(self.dir / "r.xml")
        rc, out = self.main(["run", "--config", cfg, "--json", j, "--junit", x])
        self.assertEqual(rc, 0, out)
        self.assertIn("6/6 probes passed", out)
        self.assertTrue(json.loads(Path(j).read_text())["ok"])
        root = ET.parse(x).getroot()
        self.assertEqual(root.get("tests"), "6")
        self.assertEqual(root.get("failures"), "0")

    def test_failures_exit_1_and_junit_failure(self):
        cfg = self.cfg([
            {"name": "missing", "url": self.base + "/nope"},
            {"name": "slow", "url": self.base + "/slow", "max_ms": 50},
            {"name": "closed", "type": "tcp", "host": "127.0.0.1", "port": closed_port(), "timeout_s": 1},
            {"name": "badexit", "type": "command", "argv": [sys.executable, "-c", "raise SystemExit(3)"]},
            {"name": "wrongver", "type": "version", "url": self.base + "/version", "expect_digest": "sha256:zzz"},
        ])
        x = str(self.dir / "r.xml")
        rc, out = self.main(["run", "--config", cfg, "--junit", x])
        self.assertEqual(rc, 1)
        self.assertIn("status 404", out)
        self.assertIn("max_ms", out)
        self.assertIn("exit 3", out)
        self.assertIn("sha256:zzz", out)
        self.assertEqual(ET.parse(x).getroot().get("failures"), "5")

    def test_retries_with_backoff(self):
        cfg = self.cfg([{"name": "flaky", "url": self.base + "/flaky", "retries": 3}])
        rc, out = self.main(["run", "--config", cfg])
        self.assertEqual(rc, 0, out)
        self.assertIn("after 3 attempts", out)

    def test_overall_deadline_stops_retries(self):
        cfg = self.cfg([{"name": "flaky", "url": self.base + "/flaky", "retries": 5, "backoff_s": 5}],
                       deadline_s=1)
        t0 = time.monotonic()
        rc, out = self.main(["run", "--config", cfg])
        self.assertEqual(rc, 1)
        self.assertLess(time.monotonic() - t0, 3)
        self.assertIn("deadline", out)

    def test_header_from_env_never_printed(self):
        cfg = self.cfg([{"name": "auth", "url": self.base + "/auth",
                         "headers_env": {"Authorization": "SMOKE_TEST_TOKEN"},
                         "header_prefix": {"Authorization": "Bearer "}}])
        j = str(self.dir / "r.json")
        os.environ.pop("SMOKE_TEST_TOKEN", None)
        rc, out = self.main(["run", "--config", cfg])
        self.assertEqual(rc, 1)
        self.assertIn("env var not set: SMOKE_TEST_TOKEN", out)
        os.environ["SMOKE_TEST_TOKEN"] = TOKEN
        try:
            rc, out = self.main(["run", "--config", cfg, "--json", j])
        finally:
            os.environ.pop("SMOKE_TEST_TOKEN", None)
        self.assertEqual(rc, 0, out)
        self.assertNotIn(TOKEN, out)
        self.assertNotIn(TOKEN, Path(j).read_text())

    def test_version_digest_from_env(self):
        cfg = self.cfg([{"name": "v", "type": "version", "url": self.base + "/version",
                         "expect_digest_env": "SMOKE_EXPECT_DIGEST"}])
        os.environ["SMOKE_EXPECT_DIGEST"] = "sha256:abc123"
        try:
            rc, out = self.main(["run", "--config", cfg])
        finally:
            os.environ.pop("SMOKE_EXPECT_DIGEST")
        self.assertEqual(rc, 0, out)

    def test_no_redirect(self):
        cfg = self.cfg([{"name": "r", "url": self.base + "/redirect", "follow_redirects": False,
                         "expect_status": 302},
                        {"name": "f", "url": self.base + "/redirect",
                         "asserts": [{"path": "$.status", "equals": "ok"}]}])
        rc, out = self.main(["run", "--config", cfg])
        self.assertEqual(rc, 0, out)

    def test_only_filter_and_bad_config(self):
        cfg = self.cfg([{"name": "health", "url": self.base + "/health"},
                        {"name": "missing", "url": self.base + "/nope"}])
        self.assertEqual(self.main(["run", "--config", cfg, "--only", "health"])[0], 0)
        self.assertEqual(self.main(["run", "--config", cfg, "--only", "ghost"])[0], 2)
        self.assertEqual(self.main(["run", "--config", str(self.dir / "none.json")])[0], 2)
        bad = self.cfg([{"name": "c", "type": "command", "argv": "echo hi"}])
        self.assertEqual(self.main(["run", "--config", bad])[0], 2)
        dup = self.cfg([{"name": "a", "url": "x"}, {"name": "a", "url": "y"}])
        self.assertEqual(self.main(["run", "--config", dup])[0], 2)

    def test_example_config_is_valid(self):
        cfg = sp.load_config(str(HERE.parent / "smoke-probe.example.json"))
        self.assertGreaterEqual(len(cfg["probes"]), 4)

    # ---- watch
    def test_watch_appends_jsonl(self):
        cfg = self.cfg([{"name": "health", "url": self.base + "/health"}])
        out = self.dir / "uptime.jsonl"
        rc, _ = self.main(["watch", "--config", cfg, "--every", "0", "--count", "3", "--out", str(out)])
        self.assertEqual(rc, 0)
        lines = [json.loads(l) for l in out.read_text().splitlines()]
        self.assertEqual(len(lines), 3)
        self.assertTrue(all(l["ok"] for l in lines))

    # ---- load
    def test_load_percentiles(self):
        cfg = self.cfg([{"name": "health", "url": self.base + "/health"}])
        j = str(self.dir / "load.json")
        rc, out = self.main(["load", "--config", cfg, "--probe", "health", "--rps", "20",
                             "--duration", "1", "--concurrency", "4", "--json", j])
        self.assertEqual(rc, 0, out)
        s = json.loads(Path(j).read_text())
        self.assertEqual(s["requests"], 20)
        self.assertEqual(s["errors"], 0)
        self.assertLessEqual(s["p50_ms"], s["p95_ms"])
        self.assertLessEqual(s["p95_ms"], s["p99_ms"])

    def test_load_error_rate_breach_and_ceiling(self):
        cfg = self.cfg([{"name": "missing", "url": self.base + "/nope"},
                        {"name": "port", "type": "tcp", "host": "127.0.0.1", "port": 1}])
        rc, out = self.main(["load", "--config", cfg, "--probe", "missing", "--rps", "5", "--duration", "1"])
        self.assertEqual(rc, 1)
        self.assertIn("error_rate", out)
        self.assertEqual(self.main(["load", "--config", cfg, "--probe", "missing",
                                    "--rps", str(sp.MAX_RPS + 1), "--duration", "1"])[0], 2)
        self.assertEqual(self.main(["load", "--config", cfg, "--probe", "missing",
                                    "--concurrency", str(sp.MAX_CONCURRENCY + 1)])[0], 2)
        self.assertEqual(self.main(["load", "--config", cfg, "--probe", "port"])[0], 2)

    def test_percentile(self):
        vals = sorted(float(i) for i in range(1, 101))
        self.assertEqual(sp.percentile(vals, 50), 50.0)
        self.assertEqual(sp.percentile(vals, 99), 99.0)
        self.assertEqual(sp.percentile([], 95), 0.0)

    # ---- from-openapi
    def test_from_openapi(self):
        spec = {"openapi": "3.0.0", "paths": {
            "/health": {"get": {"operationId": "getHealth", "responses": {"200": {}}}},
            "/items/{id}": {"get": {"responses": {"200": {}}}},
            "/search": {"get": {"parameters": [{"name": "q", "in": "query", "required": True}]}},
            "/status/live": {"get": {"responses": {"204": {}}}},
            "/submit": {"post": {}},
        }}
        sf, of = self.dir / "spec.json", self.dir / "gen.json"
        sf.write_text(json.dumps(spec))
        rc, _ = self.main(["from-openapi", str(sf), "--base-url", "https://svc.example.com/", "--out", str(of)])
        self.assertEqual(rc, 0)
        probes = json.loads(of.read_text())["probes"]
        self.assertEqual([p["url"] for p in probes],
                         ["https://svc.example.com/health", "https://svc.example.com/status/live"])
        self.assertEqual(probes[1]["expect_status"], 204)
        self.assertEqual(probes[0]["name"], "getHealth")
        sp.load_config(str(of))


if __name__ == "__main__":
    unittest.main()
