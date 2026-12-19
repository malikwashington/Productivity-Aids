"""Offline tests: schema subset, OpenAPI diff, shape snapshots, the mock server (on an ephemeral
127.0.0.1 port), and live validate / verify-consumer against that mock."""
import io
import json
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import contract_check as cc  # noqa: E402

EX = ROOT / "examples"
V1, V2 = str(EX / "api.v1.json"), str(EX / "api.v2.json")


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cc.main([str(a) for a in argv])
    return code, out.getvalue(), err.getvalue()


class SchemaSubset(unittest.TestCase):
    root = {"components": {"schemas": {"N": {"type": "integer", "minimum": 0}}}}

    def v(self, value, schema):
        return cc.validate(value, schema, self.root)

    def test_types_and_bool_is_not_integer(self):
        self.assertEqual(self.v(3, {"type": "integer"}), [])
        self.assertEqual(self.v(3.0, {"type": "integer"}), [])
        self.assertTrue(self.v(True, {"type": "integer"}))
        self.assertEqual(self.v(2, {"type": "number"}), [])
        self.assertEqual(self.v(None, {"type": "string", "nullable": True}), [])
        self.assertEqual(self.v(None, {"type": ["string", "null"]}), [])
        self.assertTrue(self.v("x", {"type": "object"}))

    def test_keywords(self):
        s = {"type": "object", "required": ["a"], "additionalProperties": False,
             "properties": {"a": {"$ref": "#/components/schemas/N"}, "b": {"enum": ["x"]}, "c": {"const": 1},
                            "d": {"type": "string", "pattern": "^[a-z]+$", "minLength": 2, "maxLength": 3},
                            "e": {"type": "array", "minItems": 1, "items": {"type": "string"}},
                            "f": {"oneOf": [{"type": "string"}, {"type": "integer"}]},
                            "g": {"type": "number", "maximum": 10, "exclusiveMinimum": 0}}}
        self.assertEqual(self.v({"a": 1, "b": "x", "c": 1, "d": "ab", "e": ["z"], "f": 2, "g": 5}, s), [])
        errs = self.v({"b": "y", "c": 2, "d": "ABCD", "e": [], "f": 1.5, "g": 0, "z": 1}, s)
        text = "\n".join(errs)
        for needle in ("missing required field 'a'", "not in enum", "must equal", "pattern", "maxLength", "minItems",
                       "oneOf", "exclusiveMinimum", "unexpected field 'z'"):
            self.assertIn(needle, text)
        self.assertIn("$.a: -1 < minimum 0", self.v({"a": -1}, s))

    def test_additional_properties_schema(self):
        s = {"type": "object", "additionalProperties": {"type": "integer"}}
        self.assertEqual(self.v({"x": 1}, s), [])
        self.assertEqual(self.v({"x": "no"}, s), ["$.x: expected integer, got string"])

    def test_formats(self):
        f = lambda fmt, val: self.v(val, {"type": "string", "format": fmt})
        self.assertEqual(f("date", "2026-02-28"), [])
        self.assertTrue(f("date", "2026-02-30"))
        self.assertEqual(f("date-time", "2026-02-28T10:00:00.5+02:00"), [])
        self.assertTrue(f("date-time", "2026-02-28 10:00"))
        self.assertEqual(f("email", "a@example.com"), [])
        self.assertTrue(f("email", "nope"))
        self.assertEqual(f("uuid", "6f1c2a1e-7f0b-4c55-9d1e-2b9f3a0c8d11"), [])
        self.assertTrue(f("uuid", "6f1c2a1e"))

    def test_bad_ref(self):
        with self.assertRaises(cc.InputError):
            cc.validate(1, {"$ref": "other.json#/x"}, {})


class Commands(unittest.TestCase):
    def test_validate_config_and_files(self):
        code, out, _ = run("validate", "--spec", V1, "--config", ROOT / "contract-check.example.json")
        self.assertEqual(code, 0, out)
        code, out, _ = run("validate", "--spec", V1, "--path", "/api/v1/items/{id}", EX / "responses" / "get_item_bad.json")
        self.assertEqual(code, 1)
        self.assertEqual(out.count("        $"), 7)
        code, _, err = run("validate", "--spec", V1, "--path", "/nope", EX / "responses" / "get_item.json")
        self.assertEqual(code, 2)
        self.assertIn("no operation", err)

    def test_diff_flags_every_breaking_class(self):
        r = cc.diff_specs(cc.load_spec(V1), cc.load_spec(V2))
        b = "\n".join(r["breaking"])
        for needle in ("path removed", "moved query -> header", "response field removed", "response enum widened",
                       "new required request field", "request enum narrowed"):
            self.assertIn(needle, b)
        nb = "\n".join(r["non_breaking"])
        for needle in ("path added", "optional parameter 'offset' added", "created_at: response field added"):
            self.assertIn(needle, nb)
        self.assertEqual(run("diff", V1, V2)[0], 1)
        self.assertEqual(run("diff", V1, V1)[0], 0)

    def test_diff_method_removed_and_type_narrowed(self):
        old = {"paths": {"/x": {"get": {"responses": {}}, "post": {"requestBody": {"content": {"application/json": {
            "schema": {"type": "object", "properties": {"n": {"type": "number"}}}}}}, "responses": {}}}}}
        new = {"paths": {"/x": {"post": {"requestBody": {"content": {"application/json": {
            "schema": {"type": "object", "properties": {"n": {"type": "integer"}}}}}}, "responses": {}}}}}
        b = cc.diff_specs(old, new)["breaking"]
        self.assertIn("GET /x: method removed", b)
        self.assertTrue(any("request type narrowed" in x for x in b))
        self.assertFalse(cc.diff_specs(new, old)["breaking"])       # widening a request type is fine

    def test_snapshot_verify(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "list_items.json"
            shutil.copy(EX / "responses" / "list_items.json", src)
            snap = Path(d) / "shapes.json"
            self.assertEqual(run("snapshot", src, "--out", snap)[0], 0)
            self.assertEqual(run("verify", src, "--snapshot", snap)[0], 0)
            body = json.loads(src.read_text())
            body["items"][0]["quantity"] = 99                         # values change: shape does not
            src.write_text(json.dumps(body))
            self.assertEqual(run("verify", src, "--snapshot", snap)[0], 0)
            for it in body["items"]:
                del it["quantity"]
            src.write_text(json.dumps(body))
            code, out, _ = run("verify", src, "--snapshot", snap)
            self.assertEqual(code, 1)
            self.assertIn("$.items[]", out)

    def test_consumer_static(self):
        exp = ROOT / "consumer" / "consumer.example.json"
        self.assertEqual(run("verify-consumer", "--spec", V1, "--expectations", exp)[0], 0)
        code, out, _ = run("verify-consumer", "--spec", V2, "--expectations", exp)
        self.assertEqual(code, 1)
        self.assertIn("quantity: not in provider response schema", out)

    def test_bad_inputs_exit_2(self):
        self.assertEqual(run("validate", "--spec", ROOT / "missing.json", "--config", ROOT / "contract-check.example.json")[0], 2)
        self.assertEqual(run("validate", "--spec", V1, "--config", ROOT / "contract-check.example.json", "--live")[0], 2)


class MockAndLive(unittest.TestCase):
    def setUp(self):
        self.srv = cc.MockServer(cc.load_spec(V1), port=0, quiet=True)
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def req(self, path, method="GET", body=None, headers=None):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(self.base + path, data=data, method=method,
                                   headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(r, timeout=5) as resp:
                return resp.status, dict(resp.headers), json.loads(resp.read() or b"null")
        except urllib.error.HTTPError as e:
            with e:
                return e.code, dict(e.headers), json.loads(e.read() or b"null")

    def test_examples_served(self):
        st, hd, body = self.req("/api/v1/items/7")
        self.assertEqual((st, body["name"], hd["X-Mock-Template"]), (200, "widget", "/api/v1/items/{id}"))
        st, _, body = self.req("/api/v1/items", "POST", {"name": "x"})
        self.assertEqual((st, body["id"]), (201, 2))                 # from named examples
        st, _, body = self.req("/api/v1/items/7", headers={"Prefer": "code=404"})
        self.assertEqual((st, body), (404, {"error": "item not found"}))
        st, _, body = self.req("/api/v1/orders")                     # no example: synthesised from schema
        self.assertEqual(st, 200)
        self.assertEqual(cc.validate(body, cc.response_schema(self.srv.spec, "/api/v1/orders", "get", 200), self.srv.spec), [])

    def test_request_validation_and_routing(self):
        st, _, body = self.req("/api/v1/items", "POST", {"quantity": -1})
        self.assertEqual(st, 400)
        self.assertTrue(any("missing required field 'name'" in e for e in body["errors"]))
        self.assertEqual(self.req("/nowhere")[0], 404)
        st, hd, _ = self.req("/api/v1/items/1", "DELETE")
        self.assertEqual((st, hd["Allow"]), (405, "GET"))

    def test_error_rate_and_latency(self):
        self.srv.error_rate, self.srv.latency_ms = 1.0, 0
        st, hd, _ = self.req("/api/v1/items")
        self.assertEqual((st, hd.get("X-Mock-Injected")), (503, "true"))
        self.srv.error_rate, self.srv.latency_ms = 0.0, 150
        t0 = time.perf_counter()
        self.assertEqual(self.req("/api/v1/items")[0], 200)
        self.assertGreaterEqual(time.perf_counter() - t0, 0.14)

    def test_error_rate_is_seeded(self):
        a = cc.MockServer(cc.load_spec(V1), port=0, error_rate=0.5, seed=7, quiet=True)
        b = cc.MockServer(cc.load_spec(V1), port=0, error_rate=0.5, seed=7, quiet=True)
        try:
            self.assertEqual([a.chance() for _ in range(5)], [b.chance() for _ in range(5)])
        finally:
            a.server_close()
            b.server_close()

    def test_live_validate_snapshot_and_consumer_against_mock(self):
        cfg = ROOT / "contract-check.example.json"
        self.assertEqual(run("validate", "--spec", V1, "--config", cfg, "--live", "--base-url", self.base)[0], 0)
        exp = ROOT / "consumer" / "consumer.example.json"
        code, out, _ = run("verify-consumer", "--spec", V1, "--expectations", exp, "--live", "--base-url", self.base)
        self.assertEqual(code, 0, out)
        with tempfile.TemporaryDirectory() as d:
            snap = Path(d) / "s.json"
            self.assertEqual(run("snapshot", "--config", cfg, "--live", "--base-url", self.base, "--out", snap)[0], 0)
            self.assertEqual(run("verify", "--config", cfg, "--live", "--base-url", self.base, "--snapshot", snap)[0], 0)
        self.srv.error_rate = 1.0
        code, out, _ = run("validate", "--spec", V1, "--config", cfg, "--live", "--base-url", self.base)
        self.assertEqual(code, 1)
        self.assertIn("HTTP 503", out)


if __name__ == "__main__":
    unittest.main()
