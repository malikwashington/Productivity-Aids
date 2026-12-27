import contextlib
import io
import json
import os
import random
import subprocess
import sys
import tempfile
import time
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import llm_client as lc  # noqa: E402

FIX = HERE / "fixtures"
POLICY = FIX / "llm-policy.json"
SRC = {"source": "https://example.com/pricing", "read": "2026-12-01"}
# pricing's table format; claude-haiku-5-5 is absent, so unpriced
PRICING = {"anthropic/claude-sonnet-5-5": dict(SRC, input="2.0", cached_input="0.2", output="10.0",
                                               cache_write="2.5")}
# Sending to a provider needs a privacy decision; these tests opt out explicitly.
OPT_OUT = {"policy": None, "approval_ref": "test-opt-out"}


def fx(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def req(**kw):
    base = dict(model="claude-sonnet-5-5", messages=[{"role": "user", "content": "hi"}])
    base.update(kw)
    return lc.Request(**base)


def spend_ledger():
    return lc._lib("spend").ledger


def pricing_cost():
    return lc._lib("pricing").cost


class FakeTransport:
    """Scripted (status, headers, body) answers; records every call."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, method, url, headers, body, connect_s, read_s):
        self.calls.append({"url": url, "headers": headers, "body": body, "timeouts": (connect_s, read_s)})
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        status, h, js = a
        return status, h, json.dumps(js).encode()


class FakeClock:
    def __init__(self):
        self.t = 0.0
        self.slept = []

    def clock(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


OK = (200, {}, fx("anthropic_tool_use.json"))


def one_call_budget(request=None):
    """The amount a budget reserves for one call of `request` under PRICING."""
    r = request or req()
    prompt = len(lc.canonical({"system": r.system, "messages": r.messages, "tools": r.tools}).encode("utf-8"))
    return spend_ledger().budget_estimate(PRICING["anthropic/claude-sonnet-5-5"], prompt_bytes=prompt,
                                          max_tokens=r.max_tokens)


class HashAndCost(unittest.TestCase):
    def test_hash_ignores_metadata_and_is_order_stable(self):
        a = lc.request_sha256(req(metadata={"actor": "x"}), "anthropic")
        b = lc.request_sha256(req(metadata={"actor": "y"}), "anthropic")
        self.assertEqual(a, b)
        self.assertNotEqual(a, lc.request_sha256(req(max_tokens=5), "anthropic"))
        self.assertNotEqual(a, lc.request_sha256(req(), "bedrock"))

    def test_example_pricing_has_no_hosted_prices(self):
        table = pricing_cost().load_prices(str(HERE.parent / "pricing.example.json"))
        self.assertEqual(sorted(table), ["ollama/<model>", "openai-compatible/<model>"])
        for entry in table.values():
            self.assertEqual((entry["input"], entry["cached_input"], entry["output"]), ("0", "0", "0"))
        # a hosted model is unpriced, so a budget refuses it before anything is sent
        t = FakeTransport([OK])
        with mock.patch.dict(os.environ, {"K": "x"}), tempfile.TemporaryDirectory() as d:
            cl = lc.Client({"mode": "live", "api_key_env": "K", "privacy": OPT_OUT, "ledger": "l.jsonl",
                            "pricing": str(HERE.parent / "pricing.example.json"), "budget_usd": 10},
                           base_dir=Path(d), transport=t)
            with self.assertRaises(lc.BudgetExceeded):
                cl.call(req(model="claude-opus-5-5"))
        self.assertEqual(t.calls, [])

    def test_old_pricing_table_shape_is_exit_2_naming_the_new_key(self):
        old = {"per_million_tokens": {"anthropic/claude-sonnet-5-5": {"input": "<usd>", "output": "<usd>",
                                                                      "cache_read": "<usd>"}}}
        with self.assertRaises(lc.ConfigError) as cm:
            lc.Client({"mode": "mock", "pricing": old})
        self.assertIn("cached_input", str(cm.exception))
        flat_old = {"anthropic/claude-sonnet-5-5": {"input": 2.0, "output": 10.0, "cache_read": 0.2}}
        with self.assertRaises(lc.ConfigError) as cm:
            lc.Client({"mode": "mock", "pricing": flat_old})
        self.assertIn("cached_input", str(cm.exception))
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "pricing.json"
            p.write_text(json.dumps(old), encoding="utf-8")
            cfg = Path(d) / "c.json"
            cfg.write_text(json.dumps({"mode": "mock", "pricing": str(p)}), encoding="utf-8")
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                rc = lc.main(["ask", "hi", "--config", str(cfg)])
            self.assertEqual(rc, 2)
            self.assertIn("cached_input", err.getvalue())
            self.assertIn("source", err.getvalue())


def no_cache_write(model="claude-sonnet-5-5"):
    """PRICING with the cache_write price removed for one model."""
    row = {k: v for k, v in PRICING["anthropic/" + model].items() if k != "cache_write"}
    return {"anthropic/" + model: row}


class CostAndBudget(unittest.TestCase):
    """Cost comes from pricing and is never guessed; the budget is spend's ledger."""

    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"K": "secret-value"})
        self.env.start()
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def client(self, transport, pricing=PRICING, **cfg):
        base = {"mode": "live", "api_key_env": "K", "pricing": pricing, "ledger": "ledger.jsonl",
                "privacy": OPT_OUT}
        base.update(cfg)
        return lc.Client(base, base_dir=self.d, transport=transport, sleep=lambda s: None)

    def rows(self):
        return [json.loads(x) for x in (self.d / "ledger.jsonl").read_text().splitlines()]

    def test_cost_comes_from_pricing(self):
        for name in ("compute_cost", "estimate_max_cost", "load_pricing", "ledger_committed",
                     "open_reserves", "ledger_total", "release_reserve", "ledger_lock", "MILLION"):
            self.assertFalse(hasattr(lc, name), name)
        # behaviour: the owner's figure is the one the client reports and stores
        with mock.patch.object(pricing_cost(), "cost", return_value="1.234567") as owner:
            r = self.client(FakeTransport([OK])).call(req())
        self.assertEqual(r.cost_usd, 1.234567)
        self.assertEqual(self.rows()[-1]["cost_usd"], "1.234567")
        owner.assert_called()
        # and llm-client's usage shape reaches it: cache_read billed at cached_input, not at nothing
        price = dict(SRC, input="3.00", cached_input="0.30", output="15.00")
        text = {"type": "message", "content": [{"type": "text", "text": "x"}], "model": "m",
                "usage": {"input_tokens": 1000, "output_tokens": 500, "cache_read_input_tokens": 2000}}
        r = self.client(FakeTransport([(200, {}, text)]), {"anthropic/claude-sonnet-5-5": price}).call(req())
        self.assertEqual(self.rows()[-1]["cost_usd"], "0.011100")
        self.assertEqual(r.cost_usd, 0.0111)

    def test_missing_cache_write_price_makes_call_unpriced(self):
        pricing = no_cache_write()
        # the response reports cache writes the row cannot price: cost unknown, not billed at input
        t = FakeTransport([OK])
        r = self.client(t, pricing).call(req())
        self.assertIsNone(r.cost_usd)
        self.assertIsNone(self.rows()[-1]["cost_usd"])
        # a request that asks for caching under a budget is refused before it is sent
        t = FakeTransport([OK])
        cached = req(system=[{"type": "text", "text": "long", "cache_control": {"type": "ephemeral"}}])
        with self.assertRaises(lc.BudgetExceeded):
            self.client(t, pricing, budget_usd=100).call(cached)
        self.assertEqual(t.calls, [])

    def test_ledger_cost_is_pricings_decimal_string(self):
        cl = self.client(FakeTransport([OK, OK, OK]))
        for _ in range(3):
            r = cl.call(req())
        # 120*2.0 + 30*10.0 + 2000*0.2 + 1000*2.5 = 3440 micro-dollars
        self.assertEqual([row["cost_usd"] for row in self.rows()], ["0.003440"] * 3)
        self.assertEqual(r.cost_usd, 0.00344)
        self.assertEqual(spend_ledger().ledger_total(self.d / "ledger.jsonl"), Decimal("0.010320"))

    def test_budget_ledger_lines_keep_their_format(self):
        cl = self.client(FakeTransport([OK]), budget_usd="1")
        cl.call(req())
        reserve, call = self.rows()
        self.assertEqual(sorted(reserve), ["id", "kind", "request_sha256", "reserve_usd", "ts"])
        self.assertEqual(reserve["reserve_usd"], str(one_call_budget()))
        self.assertEqual(sorted(call), ["cost_usd", "model", "provider", "request_sha256", "reserve_id",
                                        "ts", "usage"])
        self.assertEqual((call["reserve_id"], call["cost_usd"]), (reserve["id"], "0.003440"))

    def test_failed_call_releases_its_reserve(self):
        with self.assertRaises(lc.LLMError):
            self.client(FakeTransport([(400, {}, {"error": "bad"})]), budget_usd="1").call(req())
        self.assertEqual([r.get("kind") for r in self.rows()], ["reserve", "release"])

    def test_bad_budget_is_config_error(self):
        for bad in ("lots", True, -1):
            with self.assertRaises(lc.ConfigError, msg=bad):
                self.client(FakeTransport([]), budget_usd=bad)
        with self.assertRaises(lc.ConfigError):
            self.client(FakeTransport([]), budget_usd=1, ledger=None)

    def test_parallel_processes_cannot_overshoot_budget_through_client(self):
        # Review Focus 4: four processes, a budget for two calls, every call held in flight
        budget = str(one_call_budget() * 2)
        go, done = self.d / "go", self.d / "done"
        script = (
            "import json, os, sys, time\n"
            "from pathlib import Path\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "import llm_client as lc\n"
            "d, go, done, ok, budget = Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]), sys.argv[5], sys.argv[6]\n"
            "def slow(*a):\n"
            "    while not done.exists():\n"
            "        time.sleep(0.01)\n"
            "    return 200, {}, ok.encode()\n"
            "os.environ['K'] = 'x'\n"
            "cl = lc.Client({'mode': 'live', 'api_key_env': 'K', 'pricing': json.loads(sys.argv[7]),\n"
            "                'ledger': 'ledger.jsonl', 'budget_usd': budget,\n"
            "                'privacy': {'policy': None, 'approval_ref': 'test'}}, base_dir=d, transport=slow)\n"
            "while not go.exists():\n"
            "    time.sleep(0.005)\n"
            "try:\n"
            "    cl.call(lc.Request(model='claude-sonnet-5-5', messages=[{'role': 'user', 'content': 'hi'}]))\n"
            "    print('sent')\n"
            "except lc.BudgetExceeded:\n"
            "    print('refused')\n")
        args = [sys.executable, "-B", "-c", script, str(HERE.parent), str(self.d), str(go), str(done),
                json.dumps(OK[2]), budget, json.dumps(PRICING)]
        procs = [subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for _ in range(4)]
        time.sleep(0.5)                                 # all imported and waiting
        go.write_text("go")
        # The calls that got a reserve wait in flight until `done`; the refused ones exit.
        deadline = time.monotonic() + 20
        while sum(p.poll() is not None for p in procs) < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
        done.write_text("done")
        outs = [p.communicate(timeout=30) for p in procs]
        self.assertEqual(sorted(o.strip() for o, _ in outs), ["refused", "refused", "sent", "sent"], outs)
        self.assertLessEqual(spend_ledger().ledger_total(self.d / "ledger.jsonl"), Decimal(budget))
        self.assertLessEqual(spend_ledger().ledger_committed(self.d / "ledger.jsonl"), Decimal(budget))


class ReserveRecovery(unittest.TestCase):
    """The reserve CLI reads spend's ledger; a failed settle never loses a paid call."""

    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"K": "secret-value"})
        self.env.start()
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.ledger = self.d / "ledger.jsonl"
        self.budget = str(one_call_budget())

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def client(self, transport, **cfg):
        base = {"mode": "live", "api_key_env": "K", "pricing": PRICING, "ledger": "ledger.jsonl",
                "budget_usd": self.budget, "privacy": OPT_OUT}
        base.update(cfg)
        return lc.Client(base, base_dir=self.d, transport=transport, sleep=lambda s: None)

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = lc.main(list(argv))
        return rc, out.getvalue(), err.getvalue()

    def test_cli_lists_and_releases_an_open_reserve(self):
        rid = spend_ledger().LedgerSpend(self.ledger, self.budget).reserve(Decimal(self.budget),
                                                                          request_sha256="s")
        t = FakeTransport([OK])
        with self.assertRaises(lc.BudgetExceeded):          # the open reserve holds the budget
            self.client(t).call(req())
        self.assertEqual(t.calls, [])
        rc, out, _ = self.cli("cost", "--ledger", str(self.ledger))
        self.assertEqual(rc, 0)
        self.assertIn(f"open reserves: ${self.budget}", out)
        self.assertIn(rid, out)
        before = self.ledger.read_text()
        rc, out, _ = self.cli("release", rid, "--ledger", str(self.ledger))   # preview
        self.assertEqual((rc, self.ledger.read_text()), (0, before))
        self.assertIn("preview", out)
        self.assertEqual(self.cli("release", rid, "--ledger", str(self.ledger), "--apply")[0], 0)
        self.client(t).call(req())                          # the budget is usable again
        self.assertEqual(len(t.calls), 1)

    def test_cli_names_a_stale_or_unknown_reserve_not_a_corrupt_ledger(self):
        self.client(FakeTransport([OK])).call(req())
        settled = next(json.loads(x)["reserve_id"] for x in self.ledger.read_text().splitlines()
                       if "reserve_id" in json.loads(x))
        for rid, why in ((settled, "already settled"), ("no-such-id", "no reserve")):
            rc, _, err = self.cli("release", rid, "--ledger", str(self.ledger), "--apply")
            self.assertEqual(rc, 2)
            self.assertIn(why, err)
            self.assertNotIn("corrupt", err)

    def test_settle_failure_keeps_paid_response(self):
        events, t = [], FakeTransport([OK])
        cl = self.client(t, cache_dir="cache")
        cl.audit = events.append
        err = io.StringIO()
        stuck = TimeoutError("could not lock ledger.jsonl.lock: held by pid 1")
        with mock.patch.object(spend_ledger().LedgerSpend, "settle", side_effect=stuck), \
                contextlib.redirect_stderr(err):
            r = cl.call(req())
        self.assertEqual(r.tool_calls[0]["name"], "lookup")  # the paid response reaches the caller
        self.assertEqual(len(events), 1)                     # and the audit trail
        held = spend_ledger().open_reserves(self.ledger)
        self.assertEqual(len(held), 1)                       # the reserve stays open: fail closed
        self.assertIn(held[0]["id"], err.getvalue())
        self.assertIn("release", err.getvalue())
        with self.assertRaises(lc.BudgetExceeded):
            self.client(FakeTransport([OK])).call(req())

    def test_unreadable_reserve_refuses_the_call(self):
        self.ledger.write_text(json.dumps({"kind": "reserve", "id": "r1", "reserve_usd": "lots",
                                           "ts": "x"}) + "\n")
        t = FakeTransport([OK])
        with self.assertRaises(lc.BudgetExceeded) as cm:
            self.client(t).call(req())
        self.assertIn("unreadable", str(cm.exception))
        self.assertEqual(t.calls, [])

    def test_cli_maps_lock_timeout_and_corrupt_ledger_to_exit_2(self):
        self.ledger.write_text("{not json\n")
        rc, _, err = self.cli("cost", "--ledger", str(self.ledger))
        self.assertEqual(rc, 2)
        self.assertIn("corrupt ledger", err)
        rc, _, err = self.cli("release", "r1", "--ledger", str(self.ledger), "--apply")
        self.assertEqual(rc, 2)
        self.assertIn("corrupt ledger", err)
        self.ledger.write_text(json.dumps({"kind": "reserve", "id": "r1", "reserve_usd": "1", "ts": "x"}) + "\n")

        def stuck(p, timeout=10.0):
            raise TimeoutError("could not lock: held by pid 1")
        with mock.patch.object(spend_ledger(), "ledger_lock", stuck):
            rc, _, err = self.cli("release", "r1", "--ledger", str(self.ledger), "--apply")
        self.assertEqual(rc, 2)
        self.assertIn("ledger lock", err)


class Privacy(unittest.TestCase):
    """Sending to a provider needs a privacy decision: a redaction policy, or an approved opt-out."""

    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"K": "secret-value"})
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def test_privacy_redacts_before_send(self):
        seen, events = [], []
        c = lc.Client({"mode": "mock", "privacy": {"policy": str(POLICY), "approval_ref": "D-1"}},
                      mock_responder=lambda r, sha: seen.append(r) or {"text": ""}, audit=events.append)
        c.call(lc.Request("m", [{"role": "user", "content": "card 4111111111111111"}]))
        self.assertEqual(seen[0].messages[0]["content"], "card [CARD]")
        self.assertEqual(seen[0].metadata["approval_ref"], "D-1")
        self.assertEqual(events[0]["approval_ref"], "D-1")
        self.assertEqual(events[0]["redaction_counts"], {"CARD": 1})
        self.assertNotIn("4111111111111111", events[0]["prompt"])

    def test_privacy_rewrites_every_text_block_before_user_pre_send(self):
        seen = []
        c = lc.Client({"mode": "mock", "privacy": {"policy": str(POLICY), "approval_ref": "D-1"}},
                      mock_responder=lambda r, sha: {"text": ""}, pre_send=lambda r: seen.append(r) or r)
        original = [{"role": "user", "content": [{"type": "text", "text": "pay 4111111111111111"}]},
                    {"role": "assistant", "content": [{"type": "tool_use", "id": "t", "name": "n", "input": {}}]},
                    {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t",
                                                  "content": "card 5555555555554444"}]}]
        r = lc.Request("m", original, system=[{"type": "text", "text": "ref 378282246310005"}])
        c.call(r)
        sent = seen[0]                                   # the user hook sees the redacted request
        self.assertEqual(sent.system[0]["text"], "ref [CARD]")
        self.assertEqual(sent.messages[0]["content"][0]["text"], "pay [CARD]")
        self.assertEqual(sent.messages[2]["content"][0]["content"], "card [CARD]")
        self.assertEqual(sent.metadata["redaction_counts"], {"CARD": 3})
        self.assertEqual(original[0]["content"][0]["text"], "pay 4111111111111111")   # caller's copy untouched

    def privacy_client(self, seen, **cfg):
        base = {"mode": "mock", "privacy": {"policy": str(POLICY), "approval_ref": "D-1"}}
        base.update(cfg)
        return lc.Client(base, mock_responder=lambda r, sha: seen.append(r) or {"text": ""})

    def test_privacy_redacts_every_string_leaf_of_every_block(self):
        cards = ["4111111111111111", "5555555555554444", "378282246310005", "4012888888881881",
                 "6011111111111117"]
        seen, events = [], []
        c = self.privacy_client(seen)
        c.audit = events.append
        doc = {"type": "document", "source": {"type": "text", "media_type": "text/plain",
                                              "data": f"invoice card {cards[0]}"}, "title": "inv"}
        nested = {"type": "document", "source": {"type": "text", "media_type": "text/plain",
                                                 "data": f"stored {cards[1]}"}}
        search = {"type": "search_result", "source": "https://example.com/r", "title": "r",
                  "content": [{"type": "text", "text": f"result {cards[4]}"}]}
        messages = [
            {"role": "user", "content": [doc, search]},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "charge",
                                               "input": {"card": cards[2], "items": [{"note": f"or {cards[3]}"}]}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": [nested]}]}]
        c.call(lc.Request("m", messages))
        sent = lc.canonical(seen[0].messages)
        for card in cards:
            self.assertNotIn(card, sent)
        self.assertEqual(seen[0].messages[1]["content"][0]["input"]["card"], "[CARD]")
        self.assertEqual(seen[0].messages[1]["content"][0]["id"], "t1")      # structure kept
        self.assertEqual(events[0]["redaction_counts"], {"CARD": 5})
        # on openai-compatible the tool_use input becomes function.arguments: redacted there too
        _, _, body = lc.load_adapter("openai-compatible").build_request(seen[0], {"base_url": "https://gw.example.com/v1"})
        self.assertNotIn(cards[2], lc.canonical(body))

    def test_privacy_refuses_blocks_it_cannot_redact(self):
        c = self.privacy_client([])
        image = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBO"}}
        pdf = {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": "JVBE"}}
        url_doc = {"type": "document", "source": {"type": "url", "url": "https://example.com/a.pdf"}}
        for block in (image, pdf, url_doc, {"type": "mystery", "text": "x"}):
            for content in ([block], [{"type": "tool_result", "tool_use_id": "t", "content": [block]}]):
                with self.assertRaises(lc.ConfigError, msg=(block, content)) as cm:
                    c.call(lc.Request("m", [{"role": "user", "content": content}]))
                self.assertIn("privacy", str(cm.exception))

    def test_privacy_refuses_extra_that_overrides_redacted_fields(self):
        seen = []
        c = self.privacy_client(seen)
        for key in ("messages", "system", "tools"):
            with self.assertRaises(lc.ConfigError) as cm:
                c.call(lc.Request("m", [{"role": "user", "content": "hi"}],
                                  extra={key: [{"role": "user", "content": "card 4111111111111111"}]}))
            self.assertIn(key, str(cm.exception))
        self.assertEqual(seen, [])
        c.call(lc.Request("m", [{"role": "user", "content": "hi"}], extra={"tool_choice": {"type": "auto"}}))
        self.assertEqual(len(seen), 1)

    CARD = "4111111111111111"
    BODIES = {"anthropic": {"api_key_env": "K"}, "bedrock": {"region": "us-east-1"},
              "openai-compatible": {"base_url": "https://gw.example.com/v1"}, "ollama": {}}

    def bodies(self, r):
        """The request body each of four adapters would send for the request the provider gets."""
        env = {"AWS_ACCESS_KEY_ID": "AKIDEXAMPLE", "AWS_SECRET_ACCESS_KEY": "s3cr3t"}
        with mock.patch.dict(os.environ, env):
            return {name: lc.canonical(lc.load_adapter(name).build_request(r, cfg)[2])
                    for name, cfg in self.BODIES.items()}

    def assert_never_sent(self, request):
        """The card is redacted out of every adapter's body, or the call is refused before sending."""
        seen = []
        try:
            self.privacy_client(seen).call(request)
        except lc.ConfigError as e:
            self.assertIn("privacy", str(e))
            self.assertEqual(seen, [])
            return "refused"
        for name, body in self.bodies(seen[0]).items():
            self.assertNotIn(self.CARD, body, name)
        return "redacted"

    def test_request_fails_closed_everywhere_a_card_can_hide(self):
        card = self.CARD
        U = lambda content, **kw: lc.Request("m", [{"role": "user", "content": content}], **kw)  # noqa: E731
        use = lambda **inp: lc.Request("m", [{"role": "assistant", "content": [  # noqa: E731
            {"type": "tool_use", "id": "t", "name": "f", "input": inp}]}])
        cases = {
            "int leaf": (use(acct=int(card)), "redacted"),
            "dict key": (use(by_card={card: 1}), "refused"),
            "tuple": (use(c=(card,)), "redacted"),
            "bytes leaf": (use(c=card.encode()), "refused"),
            "tool_use id": (lc.Request("m", [{"role": "assistant", "content": [
                {"type": "tool_use", "id": card, "name": "f", "input": {}}]}]), "refused"),
            "tool_result tool_use_id": (U([{"type": "tool_result", "tool_use_id": card, "content": "x"}]), "refused"),
            "extra.metadata.user_id": (U("x", extra={"metadata": {"user_id": card}}), "redacted"),
            "extra.stop_sequences": (U("x", extra={"stop_sequences": [card]}), "redacted"),
            "extra.prediction.content": (U("x", extra={"prediction": {"type": "content", "content": "card " + card}}),
                                         "redacted"),
            "response_format description": (U("x", extra={"response_format": {"type": "json_schema", "json_schema": {
                "name": "s", "schema": {"description": "card " + card}}}}), "redacted"),
            "tool_choice.name": (U("x", extra={"tool_choice": {"type": "tool", "name": card}}), "redacted"),
            "tool description": (U("x", tools=[{"name": "f", "description": "card " + card,
                                                "input_schema": {"type": "object"}}]), "redacted"),
            "input_schema enum": (U("x", tools=[{"name": "f", "input_schema": {
                "type": "object", "properties": {"c": {"enum": [card]}}}}]), "redacted"),
            "tool name": (U("x", tools=[{"name": card, "input_schema": {"type": "object"}}]), "refused"),
            "user_location": (U("x", tools=[{"type": "web_search_20250305", "name": "web_search",
                                             "user_location": {"type": "approximate", "city": card}}]), "redacted"),
            "message name key": (lc.Request("m", [{"role": "user", "content": "x", "name": card}]), "refused"),
            "message role": (lc.Request("m", [{"role": "user " + card, "content": "x"}]), "refused"),
            "non-dict message": (lc.Request("m", ["card " + card]), "refused"),
            "text-block name": (U([{"type": "text", "text": "x", "name": card}]), "refused"),
            "tool_use name": (lc.Request("m", [{"role": "assistant", "content": [
                {"type": "tool_use", "id": "t", "name": card, "input": {}}]}]), "refused"),
            "cache_control payload": (U([{"type": "text", "text": "x",
                                          "cache_control": {"type": "ephemeral", "n": card}}]), "refused"),
            "document media_type": (U([{"type": "document", "source": {
                "type": "text", "media_type": "text/plain;" + card, "data": "x"}}]), "refused"),
            "thinking block": (lc.Request("m", [{"role": "assistant", "content": [
                {"type": "thinking", "thinking": card, "signature": "s"}]}]), "refused"),
        }
        for name, (request, expected) in cases.items():
            with self.subTest(name):
                self.assertEqual(self.assert_never_sent(request), expected)

    def test_signed_and_disguised_numbers_and_tool_keys_fail_closed(self):
        card = self.CARD

        class Sneaky(int):
            def __str__(self):
                return "7"
        use = lambda **inp: lc.Request("m", [{"role": "assistant", "content": [  # noqa: E731
            {"type": "tool_use", "id": "t", "name": "f", "input": inp}]}])
        U = lambda content, **kw: lc.Request("m", [{"role": "user", "content": content}], **kw)  # noqa: E731
        cases = {
            "negative int": (use(a=-int(card)), "redacted"),
            "negative float": (use(a=-4.111111111111111e15), "redacted"),
            "int subclass hiding its digits": (use(a=Sneaky(int(card))), "redacted"),
            "tool top-level key": (U("x", tools=[{"name": "f", "input_schema": {"type": "object"}, card: "x"}]),
                                   "refused"),
            "model": (lc.Request("card-" + card, [{"role": "user", "content": "x"}]), "refused"),
        }
        for name, (request, expected) in cases.items():
            with self.subTest(name):
                self.assertEqual(self.assert_never_sent(request), expected)
        for bad in ({"max_tokens": True}, {"max_tokens": "1024"}, {"temperature": "0.5"},
                    {"temperature": True}, {"max_tokens": int(card)}, {"temperature": float(card)}):
            with self.subTest(bad), self.assertRaises(lc.ConfigError):
                self.privacy_client([]).call(lc.Request("m", [{"role": "user", "content": "x"}], **bad))

    def test_redacted_numbers_and_allowed_structure_still_send(self):
        seen = []
        self.privacy_client(seen).call(lc.Request("m", [
            {"role": "user", "content": [{"type": "text", "text": "hi",
                                          "cache_control": {"type": "ephemeral", "ttl": "1h"}}]},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "f",
                                               "input": {"n": 3, "ok": True, "acct": int(self.CARD)}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "done",
                                          "is_error": False}]}],
            tools=[{"name": "f", "description": "d", "input_schema": {"type": "object"}, "effect": "read"}],
            extra={"tool_choice": {"type": "auto"}, "temperature_note": 0.5}))
        r = seen[0]
        self.assertEqual(r.messages[1]["content"][0]["input"], {"n": 3, "ok": True, "acct": "[CARD]"})
        self.assertEqual(r.messages[0]["content"][0]["cache_control"], {"type": "ephemeral", "ttl": "1h"})
        self.assertEqual(r.tools[0]["name"], "f")
        self.assertEqual(r.extra, {"tool_choice": {"type": "auto"}, "temperature_note": 0.5})

    def test_redaction_profile_comes_from_the_policy(self):
        events = []
        c = self.privacy_client([])
        c.audit = events.append
        c.call(lc.Request("m", [{"role": "user", "content": "hi"}], metadata={"redaction_profile": "none, trust me"}))
        policy = c.privacy["policy"]
        self.assertEqual(events[0]["redaction_profile"], f"policy {policy.version} {policy.sha256}")
        self.assertIn("llm-client-test.1", events[0]["redaction_profile"])

    def live_policy_client(self, provider, transport):
        cfgs = {"openai-compatible": {"base_url": "https://gw.example.com/v1"},
                "azure-openai": {"endpoint": "https://res.example.com", "deployments": {"m": "dep"}},
                "ollama": {}, "anthropic": {}}
        return lc.Client(dict(cfgs[provider], mode="live", provider=provider, api_key_env="K",
                              privacy={"policy": str(POLICY), "approval_ref": "D-1"}),
                         transport=transport, sleep=lambda s: None)

    def test_wire_scan_refuses_a_card_an_adapter_joins_back_together(self):
        halves = [{"type": "text", "text": "card 41111111"}, {"type": "text", "text": "11111111 ok"}]
        requests = {
            "text": lc.Request("m", [{"role": "user", "content": halves}]),
            "system": lc.Request("m", [{"role": "user", "content": "x"}], system=halves),
            "tool_result": lc.Request("m", [{"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t", "content": halves}]}]),
        }
        for provider in ("openai-compatible", "azure-openai", "ollama"):
            for name, request in requests.items():
                with self.subTest(provider=provider, part=name):
                    t = FakeTransport([OK])
                    with self.assertRaises(lc.ConfigError) as cm:
                        self.live_policy_client(provider, t).call(request)
                    self.assertIn("privacy", str(cm.exception))
                    self.assertNotIn("4111", str(cm.exception))
                    self.assertEqual(t.calls, [])

    def test_wire_scan_passes_a_redacted_request(self):
        ok = (200, {}, {"choices": [{"message": {"content": "fine"}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 1, "completion_tokens": 1}})
        t = FakeTransport([ok])
        r = self.live_policy_client("openai-compatible", t).call(lc.Request("m", [{"role": "user", "content": [
            {"type": "text", "text": "card 4111111111111111"}, {"type": "text", "text": " mail a@example.com"}]}],
            system="ref 5555555555554444"))
        self.assertEqual(r.text, "fine")
        self.assertEqual(len(t.calls), 1)
        self.assertNotIn(b"4111111111111111", t.calls[0]["body"])

    def test_wire_scan_skips_the_configured_host(self):
        replies = {"ollama": {"model": "m", "message": {"role": "assistant", "content": "ok"}, "done": True},
                   "openai-compatible": {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                                         "usage": {"prompt_tokens": 1, "completion_tokens": 1}}}
        cases = [("ollama", "http://127.0.0.1:11434"), ("ollama", "http://192.168.1.20:11434"),
                 ("openai-compatible", "http://10.0.0.5:8000/v1")]
        for mode in ("live", "record"):
            for provider, base in cases:
                with self.subTest(mode=mode, provider=provider, base=base), tempfile.TemporaryDirectory() as d:
                    t = FakeTransport([(200, {}, replies[provider])])
                    c = lc.Client({"mode": mode, "provider": provider, "base_url": base, "api_key_env": "K",
                                   "cassettes_dir": d, "privacy": {"policy": str(POLICY), "approval_ref": "D-1"}},
                                  transport=t, sleep=lambda s: None)
                    self.assertEqual(c.call(lc.Request("m", [{"role": "user", "content": "hello"}])).text, "ok")
                    self.assertEqual(len(t.calls), 1)
                    self.assertTrue(t.calls[0]["url"].startswith(base))

    def test_wire_scan_still_scans_the_request_part_of_the_url(self):
        card = "4111111111111111"
        azure = {"mode": "live", "provider": "azure-openai", "endpoint": "http://10.0.0.5", "api_key_env": "K",
                 "privacy": {"policy": str(POLICY), "approval_ref": "D-1"}}
        # A card as the model is refused by the model check before any URL is built...
        t = FakeTransport([OK])
        with self.assertRaises(lc.ConfigError) as cm:
            lc.Client(azure, transport=t).call(lc.Request(card, [{"role": "user", "content": "hi"}]))
        self.assertIn("privacy", str(cm.exception))
        self.assertEqual(t.calls, [])
        # ...and the wire scan would catch it too: the deployment segment after the endpoint is scanned.
        c = lc.Client(azure, transport=t)
        for url in (f"http://10.0.0.5/openai/deployments/{card}/chat/completions?api-version=2024-10-21",
                    "http://10.0.0.5/openai/deployments/10.0.0.9/chat/completions?api-version=2024-10-21"):
            with self.subTest(url=url):
                with self.assertRaises(lc.ConfigError) as cm:
                    c._wire_scan(url, {})
                self.assertIn("URL", str(cm.exception))
                self.assertNotIn(card, str(cm.exception))
        # Through a real call: a model the check passes, mapped to a deployment that puts a card in the URL.
        t = FakeTransport([OK])
        with self.assertRaises(lc.ConfigError):
            lc.Client(dict(azure, deployments={"m": card}), transport=t).call(
                lc.Request("m", [{"role": "user", "content": "hi"}]))
        self.assertEqual(t.calls, [])

    def test_wire_scan_refuses_a_value_it_cannot_scan(self):
        class Opaque:
            def __str__(self):
                return "card 4111111111111111"

        def inject(r):
            return lc.Request(r.model, [{"role": "assistant", "content": [
                {"type": "tool_use", "id": "t1", "name": "f", "input": {"x": Opaque()}}]}], metadata=r.metadata)

        t = FakeTransport([OK])
        c = lc.Client({"mode": "live", "provider": "ollama", "api_key_env": "K",
                       "privacy": {"policy": str(POLICY), "approval_ref": "D-1"}},
                      transport=t, sleep=lambda s: None, pre_send=inject)
        with self.assertRaises(lc.ConfigError) as cm:
            c.call(lc.Request("m", [{"role": "user", "content": "hi"}]))
        self.assertIn("privacy", str(cm.exception))
        self.assertEqual(t.calls, [])

    def test_live_without_privacy_is_exit_2(self):
        for mode in ("live", "record"):
            with self.assertRaises(lc.ConfigError) as cm:
                lc.Client({"mode": mode, "api_key_env": "K"})
            self.assertIn("privacy", str(cm.exception))
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "c.json"
            cfg.write_text(json.dumps({"mode": "live", "api_key_env": "K"}), encoding="utf-8")
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(lc.main(["ask", "hi", "--config", str(cfg)]), 2)
            self.assertIn("privacy", err.getvalue())

    def test_explicit_opt_out_needs_approval_ref(self):
        for bad in ({"policy": None}, {"policy": None, "approval_ref": ""},
                    {"policy": None, "approval_ref": "  "}, {"approval_ref": "D-1"}, "off",
                    {"policy": None, "approval_ref": "D-1", "polcy": "x"}):
            with self.assertRaises(lc.ConfigError, msg=bad) as cm:
                lc.Client({"mode": "live", "api_key_env": "K", "privacy": bad})
            self.assertIn("privacy", str(cm.exception))
        events, t = [], FakeTransport([OK])
        cl = lc.Client({"mode": "live", "api_key_env": "K", "privacy": {"policy": None, "approval_ref": "D-7"}},
                       transport=t, audit=events.append)
        cl.call(req(messages=[{"role": "user", "content": "card 4111111111111111"}]))
        self.assertIn("4111111111111111", t.calls[0]["body"].decode())   # sent as is: the opt-out
        self.assertEqual(events[0]["approval_ref"], "D-7")

    def test_mock_mode_needs_no_privacy(self):
        for mode in ("mock", "replay"):
            lc.Client({"mode": mode})

    def test_privacy_without_redact_is_exit_2(self):
        real = lc.resolve

        def no_redact(name, *a, **kw):
            if name == "redact":
                raise LookupError("unknown module 'redact'")
            return real(name, *a, **kw)
        with mock.patch.object(lc, "resolve", no_redact):
            with self.assertRaises(LookupError):
                lc.Client({"mode": "mock", "privacy": {"policy": str(POLICY), "approval_ref": "D-1"}})
            with tempfile.TemporaryDirectory() as d:
                cfg = Path(d) / "c.json"
                cfg.write_text(json.dumps({"mode": "mock", "privacy": {"policy": str(POLICY),
                                                                       "approval_ref": "D-1"}}))
                err = io.StringIO()
                with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(lc.main(["ask", "hi", "--config", str(cfg)]), 2)
                self.assertIn("redact", err.getvalue())

    def test_bad_policy_is_config_error(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "p.json"
            p.write_text(json.dumps({"version": "1", "classes": {}}), encoding="utf-8")
            with self.assertRaises(lc.ConfigError):      # no rule for the classes redact detects
                lc.Client({"mode": "mock", "privacy": {"policy": str(p), "approval_ref": "D-1"}})
            with self.assertRaises(lc.ConfigError):
                lc.Client({"mode": "mock", "privacy": {"policy": str(Path(d) / "missing.json"),
                                                       "approval_ref": "D-1"}})


class Runner(unittest.TestCase):
    def test_runner_returns_reply_text(self):
        c = lc.Client({"mode": "mock"}, mock_responder=lambda req, sha: {"text": "ok"})
        self.assertEqual(c.runner("m")("hi", label="t"), "ok")

    def test_runner_sends_one_user_message_with_its_settings(self):
        seen = []
        c = lc.Client({"mode": "mock"}, mock_responder=lambda r, sha: seen.append(r) or {"text": "ok"})
        c.runner("m", system="be brief", max_tokens=7)("hi", label="t1")
        r = seen[0]
        self.assertEqual((r.model, r.messages, r.system, r.max_tokens, r.metadata["label"]),
                         ("m", [{"role": "user", "content": "hi"}], "be brief", 7, "t1"))
        c.runner()("hi")
        self.assertEqual(seen[1].model, lc.DEFAULTS["model"])

    def test_runner_tracks_the_prefix_and_writes_the_cache_ledger(self):
        pc = lc._lib("promptcache")
        prefix = "rubric " * 20
        usage = iter([{"input_tokens": 50}, {"input_tokens": 5, "cache_read": 45}])
        c = lc.Client({"mode": "mock"},
                      mock_responder=lambda r, sha: {"text": "ok", "usage": next(usage)})
        with tempfile.TemporaryDirectory() as d:
            guarded = []
            c.write_guard = guarded.append
            run = c.runner("m", cache_ledger=str(Path(d) / "cache.jsonl"))
            run(pc.prefix.join_prompt(prefix, "case 1"), label="a")
            run(pc.prefix.join_prompt(prefix, "case 2"), label="b")
            rows = pc.outcome.read(str(Path(d) / "cache.jsonl"))
        # the first call reports no cache_read: unreported, not a miss
        self.assertEqual([(r["label"], r["outcome"]) for r in rows], [("a", None), ("b", "HIT")])
        self.assertEqual(guarded, [str(Path(d) / "cache.jsonl")] * 2)

    def test_runner_prefix_change_is_llm_error(self):
        pc = lc._lib("promptcache")
        c = lc.Client({"mode": "mock"},
                      mock_responder=lambda r, sha: {"text": "ok", "usage": {"input_tokens": 9, "cache_read": 0}})
        run = c.runner("m", stop_on_prefix_change=True)
        run(pc.prefix.join_prompt("stable", "1"))
        with self.assertRaises(lc.LLMError) as cm:
            run(pc.prefix.join_prompt("changed", "2"), label="x")
        self.assertIn("prefix changed", str(cm.exception))


class RunnerParity(unittest.TestCase):
    """What llmkit's make_runner did that Client.runner must still do."""

    PRICE = dict(SRC, input="0.28", cached_input="0.028", output="0.42")

    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-test"})
        self.env.start()
        self.tmp = tempfile.TemporaryDirectory()
        self.ledger = str(Path(self.tmp.name) / "cache.jsonl")
        self.seen = set()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def provider(self, *failures):
        """Answers like DeepSeek: a 1000-token prefix is cached once seen; the 300-token suffix never is."""
        pc = lc._lib("promptcache")
        outer = self

        class T(FakeTransport):
            def __call__(self, method, url, headers, body, connect_s, read_s):
                if failures and len(self.calls) < len(failures):
                    self.answers.insert(0, (failures[len(self.calls)], {}, {"error": "busy"}))
                    return super().__call__(method, url, headers, body, connect_s, read_s)
                prompt = json.loads(body)["messages"][0]["content"]
                prefix, _ = pc.prefix.split_prompt(prompt)
                hit = 1000 if prefix in outer.seen else 0
                outer.seen.add(prefix)
                self.answers.insert(0, (200, {}, {"choices": [{"message": {"content": "reply"}}],
                                                  "usage": {"prompt_tokens": 1300, "completion_tokens": 5,
                                                            "prompt_cache_hit_tokens": hit,
                                                            "prompt_cache_miss_tokens": 1300 - hit}}))
                return super().__call__(method, url, headers, body, connect_s, read_s)
        return T([])

    def client(self, t, **cfg):
        base = {"mode": "live", "provider": "openai-compatible", "preset": "deepseek", "api_key_env": None,
                "privacy": OPT_OUT}
        base.update(cfg)
        return lc.Client(base, base_dir=Path(self.tmp.name), transport=t, sleep=lambda s: None)

    def rows(self):
        return lc._lib("promptcache").outcome.read(self.ledger)

    def test_a_changed_prefix_stops_the_run_by_default(self):
        pc = lc._lib("promptcache")
        run = self.client(self.provider()).runner("deepseek-v4-flash", cache_ledger=self.ledger)
        run(pc.prefix.join_prompt("STABLE", "a"))
        with self.assertRaises(lc.LLMError):
            run(pc.prefix.join_prompt("STABLE but batch 2", "b"))
        self.assertEqual(self.rows()[-1]["outcome"], pc.outcome.MISS_PREFIX_CHANGED)
        free = self.client(self.provider()).runner("m", stop_on_prefix_change=False)
        free(pc.prefix.join_prompt("A", "a"))
        free(pc.prefix.join_prompt("B", "b"))                     # opting out still works

    def test_request_settings_reach_the_body_and_the_wire(self):
        t = self.provider()
        run = self.client(t).runner("deepseek-v4-flash", temperature=0, response_format={"type": "json_object"},
                                    extra={"top_p": 0.5}, timeout=12.5)
        run("hello", label="t")
        body = json.loads(t.calls[0]["body"])
        self.assertEqual((body["temperature"], body["response_format"], body["top_p"], body["stream"]),
                         (0, {"type": "json_object"}, 0.5, False))
        self.assertEqual(body["messages"], [{"role": "user", "content": "hello"}])
        self.assertNotIn("tools", body)
        self.assertEqual(t.calls[0]["timeouts"][1], 12.5)

    def test_max_retries_bounds_the_attempts_and_is_recorded(self):
        t = self.provider(429, 503)
        run = self.client(t).runner("m", cache_ledger=self.ledger, max_retries=2)
        self.assertEqual(run("p"), "reply")
        self.assertEqual(self.rows()[0]["retries"], 2)
        t = self.provider(503, 503, 503)
        with self.assertRaises(lc.LLMError):
            self.client(t).runner("m", max_retries=1)("p")
        self.assertEqual(len(t.calls), 2)                          # the first attempt and one retry

    def test_cache_ledger_rows_carry_the_call_details(self):
        run = self.client(self.provider()).runner("deepseek-v4-flash", cache_ledger=self.ledger)
        run("plain", label="lab")
        row = self.rows()[0]
        for key, want in (("label", "lab"), ("provider", "openai-compatible"), ("model", "deepseek-v4-flash"),
                          ("prompt_tokens", 1300), ("completion_tokens", 5), ("retries", 0)):
            self.assertEqual(row[key], want, key)
        self.assertIn("seconds", row)
        self.assertNotIn("cost_usd", row)                          # no price table named: no cost

    def test_prices_add_cost_to_records_and_ledger(self):
        pc = lc._lib("promptcache")
        run = self.client(self.provider(), pricing={"openai-compatible/deepseek-v4-flash": self.PRICE}) \
            .runner("deepseek-v4-flash", cache_ledger=self.ledger)
        run(pc.prefix.join_prompt("STABLE", "a"))
        run(pc.prefix.join_prompt("STABLE", "b"))
        # Miss: 1300 * 0.28 + 5 * 0.42 = 366.1 micro-dollars, rounded to 366.
        # Hit: 300 * 0.28 + 1000 * 0.028 + 5 * 0.42 = 114.1, rounded to 114.
        self.assertEqual([r["cost_usd"] for r in run.tracker.records], ["0.000366", "0.000114"])
        self.assertEqual([r["cost_usd"] for r in self.rows()], ["0.000366", "0.000114"])
        self.assertEqual(pc.outcome.summarize(self.rows())["cost_usd"], "0.000480")

    def test_without_prices_records_have_no_cost(self):
        run = self.client(self.provider()).runner("m", cache_ledger=self.ledger)
        run("p")
        self.assertNotIn("cost_usd", run.tracker.records[0])
        self.assertNotIn("cost_usd", lc._lib("promptcache").outcome.summarize(self.rows()))

    def test_unpriced_model_fails_before_any_request(self):
        t = self.provider()
        cl = self.client(t, pricing={"openai-compatible/other-model": self.PRICE})
        with self.assertRaisesRegex(lc.ConfigError, "no price for model 'deepseek-v4-flash'"):
            cl.runner("deepseek-v4-flash")
        self.assertEqual(t.calls, [])
        bad = {"openai-compatible/deepseek-v4-flash": dict(self.PRICE, input="-1")}
        with self.assertRaisesRegex(lc.ConfigError, "input"):
            self.client(t, pricing=bad)
        self.assertEqual(t.calls, [])

    def test_a_missing_named_price_file_is_a_config_error(self):
        with self.assertRaisesRegex(lc.ConfigError, "does not exist"):
            self.client(self.provider(), pricing="no-such-prices.json")

    def test_an_empty_named_table_fails_the_runner_build(self):
        t = self.provider()
        cl = self.client(t, pricing={})
        with self.assertRaisesRegex(lc.ConfigError, "no price for model"):
            cl.runner("deepseek-v4-flash")
        self.assertEqual(t.calls, [])

    def test_no_pricing_key_builds_and_records_no_cost(self):
        t = self.provider()
        run = self.client(t).runner("deepseek-v4-flash", cache_ledger=self.ledger)   # the default table is not a check
        self.assertEqual(run("p"), "reply")
        self.assertNotIn("cost_usd", self.rows()[0])
        mock_client = lc.Client({"mode": "mock"}, base_dir=Path(self.tmp.name),
                                mock_responder=lambda r, s: {"text": "ok"})
        self.assertEqual(mock_client.runner("whatever")("hi"), "ok")

    def test_response_over_8_mib_is_refused(self):
        class Big(FakeConnection):
            def getresponse(self):
                resp = mock.Mock(status=200)
                resp.getheaders.return_value = []
                resp.read.side_effect = lambda n=-1: b"x" * (n if n >= 0 else 9 * 1024 * 1024)
                return resp
        with mock.patch.object(lc.http.client, "HTTPSConnection", Big):
            with self.assertRaisesRegex(lc.LLMError, "too large"):
                lc.http_transport("POST", "https://api.example.com/v1", {}, b"{}", 1, 1)


class UsageReporting(unittest.TestCase):
    def test_unreported_cache_counts_stay_absent(self):
        a = lc.load_adapter("anthropic")
        r = a.parse_response({"type": "message", "content": [], "usage": {"input_tokens": 3, "output_tokens": 1}})
        self.assertEqual(r.usage, {"input_tokens": 3, "output_tokens": 1})
        o = lc.load_adapter("openai-compatible")
        r = o.parse_response({"choices": [{"message": {"content": "x"}, "finish_reason": "stop"}],
                              "usage": {"prompt_tokens": 9, "completion_tokens": 2}})
        self.assertEqual(r.usage, {"input_tokens": 9, "output_tokens": 2})
        self.assertEqual(lc.norm_usage({"input_tokens": 1, "cache_read": 0}),
                         {"input_tokens": 1, "output_tokens": 0, "cache_read": 0})   # a real 0 is kept

    def test_anthropic_reports_1h_cache_writes(self):
        js = {"type": "message", "content": [],
              "usage": {"input_tokens": 10, "output_tokens": 2, "cache_read_input_tokens": 0,
                        "cache_creation_input_tokens": 100,
                        "cache_creation": {"ephemeral_5m_input_tokens": 60, "ephemeral_1h_input_tokens": 40}}}
        r = lc.load_adapter("anthropic").parse_response(js)
        self.assertEqual(r.usage, {"input_tokens": 10, "output_tokens": 2, "cache_read": 0,
                                   "cache_write": 100, "cache_write_1h": 40})
        price = dict(SRC, input="3.00", cached_input="0.30", output="15.00", cache_write="3.75",
                     cache_write_1h="6.00")
        # 10*3 + 2*15 + 60*3.75 + 40*6 = 525 micro-dollars
        self.assertEqual(pricing_cost().cost(r.usage, price), "0.000525")


class Adapters(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"K": "secret-value", "AWS_ACCESS_KEY_ID": "AKIDEXAMPLE",
                                                "AWS_SECRET_ACCESS_KEY": "s3cr3t", "TOK": "tok"})
        self.env.start()
        self.tools = [{"name": "lookup", "description": "d", "effect": "read",
                       "input_schema": {"type": "object", "properties": {"key": {"type": "string"}}},
                       "cache_control": {"type": "ephemeral"}}]

    def tearDown(self):
        self.env.stop()

    def test_anthropic_build_and_parse(self):
        a = lc.load_adapter("anthropic")
        system = [{"type": "text", "text": "frozen", "cache_control": {"type": "ephemeral"}}]
        url, h, body = a.build_request(req(system=system, tools=self.tools,
                                           extra={"tool_choice": {"type": "auto"}}), {"api_key_env": "K"})
        self.assertEqual(url, "https://api.anthropic.com/v1/messages")
        self.assertEqual(h["x-api-key"], "secret-value")
        self.assertEqual(h["anthropic-version"], "2023-06-01")
        self.assertEqual(body["system"][0]["cache_control"], {"type": "ephemeral"})
        self.assertNotIn("effect", body["tools"][0])
        self.assertEqual(body["tools"][0]["cache_control"], {"type": "ephemeral"})
        self.assertNotIn("temperature", body)
        self.assertNotIn("metadata", body)
        r = a.parse_response(fx("anthropic_tool_use.json"))
        self.assertEqual(r.text, "Looking that up.")
        self.assertEqual(r.tool_calls, [{"id": "toolu_01", "name": "lookup", "input": {"key": "a1"}}])
        self.assertEqual(r.usage, {"input_tokens": 120, "output_tokens": 30, "cache_read": 2000, "cache_write": 1000})
        self.assertEqual(r.stop_reason, "tool_use")

    def test_anthropic_missing_key(self):
        with self.assertRaises(lc.LLMError):
            lc.load_adapter("anthropic").build_request(req(), {"api_key_env": "NOT_SET_ANYWHERE_X"})

    def test_bedrock_build_sign_parse(self):
        a = lc.load_adapter("bedrock")
        url, h, body = a.build_request(req(tools=self.tools), {"region": "us-east-1"})
        self.assertEqual(url, "https://bedrock-runtime.us-east-1.amazonaws.com/model/anthropic.claude-sonnet-5-5/invoke")
        self.assertEqual(body["anthropic_version"], "bedrock-2023-05-31")
        self.assertNotIn("model", body)
        signed = a.sign(url, h, b"{}", {"region": "us-east-1"})
        self.assertTrue(signed["Authorization"].startswith("AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/"))
        self.assertIn("/us-east-1/bedrock/aws4_request", signed["Authorization"])
        url2, _, _ = a.build_request(req(), {"region": "us-east-1", "model_map": {"claude-sonnet-5-5": "us.anthropic.x:0"}})
        self.assertTrue(url2.endswith("/model/us.anthropic.x%3A0/invoke"))
        self.assertEqual(a.parse_response(fx("anthropic_tool_use.json")).provider, "bedrock")

    def test_sigv4_known_vectors(self):
        a = lc.load_adapter("bedrock")
        # AWS documentation example for deriving a signing key.
        k = a.signing_key("wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY", "20120215", "us-east-1", "iam")
        self.assertEqual(k.hex(), "f4780e2d9f65fa895f9c67b32ce1baf0b0d8a43505a000a1a9e090d414db404d")
        # AWS SigV4 test suite, "get-vanilla".
        h = a.sigv4("GET", "https://example.amazonaws.com/", {}, b"", "us-east-1", "service",
                    "AKIDEXAMPLE", "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY", amz_date="20150830T123600Z")
        self.assertTrue(h["Authorization"].endswith(
            "Signature=5fa00fa31553b73ebf1942676e86291e8372ff2a2260956d9b8aae1d763fbf31"))
        self.assertIn("SignedHeaders=host;x-amz-date", h["Authorization"])

    def test_sigv4_deterministic_and_payload_bound(self):
        a = lc.load_adapter("bedrock")
        args = ("POST", "https://h.example.com/model/x/invoke", {"content-type": "application/json"})
        s1 = a.sigv4(*args, b"{}", "r", "bedrock", "AK", "SK", amz_date="20260101T000000Z")
        s2 = a.sigv4(*args, b"{}", "r", "bedrock", "AK", "SK", amz_date="20260101T000000Z")
        s3 = a.sigv4(*args, b"{ }", "r", "bedrock", "AK", "SK", amz_date="20260101T000000Z")
        self.assertEqual(s1, s2)
        self.assertNotEqual(s1["Authorization"], s3["Authorization"])

    def test_vertex(self):
        a = lc.load_adapter("vertex")
        url, h, body = a.build_request(req(), {"project_id": "p-1", "token_env": "TOK"})
        self.assertEqual(url, "https://aiplatform.googleapis.com/v1/projects/p-1/locations/global/"
                              "publishers/anthropic/models/claude-sonnet-5-5:rawPredict")
        self.assertEqual(h["Authorization"], "Bearer tok")
        self.assertEqual(body["anthropic_version"], "vertex-2023-10-16")
        url, _, _ = a.build_request(req(), {"project_id": "p", "region": "europe-west1", "token_env": "TOK"})
        self.assertTrue(url.startswith("https://europe-west1-aiplatform.googleapis.com/"))
        with self.assertRaises(lc.LLMError):
            a.build_request(req(), {"project_id": "p", "token_command": "gcloud auth"})   # not an argv list

    def tool_conversation(self):
        return req(system="be brief", tools=self.tools, messages=[
            {"role": "user", "content": "find a1"},
            {"role": "assistant", "content": [{"type": "text", "text": "ok"},
                                              {"type": "tool_use", "id": "t1", "name": "lookup", "input": {"key": "a1"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "value"}]}])

    def test_openai_compatible(self):
        a = lc.load_adapter("openai-compatible")
        url, h, body = a.build_request(self.tool_conversation(), {"base_url": "https://gw.example.com/v1/", "api_key_env": "K"})
        self.assertEqual(url, "https://gw.example.com/v1/chat/completions")
        self.assertEqual(h["Authorization"], "Bearer secret-value")
        m = body["messages"]
        self.assertEqual(m[0], {"role": "system", "content": "be brief"})
        self.assertEqual(m[2]["tool_calls"][0]["function"]["name"], "lookup")
        self.assertEqual(m[3], {"role": "tool", "tool_call_id": "t1", "content": "value"})
        self.assertEqual(body["tools"][0]["function"]["parameters"]["type"], "object")
        r = a.parse_response(fx("openai_tool_call.json"))
        self.assertEqual(r.tool_calls, [{"id": "call_1", "name": "lookup", "input": {"key": "a1"}}])
        self.assertEqual(r.usage["input_tokens"], 100)
        self.assertEqual(r.usage["cache_read"], 50)
        self.assertEqual(r.stop_reason, "tool_use")

    def test_azure(self):
        a = lc.load_adapter("azure-openai")
        cfg = {"endpoint": "https://res.example.com", "deployments": {"claude-sonnet-5-5": "dep one"},
               "api_key_env": "K"}
        url, h, body = a.build_request(req(), cfg)
        self.assertEqual(url, "https://res.example.com/openai/deployments/dep%20one/chat/completions?api-version=2024-10-21")
        self.assertEqual(h["api-key"], "secret-value")
        self.assertNotIn("model", body)
        _, h2, _ = a.build_request(req(), {"endpoint": "https://r.example.com", "token_env": "TOK"})
        self.assertEqual(h2["Authorization"], "Bearer tok")
        self.assertEqual(a.parse_response(fx("openai_tool_call.json")).provider, "azure-openai")

    def test_ollama(self):
        a = lc.load_adapter("ollama")
        url, _, body = a.build_request(self.tool_conversation(), {})
        self.assertEqual(url, "http://localhost:11434/api/chat")
        self.assertFalse(body["stream"])
        self.assertEqual(body["options"]["num_predict"], 1024)
        self.assertEqual(body["messages"][-1]["role"], "tool")
        r = a.parse_response(fx("ollama_chat.json"))
        self.assertEqual(r.tool_calls[0], {"id": "call_0", "name": "lookup", "input": {"key": "a1"}})
        self.assertEqual(r.stop_reason, "tool_use")
        self.assertEqual(r.usage["input_tokens"], 40)


class RawTransport(FakeTransport):
    """Like FakeTransport, but an answer's body is bytes sent as they are."""

    def __call__(self, method, url, headers, body, connect_s, read_s):
        status, h, data = self.answers[0]
        if isinstance(data, bytes):
            self.calls.append({"url": url, "headers": headers, "body": body})
            self.answers.pop(0)
            return status, h, data
        return super().__call__(method, url, headers, body, connect_s, read_s)


class FakeConnection:
    """Stands in for http.client.HTTPSConnection: every request is recorded, the answer is a 302."""
    requests = []

    def __init__(self, host, port=None, timeout=None):
        self.sock = mock.Mock()

    def connect(self):
        pass

    def request(self, method, path, body=None, headers=None):
        FakeConnection.requests.append((method, path, dict(headers or {})))

    def getresponse(self):
        resp = mock.Mock(status=302)
        resp.getheaders.return_value = [("Location", "https://elsewhere.example.com/v1/messages")]
        resp.read.return_value = b""
        return resp

    def close(self):
        pass


class MovedFromLlmkit(unittest.TestCase):
    """What llmkit's retired Anthropic and OpenAI-compatible clients did on the wire, now llm-client's."""

    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"K": "secret-value", "DEEPSEEK_API_KEY": "ds-key",
                                                "MOONSHOT_API_KEY": "ms-key"})
        self.env.start()
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def client(self, transport, **cfg):
        base = {"mode": "live", "api_key_env": "K", "pricing": PRICING, "privacy": OPT_OUT}
        base.update(cfg)
        return lc.Client(base, base_dir=Path(self.tmp.name), transport=transport, sleep=lambda s: None)

    def test_extra_output_config_reaches_body(self):
        t = FakeTransport([OK])
        extra = {"output_config": {"effort": "low", "format": {"type": "json_schema", "schema": {"type": "object"}}}}
        self.client(t).call(req(extra=extra))
        self.assertEqual(json.loads(t.calls[0]["body"])["output_config"], extra["output_config"])

    def test_nan_in_reply_is_an_error(self):
        for raw in (b'{"content": [], "usage": {"input_tokens": NaN}}',
                    b'{"content": [], "usage": {"input_tokens": Infinity}}',
                    b'{"content": [], "usage": {"input_tokens": 1e999}}'):
            t = RawTransport([(200, {}, raw)])
            with self.assertRaises(lc.LLMError) as cm:
                self.client(t).call(req())
            self.assertIn("not JSON", str(cm.exception), raw)
            self.assertEqual(len(t.calls), 1)

    def test_redirect_is_not_followed(self):
        FakeConnection.requests = []
        with mock.patch.object(lc.http.client, "HTTPSConnection", FakeConnection):
            status, headers, _ = lc.http_transport("POST", "https://api.example.com/v1/messages",
                                                   {"x-api-key": "secret-value"}, b"{}", 1, 1)
            self.assertEqual((status, headers["location"]), (302, "https://elsewhere.example.com/v1/messages"))
            self.assertEqual(len(FakeConnection.requests), 1)
            cl = self.client(lc.http_transport, base_url="https://api.example.com")
            with self.assertRaises(lc.LLMError) as cm:
                cl.call(req())
        self.assertEqual(cm.exception.status, 302)
        self.assertEqual(len(FakeConnection.requests), 2)          # one more call, no hop to the Location
        self.assertTrue(all("example.com/v1" in p or p == "/v1/messages" for _, p, _h in FakeConnection.requests))

    def test_non_ascii_key_is_config_error(self):
        for provider, cfg in (("anthropic", {}), ("openai-compatible", {"base_url": "https://gw.example.com/v1"})):
            for bad in ("sk-caf\u00e9", "sk with space", "sk-\u2603"):
                with mock.patch.dict(os.environ, {"K": bad}):
                    with self.assertRaises(lc.ConfigError) as cm:
                        lc.load_adapter(provider).build_request(req(), dict(cfg, api_key_env="K"))
                self.assertNotIn(bad, str(cm.exception))
                self.assertIn("K", str(cm.exception))
        t = FakeTransport([OK])
        with mock.patch.dict(os.environ, {"K": "sk-caf\u00e9"}):
            with self.assertRaises(lc.ConfigError):
                self.client(t).call(req())
        self.assertEqual(t.calls, [])                                # refused before anything was sent
        with mock.patch.dict(os.environ, {"K": "  padded-key \n"}):  # surrounding whitespace is trimmed
            _, h, _ = lc.load_adapter("anthropic").build_request(req(), {"api_key_env": "K"})
        self.assertEqual(h["x-api-key"], "padded-key")

    DEEPSEEK = {"choices": [{"message": {"content": "hi"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 5,
                          "prompt_cache_hit_tokens": 70, "prompt_cache_miss_tokens": 30}}

    def test_deepseek_cache_hit_maps_to_cache_read(self):
        t = FakeTransport([(200, {}, self.DEEPSEEK)])
        cl = self.client(t, provider="openai-compatible", preset="deepseek", api_key_env=None)
        r = cl.call(req(model="deepseek-v4-pro"))
        self.assertEqual(r.usage, {"input_tokens": 30, "output_tokens": 5, "cache_read": 70})
        self.assertEqual(t.calls[0]["url"], "https://api.deepseek.com/v1/chat/completions")
        self.assertEqual(t.calls[0]["headers"]["Authorization"], "Bearer ds-key")
        # replay and mock parse the same way: the cache paths belong to the config, not the call
        again = lc.Client({"mode": "mock", "provider": "openai-compatible", "preset": "deepseek"},
                          base_dir=Path(self.tmp.name), mock_responder=lambda rq, sha: {"raw": self.DEEPSEEK})
        self.assertEqual(again.call(req(model="deepseek-v4-pro")).usage["cache_read"], 70)

    def test_moonshot_and_vllm_presets(self):
        nested = {"choices": [{"message": {"content": "hi"}}],
                  "usage": {"prompt_tokens": 100, "completion_tokens": 5,
                            "prompt_tokens_details": {"cached_tokens": 40}}}
        t = FakeTransport([(200, {}, nested)])
        r = self.client(t, provider="openai-compatible", preset="moonshot", api_key_env=None).call(req(model="m"))
        self.assertEqual(r.usage, {"input_tokens": 60, "output_tokens": 5, "cache_read": 40})
        self.assertEqual(t.calls[0]["url"], "https://api.moonshot.ai/v1/chat/completions")
        self.assertEqual(t.calls[0]["headers"]["Authorization"], "Bearer ms-key")
        a = lc.load_adapter("openai-compatible")
        env = {k: v for k, v in os.environ.items() if k not in ("VLLM_API_KEY", "VLLM_BASE_URL")}
        with mock.patch.dict(os.environ, env, clear=True):
            url, h, _ = a.build_request(req(model="m"), {"preset": "vllm"})
            self.assertEqual(url, "http://127.0.0.1:8000/v1/chat/completions")
            self.assertNotIn("Authorization", h)                      # the key is optional for vllm
        with mock.patch.dict(os.environ, {"VLLM_BASE_URL": "http://gpu:9000/v1", "VLLM_API_KEY": "v"}):
            url, h, _ = a.build_request(req(model="m"), {"preset": "vllm"})
            self.assertEqual((url, h["Authorization"]), ("http://gpu:9000/v1/chat/completions", "Bearer v"))
        env.pop("DEEPSEEK_API_KEY")
        with mock.patch.dict(os.environ, env, clear=True):
            with self.assertRaises(lc.ConfigError) as cm:             # a keyed preset needs its key
                a.build_request(req(model="m"), {"preset": "deepseek"})
        self.assertIn("DEEPSEEK_API_KEY", str(cm.exception))

    def test_preset_is_overridable_and_unknown_one_is_refused(self):
        a = lc.load_adapter("openai-compatible")
        url, h, _ = a.build_request(req(model="m"), {"preset": "deepseek", "base_url": "https://proxy.example.com/v1",
                                                     "api_key_env": "K"})
        self.assertEqual((url, h["Authorization"]), ("https://proxy.example.com/v1/chat/completions", "Bearer secret-value"))
        js = {"choices": [{"message": {"content": "x"}}],
              "usage": {"prompt_tokens": 10, "completion_tokens": 1, "hits": 4}}
        self.assertEqual(a.parse_response(js, cfg={"preset": "deepseek", "cache_hit_path": "hits"}).usage["cache_read"], 4)
        self.assertNotIn("cache_read", a.parse_response(js, cfg={"preset": "deepseek"}).usage)   # silent: not a miss
        with self.assertRaises(lc.ConfigError) as cm:
            a.build_request(req(model="m"), {"preset": "nope"})
        self.assertIn("deepseek", str(cm.exception))

    def test_concurrency_cap_default_and_model(self):
        self.assertEqual(lc.concurrency_cap("deepseek", "deepseek-v4-flash"), 2500)
        self.assertEqual(lc.concurrency_cap("deepseek", "deepseek-v4-pro"), 500)
        self.assertEqual(lc.concurrency_cap("deepseek", "some-other-model"), 500)
        self.assertEqual(lc.concurrency_cap("moonshot", "kimi"), 64)
        self.assertEqual(lc.concurrency_cap("vllm", "any"), 256)
        with self.assertRaises(lc.ConfigError):
            lc.concurrency_cap("nope", "m")


class Retry(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"K": "secret-value"})
        self.env.start()
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def client(self, answers, **cfg):
        c = FakeClock()
        t = FakeTransport(answers)
        base = {"mode": "live", "api_key_env": "K", "pricing": PRICING, "privacy": OPT_OUT}
        base.update(cfg)
        cl = lc.Client(base, base_dir=Path(self.tmp.name), transport=t, sleep=c.sleep, clock=c.clock,
                       rng=random.Random(1))
        return cl, t, c

    def test_retry_on_retryable_then_success(self):
        cl, t, c = self.client([(529, {}, {"type": "error"}), (500, {}, {}), (429, {"retry-after": "7"}, {}), OK])
        r = cl.call(req())
        self.assertEqual(len(t.calls), 4)
        self.assertEqual(c.slept[2], 7.0)                # retry-after honoured
        self.assertEqual(r.tool_calls[0]["name"], "lookup")
        self.assertEqual(t.calls[0]["timeouts"], (10.0, 300.0))

    def test_no_retry_on_400(self):
        cl, t, _ = self.client([(400, {}, {"error": "bad"}), OK])
        with self.assertRaises(lc.LLMError) as e:
            cl.call(req())
        self.assertEqual(e.exception.status, 400)
        self.assertEqual(len(t.calls), 1)

    def test_attempt_cap(self):
        cl, t, _ = self.client([(503, {}, {})] * 5, retry={"max_attempts": 3})
        with self.assertRaises(lc.LLMError):
            cl.call(req())
        self.assertEqual(len(t.calls), 3)

    def test_wall_clock_budget(self):
        cl, t, _ = self.client([(429, {"retry-after": "20"}, {})] * 5,
                               retry={"max_attempts": 5, "budget_s": 30, "max_delay_s": 25})
        with self.assertRaises(lc.LLMError) as e:
            cl.call(req())
        self.assertIn("wall-clock budget", str(e.exception))
        self.assertEqual(len(t.calls), 2)

    def test_connect_errors_are_retried(self):
        cl, t, _ = self.client([lc.LLMError("connect failed", retryable=True), OK])
        cl.call(req())
        self.assertEqual(len(t.calls), 2)

    def test_retryable_set(self):
        for s in (408, 409, 429, 500, 503, 529):
            self.assertTrue(lc.is_retryable_status(s), s)
        for s in (400, 401, 403, 404, 422):
            self.assertFalse(lc.is_retryable_status(s), s)

    def test_backoff_bounded(self):
        rng = random.Random(0)
        for att in range(10):
            self.assertLessEqual(lc.backoff_delay(att, 1.0, 30.0, rng), 30.0)


class ModesBudgetHooks(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"K": "secret-value"})
        self.env.start()
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def mk(self, answers=(), **cfg):
        base = {"mode": "live", "api_key_env": "K", "pricing": PRICING, "ledger": "ledger.jsonl",
                "privacy": OPT_OUT}
        base.update(cfg)
        t = FakeTransport(list(answers))
        return lc.Client(base, base_dir=self.d, transport=t, sleep=lambda s: None), t

    def test_cost_ledger_and_budget(self):
        cl, t = self.mk([OK, OK, OK], budget_usd=float(one_call_budget()))
        r = cl.call(req())
        # 120*2 + 30*10 + 2000*0.2 + 1000*2.5 = 3440 / 1e6
        self.assertAlmostEqual(r.cost_usd, 0.00344)
        with self.assertRaises(lc.BudgetExceeded):     # spent + this call's maximum > budget
            cl.call(req())
        self.assertEqual(len(t.calls), 1)
        self.assertEqual(spend_ledger().ledger_total(self.d / "ledger.jsonl"), Decimal("0.00344"))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lc.main(["cost", "--ledger", str(self.d / "ledger.jsonl")]), 0)

    def test_budget_refuses_unpriced(self):
        cl, t = self.mk([OK], budget_usd=10)
        with self.assertRaises(lc.BudgetExceeded):
            cl.call(req(model="claude-haiku-5-5"))
        self.assertEqual(t.calls, [])

    def test_record_then_replay_without_secrets(self):
        cl, _ = self.mk([OK], mode="record")
        r1 = cl.call(req())
        cas = list((self.d / "cassettes").glob("*.json"))
        self.assertEqual(len(cas), 1)
        text = cas[0].read_text(encoding="utf-8")
        self.assertNotIn("secret-value", text)
        self.assertNotIn("x-api-key", text)
        rp, t = self.mk([], mode="replay")
        r2 = rp.call(req())
        self.assertEqual(t.calls, [])
        self.assertEqual((r1.text, r1.tool_calls, r1.request_sha256), (r2.text, r2.tool_calls, r2.request_sha256))
        with self.assertRaises(lc.FixtureMiss):
            rp.call(req(max_tokens=1))

    def test_cassette_redact_hook(self):
        hook = self.d / "red.py"
        hook.write_text("def red(text):\n    return text.replace('Looking', '[R]')\n", encoding="utf-8")
        cl, _ = self.mk([OK], mode="record", cassette_redact="red.py:red")
        cl.call(req())
        text = next((self.d / "cassettes").glob("*.json")).read_text(encoding="utf-8")
        self.assertIn("[R]", text)

    def test_mock_fixture_responder_and_miss(self):
        cl, t = self.mk([], mode="mock", fixtures_dir="fx")
        sha = lc.request_sha256(req(), "anthropic")
        (self.d / "fx").mkdir()
        (self.d / "fx" / f"{sha}.json").write_text(json.dumps({"text": "fixture!", "usage": {"input_tokens": 3}}))
        self.assertEqual(cl.call(req()).text, "fixture!")
        with self.assertRaises(lc.FixtureMiss):
            cl.call(req(max_tokens=2))
        raw = self.d / "fx" / (lc.request_sha256(req(max_tokens=3), "anthropic") + ".json")
        raw.write_text(json.dumps({"raw": fx("anthropic_tool_use.json")}))
        self.assertEqual(cl.call(req(max_tokens=3)).tool_calls[0]["name"], "lookup")
        scripted = lc.Client({"mode": "mock"}, mock_responder=lambda r, s: "scripted")
        self.assertEqual(scripted.call(req()).text, "scripted")
        self.assertEqual(t.calls, [])

    def test_exact_cache(self):
        cl, t = self.mk([OK], cache_dir="cache")
        cl.call(req())
        r = cl.call(req())
        self.assertEqual(len(t.calls), 1)
        self.assertEqual(r.cost_usd, 0.0)

    def test_pre_send_and_audit_hooks(self):
        events = []

        def redact(r):
            r.messages = [{"role": "user", "content": "[REDACTED]"}]
            return r
        cl = lc.Client({"mode": "mock"}, mock_responder=lambda r, s: r.messages[0]["content"],
                       pre_send=redact, audit=events.append)
        r = cl.call(req(metadata={"actor": "svc-a", "purpose": "triage"}))
        self.assertEqual(r.text, "[REDACTED]")
        self.assertEqual(events[0]["actor"], "svc-a")
        self.assertEqual(events[0]["prompt_sha256"], r.request_sha256)
        self.assertEqual(r.request_sha256, lc.request_sha256(req(messages=[{"role": "user", "content": "[REDACTED]"}]), "anthropic"))

    def test_audit_sibling_fail_closed_when_missing(self):
        with mock.patch.object(lc, "HERE", self.d / "nowhere"):
            with self.assertRaises(lc.ConfigError):
                lc.Client({"mode": "mock", "audit": {"path": "a.jsonl"}})

    def test_bad_config(self):
        with self.assertRaises(lc.ConfigError):
            lc.Client({"mode": "yolo"})
        with self.assertRaises(lc.ConfigError):
            lc.Client({"provider": "nope"})

    def test_cli_mock_echo_and_exit_codes(self):
        cfg = self.d / "c.json"
        cfg.write_text(json.dumps({"mode": "mock", "mock_default": "echo"}))
        quiet = contextlib.ExitStack()
        quiet.enter_context(contextlib.redirect_stdout(io.StringIO()))
        quiet.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.addCleanup(quiet.close)
        self.assertEqual(lc.main(["ask", "ping", "--config", str(cfg)]), 0)
        self.assertEqual(lc.main(["ask", "ping", "--mode", "replay", "--config", str(cfg)]), 1)
        self.assertEqual(lc.main(["ask", "ping", "--config", str(self.d / "missing.json")]), 2)
        self.assertEqual(lc.main(["models"]), 0)


if __name__ == "__main__":
    unittest.main()
