import io
import json
import os
import tempfile
import unittest
import urllib.error
from unittest import mock

from llmkit import openai_compat as oc
from llmkit._kit import promptcache
from llmkit.runners import RunnerError

pc = promptcache().outcome


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeProvider:
    """Answers like DeepSeek: a 1000-token prefix is served from cache once it has been
    seen; the per-call suffix (300 tokens) never is."""

    def __init__(self, failures=()):
        self.requests, self.failures, self.seen = [], list(failures), set()

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        if self.failures:
            code = self.failures.pop(0)
            raise urllib.error.HTTPError(req.full_url, code, "err", {}, io.BytesIO(b"busy"))
        prompt = json.loads(req.data)["messages"][0]["content"]
        prefix, _ = oc.split_prompt(prompt)
        hit = 1000 if prefix in self.seen else 0
        self.seen.add(prefix)
        return _Resp(json.dumps({
            "choices": [{"message": {"content": "reply"}}],
            "usage": {"prompt_tokens": 1300, "completion_tokens": 5,
                      "prompt_cache_hit_tokens": hit,
                      "prompt_cache_miss_tokens": 1300 - hit}}).encode())


class RunnerTest(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-test"})
        env.start()
        self.addCleanup(env.stop)
        self.fake = FakeProvider()
        self.ledger = os.path.join(tempfile.mkdtemp(), "cache.jsonl")

    def runner(self, **kw):
        return oc.make_runner("deepseek", "deepseek-v4-flash", ledger_path=self.ledger,
                              urlopen=self.fake, sleep=lambda s: None, **kw)

    def test_request_shape_and_reply(self):
        r = self.runner(temperature=0)
        self.assertEqual(r("hello", label="t"), "reply")
        req = self.fake.requests[0]
        self.assertEqual(req.full_url, "https://api.deepseek.com/v1/chat/completions")
        self.assertEqual(req.get_header("Authorization"), "Bearer sk-test")
        body = json.loads(req.data)
        self.assertEqual(body["messages"], [{"role": "user", "content": "hello"}])
        self.assertNotIn("tools", body)
        self.assertEqual(body["temperature"], 0)

    def test_steady_hits_are_hits_once_calibrated(self):
        # The first call's miss count includes the suffix, so calibrating from it would
        # make every later full prefix hit read as partial.
        r = self.runner()
        for i in range(4):
            r(oc.join_prompt("STABLE", f"batch {i}"), label=str(i))
        self.assertEqual([x["outcome"] for x in r.records],
                         [pc.MISS_EVICTED, pc.HIT, pc.HIT, pc.HIT])
        self.assertEqual(r.expected_prefix_tokens, 1000)
        s = pc.summarize(pc.read(self.ledger))
        self.assertEqual((s["hit_rate"], s["wasted_prefill_tokens"]), (1.0, 0))

    def test_changed_prefix_stops_the_run(self):
        r = self.runner()
        r(oc.join_prompt("STABLE", "a"))
        with self.assertRaises(oc.PrefixChanged):
            r(oc.join_prompt("STABLE but batch 2", "b"))
        self.assertEqual(pc.read(self.ledger)[-1]["outcome"], pc.MISS_PREFIX_CHANGED)

    def test_prompt_without_marker_is_not_attributed(self):
        r = self.runner()
        r("plain")
        self.assertIsNone(r.records[0]["outcome"])

    def test_retries_429_then_succeeds_and_gives_up_on_400(self):
        self.fake.failures = [429, 503]
        r = self.runner()
        self.assertEqual(r("p"), "reply")
        self.assertEqual(r.records[0]["retries"], 2)
        self.fake.failures = [400]
        with self.assertRaisesRegex(RunnerError, "HTTP 400"):
            r("p")

    def test_missing_key_and_unknown_provider_fail_before_any_request(self):
        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": ""}):
            with self.assertRaises(RunnerError):
                self.runner()
        with self.assertRaisesRegex(RunnerError, "deepseek"):
            oc.make_runner("openai", "m", urlopen=self.fake)
        self.assertEqual(self.fake.requests, [])

    def test_base_url_and_keyless_vllm(self):
        r = oc.make_runner("http://localhost:9/v1/", "m", urlopen=self.fake)
        r("p")
        self.assertEqual(self.fake.requests[0].full_url, "http://localhost:9/v1/chat/completions")
        self.assertIsNone(self.fake.requests[0].get_header("Authorization"))
        with mock.patch.dict(os.environ, {"VLLM_BASE_URL": "http://gpu:8000/v1"}):
            oc.make_runner("vllm", "m", urlopen=self.fake)("p")
        self.assertTrue(self.fake.requests[1].full_url.startswith("http://gpu:8000/"))

    def test_prices_add_cost_to_records_and_ledger(self):
        price = {"input": "0.28", "cached_input": "0.028", "output": "0.42",
                 "source": "https://example.com/pricing", "read": "2026-01-31"}
        r = self.runner(prices={"deepseek-v4-flash": price, "_note": "ignored"})
        r(oc.join_prompt("STABLE", "a"))
        r(oc.join_prompt("STABLE", "b"))
        # Miss: 1300 * 0.28 + 5 * 0.42 = 366.1 micro-dollars, rounded to 366.
        # Hit: 300 * 0.28 + 1000 * 0.028 + 5 * 0.42 = 114.1, rounded to 114.
        self.assertEqual([x["cost_usd"] for x in r.records], ["0.000366", "0.000114"])
        self.assertEqual([x["cost_usd"] for x in pc.read(self.ledger)],
                         ["0.000366", "0.000114"])
        self.assertEqual(pc.summarize(pc.read(self.ledger))["cost_usd"], "0.000480")
        # A single entry works as well as a table.
        single = self.runner(prices=price)
        single("p")
        self.assertEqual(single.records[0]["cost_usd"], "0.000366")

    def test_without_prices_records_have_no_cost(self):
        r = self.runner()
        r("p")
        self.assertNotIn("cost_usd", r.records[0])
        self.assertNotIn("cost_usd", pc.summarize(pc.read(self.ledger)))

    def test_unpriced_model_or_bad_price_fails_before_any_request(self):
        price = {"input": "1", "cached_input": "0.1", "output": "2",
                 "source": "https://example.com/pricing", "read": "2026-01-31"}
        with self.assertRaisesRegex(RunnerError, "no price"):
            self.runner(prices={"other-model": price})
        with self.assertRaisesRegex(RunnerError, "input"):
            self.runner(prices={"deepseek-v4-flash": dict(price, input="-1")})
        self.assertEqual(self.fake.requests, [])


class HelpersTest(unittest.TestCase):
    def test_split_prompt(self):
        self.assertEqual(oc.split_prompt(oc.join_prompt("P", "S")), ("P", "S"))
        self.assertEqual(oc.split_prompt("no marker"), ("", "no marker"))

    def test_usage_shapes(self):
        ds = oc.normalize_usage({"prompt_tokens": 100, "completion_tokens": 9,
                                 "prompt_cache_hit_tokens": 80,
                                 "prompt_cache_miss_tokens": 20}, oc.PROVIDERS["deepseek"])
        self.assertEqual(ds, {"prompt": 100, "completion": 9, "cache_hit": 80, "cache_miss": 20})
        nested = oc.normalize_usage({"prompt_tokens": 100,
                                     "prompt_tokens_details": {"cached_tokens": 60}},
                                    oc.PROVIDERS["vllm"])
        self.assertEqual((nested["cache_hit"], nested["cache_miss"]), (60, 40))
        silent = oc.normalize_usage({"prompt_tokens": 100}, oc.PROVIDERS["moonshot"])
        self.assertIsNone(silent["cache_hit"])

    def test_concurrency_cap(self):
        self.assertEqual(oc.concurrency_cap("deepseek", "deepseek-v4-flash"), 2500)
        self.assertEqual(oc.concurrency_cap("moonshot", "anything"), 64)


if __name__ == "__main__":
    unittest.main()
