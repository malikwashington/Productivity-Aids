"""Offline tests for webhook_intake.py: signatures, HTTP intake on 127.0.0.1, queue semantics, work."""
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import webhook_intake as wi  # noqa: E402

SECRET_ENV = "WI_TEST_SECRET"
SECRET = "test-secret-not-real"


class Clock:
    def __init__(self, t=1_700_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def write_config(tmp, **over):
    cfg = {
        "scheme": "generic",
        "secret_env": [SECRET_ENV, "WI_TEST_SECRET_PREVIOUS"],
        "listen": {"host": "127.0.0.1", "port": 0, "path": "/hooks/test"},
        "max_skew_seconds": 300,
        "max_body_bytes": 1024,
        "queue": {"db": "q.db", "spool_dir": "spool", "visibility_timeout_seconds": 60,
                  "max_attempts": 2, "backoff_seconds": 0, "max_backoff_seconds": 0},
        "dispatch": {"type": "cmd", "argv": ["{python}", "-c", "pass"], "timeout_seconds": 30},
    }
    cfg.update(over)
    path = Path(tmp) / "intake.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return str(path)


class SignatureTests(unittest.TestCase):
    def test_github_documented_vector(self):
        # Example published in GitHub's webhook validation docs.
        sig = wi.compute_signature(wi.SCHEMES["github"], b"It's a Secret to Everybody", b"Hello, World!")
        self.assertEqual(sig, "sha256=757107ea0eb2509fc211221cce984b8a37570b6d7586c22c46f4379c8b043e17")

    def test_generic_binds_timestamp(self):
        s = wi.SCHEMES["generic"]
        sig = wi.compute_signature(s, b"k", b"{}", "100")
        self.assertTrue(wi.verify_signature(s, [b"k"], b"{}", sig, "100"))
        self.assertFalse(wi.verify_signature(s, [b"k"], b"{}", sig, "101"))
        self.assertFalse(wi.verify_signature(s, [b"k"], b"{ }", sig, "100"))
        self.assertFalse(wi.verify_signature(s, [b"k"], b"{}", None, "100"))

    def test_rotation_accepts_either_secret(self):
        s = wi.SCHEMES["generic"]
        sig = wi.compute_signature(s, b"old", b"x", "1")
        self.assertTrue(wi.verify_signature(s, [b"new", b"old"], b"x", sig, "1"))

    def test_timestamp_window(self):
        self.assertIsNone(wi.check_timestamp("1000", 1200, 300))
        self.assertIn("window", wi.check_timestamp("1000", 1400, 300))
        self.assertEqual(wi.check_timestamp("abc", 1, 300), "unparseable timestamp")


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = Clock()
        self.q = wi.Queue(os.path.join(self.tmp.name, "q.db"), max_attempts=2, visibility=60,
                          backoff=10, max_backoff=100, clock=self.clock)

    def tearDown(self):
        self.tmp.cleanup()

    def test_dedup_by_delivery_id(self):
        e1, new1 = self.q.enqueue("d-1", "push", {}, b"{}")
        e2, new2 = self.q.enqueue("d-1", "push", {}, b"{}")
        self.assertEqual(e1, e2)
        self.assertTrue(new1)
        self.assertFalse(new2)
        self.assertEqual(self.q.stats()["jobs"], {"queued": 1})

    def test_lease_ack(self):
        self.q.enqueue("d-1", "push", {}, b"{}")
        job = self.q.lease("w")
        self.assertEqual(job["attempts"], 1)
        self.assertIsNone(self.q.lease("w"))  # invisible while leased
        self.assertTrue(self.q.ack(job["job_id"], job["lease_token"]))
        self.assertFalse(self.q.ack(job["job_id"], job["lease_token"]))
        self.assertEqual(self.q.stats()["jobs"], {"done": 1})

    def test_nack_backoff_then_dead_then_replay(self):
        self.q.enqueue("d-1", "push", {}, b"{}")
        job = self.q.lease("w")
        self.assertEqual(self.q.nack(job["job_id"], job["lease_token"], "boom"), "retry")
        self.assertIsNone(self.q.lease("w"))  # backoff 10s not elapsed
        self.clock.t += 11
        job = self.q.lease("w")
        self.assertEqual(job["attempts"], 2)
        self.assertEqual(self.q.nack(job["job_id"], job["lease_token"], "boom again"), "dead")
        s = self.q.stats()
        self.assertEqual(s["jobs"], {"dead": 1})
        self.assertEqual(s["dead_letters"][0]["last_error"], "boom again")
        self.assertEqual(self.q.replay(None, "ops-role"), [job["job_id"]])
        self.assertEqual(self.q.stats()["dead_letters"], [])
        again = self.q.lease("w")
        self.assertEqual(again["attempts"], 1)

    def test_visibility_timeout_releases_and_dead_letters(self):
        self.q.enqueue("d-1", "push", {}, b"{}")
        first = self.q.lease("w1")
        self.clock.t += 61  # lease expired: visible again
        second = self.q.lease("w2")
        self.assertEqual(second["job_id"], first["job_id"])
        self.assertEqual(second["attempts"], 2)
        self.assertFalse(self.q.ack(first["job_id"], first["lease_token"]))  # stale token
        self.assertEqual(self.q.nack(first["job_id"], first["lease_token"], "x"), "lost")
        self.clock.t += 61  # expired on the last attempt -> dead, not re-leased
        self.assertIsNone(self.q.lease("w3"))
        self.assertIn("visibility timeout", self.q.stats()["dead_letters"][0]["last_error"])


class HttpIntakeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ[SECRET_ENV] = SECRET
        self.clock = Clock()
        self.cfg = wi.load_config(write_config(self.tmp.name))
        self.queue = wi.Queue.from_config(self.cfg, self.clock)
        self.srv = wi.build_server(self.cfg, self.queue, self.clock, port=0)
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()
        self._stderr, sys.stderr = sys.stderr, io.StringIO()

    def tearDown(self):
        sys.stderr = self._stderr
        self.srv.shutdown()
        self.srv.server_close()
        os.environ.pop(SECRET_ENV, None)
        self.tmp.cleanup()

    def post(self, body=b'{"a":1}', delivery="d-1", ts=None, sig=None, path="/hooks/test", extra=None):
        ts = str(int(self.clock.t)) if ts is None else ts
        if sig is None:
            sig = wi.compute_signature(self.cfg["_scheme"], SECRET.encode(), body, ts)
        headers = {"Content-Type": "application/json", "X-Webhook-Timestamp": ts,
                   "X-Webhook-Signature": sig, "X-Webhook-Event": "order.created"}
        if delivery:
            headers["X-Webhook-Delivery"] = delivery
        headers.update(extra or {})
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=body,
                                     headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read() or b"{}")
            finally:
                exc.close()

    def test_accept_then_duplicate(self):
        code, body = self.post()
        self.assertEqual(code, 202)
        self.assertTrue(body["event_id"].startswith("evt_"))
        code, body = self.post()
        self.assertEqual((code, body["status"]), (200, "duplicate"))
        self.assertEqual(self.queue.stats()["jobs"], {"queued": 1})
        stored = self.queue.lease("w")
        con = self.queue._conn()
        try:
            headers = json.loads(con.execute("SELECT headers FROM events").fetchone()[0])
        finally:
            con.close()
        self.assertNotIn("X-Webhook-Signature", headers)
        self.assertEqual(stored["event_type"], "order.created")

    def test_bad_signature(self):
        code, body = self.post(sig="sha256=" + "0" * 64)
        self.assertEqual((code, body["status"]), (401, "rejected"))
        self.assertEqual(self.queue.stats()["rejections"], {"bad signature": 1})

    def test_stale_timestamp(self):
        code, _ = self.post(ts=str(int(self.clock.t) - 301))
        self.assertEqual(code, 401)
        self.assertIn("timestamp outside 300s window", self.queue.stats()["rejections"])

    def test_body_cap(self):
        code, _ = self.post(body=b"x" * 2000)
        self.assertEqual(code, 413)
        self.assertEqual(self.queue.stats()["events"], 0)

    def test_missing_delivery_id(self):
        code, _ = self.post(delivery=None)
        self.assertEqual(code, 400)

    def test_unknown_path_and_health(self):
        self.assertEqual(self.post(path="/other")[0], 404)
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/healthz", timeout=10) as resp:
            self.assertEqual(resp.status, 200)

    def test_missing_secret_fails_closed(self):
        os.environ.pop(SECRET_ENV)
        with self.assertRaises(wi.ConfigError):
            wi.build_server(self.cfg, self.queue, port=0)


class GithubSchemeTests(unittest.TestCase):
    def test_github_scheme_server(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.environ[SECRET_ENV] = SECRET
            cfg = wi.load_config(write_config(tmp, scheme="github"))
            q = wi.Queue.from_config(cfg)
            srv = wi.build_server(cfg, q, port=0)
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            old, sys.stderr = sys.stderr, io.StringIO()
            try:
                body = b'{"zen":"x"}'
                req = urllib.request.Request(
                    f"http://127.0.0.1:{srv.server_address[1]}/hooks/test", data=body, method="POST",
                    headers={"X-Hub-Signature-256": wi.compute_signature(cfg["_scheme"], SECRET.encode(), body),
                             "X-GitHub-Delivery": "72d3162e-cc78-11e3-81ab-4c9367dc0958",
                             "X-GitHub-Event": "ping", "Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=10) as resp:
                    self.assertEqual(resp.status, 202)
            finally:
                sys.stderr = old
                srv.shutdown()
                srv.server_close()
                os.environ.pop(SECRET_ENV, None)


class WorkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.marker = Path(self.tmp.name) / "seen.txt"

    def tearDown(self):
        self.tmp.cleanup()

    def setup_cfg(self, argv, **over):
        cfg = wi.load_config(write_config(self.tmp.name, dispatch={"type": "cmd", "argv": argv}, **over))
        q = wi.Queue.from_config(cfg)
        q.enqueue("d-1", "order.created", {}, b'{"n":1}')
        return cfg, q

    def test_preview_leases_nothing(self):
        cfg, q = self.setup_cfg(["{python}", "-c", "pass", "{idempotency_key}"])
        out = io.StringIO()
        self.assertEqual(wi.work(cfg, q, False, None, False, 0, "w", out), 0)
        self.assertIn("PREVIEW", out.getvalue())
        self.assertEqual(q.stats()["jobs"], {"queued": 1})

    def test_apply_runs_with_idempotency_key(self):
        script = ("import os,sys;open(sys.argv[1],'a').write(os.environ['IDEMPOTENCY_KEY']+'|'+"
                  "open(sys.argv[2]).read()+'|'+str('WI_TEST_SECRET' in os.environ))")
        cfg, q = self.setup_cfg(["{python}", "-c", script, str(self.marker), "{payload_file}"])
        os.environ[SECRET_ENV] = SECRET
        try:
            rc = wi.work(cfg, q, True, None, False, 0, "w", io.StringIO())
        finally:
            os.environ.pop(SECRET_ENV, None)
        self.assertEqual(rc, 0)
        key, payload, leaked = self.marker.read_text().split("|")
        self.assertTrue(key.startswith("evt_"))
        self.assertEqual(payload, '{"n":1}')
        self.assertEqual(leaked, "False")  # intake secret is not passed to handlers
        self.assertEqual(q.stats()["jobs"], {"done": 1})

    def test_failing_command_dead_letters(self):
        cfg, q = self.setup_cfg(["{python}", "-c", "import sys; sys.exit(3)"])
        out = io.StringIO()
        self.assertEqual(wi.work(cfg, q, True, None, False, 0, "w", out), 1)
        s = q.stats()
        self.assertEqual(s["jobs"], {"dead": 1})
        self.assertIn("exit 3", s["dead_letters"][0]["last_error"])
        old, sys.stdout = sys.stdout, io.StringIO()
        try:
            rc = wi.main(["stats", "--config", str(Path(self.tmp.name) / "intake.json"), "--fail-on-dead"])
        finally:
            sys.stdout = old
        self.assertEqual(rc, 1)

    def test_unknown_placeholder_is_config_error(self):
        cfg, q = self.setup_cfg(["{python}", "{nope}"])
        with self.assertRaises(wi.ConfigError):
            wi.work(cfg, q, False, None, False, 0, "w", io.StringIO())

    def test_workflow_sibling_missing_degrades(self):
        cfg = wi.load_config(write_config(self.tmp.name, dispatch={
            "type": "workflow", "workflow": "wf.json", "runner": "missing/workflow_runner.py"}))
        q = wi.Queue.from_config(cfg)
        q.enqueue("d-1", "x", {}, b"{}")
        with self.assertRaises(wi.ConfigError) as ctx:
            wi.work(cfg, q, True, None, False, 0, "w", io.StringIO())
        self.assertIn("workflow-runner sibling not found", str(ctx.exception))
        self.assertEqual(q.stats()["jobs"], {"queued": 1})  # nothing leased

    def test_workflow_dispatch_uses_event_id_as_run_id(self):
        runner = Path(self.tmp.name) / "fake_runner.py"
        runner.write_text("import sys; open(__file__ + '.args', 'w').write(' '.join(sys.argv[1:]))")
        cfg = wi.load_config(write_config(self.tmp.name, dispatch={
            "type": "workflow", "workflow": "wf.json", "runner": str(runner)}))
        q = wi.Queue.from_config(cfg)
        eid, _ = q.enqueue("d-9", "x", {}, b"{}")
        self.assertEqual(wi.work(cfg, q, True, None, False, 0, "w", io.StringIO()), 0)
        args = Path(str(runner) + ".args").read_text()
        self.assertIn(f"--run-id {eid}", args)
        self.assertIn("--param payload_file=", args)

    def test_cli_bad_config_exit_2(self):
        old, sys.stderr = sys.stderr, io.StringIO()
        try:
            self.assertEqual(wi.main(["stats", "--config", str(Path(self.tmp.name) / "nope.json")]), 2)
        finally:
            sys.stderr = old


if __name__ == "__main__":
    unittest.main()
