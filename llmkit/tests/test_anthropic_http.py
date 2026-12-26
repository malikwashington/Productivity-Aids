import http.server
import json
import os
import threading
import unittest
from unittest import mock

from llmkit import anthropic_http as ah
from llmkit._kit import structured_output
from llmkit.runners import RunnerError

object_schema = structured_output().object_schema

KEY = "sk-ant-test-not-a-real-key"
PRICE = {"input": "1.00", "cached_input": "0.10", "output": "5.00",
         "cache_write": "1.25", "source": "https://example.com/pricing",
         "read": "2026-01-31"}
SCHEMA = object_schema(verdict={"type": "string", "enum": ["yes", "no"]},
                       score={"type": "integer"})
USAGE = {"input_tokens": 1000, "output_tokens": 200, "cache_read_input_tokens": 0,
         "cache_creation_input_tokens": 0}


def reply(text='{"verdict": "yes", "score": 3}', stop="end_turn", usage=USAGE, **extra):
    body = {"type": "message", "stop_reason": stop, "usage": usage,
            "content": [{"type": "text", "text": text}]}
    body.update(extra)
    return json.dumps(body).encode()


class Transport:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def __call__(self, url, headers, body, timeout):
        self.calls.append((url, headers, json.loads(body), timeout))
        item = self.replies.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class Clock:
    """Each call is 2.5 seconds after the one before."""

    def __init__(self):
        self.now = 7.5

    def __call__(self):
        self.now += 2.5
        return self.now


class _Base(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": KEY})
        patcher.start()
        self.addCleanup(patcher.stop)

    def client(self, *replies, **kw):
        t = Transport(*replies)
        kw.setdefault("prices", {"m": PRICE})
        return ah.MessagesClient(transport=t, clock=Clock(), **kw), t


class ClientTest(_Base):
    def test_ok_request_and_result(self):
        c, t = self.client((200, reply()))
        r = c.call("m", "Be terse.", "Is it?", SCHEMA)
        self.assertEqual(r, {"status": "ok", "value": {"verdict": "yes", "score": 3},
                             "reason": None, "usage": USAGE, "cost_usd": "0.002000",
                             "seconds": 2.5})
        url, headers, body, timeout = t.calls[0]
        self.assertEqual(url, "https://api.anthropic.com/v1/messages")
        self.assertEqual(headers["x-api-key"], KEY)
        self.assertEqual(headers["anthropic-version"], "2023-06-01")
        self.assertEqual(body["output_config"],
                         {"format": {"type": "json_schema", "schema": SCHEMA},
                          "effort": "low"})
        self.assertEqual(body["messages"], [{"role": "user", "content": "Is it?"}])
        self.assertEqual((body["system"], body["model"], body["max_tokens"]),
                         ("Be terse.", "m", 2000))
        self.assertEqual(timeout, 60.0)

    def test_text_blocks_are_joined_and_others_skipped(self):
        body = json.dumps({"stop_reason": "end_turn", "usage": USAGE, "content": [
            {"type": "thinking", "thinking": ""}, {"type": "text", "text": '{"verdict": '},
            {"type": "text", "text": '"no", "score": 0}'}]}).encode()
        c, _ = self.client((200, body))
        self.assertEqual(c.call("m", None, "q", SCHEMA)["value"],
                         {"verdict": "no", "score": 0})

    def test_unscored_replies_keep_usage_and_cost(self):
        cases = [
            (reply(stop="max_tokens"), "max_tokens"),
            (reply(text="not json"), "not JSON"),
            (reply(text='{"verdict": NaN, "score": 1}'), "not JSON"),
            (reply(text='{"verdict": "yes", "score": 1e999}'), "not JSON"),
            (reply(text='{"verdict": "maybe", "score": 1}'), "does not match"),
            (reply(text='{"verdict": "yes", "score": true}'), "does not match"),
        ]
        for body, fragment in cases:
            c, _ = self.client((200, body))
            r = c.call("m", None, "q", SCHEMA)
            self.assertEqual(r["status"], "unscored", body)
            self.assertIn(fragment, r["reason"])
            self.assertEqual(r["cost_usd"], "0.002000")
            self.assertIsNone(r["value"])

    def test_regression_overflowing_number_is_rejected(self):
        # "1e999" is not a NaN/Infinity literal, so rejecting constants alone let it
        # through as float('inf'), which later serializes as invalid JSON.
        with self.assertRaises(ValueError):
            ah._read_json('{"x": 1e999}')
        self.assertEqual(ah._read_json('{"x": 1.5}'), {"x": 1.5})

    def test_unreadable_200(self):
        for body in (b"<html>", b"[]", json.dumps({"stop_reason": "end_turn"}).encode()):
            c, _ = self.client((200, body))
            r = c.call("m", None, "q", SCHEMA)
            self.assertEqual(r["status"], "unscored")
            self.assertIsNone(r["cost_usd"])

    def test_failures_never_raise(self):
        c, _ = self.client((529, b'{"error": {"message": "overloaded"}}'))
        r = c.call("m", None, "q", SCHEMA)
        self.assertEqual((r["status"], r["reason"]), ("failed", "HTTP 529"))
        c, _ = self.client(TimeoutError("slow"))
        r = c.call("m", None, "q", SCHEMA)
        self.assertEqual((r["status"], r["reason"]), ("failed", "transport error: TimeoutError"))
        self.assertEqual(r["seconds"], 2.5)
        c, _ = self.client(ValueError(f"leaked {KEY}"))
        self.assertNotIn(KEY, c.call("m", None, "q", SCHEMA)["reason"])

    def test_schema_refused_before_sending(self):
        c, t = self.client()
        bad = object_schema(a={"oneOf": [{"type": "string"}]},
                            b={"type": "array", "items": {"$ref": "#/x"}})
        r = c.call("m", None, "q", bad)
        self.assertEqual(r["status"], "failed")
        self.assertIn(".properties.a: unsupported keyword oneOf", r["reason"])
        self.assertIn(".properties.b.items: unsupported keyword $ref", r["reason"])
        self.assertEqual(t.calls, [])

    def test_keyword_spellings_are_fine_as_property_names_and_data(self):
        schema = object_schema(oneOf={"type": "string", "enum": ["if", "then"]})
        schema["required"] = ["oneOf"]
        self.assertEqual(ah.check_schema(schema), [])
        self.assertEqual(ah.check_schema(True), [])
        self.assertTrue(ah.check_schema({"anyOf": [{"not": {}}]}))
        self.assertTrue(ah.check_schema({"properties": {"a": "string"}}))

    def test_anyof_and_const_are_checked(self):
        schema = object_schema(part={"anyOf": [object_schema(text={"type": "string"}),
                                               object_schema(ref={"const": "S-1"})]})
        c, _ = self.client((200, reply(text='{"part": {"ref": "S-1"}}')),
                           (200, reply(text='{"part": {"ref": "S-2"}}')))
        self.assertEqual(c.call("m", None, "q", schema)["status"], "ok")
        self.assertEqual(c.call("m", None, "q", schema)["status"], "unscored")

    def test_cache_usage_is_priced(self):
        usage = {"input_tokens": 100, "output_tokens": 10, "cache_read_input_tokens": 1000,
                 "cache_creation_input_tokens": 400}
        c, _ = self.client((200, reply(usage=usage)))
        # 100*1.00 + 1000*0.10 + 400*1.25 + 10*5.00 = 750 micro-dollars
        self.assertEqual(c.call("m", None, "q", SCHEMA)["cost_usd"], "0.000750")
        no_write_rate = {k: v for k, v in PRICE.items() if k != "cache_write"}
        c, _ = self.client((200, reply(usage=usage)), prices={"m": no_write_rate})
        self.assertIsNone(c.call("m", None, "q", SCHEMA)["cost_usd"])

    def test_unpriced_model_and_no_prices(self):
        c, _ = self.client((200, reply()))
        self.assertIsNone(c.call("other", None, "q", SCHEMA)["cost_usd"])
        c, _ = self.client((200, reply()), prices=None)
        self.assertIsNone(c.call("m", None, "q", SCHEMA)["cost_usd"])
        c, _ = self.client((200, reply()), prices=PRICE)
        self.assertEqual(c.call("any", None, "q", SCHEMA)["cost_usd"], "0.002000")

    def test_bad_prices_fail_at_construction(self):
        with self.assertRaises(ValueError):
            ah.MessagesClient(prices={"m": dict(PRICE, output="5,00")})

    def test_key_from_environment_only(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}):
            with self.assertRaisesRegex(ValueError, "ANTHROPIC_API_KEY"):
                ah.MessagesClient()
        with mock.patch.dict(os.environ, {"OTHER_KEY": "sk-other"}):
            c = ah.MessagesClient(key_env="OTHER_KEY", transport=Transport((200, reply())))
            c.call("m", None, "q", SCHEMA)
            self.assertEqual(c._transport.calls[0][1]["x-api-key"], "sk-other")
            self.assertNotIn("sk-other", repr(c))
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-a b"}):
            with self.assertRaises(ValueError) as cm:
                ah.MessagesClient()
            self.assertNotIn("sk-a", str(cm.exception))

    def test_plain_text_and_options(self):
        c, t = self.client((200, reply(text="hello")))
        r = c.call("m", "", "q", None, effort=None, max_tokens=50, timeout=5)
        self.assertEqual((r["status"], r["value"]), ("ok", "hello"))
        _, _, body, timeout = t.calls[0]
        self.assertNotIn("output_config", body)
        self.assertNotIn("system", body)
        self.assertEqual((body["max_tokens"], timeout), (50, 5))


class RunnerTest(_Base):
    def test_runner_returns_json_and_raises_on_failure(self):
        seen = []
        c, _ = self.client((200, reply()), (500, b""))
        run = c.runner("m", "sys", schema=SCHEMA, on_result=lambda l, r: seen.append(l))
        self.assertEqual(json.loads(run("q", label="item-1")), {"verdict": "yes", "score": 3})
        with self.assertRaisesRegex(RunnerError, "item-2: failed: HTTP 500"):
            run("q", label="item-2")
        self.assertEqual(seen, ["item-1", "item-2"])

    def test_text_runner(self):
        c, _ = self.client((200, reply(text="plain")))
        self.assertEqual(c.runner("m")("q"), "plain")


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/redirect":
            self.send_response(307)
            self.send_header("Location", "/elsewhere")
            self.end_headers()
            return
        self.server.seen.append(self.path)
        payload = b"x" * (ah._MAX_BODY + 1) if self.path == "/big" else b"{}"
        self.send_response(200)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


class PostJsonTest(unittest.TestCase):
    def setUp(self):
        self.server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
        self.server.seen = []
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def test_redirect_is_returned_not_followed(self):
        status, _ = ah.post_json(self.base + "/redirect", {"x-api-key": KEY}, b"{}", 5)
        self.assertEqual(status, 307)
        self.assertEqual(self.server.seen, [])

    def test_ok_and_oversized(self):
        self.assertEqual(ah.post_json(self.base + "/ok", {}, b"{}", 5), (200, b"{}"))
        with self.assertRaisesRegex(OSError, "too large"):
            ah.post_json(self.base + "/big", {}, b"{}", 5)


if __name__ == "__main__":
    unittest.main()
