"""Offline tests for notify.py and its vendor payload builders. Network: 127.0.0.1 only."""
from __future__ import annotations

import contextlib
import email
import hashlib
import hmac
import importlib.util
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import notify  # noqa: E402


def load(rel: str):
    path = HERE / rel
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeSMTP:
    instances = []
    refuse = {}

    def __init__(self, host, port, timeout=None, context=None):
        self.host, self.port, self.calls, self.sent = host, port, [], []
        FakeSMTP.instances.append(self)

    def ehlo(self):
        self.calls.append("ehlo")

    def starttls(self, context=None):
        self.calls.append("starttls")

    def login(self, user, pwd):
        self.calls.append(("login", user, pwd))

    def send_message(self, msg, to_addrs=None):
        self.calls.append("send")
        self.sent.append((msg, to_addrs))
        return dict(FakeSMTP.refuse)

    def quit(self):
        self.calls.append("quit")


class Capture(BaseHTTPRequestHandler):
    received = []
    status = 200

    def do_POST(self):  # noqa: N802
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        Capture.received.append((dict(self.headers), body))
        self.send_response(Capture.status)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *a):
        pass


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = notify.main(argv)
    return code, out.getvalue(), err.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        (self.d / "templates").mkdir()
        (self.d / "templates" / "t.md").write_text(
            "Subject: {{job}} is {{status}}\n\nHello,\n{{job}} finished: {{ status }}.\n", encoding="utf-8")
        (self.d / "vars.json").write_text(json.dumps({"job": "nightly", "status": "ok"}), encoding="utf-8")
        self.now = 1_800_000_000.0
        notify.CLOCK = lambda: self.now
        FakeSMTP.instances, FakeSMTP.refuse = [], {}
        notify.SMTP_FACTORY = FakeSMTP
        notify.SMTP_SSL_FACTORY = FakeSMTP
        self.env = {}
        for k in ("NT_USER", "NT_PASS", "NT_SECRET", "NT_URL"):
            os.environ.pop(k, None)

    def tearDown(self):
        notify.CLOCK = __import__("time").time
        notify.SMTP_FACTORY = notify.smtplib.SMTP
        notify.SMTP_SSL_FACTORY = notify.smtplib.SMTP_SSL
        for k in ("NT_USER", "NT_PASS", "NT_SECRET", "NT_URL"):
            os.environ.pop(k, None)
        self.tmp.cleanup()

    def config(self, **over):
        cfg = {
            "from": "notifications@example.com",
            "templates_dir": "templates",
            "outbox_dir": "outbox",
            "allowlist": {"recipients": ["ops@example.org"], "domains": ["example.com"],
                          "webhook_hosts": ["127.0.0.1"]},
            "rate_limit": {"max_per_window": 2, "window_seconds": 60, "state_file": "state.json"},
            "channels": {
                "email": {"type": "smtp", "host": "smtp.example.com", "port": 587,
                          "username_env": "NT_USER", "password_env": "NT_PASS",
                          "to": ["data-owner@example.com"]},
                "drafts": {"type": "outbox", "format": "eml", "to": ["data-owner@example.com"]},
                "notes": {"type": "outbox", "format": "md"},
                "console": {"type": "stdout"},
            },
        }
        cfg.update(over)
        p = self.d / "notify.json"
        p.write_text(json.dumps(cfg), encoding="utf-8")
        return str(p)

    def send(self, cfg, channel, *extra):
        return run(["send", "--config", cfg, "--channel", channel, "--template", "t.md",
                    "--vars", str(self.d / "vars.json"), *extra])


class TestRender(Base):
    def test_render_ok(self):
        code, out, _ = run(["render", "--config", self.config(), "--template", "t.md",
                            "--vars", str(self.d / "vars.json")])
        self.assertEqual(code, 0)
        self.assertIn("Subject: nightly is ok", out)
        self.assertIn("nightly finished: ok.", out)

    def test_unknown_variable_is_exit_2(self):
        code, _, err = run(["render", "--config", self.config(), "--template", "t.md", "--var", "job=x"])
        self.assertEqual(code, 2)
        self.assertIn("unknown variable(s): status", err)

    def test_var_overrides_file(self):
        code, out, _ = run(["render", "--config", self.config(), "--template", "t.md",
                            "--vars", str(self.d / "vars.json"), "--var", "status=failed"])
        self.assertEqual(code, 0)
        self.assertIn("nightly is failed", out)

    def test_missing_template_and_escape(self):
        cfg = self.config()
        self.assertEqual(run(["render", "--config", cfg, "--template", "nope.md"])[0], 2)
        self.assertEqual(run(["render", "--config", cfg, "--template", "../vars.json"])[0], 2)

    def test_template_without_headers(self):
        (self.d / "templates" / "plain.txt").write_text("just {{job}}\n", encoding="utf-8")
        msg = notify.render_template(notify.load_config(self.config()), "plain.txt", {"job": "a"})
        self.assertEqual(msg["subject"], "")
        self.assertEqual(msg["body"].strip(), "just a")


class TestConfig(Base):
    def test_inline_secret_rejected(self):
        cfg = self.config(channels={"w": {"type": "webhook", "url": "https://x.example.com", "secret": "abc"}})
        code, _, err = run(["check", "--config", cfg])
        self.assertEqual(code, 2)
        self.assertIn("secret_env", err)

    def test_plaintext_smtp_needs_opt_in(self):
        cfg = self.config(channels={"e": {"type": "smtp", "host": "h", "tls": "none"}})
        self.assertEqual(run(["check", "--config", cfg])[0], 2)

    def test_check_reports_env_without_values(self):
        os.environ["NT_USER"] = "user-value"
        code, out, _ = run(["check", "--config", self.config()])
        self.assertEqual(code, 0)
        self.assertIn("unset: NT_PASS", out)
        self.assertNotIn("user-value", out)

    def test_unknown_channel(self):
        self.assertEqual(self.send(self.config(), "nope")[0], 2)


class TestOutbox(Base):
    def test_eml_draft(self):
        code, out, _ = self.send(self.config(), "drafts")
        self.assertEqual(code, 0, out)
        files = list((self.d / "outbox").glob("*.eml"))
        self.assertEqual(len(files), 1)
        msg = email.message_from_bytes(files[0].read_bytes())
        self.assertEqual(msg["To"], "data-owner@example.com")
        self.assertEqual(msg["Subject"], "nightly is ok")
        self.assertEqual(msg["X-Unsent"], "1")
        self.assertIn("nightly finished: ok.", msg.get_payload())

    def test_md_note(self):
        code, _, _ = self.send(self.config(), "notes")
        self.assertEqual(code, 0)
        text = next((self.d / "outbox").glob("*.md")).read_text(encoding="utf-8")
        self.assertIn("# nightly is ok", text)
        self.assertIn("DRAFT (not sent)", text)

    def test_allowlist_blocks_draft_too(self):
        code, _, err = self.send(self.config(), "drafts", "--to", "someone@elsewhere.example.net")
        self.assertEqual(code, 1)
        self.assertIn("not on the allowlist", err)
        self.assertFalse((self.d / "outbox").exists() and any((self.d / "outbox").iterdir()))

    def test_exact_recipient_allowed(self):
        self.assertEqual(self.send(self.config(), "drafts", "--to", "ops@example.org")[0], 0)

    def test_empty_allowlist_fails_closed(self):
        cfg = self.config(allowlist={})
        self.assertEqual(self.send(cfg, "drafts")[0], 1)

    def test_stdout(self):
        code, out, _ = self.send(self.config(), "console")
        self.assertEqual(code, 0)
        self.assertIn("Subject: nightly is ok", out)


class TestSmtp(Base):
    def test_default_is_draft_no_connection(self):
        code, out, _ = self.send(self.config(), "email")
        self.assertEqual(code, 0)
        self.assertIn("DRAFT", out)
        self.assertEqual(FakeSMTP.instances, [])
        self.assertEqual(len(list((self.d / "outbox").glob("*.eml"))), 1)

    def test_send_uses_starttls_then_login(self):
        os.environ["NT_USER"], os.environ["NT_PASS"] = "svc-user", "pw-value"
        code, out, err = self.send(self.config(), "email", "--send")
        self.assertEqual(code, 0, err)
        s = FakeSMTP.instances[0]
        self.assertEqual((s.host, s.port), ("smtp.example.com", 587))
        self.assertLess(s.calls.index("starttls"), s.calls.index(("login", "svc-user", "pw-value")))
        msg, to = s.sent[0]
        self.assertEqual(to, ["data-owner@example.com"])
        self.assertIsNone(msg["X-Unsent"])
        self.assertNotIn("pw-value", out + err)

    def test_send_missing_env_is_exit_2(self):
        self.assertEqual(self.send(self.config(), "email", "--send")[0], 2)
        self.assertEqual(FakeSMTP.instances, [])

    def test_rate_limit(self):
        os.environ["NT_USER"], os.environ["NT_PASS"] = "u", "p"
        cfg = self.config()
        self.assertEqual(self.send(cfg, "email", "--send")[0], 0)
        self.assertEqual(self.send(cfg, "email", "--send")[0], 0)
        code, _, err = self.send(cfg, "email", "--send")
        self.assertEqual(code, 1)
        self.assertIn("rate limit", err)
        self.now += 61  # window slides
        self.assertEqual(self.send(cfg, "email", "--send")[0], 0)
        self.assertEqual(len(FakeSMTP.instances), 3)

    def test_drafts_do_not_count_toward_rate_limit(self):
        cfg = self.config()
        for _ in range(5):
            self.assertEqual(self.send(cfg, "email")[0], 0)
        self.assertFalse((self.d / "state.json").exists())

    def test_refused_recipient_is_exit_1(self):
        os.environ["NT_USER"], os.environ["NT_PASS"] = "u", "p"
        FakeSMTP.refuse = {"data-owner@example.com": (550, b"no")}
        self.assertEqual(self.send(self.config(), "email", "--send")[0], 1)


class TestWebhook(Base):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Capture)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        super().setUp()
        Capture.received, Capture.status = [], 200

    def hook_config(self, **ch):
        chan = {"type": "webhook", "url": f"http://127.0.0.1:{self.port}/hook",
                "secret_env": "NT_SECRET", "timestamp_header": "X-Signature-Timestamp"}
        chan.update(ch)
        return self.config(channels={"hook": chan})

    def test_draft_does_not_post(self):
        code, out, _ = self.send(self.hook_config(), "hook")
        self.assertEqual(code, 0)
        self.assertIn("computed at send", out)
        self.assertEqual(Capture.received, [])

    def test_send_signed(self):
        os.environ["NT_SECRET"] = "s3cret"
        code, out, err = self.send(self.hook_config(), "hook", "--send")
        self.assertEqual(code, 0, err)
        headers, body = Capture.received[0]
        ts = headers["X-Signature-Timestamp"]
        self.assertEqual(ts, str(int(self.now)))
        want = "sha256=" + hmac.new(b"s3cret", ts.encode() + b"." + body, hashlib.sha256).hexdigest()
        self.assertEqual(headers["X-Signature-256"], want)
        self.assertEqual(json.loads(body)["subject"], "nightly is ok")
        self.assertNotIn("s3cret", out + err)

    def test_payload_file_and_url_env(self):
        payload = self.d / "card.json"
        payload.write_text(json.dumps({"type": "message", "attachments": []}), encoding="utf-8")
        cfg = self.config(channels={"teams": {"type": "webhook", "url_env": "NT_URL"}})
        os.environ["NT_URL"] = f"http://127.0.0.1:{self.port}/secret-path"
        code, out, _ = run(["send", "--config", cfg, "--channel", "teams", "--payload-file", str(payload),
                            "--send"])
        self.assertEqual(code, 0)
        self.assertNotIn("secret-path", out)
        self.assertEqual(json.loads(Capture.received[0][1]), {"type": "message", "attachments": []})

    def test_host_not_allowlisted(self):
        cfg = self.config(allowlist={"webhook_hosts": ["hooks.example.com"]},
                          channels={"hook": {"type": "webhook", "url": f"http://127.0.0.1:{self.port}/"}})
        self.assertEqual(self.send(cfg, "hook", "--send")[0], 1)
        self.assertEqual(Capture.received, [])

    def test_http_to_non_loopback_rejected(self):
        cfg = self.config(allowlist={"webhook_hosts": ["hooks.example.com"]},
                          channels={"hook": {"type": "webhook", "url": "http://hooks.example.com/x"}})
        self.assertEqual(self.send(cfg, "hook")[0], 2)

    def test_http_error_is_exit_1(self):
        Capture.status = 500
        os.environ["NT_SECRET"] = "x"
        self.assertEqual(self.send(self.hook_config(), "hook", "--send")[0], 1)

    def test_payload_file_only_for_webhook(self):
        p = self.d / "p.json"
        p.write_text("{}", encoding="utf-8")
        code, _, _ = run(["send", "--config", self.config(), "--channel", "console", "--payload-file", str(p)])
        self.assertEqual(code, 2)


class TestVendors(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        (self.d / "body.txt").write_text("All checks passed.", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def quiet(self, fn, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = fn(argv)
        return code, out.getvalue()

    def test_teams_card(self):
        m = load("teams/teams_card.py")
        p = m.build_payload("T", "body", [("Status", "ok")], [("Evidence", "https://example.com/e")])
        att = p["attachments"][0]
        self.assertEqual(att["contentType"], "application/vnd.microsoft.card.adaptive")
        self.assertEqual(att["content"]["body"][2]["facts"][0], {"title": "Status", "value": "ok"})
        with self.assertRaises(ValueError):
            m.build_payload("T", "b", links=[("x", "http://insecure.example.com")])
        out = str(self.d / "card.json")
        code, text = self.quiet(m.main, ["--title", "T", "--text", "b", "--out", out])
        self.assertEqual(code, 0)
        self.assertIn("--payload-file", text)
        self.assertTrue(Path(out).is_file())

    def test_slack_blocks_escape(self):
        m = load("slack/slack_blocks.py")
        p = m.build_payload("T", "<!channel> & go", [("k", "v")], "ctx")
        self.assertEqual(p["blocks"][1]["text"]["text"], "&lt;!channel&gt; &amp; go")
        self.assertEqual(p["blocks"][0]["type"], "header")
        self.assertEqual(len(p["blocks"]), 4)

    def test_ses_request_and_allowlist(self):
        m = load("ses/ses_draft.py")
        out = str(self.d / "req.json")
        code, text = self.quiet(m.main, ["--from", "n@example.com", "--to", "a@example.com", "--subject", "S",
                                         "--body-file", str(self.d / "body.txt"), "--allow-domain",
                                         "example.com", "--out", out])
        self.assertEqual(code, 0)
        req = json.loads(Path(out).read_text(encoding="utf-8"))
        self.assertEqual(req["Destination"]["ToAddresses"], ["a@example.com"])
        self.assertIn("aws sesv2 send-email --cli-input-json file://", text)
        code, _ = self.quiet(m.main, ["--from", "n@example.com", "--to", "a@other.example.net", "--subject", "S",
                                      "--body-file", str(self.d / "body.txt"), "--allow-domain", "example.com"])
        self.assertEqual(code, 2)

    def test_graph_draft_never_sends(self):
        m = load("graph-mail/graph_draft.py")
        msg = m.build_message(["a@example.com"], "S", "b")
        self.assertEqual(msg["toRecipients"][0]["emailAddress"]["address"], "a@example.com")
        argv = m.cli_argv("d.json")
        self.assertTrue(argv[argv.index("--url") + 1].endswith("/me/messages"))
        self.assertFalse(any("send" in a for a in argv))


if __name__ == "__main__":
    unittest.main()
