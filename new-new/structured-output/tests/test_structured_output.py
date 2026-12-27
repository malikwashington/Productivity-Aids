import json
import sys
import tempfile
import unittest
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, List, Optional

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import structured_output as so  # noqa: E402
from _kitpath import resolve  # noqa: E402

SCHEMA = json.loads((HERE.parent / "schema.example.json").read_text(encoding="utf-8"))
# The example schema with its $ref inlined: Anthropic's endpoint refuses $ref and $defs.
FLAT = json.loads(json.dumps(SCHEMA))
FLAT["properties"]["items"]["items"] = FLAT.pop("$defs")["item"]
GOOD = {"summary": "s", "severity": "low", "items": [{"id": "AB-1", "note": "n"}]}


@dataclass
class Req:                       # same attributes as llm_client.Request
    model: str
    messages: list
    system: Any = None
    tools: Optional[list] = None
    max_tokens: int = 1024
    temperature: Optional[float] = None
    metadata: Optional[dict] = None
    extra: Optional[dict] = None


@dataclass
class Resp:
    text: str = ""
    tool_calls: List[dict] = field(default_factory=list)


class Scripted:
    def __init__(self, outs):
        self.outs, self.requests = list(outs), []

    def call(self, req):
        self.requests.append(req)
        return self.outs.pop(0)


def paths(errs):
    return sorted(e["path"] for e in errs)


class Validator(unittest.TestCase):
    def test_true_is_not_in_enum_of_one(self):
        self.assertTrue(so.validate(True, {"enum": [1]}))
        self.assertTrue(so.validate([True], {"enum": [[1]]}))
        self.assertTrue(so.validate({"a": True}, {"enum": [{"a": 1}]}))

    def test_const_false_rejects_zero(self):
        self.assertTrue(so.validate(0, {"const": False}))
        self.assertTrue(so.validate({"a": [0]}, {"const": {"a": [False]}}))
        self.assertEqual(so.validate(False, {"const": False}), [])

    def test_unique_items_keeps_true_and_one_distinct(self):
        self.assertEqual(so.validate([True, 1], {"uniqueItems": True}), [])
        self.assertEqual(so.validate([[True], [1]], {"uniqueItems": True}), [])
        self.assertEqual(so.validate([{"a": False}, {"a": 0}], {"uniqueItems": True}), [])
        self.assertTrue(so.validate([1, 1.0], {"uniqueItems": True}))

    def test_one_equals_one_point_zero_in_enum(self):
        self.assertEqual(so.validate(1.0, {"enum": [1]}), [])
        self.assertEqual(so.validate([1.0], {"const": [1]}), [])

    def test_required_empty_string_is_missing(self):
        # Replaces test_required_empty_string_stays_valid: Malik ruled on 2026-12-26 that an
        # empty required value is missing unless its schema explicitly accepts it.
        errs = so.validate({"a": ""}, {"required": ["a"]})
        self.assertEqual([e["message"] for e in errs], ["missing required property 'a'"])

    def test_good(self):
        self.assertEqual(so.validate(GOOD, SCHEMA), [])

    def test_errors_have_json_pointers(self):
        bad = {"summary": "", "severity": "huge", "items": [{"id": "x", "note": 1, "zz": 0}], "extra": 1,
               "confidence": 2}
        errs = so.validate(bad, SCHEMA)
        ps = set(paths(errs))
        self.assertIn("missing required property 'summary'", [e["message"] for e in errs])  # "" is empty
        for p in ("/severity", "/items/0/id", "/items/0/note", "/items/0/zz", "/extra", "/confidence"):
            self.assertIn(p, ps)

    def test_required_and_types(self):
        errs = so.validate({"summary": "s"}, SCHEMA)
        msgs = " ".join(e["message"] for e in errs)
        self.assertIn("'severity'", msgs)
        self.assertIn("'items'", msgs)
        self.assertTrue(so.validate(True, {"type": "integer"}))       # bool is not an integer
        self.assertEqual(so.validate(3, {"type": "integer"}), [])
        self.assertEqual(so.validate(None, {"type": ["string", "null"]}), [])

    def test_keywords(self):
        v = so.validate
        self.assertTrue(v(5, {"maximum": 4}))
        self.assertTrue(v(4, {"exclusiveMaximum": 4}))
        self.assertTrue(v("abc", {"maxLength": 2}))
        self.assertTrue(v([1, 2, 3], {"maxItems": 2}))
        self.assertTrue(v([], {"minItems": 1}))
        self.assertTrue(v("b", {"const": "a"}))
        self.assertEqual(v(1, {"anyOf": [{"type": "string"}, {"type": "integer"}]}), [])
        self.assertTrue(v(1.5, {"anyOf": [{"type": "string"}, {"type": "integer"}]}))
        self.assertTrue(v(1, {"oneOf": [{"type": "integer"}, {"type": "number"}]}))   # matches both
        self.assertEqual(v("x", {"oneOf": [{"type": "integer"}, {"type": "string"}]}), [])
        self.assertTrue(v({"a": 1}, {"additionalProperties": {"type": "string"}}))
        self.assertEqual(v({"a/b": 1}, {"additionalProperties": False})[0]["path"], "/a~1b")

    def test_ref_errors(self):
        with self.assertRaises(so.SchemaError):
            so.validate(1, {"$ref": "other.json#/x"})
        with self.assertRaises(so.SchemaError):
            so.validate(1, {"$ref": "#/$defs/missing"})
        loop = {"$defs": {"a": {"$ref": "#/$defs/a"}}, "$ref": "#/$defs/a"}
        with self.assertRaises(so.SchemaError):
            so.validate(1, loop)

    def test_unsupported_keywords_listed(self):
        u = so.unsupported_keywords({"type": "object", "properties": {"d": {"format": "date"}}, "patternProperties": {}})
        self.assertEqual(sorted(u), ["/: patternProperties", "/properties/d: format"])
        self.assertEqual(so.unsupported_keywords(SCHEMA), [])


class Extract(unittest.TestCase):
    def test_plain_and_fenced(self):
        self.assertEqual(so.extract_json('{"a": 1}'), {"a": 1})
        self.assertEqual(so.extract_json('Here:\n```json\n{"a": 2}\n```\nthanks'), {"a": 2})
        self.assertEqual(so.extract_json('```\n[1, 2]\n```'), [1, 2])

    def test_first_balanced_string_aware(self):
        t = 'Result: {"msg": "a } brace and \\" quote {", "n": [1, {"x": 2}]} trailing {junk'
        self.assertEqual(so.extract_json(t), {"msg": 'a } brace and " quote {', "n": [1, {"x": 2}]})
        self.assertEqual(so.extract_json('noise {not json} then {"ok": true}'), {"ok": True})

    def test_lenient_trailing_commas(self):
        self.assertEqual(so.extract_json('{"a": [1, 2,], "b": "x,]",}'), {"a": [1, 2], "b": "x,]"})

    def test_none(self):
        with self.assertRaises(so.ExtractError):
            so.extract_json("no json here")
        with self.assertRaises(so.ExtractError):
            so.extract_json("")


class CallStructured(unittest.TestCase):
    def req(self, model="claude-haiku-5-5"):
        return Req(model=model, messages=[{"role": "user", "content": "triage this"}])

    def test_text_repair_with_exact_errors(self):
        c = Scripted([Resp(text='{"summary": "s", "severity": "huge", "items": []}'),
                      Resp(text="```json\n" + json.dumps(GOOD) + "\n```")])
        r = so.call_structured(c, self.req(), SCHEMA)
        self.assertEqual(r.value, GOOD)
        self.assertEqual(r.attempts, 2)
        repair = c.requests[1].messages[-1]["content"]
        self.assertIn("/severity", repair)
        self.assertIn("missing required property 'items'", repair)       # [] is an empty required value
        self.assertEqual(c.requests[1].messages[-2]["role"], "assistant")
        self.assertIn("JSON Schema", c.requests[0].messages[0]["content"])

    def test_gives_up(self):
        c = Scripted([Resp(text="nope")] * 3)
        with self.assertRaises(so.StructuredOutputError) as e:
            so.call_structured(c, self.req(), SCHEMA, max_repairs=2)
        self.assertEqual(e.exception.attempts, 3)
        self.assertIn("not JSON", e.exception.errors[0]["message"])

    def test_original_request_not_mutated(self):
        req = self.req()
        so.call_structured(Scripted([Resp(text=json.dumps(GOOD))]), req, SCHEMA)
        self.assertEqual(req.messages, [{"role": "user", "content": "triage this"}])

    def test_anthropic_tool_forced_on_older_model_and_root_recheck(self):
        bad = dict(GOOD, severity="huge")
        c = Scripted([Resp(tool_calls=[{"id": "t1", "name": "emit_result", "input": bad}]),
                      Resp(tool_calls=[{"id": "t2", "name": "emit_result", "input": GOOD}])])
        r = so.call_structured(c, self.req("claude-haiku-5-5"), FLAT, strategy="anthropic-tool")
        self.assertEqual(r.value, GOOD)
        first = c.requests[0]
        self.assertEqual(first.extra["tool_choice"], {"type": "tool", "name": "emit_result"})
        self.assertEqual(first.tools[0]["input_schema"], FLAT)
        tr = c.requests[1].messages[-1]["content"][0]
        self.assertEqual(tr["type"], "tool_result")
        self.assertTrue(tr["is_error"])
        self.assertIn("/severity", tr["content"])

    def test_anthropic_tool_auto_on_models_rejecting_forced_choice(self):
        c = Scripted([Resp(text=json.dumps(GOOD))])          # model answered in text: still accepted
        r = so.call_structured(c, self.req("claude-opus-5-5"), FLAT, strategy="anthropic-tool")
        self.assertEqual(r.value, GOOD)
        first = c.requests[0]
        self.assertEqual(first.extra["tool_choice"], {"type": "auto"})
        self.assertTrue(first.tools[0]["strict"])
        self.assertIn("emit_result tool", first.messages[-1]["content"])

    def test_anthropic_tool_refuses_oneOf_before_sending(self):
        schema = {"type": "object", "properties": {"a": {"oneOf": [{"type": "string"}, {"type": "integer"}]}}}
        c = Scripted([Resp(text="{}")])
        with self.assertRaises(so.SchemaError) as e:
            so.call_structured(c, self.req("claude-haiku-5-5"), schema, strategy="anthropic-tool")
        self.assertIn("unsupported keyword oneOf", str(e.exception))
        self.assertIn(".properties.a", str(e.exception))
        self.assertEqual(c.requests, [])                     # nothing was sent
        self.assertEqual(c.outs, [Resp(text="{}")])

    def test_check_provider_schema_walks_subschemas_not_data(self):
        self.assertEqual(so.PROVIDER_UNSUPPORTED["anthropic"],
                         frozenset({"oneOf", "allOf", "not", "$ref", "$defs", "prefixItems", "if", "then", "else"}))
        self.assertEqual(so.check_provider_schema(FLAT, "anthropic"), [])
        self.assertEqual(len(so.check_provider_schema(SCHEMA, "anthropic")), 2)   # $defs and $ref
        # "not" as a property name and inside enum/required is data, not a keyword.
        ok = {"type": "object", "required": ["not"], "properties": {"not": {"enum": ["oneOf"]}}}
        self.assertEqual(so.check_provider_schema(ok, "anthropic"), [])
        deep = {"properties": {"a": {"items": {"anyOf": [{"type": "string"}, {"allOf": []}]}}}}
        self.assertEqual(so.check_provider_schema(deep, "anthropic"),
                         [".properties.a.items.anyOf[1]: unsupported keyword allOf"])
        self.assertEqual(so.check_provider_schema({"oneOf": []}, "azure-openai"), [])   # no list for it
        self.assertEqual(so.check_provider_schema({"type": 3}, "anthropic"), [])

    def test_azure_response_format(self):
        c = Scripted([Resp(text=json.dumps(GOOD))])
        so.call_structured(c, self.req("<deployment-model>"), SCHEMA, strategy="azure-json-schema")
        rf = c.requests[0].extra["response_format"]
        self.assertEqual(rf["type"], "json_schema")
        self.assertTrue(rf["json_schema"]["strict"])
        self.assertEqual(rf["json_schema"]["schema"], SCHEMA)

    def test_with_real_llm_client_mock_if_present(self):
        folder = resolve("llm-client", start=HERE, optional=True, fallback="skipping the real-client test")
        if folder is None:
            self.skipTest("llm-client not found through the registry")
        p = folder / "llm_client.py"
        import importlib.util
        spec = importlib.util.spec_from_file_location("llm_client_for_so", str(p))
        lc = importlib.util.module_from_spec(spec)
        sys.modules["llm_client_for_so"] = lc
        spec.loader.exec_module(lc)
        client = lc.Client({"mode": "mock"}, mock_responder=lambda r, s: json.dumps(GOOD))
        r = so.call_structured(client, lc.Request(model="claude-haiku-5-5",
                                                  messages=[{"role": "user", "content": "x"}]), SCHEMA)
        self.assertEqual(r.value, GOOD)


class CLI(unittest.TestCase):
    def test_exit_codes(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            sch = str(HERE.parent / "schema.example.json")
            (d / "good.json").write_text(json.dumps(GOOD))
            (d / "bad.json").write_text(json.dumps({"summary": 1}))
            (d / "broken.json").write_text("{nope")
            (d / "model.txt").write_text("Sure!\n```json\n" + json.dumps(GOOD) + "\n```")
            self.assertEqual(so.main(["validate", "--schema", sch, str(d / "good.json")]), 0)
            self.assertEqual(so.main(["validate", "--schema", sch, str(d / "bad.json")]), 1)
            self.assertEqual(so.main(["validate", "--schema", sch, str(d / "broken.json")]), 2)
            self.assertEqual(so.main(["validate", "--schema", str(d / "missing.json"), str(d / "good.json")]), 2)
            self.assertEqual(so.main(["validate", "--schema", sch, "--extract", str(d / "model.txt")]), 0)


if __name__ == "__main__":
    unittest.main()
