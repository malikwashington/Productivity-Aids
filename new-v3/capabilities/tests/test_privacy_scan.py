import unittest

from privacy_scan import (
    NAME_NOT_ALLOWED,
    SHAPE_MISMATCH,
    FieldRule,
    project,
    require_clean_output,
    rescan,
    validate,
)

RULES = [
    FieldRule("region_code", r"[A-Z]{2}-\d{2}"),
    FieldRule("quantity", r"\d+"),
]

RECORD = {"region_code": "EU-01", "quantity": "42", "notes": "customer alex@example.com"}


class BothConditionsAreRequired(unittest.TestCase):
    def test_an_allowed_field_with_a_matching_value_is_emitted(self):
        projected, rejections = project({"region_code": "EU-01"}, RULES)
        self.assertEqual(projected, {"region_code": "EU-01"})
        self.assertEqual(rejections, ())

    def test_a_field_not_on_the_list_is_rejected(self):
        projected, rejections = project(RECORD, RULES)
        self.assertNotIn("notes", projected)
        kinds = [r.kind for r in rejections]
        self.assertIn(NAME_NOT_ALLOWED, kinds)

    def test_an_allowed_field_whose_content_changed_is_rejected(self):
        # The defining property: a name-only allowlist emits this.
        record = {"region_code": "please contact alex@example.com", "quantity": "42"}
        projected, rejections = project(record, RULES)
        self.assertNotIn("region_code", projected)
        self.assertEqual(rejections[0].kind, SHAPE_MISMATCH)
        self.assertIn("kept its name and changed its content", rejections[0].detail)

    def test_a_shape_match_does_not_admit_an_unlisted_field(self):
        record = {"new_code": "EU-02"}
        projected, rejections = project(record, RULES)
        self.assertEqual(projected, {})
        self.assertEqual(rejections[0].kind, NAME_NOT_ALLOWED)

    def test_the_shape_must_match_in_full(self):
        record = {"region_code": "EU-01-extra"}
        _, rejections = project(record, RULES)
        self.assertEqual(rejections[0].kind, SHAPE_MISMATCH)


class RejectionsCarryNoValues(unittest.TestCase):
    def test_a_rejection_does_not_reproduce_the_value(self):
        record = {"region_code": "alex@example.com", "quantity": "42"}
        _, rejections = project(record, RULES)
        self.assertNotIn("alex@example.com", rejections[0].detail)
        self.assertIn("value not reproduced", rejections[0].detail)


class NothingIsMasked(unittest.TestCase):
    def test_a_disallowed_field_is_absent_rather_than_transformed(self):
        projected, _ = project(RECORD, RULES)
        self.assertEqual(sorted(projected), ["quantity", "region_code"])


class RuleValidation(unittest.TestCase):
    def test_an_empty_rule_set_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            validate([])
        self.assertIn("declare it explicitly", str(caught.exception))

    def test_a_shape_matching_the_empty_string_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            validate([FieldRule("x", r"\d*")])
        self.assertIn("the shape check does nothing", str(caught.exception))

    def test_an_invalid_shape_is_refused(self):
        with self.assertRaises(ValueError):
            validate([FieldRule("x", "[unclosed")])

    def test_a_duplicated_field_rule_is_refused(self):
        with self.assertRaises(ValueError):
            validate([FieldRule("x", r"\d+"), FieldRule("x", r"\w+")])

    def test_an_unnamed_field_is_refused(self):
        with self.assertRaises(ValueError):
            validate([FieldRule("", r"\d+")])


class TheOutputIsRescanned(unittest.TestCase):
    def test_a_value_reintroduced_by_a_template_is_caught(self):
        # The defining property: a verdict reached before assembly is a verdict
        # about something other than what shipped.
        output = "region EU-01 for customer alex@example.com"
        leaks = rescan(output, RULES, original=RECORD)
        self.assertEqual(leaks[0].field, "notes")
        self.assertIn("survived into the output", leaks[0].detail)

    def test_a_clean_output_has_no_leaks(self):
        self.assertEqual(rescan("region EU-01 quantity 42", RULES, original=RECORD), ())

    def test_a_shape_rejected_value_is_also_caught_in_the_output(self):
        record = {"region_code": "alex@example.com", "quantity": "42"}
        leaks = rescan("error on alex@example.com", RULES, original=record)
        self.assertIn("shape-rejected", leaks[0].detail)

    def test_a_leak_does_not_reproduce_the_value(self):
        leaks = rescan("customer alex@example.com", RULES, original=RECORD)
        self.assertNotIn("alex@example.com", leaks[0].detail)

    def test_very_short_values_are_not_attributed(self):
        record = {"region_code": "EU-01", "quantity": "42", "flag": "ab"}
        self.assertEqual(rescan("ab appears everywhere", RULES, original=record), ())

    def test_require_clean_output_raises_naming_the_field(self):
        with self.assertRaises(ValueError) as caught:
            require_clean_output("customer alex@example.com", RULES, original=RECORD)
        self.assertIn("notes", str(caught.exception))

    def test_require_clean_output_passes_on_a_clean_artifact(self):
        require_clean_output("region EU-01", RULES, original=RECORD)


if __name__ == "__main__":
    unittest.main()
