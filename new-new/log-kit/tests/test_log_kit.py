"""Offline tests for every log-kit variant that can run here: Python (in-process), Node, PowerShell
and sh (subprocess, skipped when the interpreter is missing). All variants are held to the shared
cases in redaction_cases.json."""
import contextvars
import io
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import log_kit  # noqa: E402

CASES = json.loads((ROOT / "tests" / "redaction_cases.json").read_text(encoding="utf-8"))
CONFIG = json.loads((ROOT / "log-kit.example.json").read_text(encoding="utf-8"))


def check_text_case(tc, case, out):
    if "equals" in case:
        tc.assertEqual(out, case["equals"], case["in"])
    if "contains" in case:
        tc.assertIn(case["contains"], out, case["in"])
    if "not_contains" in case:
        tc.assertNotIn(case["not_contains"], out, case["in"])


class PythonRedaction(unittest.TestCase):
    def test_shared_cases(self):
        r = log_kit.Redactor.from_config(CONFIG)
        for c in CASES["text"]:
            check_text_case(self, c, r.text(c["in"]))
        for k in CASES["keys"]["denied"]:
            self.assertTrue(r.key_denied(k), k)
        for k in CASES["keys"]["allowed"]:
            self.assertFalse(r.key_denied(k), k)

    def test_defaults_match_example_config(self):
        self.assertEqual(CONFIG["redaction"]["value_patterns"], log_kit.DEFAULT_VALUE_PATTERNS)
        self.assertEqual(CONFIG["redaction"]["deny_keys"], log_kit.DEFAULT_DENY_KEYS)

    def test_nested_values(self):
        r = log_kit.Redactor()
        self.assertEqual(r.value({"a": {"password": "x", "list": ["Bearer abcdefghijkl"]}}),
                         {"a": {"password": "[REDACTED]", "list": ["[REDACTED]"]}})


class PythonFormatter(unittest.TestCase):
    def setUp(self):
        self.stream = io.StringIO()
        self.log = logging.getLogger("lk-test")
        self.log.propagate = False
        log_kit.setup("svc", "1.0.0", "test", level="debug", stream=self.stream, logger=self.log)

    def lines(self):
        return [json.loads(l) for l in self.stream.getvalue().splitlines()]

    def test_schema_and_extra_fields(self):
        with log_kit.bind("cid-1"):
            self.log.warning("hello password=hunter2", extra={"event": "greet", "api_key": "k", "n": 3, "level": "x"})
        rec = self.lines()[0]
        self.assertRegex(rec["ts"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")
        self.assertEqual((rec["level"], rec["service"], rec["version"], rec["env"]), ("warn", "svc", "1.0.0", "test"))
        self.assertEqual((rec["correlation_id"], rec["event"], rec["n"], rec["api_key"]), ("cid-1", "greet", 3, "[REDACTED]"))
        self.assertNotIn("hunter2", rec["msg"])
        self.assertEqual(len(rec["span_id"]), 16)

    def test_exception_fields(self):
        try:
            raise ValueError("bad token=abc123")
        except ValueError:
            self.log.exception("failed")
        rec = self.lines()[0]
        self.assertEqual((rec["level"], rec["err.type"]), ("error", "ValueError"))
        self.assertNotIn("abc123", rec["err.msg"] + rec["err.stack"])
        self.assertIn("Traceback", rec["err.stack"])

    def test_context_isolated_and_follows_copy_context(self):
        seen = {}
        with log_kit.bind("outer"):
            ctx = contextvars.copy_context()
            t = threading.Thread(target=lambda: seen.setdefault("cid", ctx.run(lambda: log_kit.current()["correlation_id"])))
            t.start()
            t.join()
            with log_kit.bind("inner"):
                self.assertEqual(log_kit.current()["correlation_id"], "inner")
            self.assertEqual(log_kit.current()["correlation_id"], "outer")
        self.assertIsNone(log_kit.current()["correlation_id"])
        self.assertEqual(seen["cid"], "outer")

    def test_headers_in_and_out(self):
        tp = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
        with log_kit.bind(headers={"traceparent": tp}) as cid:
            self.assertEqual(cid, "4bf92f3577b34da6a3ce929d0e0e4736")
            self.assertEqual(log_kit.current()["parent_span_id"], "00f067aa0ba902b7")
            h = log_kit.outgoing_headers()
            self.assertEqual(h["X-Correlation-ID"], cid)
            self.assertRegex(h["traceparent"], rf"^00-{cid}-[0-9a-f]{{16}}-01$")
        with log_kit.bind("plain-id"):
            self.assertRegex(log_kit.outgoing_headers()["traceparent"], r"^00-[0-9a-f]{32}-[0-9a-f]{16}-01$")
        self.assertEqual(log_kit.from_headers({"x-correlation-id": "bad id <>"})[2], "minted")

    def test_timed(self):
        with log_kit.timed(self.log, "db.query", table="t"):
            pass
        with self.assertRaises(KeyError):
            with log_kit.timed(self.log, "db.fail"):
                raise KeyError("x")
        a, b = self.lines()
        self.assertEqual((a["event"], a["table"], a["level"]), ("db.query", "t", "info"))
        self.assertIsInstance(a["duration_ms"], float)
        self.assertEqual((b["level"], b["err.type"]), ("error", "KeyError"))

    def test_http_request_propagates(self):
        seen = {}

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                seen["cid"] = self.headers.get("X-Correlation-ID")
                seen["tp"] = self.headers.get("traceparent")
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *a):
                pass

        srv = HTTPServer(("127.0.0.1", 0), H)
        t = threading.Thread(target=srv.handle_request, daemon=True)
        t.start()
        with log_kit.bind("abc-123"):
            log_kit.http_request(f"http://127.0.0.1:{srv.server_address[1]}/").close()
        t.join(5)
        srv.server_close()
        self.assertEqual(seen["cid"], "abc-123")
        self.assertTrue(seen["tp"].startswith("00-"))


@unittest.skipUnless(shutil.which("node"), "node not on PATH")
class NodeVariant(unittest.TestCase):
    def test_node_suite(self):
        p = subprocess.run(["node", "--test", "node/log_kit.test.js"], cwd=ROOT, capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stdout[-2000:] + p.stderr[-2000:])


PS = shutil.which("powershell") or shutil.which("pwsh")


def psq(path):
    """Single-quoted PowerShell literal (paths may contain an apostrophe)."""
    return "'" + str(path).replace("'", "''") + "'"


@unittest.skipUnless(PS, "PowerShell not on PATH")
class PowerShellVariant(unittest.TestCase):
    def test_write_jsonlog(self):
        script = (
            f". {psq(ROOT / 'powershell' / 'LogKit.ps1')}; "
            f"Initialize-JsonLog -Service svc -Version 1.0.0 -Env test -ConfigPath {psq(ROOT / 'log-kit.example.json')}; "
            "[void](Set-LogCorrelation -Id 'cid-ps'); "
            "Write-JsonLog info 'login password=hunter2' @{ event = 'login'; api_key = 'k'; n = 3; nested = @{ token = 'x'; ok = 1 } }; "
            "try { throw 'boom' } catch { Write-JsonLog error 'failed' @{ event = 'fail' } -ErrorRecord $_ }; "
            "$h = Get-LogHeaders; Write-Output ('TP ' + $h['traceparent']); "
            "$cases = Get-Content -Raw " + psq(ROOT / "tests" / "redaction_cases.json") + " | ConvertFrom-Json; "
            "foreach ($c in $cases.text) { Write-Output ('CASE ' + (ConvertTo-Json -Compress @((Protect-LogText $c.in)))) }; "
            "foreach ($k in $cases.keys.denied) { Write-Output ('DENY ' + $k + ' ' + (Test-DeniedKey $k)) }; "
            "foreach ($k in $cases.keys.allowed) { Write-Output ('ALLOW ' + $k + ' ' + (Test-DeniedKey $k)) }"
        )
        p = subprocess.run([PS, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                           capture_output=True, text=True, timeout=120, encoding="utf-8")
        self.assertEqual(p.returncode, 0, p.stderr)
        out = p.stdout.splitlines()
        recs = [json.loads(l) for l in out if l.startswith("{")]
        a, b = recs
        self.assertEqual((a["level"], a["service"], a["correlation_id"], a["event"], a["n"]), ("info", "svc", "cid-ps", "login", 3))
        self.assertEqual(a["api_key"], "[REDACTED]")
        self.assertEqual(a["nested"]["token"], "[REDACTED]")
        self.assertNotIn("hunter2", a["msg"])
        self.assertEqual(b["err.msg"], "boom")
        self.assertTrue(any(l.startswith("TP 00-") for l in out))
        texts = [json.loads(l[5:])[0] for l in out if l.startswith("CASE ")]
        for case, got in zip(CASES["text"], texts):
            check_text_case(self, case, got)
        self.assertTrue(all(l.endswith("True") for l in out if l.startswith("DENY ")))
        self.assertTrue(all(l.endswith("False") for l in out if l.startswith("ALLOW ")))


SH = shutil.which("sh")


@unittest.skipUnless(SH, "sh not on PATH")
class ShVariant(unittest.TestCase):
    def test_log_json(self):
        script = (". ./sh/log_json.sh; LOG_SERVICE=job; LOG_TS=2026-01-01T00:00:00.000Z; "
                  "LOG_CORRELATION_ID=cid-sh; LOG_SPAN_ID=0011223344556677; "
                  "log_json warn 'say \"hi\" password=hunter2' event=x n=5 api_key=k ok=true "
                  "url=https://u:p@h.example.com/ big=12345678901234567890; "
                  "LOG_LEVEL=error log_json info dropped; log_traceparent")
        p = subprocess.run([SH, "-c", script], cwd=ROOT, capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)
        lines = p.stdout.splitlines()
        self.assertEqual(len(lines), 2, lines)
        rec = json.loads(lines[0])
        self.assertEqual((rec["level"], rec["service"], rec["correlation_id"], rec["n"], rec["ok"]), ("warn", "job", "cid-sh", 5, True))
        self.assertEqual(rec["api_key"], "[REDACTED]")
        self.assertNotIn("hunter2", rec["msg"])
        self.assertNotIn("u:p@", rec["url"])
        self.assertEqual(rec["big"], "12345678901234567890")
        self.assertRegex(lines[1], r"^00-[0-9a-f]{32}-0011223344556677-01$")


if __name__ == "__main__":
    unittest.main()
