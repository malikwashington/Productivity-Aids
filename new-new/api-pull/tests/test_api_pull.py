"""Offline tests: a local http.server on 127.0.0.1 serves every pagination style plus a 429."""
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import api_pull as ap  # noqa: E402

RECORDS = [{"id": i, "name": f"item-{i}"} for i in range(1, 8)]  # 7 fake records
STATE = {"hits": 0, "throttled": False, "seen_auth": []}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, headers=None):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        STATE["hits"] += 1
        u = urllib.parse.urlsplit(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        STATE["seen_auth"].append(self.headers.get("Authorization"))
        if u.path == "/throttle" and not STATE["throttled"]:
            STATE["throttled"] = True
            return self._send(429, {"error": "slow down"}, {"Retry-After": "0"})
        if u.path in ("/page", "/throttle"):
            n, size = int(q.get("page", 1)), int(q.get("per_page", 3))
            return self._send(200, {"data": RECORDS[(n - 1) * size:n * size]})
        if u.path == "/offset":
            o, lim = int(q.get("offset", 0)), int(q.get("limit", 3))
            return self._send(200, {"items": RECORDS[o:o + lim]})
        if u.path == "/cursor":
            c = int(q.get("cursor", 0))
            nxt = c + 3 if c + 3 < len(RECORDS) else None
            return self._send(200, {"results": RECORDS[c:c + 3], "meta": {"next": nxt and str(nxt)}})
        if u.path == "/link":
            p = int(q.get("p", 1))
            hdr = {"Link": f'</link?p={p + 1}>; rel="next"'} if p * 3 < len(RECORDS) else {}
            return self._send(200, RECORDS[(p - 1) * 3:p * 3], hdr)
        if u.path == "/forbidden":
            return self._send(403, {"error": "no"})
        return self._send(404, {})


class ApiPullTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name) / "out"
        STATE.update(hits=0, throttled=False, seen_auth=[])
        os.environ["API_PULL_TEST_TOKEN"] = "s3cr3t-value"

    def tearDown(self):
        self.tmp.cleanup()

    def cfg(self, path, pagination, records_path=""):
        return {"base_url": self.base + path, "pagination": pagination, "records_path": records_path,
                "auth": {"env": "API_PULL_TEST_TOKEN"},
                "retry": {"max_attempts": 3, "backoff_base_s": 0.01, "max_sleep_s": 0.5}}

    def ids(self):
        return [json.loads(x)["id"] for x in (self.out / "data.jsonl").read_text().splitlines()]

    def test_page_style(self):
        m = ap.pull(self.cfg("/page", {"style": "page", "page_size": 3}, "data"), self.out)
        self.assertEqual(self.ids(), list(range(1, 8)))
        self.assertTrue(m["complete"])
        self.assertEqual((m["pages"], m["records"]), (3, 7))
        self.assertEqual(m["sha256"], ap.sha256_file(self.out / "data.jsonl"))
        self.assertEqual(STATE["seen_auth"][0], "Bearer s3cr3t-value")

    def test_offset_style(self):
        ap.pull(self.cfg("/offset", {"style": "offset", "page_size": 3}, "items"), self.out)
        self.assertEqual(self.ids(), list(range(1, 8)))

    def test_cursor_style(self):
        m = ap.pull(self.cfg("/cursor", {"style": "cursor", "cursor_path": "meta.next"}, "results"), self.out)
        self.assertEqual(self.ids(), list(range(1, 8)))
        self.assertEqual(m["pages"], 3)

    def test_link_style(self):
        ap.pull(self.cfg("/link", {"style": "link"}), self.out)
        self.assertEqual(self.ids(), list(range(1, 8)))

    def test_retry_after_429(self):
        slept = []
        m = ap.pull(self.cfg("/throttle", {"style": "page", "page_size": 3}, "data"), self.out,
                    sleep=slept.append)
        self.assertEqual(slept, [0.0])  # honoured Retry-After: 0, not the backoff
        self.assertEqual(m["records"], 7)
        log = (self.out / "requests.log").read_text()
        self.assertIn("429", log)
        self.assertIn("retry-after", log)

    def test_fatal_status_no_retry(self):
        with self.assertRaises(ap.PullError):
            ap.pull(self.cfg("/forbidden", {"style": "none"}), self.out, sleep=lambda s: None)
        self.assertEqual(STATE["hits"], 1)

    def test_max_pages_then_resume_no_duplicates(self):
        c = self.cfg("/page", {"style": "page", "page_size": 3}, "data")
        m1 = ap.pull(c, self.out, max_pages=1)
        self.assertFalse(m1["complete"])
        self.assertEqual(m1["stop_reason"], "max_pages")
        self.assertTrue((self.out / "checkpoint.json").exists())
        # simulate a crash that wrote half a page after the checkpoint
        with (self.out / "data.jsonl").open("a") as f:
            f.write('{"id": 99}\n')
        m2 = ap.pull(c, self.out, resume=True)
        self.assertTrue(m2["complete"])
        self.assertEqual(self.ids(), list(range(1, 8)))
        self.assertFalse((self.out / "checkpoint.json").exists())
        self.assertEqual(ap.verify_manifest(self.out), [])

    def test_secret_redaction_in_log(self):
        c = self.cfg("/page", {"style": "page", "page_size": 3}, "data")
        c["auth"] = {"env": "API_PULL_TEST_TOKEN", "query_param": "api_key"}
        ap.pull(c, self.out)
        log = (self.out / "requests.log").read_text()
        self.assertNotIn("s3cr3t-value", log)
        self.assertIn("api_key=%2A%2A%2A", log)

    def test_record_then_replay_offline(self):
        fx = Path(self.tmp.name) / "fx"
        c = self.cfg("/cursor", {"style": "cursor", "cursor_path": "meta.next"}, "results")
        live = ap.pull(c, self.out, record=str(fx))
        for f in fx.glob("*.json"):
            self.assertNotIn("s3cr3t-value", f.read_text())
        hits = STATE["hits"]
        out2 = Path(self.tmp.name) / "out2"
        del os.environ["API_PULL_TEST_TOKEN"]  # replay needs no secret
        replay = ap.pull(c, out2, fixtures=str(fx))
        self.assertEqual(STATE["hits"], hits)  # no network
        self.assertEqual(replay["sha256"], live["sha256"])

    def test_bundled_fixtures_replay(self):
        here = Path(__file__).resolve().parents[1]
        cfg = ap.load_config(str(here / "api-pull.example.json"))
        m = ap.pull(cfg, self.out, fixtures=str(here / "fixtures"))
        self.assertTrue(m["complete"])
        self.assertEqual(m["records"], 3)

    def test_config_errors(self):
        p = Path(self.tmp.name) / "bad.json"
        p.write_text(json.dumps({"base_url": "ftp://x"}))
        self.assertEqual(ap.main(["pull", "--config", str(p), "--out", str(self.out)]), 2)
        p.write_text(json.dumps({"base_url": "https://api.example.com", "headers": {"X-Api-Key": "raw"}}))
        self.assertEqual(ap.main(["pull", "--config", str(p), "--out", str(self.out)]), 2)

    def test_retry_after_http_date(self):
        self.assertEqual(ap.retry_after_seconds("Wed, 21 Oct 2015 07:28:00 GMT"), 0.0)
        self.assertEqual(ap.retry_after_seconds("5"), 5.0)
        self.assertIsNone(ap.retry_after_seconds("soon"))


if __name__ == "__main__":
    unittest.main()
