import http.client
import json
import os
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

try:
    import numpy as np
except ImportError:
    np = None

from llmkit import embed

KEY = "sk-test-not-a-real-key"
POLICY = str(Path(__file__).resolve().parent / "fixtures" / "llm-policy.json")
OPT_OUT = {"policy": None, "approval_ref": "test"}
SECRET = "alice.synthetic@example.test"


class FakeTransport:
    """Answers each request from a list of (status, body or callable) replies; a reply
    that is an exception is raised. A callable body gets the parsed request."""

    def __init__(self, dims, replies=None):
        self.dims, self.replies, self.calls = dims, list(replies or []), []

    def ok(self, request):
        data = [{"index": i, "embedding": [float(i + 1)] + [0.0] * (self.dims - 1)}
                for i in range(len(request["input"]))]
        return json.dumps({"data": list(reversed(data))}).encode()

    def __call__(self, url, headers, body):
        request = json.loads(body)
        self.calls.append((url, headers, request))
        reply = self.replies.pop(0) if self.replies else (200, self.ok)
        if isinstance(reply, BaseException):
            raise reply
        status, payload = reply
        return status, payload(request) if callable(payload) else payload


class HashingEmbedderTest(unittest.TestCase):
    def test_hashing_embedder_golden(self):
        # Recorded from rag-lite's embedder on 2026-12-25: the stored vectors must not move.
        self.assertEqual(embed.HashingEmbedder(dim=8).embed(["refund policy for orders"]),
                         [[0.0, 0.0, -1.0, 0.0, 0.0, 1.0, -1.0, 0.0]])

    def test_plain_lists_not_normalised_and_empty_text_is_zero(self):
        out = embed.HashingEmbedder(dim=16).embed(["the", "", "data_set rows"])
        self.assertIsInstance(out[0], list)
        self.assertEqual(out[0], [0.0] * 16)       # a stopword alone leaves nothing
        self.assertEqual(out[1], [0.0] * 16)
        self.assertGreater(sum(abs(x) for x in out[2]), 0)
        self.assertEqual(out, embed.HashingEmbedder(16).embed(["the", "", "data_set rows"]))

    def test_max_tokens_cuts_the_text_before_hashing(self):
        h = embed.HashingEmbedder(dim=64)
        self.assertEqual(h._vector("alpha beta gamma delta", 2), h._vector("alpha beta"))
        self.assertNotEqual(h._vector("alpha beta gamma delta"), h._vector("alpha beta"))

    def test_bad_dim(self):
        for bad in (0, -1, True, 2.5):
            with self.assertRaises(ValueError):
                embed.HashingEmbedder(dim=bad)


@unittest.skipUnless(np, "numpy not installed")
class FakeEmbedderTest(unittest.TestCase):
    def test_deterministic_unit_rows(self):
        e = embed.FakeEmbedder(dims=32)
        a = e.embed(["revenue grew strongly", "", "revenue grew strongly"], "passage")
        self.assertEqual(a.dtype, np.float32)
        self.assertEqual(a.shape, (3, 32))
        self.assertAlmostEqual(float(np.linalg.norm(a[0])), 1.0, places=5)
        self.assertEqual(float(np.abs(a[1]).sum()), 0.0)
        self.assertTrue(np.array_equal(a[0], a[2]))
        self.assertEqual(e.name, "fake-32")
        # rows are HashingEmbedder's vectors scaled to unit length
        raw = np.asarray(embed.HashingEmbedder(dim=32).embed(["revenue grew strongly"])[0])
        np.testing.assert_allclose(a[0], raw / np.linalg.norm(raw), rtol=1e-6)

    def test_shared_words_score_higher(self):
        e = embed.FakeEmbedder(dims=256)
        q, near, far = e.embed(["share buyback program", "the buyback program grew",
                                "weather in lisbon"], "query")
        self.assertGreater(float(q @ near), float(q @ far))

    def test_bad_kind(self):
        with self.assertRaises(ValueError):
            embed.FakeEmbedder().embed(["x"], "document")


@unittest.skipUnless(np, "numpy not installed")
class HTTPEmbedderTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"OPENAI_API_KEY": KEY,
                                               "VOYAGE_API_KEY": KEY})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.sleeps = []

    def make(self, cls=embed.OpenAIEmbedder, replies=None, dims=4, **kw):
        t = FakeTransport(dims, replies)
        kw.setdefault("privacy", OPT_OUT)
        return cls(dims=dims, transport=t, sleeper=self.sleeps.append, **kw), t

    def test_http_embedder_without_privacy_refused(self):
        for cls in (embed.OpenAIEmbedder, embed.VoyageEmbedder):
            with self.assertRaises(TypeError):
                cls(dims=4, transport=FakeTransport(4))     # privacy is a required keyword
            with self.assertRaises(ValueError):
                cls(dims=4, transport=FakeTransport(4), privacy=None)
            with self.assertRaises(ValueError):
                cls(dims=4, transport=FakeTransport(4),
                    privacy={"policy": None, "approval_ref": " "})

    def test_embed_sends_redacted_text(self):
        for cls in (embed.OpenAIEmbedder, embed.VoyageEmbedder):
            e, t = self.make(cls, privacy={"policy": POLICY, "approval_ref": "D-1"})
            e.embed([f"contact {SECRET}", "plain"], "passage")
            sent = json.dumps(t.calls[0][2])
            self.assertNotIn(SECRET, sent)
            self.assertIn("contact", sent)

    def test_missing_key_is_reported_before_the_privacy_decision(self):
        """Pins the order: the key is read before the gate loads, so a missing key is the
        error even when privacy is also missing; either way nothing is built."""
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": ""}):
            with self.assertRaises(embed.EmbedError) as cm:
                embed.OpenAIEmbedder(privacy=None)
        self.assertIn("OPENAI_API_KEY", str(cm.exception))

    def test_load_embedder_without_privacy_is_refused(self):
        for name in ("voyage", "openai"):
            with self.subTest(name=name):
                with self.assertRaises(TypeError):
                    embed.load_embedder(name)
                with self.assertRaises(ValueError):
                    embed.load_embedder(name, privacy=None)

    def test_missing_key_names_variable(self):
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "  "}):
            with self.assertRaises(embed.EmbedError) as cm:
                embed.OpenAIEmbedder(privacy=OPT_OUT)
        self.assertIn("OPENAI_API_KEY", str(cm.exception))
        with self.assertRaises(embed.EmbedError) as cm:
            embed.VoyageEmbedder(key_env="MY_VOYAGE_KEY_UNSET", privacy=OPT_OUT)
        self.assertIn("MY_VOYAGE_KEY_UNSET", str(cm.exception))

    def test_key_with_space_rejected_without_echo(self):
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "sk-a b"}):
            with self.assertRaises(embed.EmbedError) as cm:
                embed.OpenAIEmbedder(privacy=OPT_OUT)
        self.assertNotIn("sk-a", str(cm.exception))

    def test_custom_key_env_and_repr_hides_key(self):
        with mock.patch.dict(os.environ, {"ALT_KEY": "sk-alt"}):
            e, t = self.make(key_env="ALT_KEY")
        e.embed(["x"], "passage")
        self.assertEqual(t.calls[0][1]["Authorization"], "Bearer sk-alt")
        self.assertNotIn("sk-alt", repr(e))

    def test_vectors_placed_by_index_and_normalized(self):
        e, t = self.make()
        rows = e.embed(["a", "b", "c"], "passage")
        self.assertEqual(rows.shape, (3, 4))
        self.assertEqual(rows.dtype, np.float32)
        # Replies are reversed; index must put each back in its place.
        self.assertTrue(np.allclose(rows[:, 0], [1.0, 1.0, 1.0]))
        self.assertEqual(t.calls[0][2], {"model": "text-embedding-3-small",
                                         "dimensions": 4, "input": ["a", "b", "c"]})

    def test_batches_by_count_and_characters(self):
        e, t = self.make(max_inputs=2, max_characters=10)
        e.embed(["aaaa", "bbbb", "cccc", "dddddddddddd", "e"], "passage")
        self.assertEqual([c[2]["input"] for c in t.calls],
                         [["aaaa", "bbbb"], ["cccc"], ["dddddddddddd"], ["e"]])

    def test_empty_text_sent_as_space_and_empty_list(self):
        e, t = self.make()
        self.assertEqual(e.embed([], "passage").shape, (0, 4))
        self.assertEqual(t.calls, [])
        e.embed([""], "passage")
        self.assertEqual(t.calls[0][2]["input"], [" "])

    def test_retries_429_5xx_network_then_succeeds(self):
        e, t = self.make(replies=[(429, b""), (503, b""), OSError("reset")])
        e.embed(["a"], "passage")
        self.assertEqual(len(t.calls), 4)
        self.assertEqual(self.sleeps, [1, 2, 4])

    def test_truncated_body_is_retried(self):
        # Regression: a connection dropped mid-body raises IncompleteRead, which is
        # not an OSError and used to escape the retry loop un-wrapped.
        e, t = self.make(replies=[http.client.IncompleteRead(b"{")])
        e.embed(["a"], "passage")
        self.assertEqual(len(t.calls), 2)

    def test_gives_up_after_retries(self):
        e, t = self.make(replies=[(500, b"")] * 10, retries=2)
        with self.assertRaises(embed.EmbedError) as cm:
            e.embed(["a"], "passage")
        self.assertIn("500", str(cm.exception))
        self.assertEqual(len(t.calls), 3)

    def test_client_error_and_redirect_not_retried(self):
        for status in (400, 401, 302):
            e, t = self.make(replies=[(status, b"")])
            with self.assertRaises(embed.EmbedError):
                e.embed(["a"], "passage")
            self.assertEqual(len(t.calls), 1)

    def test_bad_vectors_rejected(self):
        def body(data):
            return json.dumps({"data": data}).encode()
        good = [0.1, 0.2, 0.3, 0.4]
        cases = [
            body([]),                                                  # count
            body([{"index": 1, "embedding": good}]),                   # index range
            body([{"index": True, "embedding": good}]),                # bool index
            body([{"index": 0, "embedding": good[:3]}]),               # dims
            body([{"index": 0, "embedding": [0.1, "x", 0.3, 0.4]}]),   # type
            b'{"data":[{"index":0,"embedding":[NaN,0,0,0]}]}',         # finite
            b"not json",
        ]
        for case in cases:
            e, _ = self.make(replies=[(200, case)])
            with self.assertRaises(embed.EmbedError, msg=case):
                e.embed(["a"], "passage")

    def test_duplicate_index_rejected(self):
        e, _ = self.make(replies=[(200, json.dumps({"data": [
            {"index": 0, "embedding": [1, 0, 0, 0]},
            {"index": 0, "embedding": [1, 0, 0, 0]}]}).encode())])
        with self.assertRaises(embed.EmbedError):
            e.embed(["a", "b"], "passage")

    def test_voyage_payload(self):
        e, t = self.make(cls=embed.VoyageEmbedder, dims=1024)
        e.embed(["q"], "query")
        e.embed(["p"], "passage")
        self.assertEqual(t.calls[0][2], {"model": "voyage-4-large", "input": ["q"],
                                         "input_type": "query"})
        self.assertEqual(t.calls[1][2]["input_type"], "document")
        e, t = self.make(cls=embed.VoyageEmbedder, dims=256, model="voyage-x")
        e.embed(["q"], "query")
        self.assertEqual(t.calls[0][2]["output_dimension"], 256)
        self.assertEqual(t.calls[0][2]["model"], "voyage-x")

    def test_offline_embedders_import_without_the_package(self):
        import subprocess
        import sys
        code = ("from embed import HashingEmbedder; "
                "assert HashingEmbedder(8).embed(['refund policy for orders']) "
                "== [[0,0,-1,0,0,1,-1,0]]")
        proc = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True,
                              text=True, cwd=Path(__file__).resolve().parents[1])
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_load_embedder(self):
        self.assertEqual(embed.load_embedder("fake").name, "fake-16")
        self.assertEqual(embed.load_embedder("fake-8").dims, 8)
        self.assertEqual(embed.load_embedder("text-embedding-3-small", privacy=OPT_OUT).dims, 512)
        self.assertEqual(embed.load_embedder("voyage", privacy=OPT_OUT).name, "voyage-4-large")
        o = embed.load_embedder("openai:text-embedding-3-large", dims=256, privacy=OPT_OUT)
        self.assertEqual((o.name, o.dims), ("text-embedding-3-large", 256))
        for bad in ("fake-0", "cohere", "openai:"):
            with self.assertRaises(ValueError):
                embed.load_embedder(bad)


class VirtualClock:
    """Time that moves only when a request takes time or the embedder sleeps."""

    def __init__(self, dims, replies=()):
        self.dims, self.replies, self.now, self.events = dims, list(replies), 0.0, []

    def __call__(self):
        return self.now

    def transport(self, url, headers, body):
        self.events.append("request")
        took, status = self.replies.pop(0) if self.replies else (0, 429)
        self.now += took
        n = len(json.loads(body)["input"])
        data = [{"index": i, "embedding": [1.0] * self.dims} for i in range(n)]
        return status, json.dumps({"data": data}).encode() if status == 200 else b""

    def sleep(self, seconds):
        self.events.append(seconds)
        self.now += seconds


@unittest.skipUnless(np, "numpy not installed")
class QueryDeadlineTest(unittest.TestCase):
    PROVIDERS = (embed.OpenAIEmbedder, embed.VoyageEmbedder)

    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"OPENAI_API_KEY": KEY,
                                               "VOYAGE_API_KEY": KEY})
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_kind(self, cls, kind, replies=(), **kw):
        clock = VirtualClock(4, replies)
        kw.setdefault("privacy", OPT_OUT)
        e = cls(dims=4, transport=clock.transport, sleeper=clock.sleep, clock=clock, **kw)
        try:
            return e.embed(["q"], kind), clock
        except embed.EmbedError as exc:
            return exc, clock

    def test_query_retries_twice(self):
        for cls in self.PROVIDERS:
            err, clock = self.run_kind(cls, "query")
            self.assertIsInstance(err, embed.EmbedError)
            self.assertEqual(clock.events, ["request", 1, "request", 2, "request"])

    def test_passages_keep_the_full_schedule(self):
        for cls, waits in ((embed.OpenAIEmbedder, [1, 2, 4, 8, 16]),
                           (embed.VoyageEmbedder, [1, 2, 4, 8, 16, 30, 30, 30])):
            _, clock = self.run_kind(cls, "passage")
            expected = ["request"]
            for w in waits:
                expected += [w, "request"]
            self.assertEqual(clock.events, expected)

    def test_per_request_limit(self):
        for cls in self.PROVIDERS:
            rows, _ = self.run_kind(cls, "query", [(4.9, 200)])
            self.assertEqual(rows.shape, (1, 4))
            err, _ = self.run_kind(cls, "query", [(5.1, 200)])
            self.assertIn("timed out", str(err))

    def test_requests_and_backoff_share_the_overall_deadline(self):
        rows, _ = self.run_kind(embed.OpenAIEmbedder, "query", [(4, 429), (2.5, 200)])
        self.assertEqual(rows.shape, (1, 4))
        err, _ = self.run_kind(embed.OpenAIEmbedder, "query", [(4, 429), (3.5, 200)])
        self.assertIsInstance(err, embed.EmbedError)
        err, clock = self.run_kind(embed.OpenAIEmbedder, "query", [(4.5, 429), (2, 429)])
        self.assertIsInstance(err, embed.EmbedError)
        self.assertLessEqual(clock.now, 8.0)
        self.assertEqual(clock.events, ["request", 1, "request"])

    def test_limits_are_parameters(self):
        err, clock = self.run_kind(embed.OpenAIEmbedder, "query", query_retries=0)
        self.assertEqual(clock.events, ["request"])
        rows, _ = self.run_kind(embed.OpenAIEmbedder, "query", [(9, 200)],
                                query_deadline=20, query_timeout=10)
        self.assertEqual(rows.shape, (1, 4))

    def test_default_transport_gets_the_query_timeout(self):
        """The clock is held still. On the real clock the timeout handed over is
        min(now + 5, start + 8) - now: under 4 when the runner stalls 4 s before the send,
        and over 5 by a rounding step when now + 5 crosses a power of two. CI's
        optional-deps job (run 52710849713) failed the old 4.0 < timeout <= 5.0 bound."""
        seen = []

        def fake(url, headers, body, timeout=30.0):
            seen.append(timeout)
            return 200, json.dumps({"data": [{"index": 0, "embedding": [1, 0, 0, 0]}]}
                                   ).encode()

        with mock.patch.object(embed, "_http_transport", fake):
            e = embed.OpenAIEmbedder(dims=4, privacy=OPT_OUT, clock=lambda: 1000.0)
            e.embed(["q"], "query")
            e.embed(["p"], "passage")
        self.assertEqual(seen, [5.0, 30.0])

    def test_a_hung_request_is_abandoned_on_real_time(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def hang(url, headers, body):
            release.wait(10)
            return 200, b""

        e = embed.OpenAIEmbedder(dims=4, privacy=OPT_OUT, transport=hang, query_timeout=0.2,
                                 query_deadline=0.5)
        started = time.monotonic()
        with self.assertRaisesRegex(embed.EmbedError, "timed out"):
            e.embed(["q"], "query")
        self.assertLess(time.monotonic() - started, 2.0)

    def test_timeout_errors_from_the_socket_count_as_timeouts(self):
        import socket
        for exc in (TimeoutError("t"), socket.timeout("t"),
                    embed.urllib.error.URLError(socket.timeout("t"))):
            e = embed.OpenAIEmbedder(dims=4, privacy=OPT_OUT, transport=FakeTransport(4, [exc]))
            with self.assertRaisesRegex(embed.EmbedError, "timed out"):
                e.embed(["q"], "query")


@unittest.skipUnless(np, "numpy not installed")
class UsageTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"OPENAI_API_KEY": KEY})
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def reply(tokens):
        def body(request):
            data = [{"index": i, "embedding": [1, 0]} for i in range(len(request["input"]))]
            out = {"data": data}
            if tokens is not None:
                out["usage"] = {"total_tokens": tokens}
            return json.dumps(out).encode()
        return 200, body

    def test_accumulates_across_calls_and_batches(self):
        t = FakeTransport(2, [self.reply(5), self.reply(7), self.reply(1)])
        e = embed.OpenAIEmbedder(dims=2, privacy=OPT_OUT, transport=t, max_inputs=1)
        usage = {}
        e.embed(["a", "b"], "passage", usage=usage)
        e.embed(["c"], "query", usage=usage)
        self.assertEqual(usage, {"calls": 3, "tokens": 13})

    def test_one_missing_count_makes_tokens_unknown_for_good(self):
        t = FakeTransport(2, [self.reply(5), self.reply(None), self.reply(4)])
        e = embed.OpenAIEmbedder(dims=2, privacy=OPT_OUT, transport=t, max_inputs=1)
        usage = {}
        e.embed(["a", "b", "c"], "passage", usage=usage)
        self.assertEqual(usage, {"calls": 3, "tokens": None})

    def test_failed_calls_are_not_counted(self):
        t = FakeTransport(2, [(400, b"")])
        e = embed.OpenAIEmbedder(dims=2, privacy=OPT_OUT, transport=t)
        usage = {}
        with self.assertRaises(embed.EmbedError):
            e.embed(["a"], "passage", usage=usage)
        self.assertEqual(usage, {"calls": 0, "tokens": 0})

    def test_fake_embedder_takes_usage(self):
        usage = {}
        embed.FakeEmbedder().embed(["a"], "query", usage=usage)
        self.assertEqual(usage, {"calls": 0, "tokens": 0})


class WithoutNumpyTest(unittest.TestCase):
    def test_import_works_and_use_explains(self):
        with mock.patch.dict("sys.modules", {"numpy": None}):
            with self.assertRaises(ImportError) as cm:
                embed.FakeEmbedder().embed(["x"], "passage")
        self.assertIn("pip install numpy", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
