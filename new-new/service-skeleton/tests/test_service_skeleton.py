"""Offline tests: the Python service on an ephemeral 127.0.0.1 port, the conform checker against it,
and (when node is on PATH) the Node variant's own test suite."""
import io
import json
import shutil
import socket
import subprocess
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "python"))

import service  # noqa: E402
import service_skeleton  # noqa: E402


def call(base, path, method="GET", body=None, headers=None):
    req = urllib.request.Request(base + path, data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, dict(r.headers), json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        with e:
            return e.code, dict(e.headers), json.loads(e.read() or b"null")


class Running:
    def __init__(self, checks=None, **overrides):
        raw = {"port": 0, "version": "1.2.3", "commit": "abc1234", "build_time": "2026-01-01T00:00:00Z",
               "log_level": "debug", "request_timeout_s": 1.0, "max_body_bytes": 1024}
        raw.update(overrides)
        cfg, errors = service.validate_config(raw)
        assert not errors, errors
        self.stream = io.StringIO()
        self.server = service.make_server(cfg, checks if checks is not None else service.default_checks(), self.stream)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)

    def __enter__(self):
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.port}"
        return self

    def __exit__(self, *exc):
        if not self.server.svc.draining.is_set():
            self.server.graceful_stop()

    def logs(self):
        return [json.loads(l) for l in self.stream.getvalue().splitlines() if l.strip()]


class ConfigTests(unittest.TestCase):
    def test_all_errors_listed(self):
        _, errors = service.validate_config({"port": "x", "name": "Bad Name", "log_level": "loud",
                                             "max_body_bytes": 0, "request_timeout_s": -1, "extra": 1})
        self.assertGreaterEqual(len(errors), 6, errors)
        self.assertIn("unknown key: extra", errors)

    def test_env_overrides_file(self):
        cfg, errors = service.load_config(None, {"SERVICE_PORT": "9090", "SERVICE_ENV": "test"})
        self.assertEqual(errors, [])
        self.assertEqual((cfg["port"], cfg["env"]), (9090, "test"))

    def test_main_exits_2_on_bad_config(self):
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "c.json")
            with open(p, "w") as fh:
                json.dump({"port": 99999}, fh)
            self.assertEqual(service.main(["--config", p, "--check-config"]), 2)


class CorrelationTests(unittest.TestCase):
    def test_sources(self):
        self.assertEqual(service.correlation_from({"X-Correlation-ID": "abc-1"})[0], "abc-1")
        cid, parent, src = service.correlation_from(
            {"traceparent": "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"})
        self.assertEqual((cid, parent, src), ("4bf92f3577b34da6a3ce929d0e0e4736", "00f067aa0ba902b7", "traceparent"))
        cid, _, src = service.correlation_from({"X-Correlation-ID": "bad value<>"})
        self.assertEqual(src, "minted")
        self.assertRegex(cid, r"^[0-9a-f]{32}$")


class ServiceTests(unittest.TestCase):
    def test_contract_and_items(self):
        state = {"ok": True}
        checks = {"db": lambda: (state["ok"], "" if state["ok"] else "down"),
                  "boom": lambda: True}
        with Running(checks) as r:
            st, hd, body = call(r.base, "/healthz", headers={"X-Correlation-ID": "cid-123"})
            self.assertEqual((st, body), (200, {"status": "ok"}))
            self.assertEqual(hd["X-Correlation-ID"], "cid-123")
            st, _, body = call(r.base, "/readyz")
            self.assertEqual((st, body["status"]), (200, "ready"))
            self.assertEqual(sorted(body["checks"][0]), ["detail", "ms", "name", "ok"])
            state["ok"] = False
            st, _, body = call(r.base, "/readyz")
            self.assertEqual((st, body["status"]), (503, "not_ready"))
            state["ok"] = True
            st, _, body = call(r.base, "/version")
            self.assertEqual(body, {"name": "example-service", "version": "1.2.3", "commit": "abc1234",
                                    "build_time": "2026-01-01T00:00:00Z"})

            js = {"Content-Type": "application/json"}
            st, _, body = call(r.base, "/api/v1/items", "POST", json.dumps({"name": "widget", "quantity": 2}).encode(), js)
            self.assertEqual((st, body["id"], body["tags"]), (201, 1, []))
            st, _, body = call(r.base, "/api/v1/items", "POST", json.dumps({"quantity": -1, "x": 1}).encode(), js)
            self.assertEqual(st, 400)
            self.assertEqual(len(body["errors"]), 3)
            st, _, _ = call(r.base, "/api/v1/items", "POST", b"{nope", js)
            self.assertEqual(st, 400)
            st, _, _ = call(r.base, "/api/v1/items", "POST", b"{}", {"Content-Type": "text/plain"})
            self.assertEqual(st, 415)
            st, _, _ = call(r.base, "/api/v1/items", "POST", json.dumps({"name": "x" * 2000}).encode(), js)
            self.assertEqual(st, 413)
            st, _, body = call(r.base, "/api/v1/items")
            self.assertEqual(len(body["items"]), 1)
            st, _, body = call(r.base, "/api/v1/items/1")
            self.assertEqual(body["name"], "widget")
            st, _, _ = call(r.base, "/api/v1/items/42")
            self.assertEqual(st, 404)
            st, hd, _ = call(r.base, "/healthz", "DELETE")
            self.assertEqual((st, hd["Allow"]), (405, "GET"))
            st, _, _ = call(r.base, "/nope")
            self.assertEqual(st, 404)
        logs = r.logs()
        req = [l for l in logs if l.get("correlation_id") == "cid-123"]
        self.assertEqual(req[0]["event"], "http.request")
        self.assertIsInstance(req[0]["duration_ms"], float)
        for l in logs:
            self.assertTrue({"ts", "level", "msg", "service", "version", "env"} <= set(l))

    def test_failing_check_is_contained(self):
        def explode():
            raise RuntimeError("no route to dependency")
        with Running({"dep": explode}) as r:
            st, _, body = call(r.base, "/readyz")
            self.assertEqual(st, 503)
            self.assertIn("RuntimeError", body["checks"][0]["detail"])

    def test_request_timeout(self):
        with Running() as r:
            s = socket.create_connection(("127.0.0.1", r.server.port), timeout=5)
            s.sendall(b"POST /api/v1/items HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
                      b"Content-Length: 50\r\n\r\n{\"name\"")
            data = s.recv(4096).decode()
            s.close()
            self.assertIn(" 408 ", data.splitlines()[0])

    def test_graceful_shutdown_flips_ready_and_drains(self):
        gate = threading.Event()
        with Running({"slow": lambda: gate.wait(5) or True}) as r:
            result = {}
            t = threading.Thread(target=lambda: result.setdefault("r", call(r.base, "/readyz")))
            t.start()
            time.sleep(0.2)                       # the request is now in flight
            stopper = threading.Thread(target=lambda: result.setdefault("drained", r.server.graceful_stop()))
            stopper.start()
            time.sleep(0.2)
            self.assertTrue(r.server.svc.draining.is_set())
            gate.set()
            t.join(5)
            stopper.join(5)
            self.assertTrue(result["drained"])
            self.assertEqual(result["r"][0], 503)  # drained request still answered, as not_ready
        self.assertTrue(any(l.get("event") == "shutdown.end" and l["drained"] for l in r.logs()))


class ConformTests(unittest.TestCase):
    def test_conform_passes_against_python_service(self):
        with Running() as r:
            results = service_skeleton.conform(r.base)
        failed = [w for ok, w in results if not ok]
        self.assertEqual(failed, [])
        self.assertGreater(len(results), 10)

    def test_conform_detects_violation(self):
        with Running() as r:
            r.server.svc.cfg["commit"] = ""
            results = service_skeleton.conform(r.base)
        self.assertIn("/version.commit is a non-empty string", [w for ok, w in results if not ok])


@unittest.skipUnless(shutil.which("node"), "node not on PATH")
class NodeVariantTests(unittest.TestCase):
    def test_node_suite(self):
        p = subprocess.run(["node", "--test", "node/service.test.js"], cwd=ROOT, capture_output=True,
                           text=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stdout[-2000:] + p.stderr[-2000:])


@unittest.skipUnless(shutil.which("powershell") or shutil.which("pwsh"), "PowerShell not on PATH")
class PowerShellVariantTests(unittest.TestCase):
    def test_powershell_conforms(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        exe = shutil.which("powershell") or shutil.which("pwsh")
        proc = subprocess.Popen([exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                 str(ROOT / "powershell" / "service.ps1"), "-Port", str(port),
                                 "-MaxRequests", "3", "-Commit", "abc1234"],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            base, deadline = f"http://localhost:{port}", time.time() + 30
            while time.time() < deadline:
                if proc.poll() is not None:
                    self.skipTest("HttpListener could not start: " + proc.stderr.read()[-300:])
                try:
                    socket.create_connection(("localhost", port), timeout=0.5).close()
                    break
                except OSError:
                    time.sleep(0.3)
            results = service_skeleton.conform(base, timeout=10)
            self.assertEqual([w for ok, w in results if not ok], [])
            out, _ = proc.communicate(timeout=30)
            self.assertIn('"event":"shutdown.end"', out)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()


if __name__ == "__main__":
    unittest.main()
