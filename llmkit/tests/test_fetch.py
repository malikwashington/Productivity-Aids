import gzip
import http.client
import http.server
import os
import shutil
import tempfile
import threading
import time
import unittest
import urllib.request
from unittest import mock

from llmkit import fetch


class _Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, status, body=b"", headers=()):
        self.send_response(status)
        for k, v in headers:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        server = self.server
        with server.lock:
            server.hits[self.path] = n = server.hits.get(self.path, 0) + 1
            server.agents.append(self.headers.get("User-Agent"))
        if self.path == "/ok":
            self._send(200, b"hello")
        elif self.path == "/big":
            self._send(200, b"x" * 2000)
        elif self.path == "/missing":
            self._send(404, b"nope")
        elif self.path == "/flaky":
            if n <= 2:
                self._send(503, b"busy", [("Retry-After", "7")])
            else:
                self._send(200, b"recovered")
        elif self.path == "/slowdown":
            self._send(429, b"", [("Retry-After", "9999")])
        elif self.path == "/truncated":
            if n == 1:
                self.send_response(200)
                self.send_header("Content-Length", "100")
                self.end_headers()
                self.wfile.write(b"short")
                self.close_connection = True
            else:
                self._send(200, b"whole")
        elif self.path == "/redir-same":
            self._send(302, b"", [("Location", "/ok")])
        elif self.path == "/redir-other":
            self._send(302, b"", [("Location", f"http://127.0.0.1:{server.other_port}/ok")])
        elif self.path == "/loop":
            self._send(302, b"", [("Location", "/loop")])
        else:
            self._send(500, b"")


def _serve():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.hits, server.agents, server.lock = {}, [], threading.Lock()
    server.other_port = 0
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class LoopbackTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server, cls.other = _serve(), _serve()
        cls.server.other_port = cls.other.server_address[1]
        # A proxy configured on the machine must not see loopback test traffic.
        cls._proxies = mock.patch.object(urllib.request, "getproxies", return_value={})
        cls._proxies.start()

    @classmethod
    def tearDownClass(cls):
        cls._proxies.stop()
        for s in (cls.server, cls.other):
            s.shutdown()
            s.server_close()

    def setUp(self):
        self.server.hits.clear()
        self.other.hits.clear()
        self.sleeps = []
        self.fetcher = fetch.Fetcher("test-agent me@example.invalid", per_second=1000,
                                     max_bytes=1000, sleeper=self.sleeps.append)

    def url(self, path):
        return f"http://127.0.0.1:{self.server.server_address[1]}{path}"

    def test_ok_sends_user_agent(self):
        self.assertEqual(self.fetcher.get(self.url("/ok")), b"hello")
        self.assertEqual(self.server.agents[-1], "test-agent me@example.invalid")

    def test_4xx_is_not_retried(self):
        with self.assertRaises(fetch.FetchError) as ctx:
            self.fetcher.get(self.url("/missing"))
        self.assertEqual(ctx.exception.status, 404)
        self.assertEqual(self.server.hits["/missing"], 1)
        self.assertEqual(self.sleeps, [])

    def test_5xx_retried_honouring_retry_after(self):
        self.assertEqual(self.fetcher.get(self.url("/flaky")), b"recovered")
        self.assertEqual(self.server.hits["/flaky"], 3)
        self.assertEqual(self.sleeps, [7.0, 7.0])

    def test_retry_after_beyond_cap_gives_up(self):
        with self.assertRaises(fetch.FetchError) as ctx:
            self.fetcher.get(self.url("/slowdown"))
        self.assertEqual(ctx.exception.status, 429)
        self.assertIn("retry after", str(ctx.exception))
        self.assertEqual(self.server.hits["/slowdown"], 1)

    def test_incomplete_read_is_a_retried_network_error(self):
        self.assertEqual(self.fetcher.get(self.url("/truncated")), b"whole")
        self.assertEqual(self.server.hits["/truncated"], 2)

    def test_oversized_body_refused(self):
        with self.assertRaises(fetch.FetchError) as ctx:
            self.fetcher.get(self.url("/big"))
        self.assertIn("exceeds", str(ctx.exception))

    def test_same_origin_redirect_followed(self):
        self.assertEqual(self.fetcher.get(self.url("/redir-same")), b"hello")

    def test_cross_origin_redirect_refused_unless_allowed(self):
        with self.assertRaises(fetch.FetchError) as ctx:
            self.fetcher.get(self.url("/redir-other"))
        self.assertIn("refused", str(ctx.exception))
        self.assertNotIn("/ok", self.other.hits)
        anywhere = fetch.Fetcher("ua", per_second=1000, redirects="any",
                                 sleeper=self.sleeps.append)
        self.assertEqual(anywhere.get(self.url("/redir-other")), b"hello")

    def test_redirect_loop_stops(self):
        with self.assertRaises(fetch.FetchError):
            self.fetcher.get(self.url("/loop"))

    def test_non_http_scheme_refused(self):
        with self.assertRaises(fetch.FetchError):
            self.fetcher.get("file:///etc/hosts")


class FakeTransportTest(unittest.TestCase):
    def test_network_error_retried_then_raises_with_no_status(self):
        calls = []

        def transport(url, headers, timeout, max_bytes):
            calls.append(url)
            raise http.client.IncompleteRead(b"")

        sleeps = []
        f = fetch.Fetcher("ua", per_second=1000, retries=2, backoff=1.0,
                          transport=transport, sleeper=sleeps.append)
        with self.assertRaises(fetch.FetchError) as ctx:
            f.get("https://example.invalid/x")
        self.assertIsNone(ctx.exception.status)
        self.assertEqual(len(calls), 3)
        self.assertEqual(sleeps, [1.0, 2.0])

    def test_retry_after_http_date(self):
        replies = [(503, {"retry-after": "Thu, 01 Jan 2026 00:00:30 GMT"}, b""),
                   (200, {}, b"ok")]
        sleeps = []
        f = fetch.Fetcher("ua", per_second=1000, transport=lambda *a: replies.pop(0),
                          sleeper=sleeps.append, clock=lambda: 1767225600.0)
        self.assertEqual(f.get("https://example.invalid/x"), b"ok")
        self.assertEqual(sleeps, [30.0])

    def test_user_agent_validated(self):
        for bad in ("", "a\r\nX-Injected: 1"):
            with self.assertRaises(ValueError):
                fetch.Fetcher(bad)


class RateLimiterTest(unittest.TestCase):
    def test_slots_are_spaced_and_sleeps_happen_outside_the_lock(self):
        now = [100.0]
        sleeps = []
        limiter = fetch.RateLimiter(4, clock=lambda: now[0], sleeper=sleeps.append)
        for _ in range(3):
            limiter.wait()
        self.assertEqual(sleeps, [0.25, 0.5])

    def test_threads_get_distinct_slots(self):
        limiter = fetch.RateLimiter(50)
        stamps = []
        lock = threading.Lock()

        def go():
            limiter.wait()
            with lock:
                stamps.append(time.monotonic())

        threads = [threading.Thread(target=go) for _ in range(6)]
        start = time.monotonic()
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertGreaterEqual(max(stamps) - start, 5 * 0.02 - 0.005)

    def test_rejects_non_positive_rate(self):
        with self.assertRaises(ValueError):
            fetch.RateLimiter(0)


class ContactTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.env = os.path.join(self.dir, ".env")

    def test_environment_wins(self):
        with mock.patch.dict(os.environ, {"APP_CONTACT": " a@b.invalid "}):
            self.assertEqual(fetch.contact("APP_CONTACT", env_file=self.env), "a@b.invalid")

    def test_env_file_with_export_and_quotes(self):
        with open(self.env, "w") as fh:
            fh.write("# comment\nOTHER=1\nexport APP_CONTACT=\"q@b.invalid\"\n")
        with mock.patch.dict(os.environ, {"APP_CONTACT": "  "}):
            self.assertEqual(fetch.contact("APP_CONTACT", env_file=self.env), "q@b.invalid")

    def test_missing_names_the_variable(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(fetch.MissingContact) as ctx:
                fetch.contact("APP_CONTACT", env_file=self.env, purpose="host requires it")
        self.assertIn("APP_CONTACT", str(ctx.exception))
        self.assertIn("host requires it", str(ctx.exception))

    def test_header_breaking_value_refused(self):
        with mock.patch.dict(os.environ, {"APP_CONTACT": "a@b\nX: y"}):
            with self.assertRaises(fetch.MissingContact):
                fetch.contact("APP_CONTACT", env_file=None)


class CachedTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.path = os.path.join(self.dir, "c", "list.json")
        self.replies = []
        self.fetcher = fetch.Fetcher("ua", per_second=1000, retries=0,
                                     transport=lambda *a: self.replies.pop(0),
                                     sleeper=lambda s: None)

    def _age(self, hours):
        t = time.time() - hours * 3600
        os.utime(self.path, (t, t))

    def test_fresh_copy_is_used_without_a_request(self):
        self.replies.append((200, {}, b"v1"))
        self.assertEqual(self.fetcher.cached("https://h.invalid/l", self.path, 24),
                         fetch.Fetched(b"v1", "network"))
        self.assertEqual(self.fetcher.cached("https://h.invalid/l", self.path, 24).source,
                         "cache")

    def test_old_copy_is_refetched(self):
        self.replies += [(200, {}, b"v1"), (200, {}, b"v2")]
        self.fetcher.cached("https://h.invalid/l", self.path, 24)
        self._age(25)
        got = self.fetcher.cached("https://h.invalid/l", self.path, 24)
        self.assertEqual((got.data, got.source), (b"v2", "network"))
        with open(self.path, "rb") as fh:
            self.assertEqual(fh.read(), b"v2")

    def test_failed_refresh_falls_back_and_is_recorded(self):
        self.replies += [(200, {}, b"v1"), (503, {}, b"")]
        self.fetcher.cached("https://h.invalid/l", self.path, 24)
        self._age(25)
        got = self.fetcher.cached("https://h.invalid/l", self.path, 24)
        self.assertTrue(got.stale)
        self.assertEqual(got.data, b"v1")
        self.assertIn("503", got.error)
        self.assertEqual(self.fetcher.stale_used, ["https://h.invalid/l"])

    def test_no_copy_and_no_network_raises(self):
        self.replies.append((503, {}, b""))
        with self.assertRaises(fetch.FetchError):
            self.fetcher.cached("https://h.invalid/l", self.path, 24)
        self.assertFalse(os.path.exists(self.path))


class RawStoreTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)

    def test_round_trip_and_deterministic_bytes(self):
        a = fetch.put_raw(self.root, b"body", key="k/doc.htm")
        with open(a.path, "rb") as fh:
            stored = fh.read()
        # Bytes 4-8 of a gzip header are the mtime; by default the current second.
        self.assertEqual(stored[4:8], b"\0\0\0\0")
        self.assertEqual(stored, gzip.compress(b"body", mtime=0))
        self.assertEqual(fetch.read_raw(a.path, a.sha256), fetch.RawRead("ok", b"body"))
        self.assertEqual(a.size, 4)

    def test_content_addressed_key(self):
        s = fetch.put_raw(self.root, b"abc")
        self.assertTrue(s.path.endswith(f"{s.sha256[:2]}/{s.sha256}.gz"))

    def test_failure_statuses(self):
        s = fetch.put_raw(self.root, b"abc", key="x")
        self.assertEqual(fetch.read_raw(None, s.sha256).status, "absent")
        self.assertEqual(fetch.read_raw(s.path + "nope", s.sha256).status, "absent")
        self.assertEqual(fetch.read_raw(s.path, "0" * 64).status, "corrupt")
        self.assertEqual(fetch.read_raw(s.path, None).status, "error")
        self.assertEqual(fetch.read_raw(self.root, s.sha256).status, "error")
        self.assertEqual(fetch.read_raw(s.path, s.sha256, max_bytes=2).status, "error")
        with open(s.path, "wb") as fh:
            fh.write(b"not gzip at all")
        self.assertEqual(fetch.read_raw(s.path, s.sha256).status, "corrupt")
        with open(s.path, "wb") as fh:
            fh.write(gzip.compress(b"abc", mtime=0)[:-6])
        self.assertEqual(fetch.read_raw(s.path, s.sha256).status, "corrupt")

    def test_escaping_keys_refused(self):
        for bad in ("/etc/x", "../x", "a/../../x", "a//b", "", "a/./b"):
            with self.assertRaises(ValueError, msg=bad):
                fetch.put_raw(self.root, b"", key=bad)


if __name__ == "__main__":
    unittest.main()
