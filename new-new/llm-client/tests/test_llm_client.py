import contextlib
import io
import json
import os
import random
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import llm_client as lc  # noqa: E402

FIX = HERE / "fixtures"
PRICING = {"anthropic/claude-sonnet-5-5": {"input": 2.0, "output": 10.0, "cache_read": 0.2, "cache_write": 2.5},
           "claude-haiku-5-5": {"input": "<usd>", "output": "<usd>"}}


def fx(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def req(**kw):
    base = dict(model="claude-sonnet-5-5", messages=[{"role": "user", "content": "hi"}])
    base.update(kw)
    return lc.Request(**base)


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


class HashAndCost(unittest.TestCase):
    def test_hash_ignores_metadata_and_is_order_stable(self):
        a = lc.request_sha256(req(metadata={"actor": "x"}), "anthropic")
        b = lc.request_sha256(req(metadata={"actor": "y"}), "anthropic")
        self.assertEqual(a, b)
        self.assertNotEqual(a, lc.request_sha256(req(max_tokens=5), "anthropic"))
        self.assertNotEqual(a, lc.request_sha256(req(), "bedrock"))

    def test_cost(self):
        u = {"input_tokens": 1_000_000, "output_tokens": 100_000, "cache_read": 1_000_000, "cache_write": 0}
        self.assertEqual(lc.compute_cost(PRICING, "anthropic", "claude-sonnet-5-5", u), Decimal("3.2"))
        self.assertIsNone(lc.compute_cost(PRICING, "anthropic", "claude-haiku-5-5", u))   # placeholder
        self.assertIsNone(lc.compute_cost(PRICING, "anthropic", "nope", u))

    def test_example_pricing_is_all_placeholders_for_hosted(self):
        p = lc.load_pricing(HERE.parent / "pricing.example.json")
        self.assertIsNone(lc.compute_cost(p, "anthropic", "claude-opus-5-5", lc.norm_usage({})))


def no_cache_write(model="claude-sonnet-5-5"):
    """PRICING with the cache_write price removed for one model."""
    row = {k: v for k, v in PRICING["anthropic/" + model].items() if k != "cache_write"}
    return {"anthropic/" + model: row}


class CostAndBudget(unittest.TestCase):
    """Cost is exact and never guessed; a budget cannot be overshot by calls in flight."""

    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"K": "secret-value"})
        self.env.start()
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def client(self, transport, pricing=PRICING, **cfg):
        base = {"mode": "live", "api_key_env": "K", "pricing": pricing, "ledger": "ledger.jsonl"}
        base.update(cfg)
        return lc.Client(base, base_dir=self.d, transport=transport, sleep=lambda s: None)

    def test_missing_cache_write_price_makes_call_unpriced(self):
        pricing = no_cache_write()
        u = {"input_tokens": 100, "output_tokens": 10, "cache_read": 0, "cache_write": 1000}
        self.assertIsNone(lc.compute_cost(pricing, "anthropic", "claude-sonnet-5-5", u))
        no_cache = dict(u, cache_write=0)
        self.assertIsNotNone(lc.compute_cost(pricing, "anthropic", "claude-sonnet-5-5", no_cache))
        # the response reports cache writes the row cannot price: cost unknown, not billed at input
        t = FakeTransport([OK])
        r = self.client(t, pricing).call(req())
        self.assertIsNone(r.cost_usd)
        # a request that asks for caching under a budget is refused before it is sent
        t = FakeTransport([OK])
        cached = req(system=[{"type": "text", "text": "long", "cache_control": {"type": "ephemeral"}}])
        with self.assertRaises(lc.BudgetExceeded):
            self.client(t, pricing, budget_usd=100).call(cached)
        self.assertEqual(t.calls, [])

    def test_cost_is_exact_decimal(self):
        pricing = {"anthropic/claude-sonnet-5-5": {"input": "0.1", "output": "0.003",
                                                   "cache_read": "0.01", "cache_write": "0.125"}}
        u = {"input_tokens": 3, "output_tokens": 1, "cache_read": 0, "cache_write": 0}
        c = lc.compute_cost(pricing, "anthropic", "claude-sonnet-5-5", u)
        self.assertIsInstance(c, Decimal)
        self.assertEqual(c, Decimal("0.000000303"))     # 0.3 + 0.003 per million: no float, no rounding
        u = {"input_tokens": 120, "output_tokens": 30, "cache_read": 2000, "cache_write": 1000}
        exact = (Decimal("120") * Decimal("0.1") + Decimal("30") * Decimal("0.003")
                 + Decimal("2000") * Decimal("0.01") + Decimal("1000") * Decimal("0.125")) / Decimal(1_000_000)
        self.assertEqual(lc.compute_cost(pricing, "anthropic", "claude-sonnet-5-5", u), exact)
        cl = self.client(FakeTransport([OK, OK, OK]), pricing)
        for _ in range(3):
            cl.call(req())
        rows = [json.loads(x) for x in (self.d / "ledger.jsonl").read_text().splitlines()]
        costs = [r["cost_usd"] for r in rows if "cost_usd" in r]
        self.assertEqual(costs, [str(exact)] * 3)       # stored as a decimal string
        self.assertEqual(lc.ledger_total(self.d / "ledger.jsonl"), exact * 3)

    def test_parallel_calls_cannot_overshoot_budget(self):
        sent, lock = [], threading.Lock()

        def slow(method, url, headers, body, connect_s, read_s):
            with lock:
                sent.append(url)
            time.sleep(0.3)                             # hold the call in flight
            return 200, {}, json.dumps(OK[2]).encode()
        budget = lc.estimate_max_cost(PRICING, "anthropic", req())
        self.assertIsNotNone(budget)
        results = []

        def run():
            try:
                self.client(slow, budget_usd=str(budget)).call(req())
                results.append("sent")
            except lc.BudgetExceeded:
                results.append("refused")
        threads = [threading.Thread(target=run) for _ in range(2)]
        for th in threads:
            th.start()
        for th in threads:
            th.join(10)
        self.assertEqual(sorted(results), ["refused", "sent"])
        self.assertEqual(len(sent), 1)

    def test_parallel_processes_cannot_overshoot_budget(self):
        budget = lc.estimate_max_cost(PRICING, "anthropic", req())
        go = self.d / "go"
        script = (
            "import json, os, sys, time\n"
            "from pathlib import Path\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "import llm_client as lc\n"
            "d, go, ok, budget = Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4], sys.argv[5]\n"
            "def slow(*a):\n"
            "    time.sleep(0.4)\n"
            "    return 200, {}, ok.encode()\n"
            "pricing = json.loads(sys.argv[6])\n"
            "os.environ['K'] = 'x'\n"
            "cl = lc.Client({'mode': 'live', 'api_key_env': 'K', 'pricing': pricing, 'ledger': 'ledger.jsonl',\n"
            "                'budget_usd': budget}, base_dir=d, transport=slow)\n"
            "while not go.exists():\n"
            "    time.sleep(0.005)\n"
            "try:\n"
            "    cl.call(lc.Request(model='claude-sonnet-5-5', messages=[{'role': 'user', 'content': 'hi'}]))\n"
            "    print('sent')\n"
            "except lc.BudgetExceeded:\n"
            "    print('refused')\n")
        args = [sys.executable, "-B", "-c", script, str(HERE.parent), str(self.d), str(go),
                json.dumps(OK[2]), str(budget), json.dumps(PRICING)]
        procs = [subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for _ in range(2)]
        time.sleep(0.3)                                 # both imported and waiting
        go.write_text("go")
        outs = [p.communicate(timeout=30) for p in procs]
        self.assertEqual(sorted(o.strip() for o, _ in outs), ["refused", "sent"], outs)

    def test_reserve_released_on_error(self):
        budget = lc.estimate_max_cost(PRICING, "anthropic", req())
        seen = []

        def failing(method, url, headers, body, connect_s, read_s):
            # while this call is in flight its reserve holds the whole budget
            other = self.client(FakeTransport([OK]), budget_usd=str(budget))
            try:
                other.call(req())
                seen.append("sent")
            except lc.BudgetExceeded:
                seen.append("refused")
            return 400, {}, b'{"error": "bad request"}'
        with self.assertRaises(lc.LLMError):
            self.client(failing, budget_usd=str(budget)).call(req())
        self.assertEqual(seen, ["refused"])
        t = FakeTransport([OK])
        self.client(t, budget_usd=str(budget)).call(req())   # the failed call's reserve was released
        self.assertEqual(len(t.calls), 1)


class ReserveRecovery(unittest.TestCase):
    """A reserve a crash left open can be seen and released; a failed settle never loses a paid call."""

    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"K": "secret-value"})
        self.env.start()
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.ledger = self.d / "ledger.jsonl"
        self.budget = str(lc.estimate_max_cost(PRICING, "anthropic", req()))

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def client(self, transport, **cfg):
        base = {"mode": "live", "api_key_env": "K", "pricing": PRICING, "ledger": "ledger.jsonl",
                "budget_usd": self.budget}
        base.update(cfg)
        return lc.Client(base, base_dir=self.d, transport=transport, sleep=lambda s: None)

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = lc.main(list(argv))
        return rc, out.getvalue(), err.getvalue()

    def crash_mid_call(self):
        """A process that dies while its call is in flight, leaving its reserve open."""
        script = (
            "import os, sys, json\n"
            "from pathlib import Path\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "import llm_client as lc\n"
            "os.environ['K'] = 'x'\n"
            "cl = lc.Client({'mode': 'live', 'api_key_env': 'K', 'pricing': json.loads(sys.argv[3]),\n"
            "                'ledger': 'ledger.jsonl', 'budget_usd': sys.argv[4]}, base_dir=Path(sys.argv[2]),\n"
            "               transport=lambda *a: os._exit(9))\n"
            "cl.call(lc.Request(model='claude-sonnet-5-5', messages=[{'role': 'user', 'content': 'hi'}]))\n")
        rc = subprocess.run([sys.executable, "-B", "-c", script, str(HERE.parent), str(self.d),
                             json.dumps(PRICING), self.budget], capture_output=True, timeout=30).returncode
        self.assertEqual(rc, 9)

    def test_crashed_reserve_is_listed_and_released(self):
        self.crash_mid_call()
        t = FakeTransport([OK])
        with self.assertRaises(lc.BudgetExceeded):          # the dead call still holds the budget
            self.client(t).call(req())
        self.assertEqual(t.calls, [])
        held = lc.open_reserves(self.ledger)
        self.assertEqual(len(held), 1)
        rid = held[0]["id"]
        rc, out, _ = self.cli("cost", "--ledger", str(self.ledger))
        self.assertEqual(rc, 0)
        self.assertIn("open reserves:", out)
        self.assertIn(rid, out)
        self.assertIn("age ", out)
        before = self.ledger.read_text()
        rc, out, _ = self.cli("release", rid, "--ledger", str(self.ledger))   # preview
        self.assertEqual((rc, self.ledger.read_text()), (0, before))
        self.assertIn("preview", out)
        self.assertEqual(self.cli("release", rid, "--ledger", str(self.ledger), "--apply")[0], 0)
        self.assertEqual(lc.open_reserves(self.ledger), [])
        self.client(t).call(req())                          # the budget is usable again
        self.assertEqual(len(t.calls), 1)
        self.assertEqual(self.cli("release", rid, "--ledger", str(self.ledger), "--apply")[0], 2)
        self.assertEqual(self.cli("release", "no-such-id", "--ledger", str(self.ledger), "--apply")[0], 2)
        settled = [json.loads(x)["reserve_id"] for x in self.ledger.read_text().splitlines()
                   if "reserve_id" in json.loads(x)]
        self.assertEqual(self.cli("release", settled[0], "--ledger", str(self.ledger), "--apply")[0], 2)

    def test_settle_failure_keeps_paid_response(self):
        real = lc.ledger_lock
        calls = []

        class Stuck:
            def __enter__(self):
                raise TimeoutError("could not lock ledger.jsonl.lock: held by pid 1")

            def __exit__(self, *exc):
                return False

        def lock(p):
            calls.append(p)
            return real(p) if len(calls) == 1 else Stuck()   # reserve works, settle times out
        events, t = [], FakeTransport([OK])
        cl = self.client(t, cache_dir="cache")
        cl.audit = events.append
        err = io.StringIO()
        with mock.patch.object(lc, "ledger_lock", lock), contextlib.redirect_stderr(err):
            r = cl.call(req())
        self.assertEqual(r.tool_calls[0]["name"], "lookup")  # the paid response reaches the caller
        self.assertEqual(len(events), 1)                     # and the audit trail
        held = lc.open_reserves(self.ledger)
        self.assertEqual(len(held), 1)                       # the reserve stays open: fail closed
        self.assertIn(held[0]["id"], err.getvalue())
        self.assertIn("release", err.getvalue())
        with self.assertRaises(lc.BudgetExceeded):
            self.client(FakeTransport([OK])).call(req())

    def test_cli_maps_lock_timeout_and_corrupt_ledger_to_exit_2(self):
        self.ledger.write_text("{not json\n")
        rc, _, err = self.cli("cost", "--ledger", str(self.ledger))
        self.assertEqual(rc, 2)
        self.assertIn("corrupt ledger", err)
        self.ledger.write_text(json.dumps({"kind": "reserve", "id": "r1", "reserve_usd": "1", "ts": "x"}) + "\n")

        def stuck(p):
            raise TimeoutError("could not lock: held by pid 1")
        with mock.patch.object(lc, "ledger_lock", stuck):
            rc, _, err = self.cli("release", "r1", "--ledger", str(self.ledger), "--apply")
        self.assertEqual(rc, 2)
        self.assertIn("ledger lock", err)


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
        base = {"mode": "live", "api_key_env": "K", "pricing": PRICING}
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
        base = {"mode": "live", "api_key_env": "K", "pricing": PRICING, "ledger": "ledger.jsonl"}
        base.update(cfg)
        t = FakeTransport(list(answers))
        return lc.Client(base, base_dir=self.d, transport=t, sleep=lambda s: None), t

    def test_cost_ledger_and_budget(self):
        one_call = lc.estimate_max_cost(PRICING, "anthropic", req())
        cl, t = self.mk([OK, OK, OK], budget_usd=float(one_call))
        r = cl.call(req())
        # 120*2 + 30*10 + 2000*0.2 + 1000*2.5 = 3440 / 1e6
        self.assertAlmostEqual(r.cost_usd, 0.00344)
        with self.assertRaises(lc.BudgetExceeded):     # spent + this call's maximum > budget
            cl.call(req())
        self.assertEqual(len(t.calls), 1)
        self.assertEqual(lc.ledger_total(self.d / "ledger.jsonl"), Decimal("0.00344"))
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
        self.assertEqual(lc.main(["ask", "ping", "--config", str(cfg)]), 0)
        self.assertEqual(lc.main(["ask", "ping", "--mode", "replay", "--config", str(cfg)]), 1)
        self.assertEqual(lc.main(["ask", "ping", "--config", str(self.d / "missing.json")]), 2)
        self.assertEqual(lc.main(["models"]), 0)


if __name__ == "__main__":
    unittest.main()
