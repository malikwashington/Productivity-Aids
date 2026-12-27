import io
import os
import unittest
from pathlib import Path
from unittest import mock

from llmkit import agentloop, fsio, anthropic_http, openai_compat
from llmkit._kit import pricing, promptcache, spend
from llmkit._kitpath import resolve

LIB = resolve("pricing", start=Path(__file__))
PRICE = {"input": "1.00", "cached_input": "0.10", "output": "5.00",
         "source": "https://example.com/pricing", "read": "2026-01-31"}


class PricingOwnerTest(unittest.TestCase):
    def test_the_owner_is_the_lib(self):
        self.assertEqual(Path(pricing().__file__).resolve(), Path(LIB, "pricing", "cost.py").resolve())

    def test_every_consumer_holds_the_owner(self):
        for mod in (agentloop, anthropic_http, openai_compat):
            self.assertIs(mod.pricing, pricing(), mod.__name__)

    def test_consumers_price_through_the_owner(self):
        usage = {"prompt": 10, "completion": 10, "cache_hit": 0, "cache_miss": 10}
        with mock.patch.object(pricing(), "cost", return_value="9.999999") as owner:
            self.assertEqual(anthropic_http.pricing.cost(usage, PRICE), "9.999999")
            self.assertEqual(openai_compat.pricing.cost(usage, PRICE), "9.999999")
        self.assertEqual(owner.call_count, 2)
        with mock.patch.object(pricing(), "validate_price", return_value=["owner says no"]):
            with self.assertRaisesRegex(ValueError, "owner says no"):
                agentloop.estimate_cost(10, PRICE)


class SpendOwnerTest(unittest.TestCase):
    def test_bounds_spend_and_money_come_from_the_lib(self):
        memory = spend()
        self.assertEqual(Path(memory.__file__).resolve(),
                         Path(resolve("spend", start=Path(__file__)), "spend", "memory.py").resolve())
        for name in ("Bounds", "Spend", "_money", "_usd"):
            self.assertIs(getattr(agentloop, name), getattr(memory, name), name)

    def test_agentloop_counts_calls_through_the_owner(self):
        # A behaviour check: fan_out's Spend counts a repeated call id once, which only the
        # spend lib's identity-counted cap does.
        bounded = agentloop.Spend(agentloop.Bounds(calls=1))
        self.assertIsNotNone(bounded.reserve(call_id="x"))
        self.assertIsNotNone(bounded.reserve(call_id="x"))
        self.assertIsNone(bounded.reserve(call_id="y"))


class PromptcacheOwnerTest(unittest.TestCase):
    def test_the_prefix_rule_comes_from_the_lib(self):
        prefix = promptcache().prefix
        self.assertEqual(Path(prefix.__file__).resolve(),
                         Path(resolve("promptcache", start=Path(__file__)), "promptcache",
                              "prefix.py").resolve())
        for name in ("PREFIX_MARKER", "PrefixChanged", "join_prompt", "split_prompt"):
            self.assertIs(getattr(openai_compat, name), getattr(prefix, name), name)

    def test_the_runner_names_outcomes_through_the_owner(self):
        # A behaviour check: the runner's outcome is whatever the owner's tracker returns.
        prefix = promptcache().prefix
        body = ('{"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": 10, '
                '"completion_tokens": 1, "prompt_cache_hit_tokens": 4, "prompt_cache_miss_tokens": 6}}')

        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-test"}):
            runner = openai_compat.make_runner("deepseek", "m", stop_on_prefix_change=False,
                                               urlopen=lambda req, timeout=None: Resp(body.encode()),
                                               sleep=lambda s: None)
        with mock.patch.object(prefix.PrefixTracker, "observe", return_value="OWNER") as owner:
            runner(prefix.join_prompt("P", "S"), label="l")
        self.assertEqual(owner.call_count, 1)
        sent, usage = owner.call_args[0]
        self.assertEqual(usage, {"input_tokens": 6, "cache_read": 4})
        self.assertEqual(owner.call_args[1]["extra"]["label"], "l")

    def test_the_runner_hands_the_owner_the_fsio_guard(self):
        runner = openai_compat.make_runner("vllm", "m", urlopen=None, sleep=lambda s: None)
        self.assertIs(runner._cache._guard, fsio.assert_write_allowed)

    def test_prefix_changed_is_still_caught_as_runtime_error(self):
        # It was a RunnerError (a RuntimeError); RunnerError is not its base any more.
        self.assertTrue(issubclass(openai_compat.PrefixChanged, RuntimeError))


if __name__ == "__main__":
    unittest.main()
