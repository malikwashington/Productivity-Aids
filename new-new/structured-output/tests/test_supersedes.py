"""structured-output is the one JSON-schema checker; these pin what it took over from
llmkit's jsonschema_lite and runners.extract_json, and the empty-value rule."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import structured_output as so  # noqa: E402


class SupersedesTest(unittest.TestCase):
    def test_true_is_not_one_in_enum(self):
        self.assertNotEqual(so.validate(True, {"enum": [1]}), [])

    def test_required_empty_values_are_missing(self):
        for v in (None, "", [], {}):
            errs = so.validate({"a": v}, {"type": "object", "required": ["a"]})
            self.assertEqual([e["message"] for e in errs], ["missing required property 'a'"], repr(v))

    def test_bare_string_type_does_not_accept_empty(self):
        errs = so.validate({"a": ""}, {"type": "object", "required": ["a"],
                                       "properties": {"a": {"type": "string"}}})
        self.assertEqual([e["message"] for e in errs], ["missing required property 'a'"])

    def test_explicitly_accepted_empty_passes(self):
        for v, sub in (("", {"type": "string", "minLength": 0}), ("", {"enum": ["", "x"]}),
                       (None, {"type": ["string", "null"]}), ([], {"type": "array", "minItems": 0}),
                       ({}, {"type": "object", "minProperties": 0}), ("", {"const": ""})):
            schema = {"type": "object", "required": ["a"], "properties": {"a": sub}}
            self.assertEqual(so.validate({"a": v}, schema), [], repr((v, sub)))

    def test_acceptance_is_per_value(self):
        # minItems: 0 accepts [], not "" or None; null in type accepts None, not "".
        schema = {"type": "object", "required": ["a"],
                  "properties": {"a": {"type": ["array", "null"], "minItems": 0}}}
        self.assertEqual(so.validate({"a": []}, schema), [])
        self.assertEqual(so.validate({"a": None}, schema), [])
        self.assertTrue(so.validate({"a": ""}, schema))

    def test_acceptance_is_followed_through_ref(self):
        schema = {"type": "object", "required": ["a"], "properties": {"a": {"$ref": "#/$defs/s"}},
                  "$defs": {"s": {"type": "string", "minLength": 0}}}
        self.assertEqual(so.validate({"a": ""}, schema), [])

    def _accepted(self, value, sub):
        schema = {"type": "object", "required": ["a"], "properties": {"a": sub}}
        return so.validate({"a": value}, schema) == []

    def test_acceptance_is_followed_through_anyof(self):
        self.assertTrue(self._accepted(None, {"anyOf": [{"type": "string"}, {"type": "null"}]}))
        self.assertTrue(self._accepted("", {"anyOf": [{"type": "string", "minLength": 0}, {"type": "integer"}]}))

    def test_acceptance_is_followed_through_oneof(self):
        self.assertTrue(self._accepted(None, {"oneOf": [{"type": "string"}, {"type": "null"}]}))

    def test_acceptance_is_followed_through_allof(self):
        self.assertTrue(self._accepted("", {"allOf": [{"type": "string", "minLength": 0}]}))

    def test_allof_needs_one_acceptance_and_no_branch_forbidding_it(self):
        self.assertTrue(self._accepted("", {"allOf": [{"type": "string", "minLength": 0}, {"maxLength": 5}]}))
        self.assertFalse(self._accepted("", {"allOf": [{"type": "string", "minLength": 0}, {"minLength": 1}]}))
        self.assertFalse(self._accepted("", {"allOf": [{"type": "string"}, {"maxLength": 5}]}))

    def test_combinators_without_acceptance_still_reject(self):
        for sub in ({"anyOf": [{"type": "string"}, {"type": "integer"}]},):
            schema = {"type": "object", "required": ["a"], "properties": {"a": sub}}
            self.assertTrue(so.validate({"a": ""}, schema), repr(sub))

    def test_strict_copy_does_not_erase_acceptance(self):
        # Validation runs against the caller's schema, not the provider copy.
        schema = so.object_schema(a={"type": "array", "minItems": 0})
        self.assertNotIn("minItems", repr(so.strict_copy(schema)))
        self.assertEqual(so.validate({"a": []}, schema), [])

    def test_optional_empty_property_is_not_reported(self):
        self.assertEqual(so.validate({"a": ""}, {"type": "object", "properties": {"a": {"type": "string"}}}), [])

    def test_min_properties_is_enforced(self):
        schema = {"type": "object", "minProperties": 1}
        self.assertEqual(so.validate({"a": 1}, schema), [])
        self.assertEqual([e["message"] for e in so.validate({}, schema)],
                         ["object has fewer than minProperties 1"])
        self.assertNotIn("minProperties", so.unsupported_keywords(schema))

    def test_envelope_key_anchors_past_an_echoed_schema(self):
        text = 'schema: {"type": "object"} reply: {"responses": {"a": 1}}'
        self.assertEqual(so.extract_json(text, envelope_key="responses"), {"responses": {"a": 1}})


if __name__ == "__main__":
    unittest.main()
