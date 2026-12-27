import contextlib
import io
import os
import unittest
from pathlib import Path
from unittest import mock

from llmkit import agentloop, fsio, llm
from llmkit._kit import llm_client, pricing, promptcache, spend
from llmkit._kitpath import resolve

LIB = resolve("pricing", start=Path(__file__))
PRICE = {"input": "1.00", "cached_input": "0.10", "output": "5.00",
         "source": "https://example.com/pricing", "read": "2026-01-31"}


class PricingOwnerTest(unittest.TestCase):
    def test_the_owner_is_the_lib(self):
        self.assertEqual(Path(pricing().__file__).resolve(), Path(LIB, "pricing", "cost.py").resolve())

    def test_every_consumer_holds_the_owner(self):
        self.assertIs(agentloop.pricing, pricing())

    def test_consumers_price_through_the_owner(self):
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
            self.assertIs(getattr(llm, name), getattr(prefix, name), name)

    def test_the_runner_names_outcomes_through_the_owner(self):
        # A behaviour check: the runner's outcome is whatever the owner's tracker returns.
        prefix = promptcache().prefix
        usage = {"input_tokens": 6, "output_tokens": 1, "cache_read": 4}
        runner = llm.client({"mode": "mock"},
                            mock_responder=lambda req, sha: {"text": "ok", "usage": usage}).runner("m")
        with mock.patch.object(prefix.PrefixTracker, "observe", return_value="OWNER") as owner:
            self.assertEqual(runner(prefix.join_prompt("P", "S"), label="l"), "ok")
        self.assertEqual(owner.call_count, 1)
        sent, seen = owner.call_args[0]
        self.assertEqual(seen, {"input_tokens": 6, "output_tokens": 1, "cache_read": 4})
        self.assertEqual(owner.call_args[1]["extra"]["label"], "l")

    def test_the_runner_hands_the_owner_the_fsio_guard(self):
        runner = llm.client({"mode": "mock"}).runner("m")
        self.assertIs(runner.tracker._guard, fsio.assert_write_allowed)

    def test_prefix_changed_is_an_llm_error_through_the_runner(self):
        # llm-client turns a changed prefix into its own LLMError; PrefixChanged itself is a RuntimeError.
        self.assertTrue(issubclass(llm.PrefixChanged, RuntimeError))
        lc = llm_client()
        runner = llm.client({"mode": "mock"}, mock_responder=lambda r, s: {
            "text": "ok", "usage": {"input_tokens": 9, "cache_read": 0}}).runner("m", stop_on_prefix_change=True)
        runner(llm.join_prompt("stable", "1"))
        with self.assertRaises(lc.LLMError):
            runner(llm.join_prompt("changed", "2"))


class LlmClientOwnerTest(unittest.TestCase):
    def test_the_wire_is_the_llm_client_module(self):
        lc = llm_client()
        self.assertEqual(Path(lc.__file__).resolve(),
                         Path(resolve("llm-client", start=Path(__file__)), "llm_client.py").resolve())
        self.assertIsInstance(llm.client({"mode": "mock"}), lc.Client)

    def test_client_is_built_with_the_fsio_guard(self):
        self.assertIs(llm.client({"mode": "mock"}).write_guard, fsio.assert_write_allowed)
        self.assertIs(llm.from_config({"mode": "mock"}).write_guard, fsio.assert_write_allowed)
        with self.assertRaises(TypeError):        # the guard is not the caller's to swap out
            llm.client({"mode": "mock"}, write_guard=None)

    def test_a_ledger_outside_the_write_roots_stops_the_call_before_it_is_sent(self):
        sent = []
        cfg = {"mode": "live", "api_key_env": "K", "privacy": {"policy": None, "approval_ref": "test"},
               "ledger": "/nonexistent-outside-roots/ledger.jsonl", "pricing": {}}
        client = llm.client(cfg, transport=lambda *a: sent.append(a) or (200, {}, b"{}"))
        with mock.patch.dict(os.environ, {"K": "secret-value"}):
            with self.assertRaises(fsio.WriteOutsideAllowlist):
                client.call(llm_client().Request("m", [{"role": "user", "content": "hi"}]))
        self.assertEqual(sent, [])

    def test_a_cache_ledger_outside_the_write_roots_is_not_written(self):
        # promptcache warns and skips the row rather than failing a paid call.
        outside = "/nonexistent-outside-roots/cache.jsonl"
        runner = llm.client({"mode": "mock"}, mock_responder=lambda r, s: {"text": "ok"}).runner(
            "m", cache_ledger=outside)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(runner(llm.join_prompt("P", "S")), "ok")
        self.assertIn("cache ledger not written", err.getvalue())
        self.assertFalse(os.path.exists(outside))


if __name__ == "__main__":
    unittest.main()
