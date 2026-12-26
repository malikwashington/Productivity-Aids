import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from structured_output import STRICT_DROP, object_schema, strict_copy  # noqa: E402
from structured_output import validate as _validate  # noqa: E402


def validate(obj, schema, path=""):
    """The old jsonschema_lite call shape, over structured-output's `validate`: strings
    of "<path>: <message>", path in JSON-pointer form."""
    return [f"{e['path']}: {e['message']}" for e in _validate(obj, schema, path=path)]

SCHEMA = {
    "type": "object",
    "properties": {
        "score": {"type": "integer", "minimum": 0, "maximum": 100},
        "band": {"type": "string", "enum": ["weak", "strong"]},
        "note": {"type": ["string", "null"]},
        "tags": {"type": "array", "items": {"type": "string"}},
        "extra": {"type": "object", "additionalProperties": {"type": "number"}},
    },
    "required": ["score", "band"],
    "additionalProperties": False,
}


class ValidateTest(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(validate({"score": 70, "band": "strong", "note": None,
                                   "tags": ["a"], "extra": {"x": 1.5}}, SCHEMA), [])

    def test_errors_are_specific(self):
        errs = validate({"score": 120, "band": "meh", "tags": [1], "bogus": 1,
                         "extra": {"x": "no"}}, SCHEMA)
        joined = "\n".join(errs)
        for fragment in ("greater than maximum", "is not one of", "/tags/0: expected string",
                         "additional property 'bogus' is not allowed",
                         "/extra/x: expected number"):
            self.assertIn(fragment, joined)

    def test_bool_is_not_a_number(self):
        self.assertTrue(validate({"score": True, "band": "weak"}, SCHEMA))

    def test_empty_required_counts_as_missing(self):
        self.assertIn("missing required property 'band'",
                      "\n".join(validate({"score": 1, "band": ""}, SCHEMA)))

    def test_const_and_enum_keep_booleans_apart_from_numbers(self):
        # Regression: Python's True == 1 made `true` pass const 1 and enum [1].
        self.assertTrue(validate(True, {"const": 1}))
        self.assertTrue(validate(True, {"enum": [1, 2]}))
        self.assertTrue(validate(1, {"enum": [True]}))
        self.assertEqual(validate(1.0, {"const": 1}), [])
        self.assertEqual(validate({"a": [1, False]}, {"const": {"a": [1, False]}}), [])
        self.assertIn('must equal "x"', validate("y", {"const": "x"})[0])

    def test_items_checked_without_a_type(self):
        self.assertTrue(validate([1], {"items": {"type": "string"}}))


PARTS = {"anyOf": [object_schema(text={"type": "string"}),
                   object_schema(ref={"type": "string"},
                                 start={"type": "integer"}, end={"type": "integer"})]}


class AnyOfTest(unittest.TestCase):
    def test_any_branch_passes(self):
        self.assertEqual(validate({"text": "hi"}, PARTS), [])
        self.assertEqual(validate({"ref": "S-1", "start": 0, "end": 4}, PARTS), [])

    def test_no_branch_names_each_problem(self):
        errs = validate({"ref": "S-1"}, PARTS, "/parts/0")
        self.assertEqual(len(errs), 1)
        self.assertIn("/parts/0: does not match any schema in anyOf", errs[0])
        self.assertIn("[0] missing required property 'text'", errs[0])
        self.assertIn("[1] missing required property 'start'", errs[0])

    def test_nested_inside_items(self):
        schema = object_schema(parts={"type": "array", "items": PARTS})
        self.assertEqual(validate({"parts": [{"text": "a"}, {"ref": "x", "start": 1,
                                                             "end": 2}]}, schema), [])
        self.assertTrue(validate({"parts": [{"text": "a", "ref": "x"}]}, schema))


class HelpersTest(unittest.TestCase):
    def test_object_schema_is_strict(self):
        self.assertEqual(object_schema(a={"type": "string"}, b={"type": "integer"}),
                         {"type": "object",
                          "properties": {"a": {"type": "string"}, "b": {"type": "integer"}},
                          "required": ["a", "b"], "additionalProperties": False})
        odd = object_schema({"_properties": {"type": "string"}, "two words": {}})
        self.assertEqual(odd["required"], ["_properties", "two words"])

    def test_strict_copy_drops_constraints_at_every_depth(self):
        schema = object_schema(
            name={"type": "string", "minLength": 1, "pattern": "^S-"},
            items={"type": "array", "minItems": 1,
                   "items": {"anyOf": [{"type": "string", "minLength": 2},
                                       object_schema(x={"type": "string",
                                                        "pattern": "a"})]}})
        copy = strict_copy(schema)
        text = repr(copy)
        for keyword in STRICT_DROP:
            self.assertNotIn(repr(keyword), text)
        self.assertEqual(copy["required"], ["name", "items"])
        self.assertIn("minLength", schema["properties"]["name"])    # original untouched
        self.assertEqual(strict_copy(schema, drop=("pattern",))["properties"]["name"],
                         {"type": "string", "minLength": 1})

    def test_regression_property_named_like_a_keyword_survives(self):
        # Stripping by key name everywhere removed a property called "pattern" while
        # "required" still listed it, so the copy demanded a field it no longer defined.
        schema = object_schema(pattern={"type": "string", "minLength": 1},
                               kind={"enum": [{"minLength": 3}]})
        copy = strict_copy(schema)
        self.assertEqual(copy["properties"]["pattern"], {"type": "string"})
        self.assertEqual(copy["properties"]["kind"], {"enum": [{"minLength": 3}]})
        self.assertIsNot(copy["properties"]["kind"]["enum"],
                         schema["properties"]["kind"]["enum"])


if __name__ == "__main__":
    unittest.main()
