import http.client
import json
import os
import unittest
from unittest import mock

try:
    import numpy as np
except ImportError:
    np = None

from llmkit import embed

KEY = "sk-test-not-a-real-key"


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
        return cls(dims=dims, transport=t, sleeper=self.sleeps.append, **kw), t

    def test_missing_key_names_variable(self):
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "  "}):
            with self.assertRaises(embed.EmbedError) as cm:
                embed.OpenAIEmbedder()
        self.assertIn("OPENAI_API_KEY", str(cm.exception))
        with self.assertRaises(embed.EmbedError) as cm:
            embed.VoyageEmbedder(key_env="MY_VOYAGE_KEY_UNSET")
        self.assertIn("MY_VOYAGE_KEY_UNSET", str(cm.exception))

    def test_key_with_space_rejected_without_echo(self):
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "sk-a b"}):
            with self.assertRaises(embed.EmbedError) as cm:
                embed.OpenAIEmbedder()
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

    def test_load_embedder(self):
        self.assertEqual(embed.load_embedder("fake").name, "fake-16")
        self.assertEqual(embed.load_embedder("fake-8").dims, 8)
        self.assertEqual(embed.load_embedder("text-embedding-3-small").dims, 512)
        self.assertEqual(embed.load_embedder("voyage").name, "voyage-4-large")
        o = embed.load_embedder("openai:text-embedding-3-large", dims=256)
        self.assertEqual((o.name, o.dims), ("text-embedding-3-large", 256))
        for bad in ("fake-0", "cohere", "openai:"):
            with self.assertRaises(ValueError):
                embed.load_embedder(bad)


class WithoutNumpyTest(unittest.TestCase):
    def test_import_works_and_use_explains(self):
        with mock.patch.dict("sys.modules", {"numpy": None}):
            with self.assertRaises(ImportError) as cm:
                embed.FakeEmbedder().embed(["x"], "passage")
        self.assertIn("pip install numpy", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
