import unittest

from parameter_contract import (
    FATAL,
    INFORMATIONAL,
    MISSING_REQUIRED,
    UNFILLED_PLACEHOLDER,
    UNKNOWN_KEY,
    Parameter,
    check,
    resolve,
    validate_schema,
)

SCHEMA = [
    Parameter("source", required=True),
    Parameter("retries", default=3),
    Parameter("target", required=True, stage="load"),
    Parameter("report_to", default="", stage="report"),
]


def kinds(report):
    return [p.kind for p in report.problems]


class UnknownKeys(unittest.TestCase):
    def test_an_unknown_key_is_fatal(self):
        # The defining property: the receiver reads the keys it knows, finds the
        # one it wanted missing, and runs on a default nobody asked for.
        report = check({"source": "s", "target": "t", "retrys": 5}, SCHEMA, stage="load")
        self.assertIn(UNKNOWN_KEY, kinds(report))
        self.assertEqual(report.fatal[0].name, "retrys")
        self.assertIn("will be ignored", report.fatal[0].detail)

    def test_a_known_key_is_accepted(self):
        report = check({"source": "s", "target": "t", "retries": 5}, SCHEMA, stage="load")
        self.assertTrue(report.ok)


class RequiredParameters(unittest.TestCase):
    def test_a_required_parameter_not_supplied_is_fatal_for_its_stage(self):
        report = check({"source": "s"}, SCHEMA, stage="load")
        missing = [p for p in report.problems if p.kind == MISSING_REQUIRED]
        self.assertEqual(missing[0].name, "target")
        self.assertEqual(missing[0].severity, FATAL)

    def test_a_required_parameter_for_another_stage_is_informational(self):
        report = check({"source": "s"}, SCHEMA, stage="extract")
        missing = [p for p in report.problems if p.kind == MISSING_REQUIRED]
        self.assertEqual(missing[0].severity, INFORMATIONAL)
        self.assertTrue(report.ok)

    def test_a_stageless_required_parameter_is_fatal_at_every_stage(self):
        report = check({"target": "t"}, SCHEMA, stage="report")
        self.assertEqual([p.name for p in report.fatal], ["source"])

    def test_a_parameter_with_a_default_is_not_required(self):
        self.assertTrue(check({"source": "s"}, SCHEMA, stage="extract").ok)


class Placeholders(unittest.TestCase):
    def test_a_surviving_sentinel_is_fatal_for_the_stage_about_to_run(self):
        report = check({"source": "s", "target": "<placeholder>"}, SCHEMA, stage="load")
        self.assertEqual(report.fatal[0].kind, UNFILLED_PLACEHOLDER)

    def test_a_sentinel_for_a_later_stage_is_reported_and_does_not_block(self):
        # Failing the whole configuration because a later stage's slot is
        # unfilled blocks work that would have succeeded, so teams remove it.
        report = check(
            {"source": "s", "target": "t", "report_to": "TODO"}, SCHEMA, stage="load"
        )
        self.assertTrue(report.ok)
        self.assertEqual(report.informational[0].kind, UNFILLED_PLACEHOLDER)
        self.assertIn("reported rather than blocking", report.informational[0].detail)

    def test_every_default_sentinel_spelling_is_caught(self):
        for sentinel in ("<placeholder>", "{{placeholder}}", "CHANGEME", "TBD", "REPLACE_ME"):
            with self.subTest(sentinel=sentinel):
                report = check({"source": sentinel, "target": "t"}, SCHEMA, stage="load")
                self.assertFalse(report.ok)

    def test_surrounding_whitespace_does_not_hide_a_sentinel(self):
        report = check({"source": "  TODO  ", "target": "t"}, SCHEMA, stage="load")
        self.assertFalse(report.ok)

    def test_the_sentinel_set_can_be_replaced(self):
        report = check(
            {"source": "@@fill@@", "target": "t"}, SCHEMA, stage="load", sentinels=("@@fill@@",)
        )
        self.assertFalse(report.ok)

    def test_a_non_string_value_is_never_a_sentinel(self):
        report = check({"source": 0, "target": "t"}, SCHEMA, stage="load")
        self.assertTrue(report.ok)


class SchemaValidation(unittest.TestCase):
    def test_a_required_parameter_with_a_default_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            validate_schema([Parameter("x", required=True, default=1)])
        self.assertIn("never required", str(caught.exception))

    def test_a_duplicated_parameter_is_refused(self):
        with self.assertRaises(ValueError):
            validate_schema([Parameter("x"), Parameter("x")])

    def test_an_unnamed_parameter_is_refused(self):
        with self.assertRaises(ValueError):
            validate_schema([Parameter("")])

    def test_a_sound_schema_validates(self):
        validate_schema(SCHEMA)


class Resolution(unittest.TestCase):
    def test_supplied_values_win_over_defaults(self):
        effective = resolve({"source": "s", "target": "t", "retries": 9}, SCHEMA, stage="load")
        self.assertEqual(effective["retries"], 9)

    def test_defaults_fill_unsupplied_parameters(self):
        effective = resolve({"source": "s", "target": "t"}, SCHEMA, stage="load")
        self.assertEqual(effective["retries"], 3)

    def test_an_unsupplied_parameter_with_no_default_is_absent(self):
        effective = resolve({"source": "s"}, SCHEMA, stage="extract")
        self.assertNotIn("target", effective)

    def test_a_rejected_configuration_cannot_be_read(self):
        # The check and the resolution are the same call, so there is no path
        # that skips one.
        with self.assertRaises(ValueError) as caught:
            resolve({"source": "s", "typo": 1}, SCHEMA, stage="extract")
        self.assertIn("typo", str(caught.exception))

    def test_an_informational_problem_does_not_block_resolution(self):
        effective = resolve(
            {"source": "s", "target": "t", "report_to": "TODO"}, SCHEMA, stage="load"
        )
        self.assertEqual(effective["report_to"], "TODO")


if __name__ == "__main__":
    unittest.main()
