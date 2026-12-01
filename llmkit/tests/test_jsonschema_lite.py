import unittest

from llmkit.jsonschema_lite import validate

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
        for fragment in ("above maximum", "not in", "tags[0]: expected string",
                         "unexpected field: bogus", "extra.x: expected number"):
            self.assertIn(fragment, joined)

    def test_bool_is_not_a_number(self):
        self.assertTrue(validate({"score": True, "band": "weak"}, SCHEMA))

    def test_empty_required_counts_as_missing(self):
        self.assertIn("missing required field: band", validate({"score": 1, "band": ""}, SCHEMA))


if __name__ == "__main__":
    unittest.main()
