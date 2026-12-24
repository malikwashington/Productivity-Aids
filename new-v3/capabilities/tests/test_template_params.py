"""Tests for template_params.

The defining behaviour: a parameter the payload supplies and the template does not declare is a
fault, not a warning. That is the one that survives for years -- the value looks set, the template
never reads it, and anyone reading the payload concludes the setting is in effect.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import template_params as tp  # noqa: E402

DECLARED = [
    tp.Declared("EnvironUsed", type="string", allowed_values=["dev", "uat", "prod"]),
    tp.Declared("InstanceCount", type="number", default=1),
    tp.Declared("EnableBackups", type="bool", default=True),
]


def problems(report):
    return {fault.problem for fault in report.faults}


class TestUndeclaredIsAFault(unittest.TestCase):
    def test_a_parameter_the_template_does_not_declare_is_a_fault(self):
        """The defining behaviour: silently ignored at deploy time, so it reads as set."""
        got = tp.check(DECLARED, {"EnvironUsed": "dev", "RetiredSetting": "true"})
        self.assertFalse(got.ok)
        self.assertIn(tp.UNDECLARED, problems(got))

    def test_the_detail_explains_the_consequence(self):
        got = tp.check(DECLARED, {"EnvironUsed": "dev", "Gone": "x"})
        fault = [f for f in got.faults if f.parameter == "Gone"][0]
        self.assertIn("the deploy ignores it", fault.detail)

    def test_it_is_not_merely_a_warning(self):
        """If it is harmless the payload should not carry it."""
        got = tp.check(DECLARED, {"EnvironUsed": "dev", "Gone": "x"})
        self.assertFalse(got.ok)


class TestMissingRequired(unittest.TestCase):
    def test_a_required_parameter_with_no_default_must_be_supplied(self):
        got = tp.check(DECLARED, {})
        self.assertIn(tp.MISSING, problems(got))
        self.assertEqual([f.parameter for f in got.faults if f.problem == tp.MISSING], ["EnvironUsed"])

    def test_a_parameter_with_a_default_may_be_omitted(self):
        got = tp.check(DECLARED, {"EnvironUsed": "dev"})
        self.assertTrue(got.ok)

    def test_the_default_appears_in_the_resolved_view(self):
        """So a reviewer reads the effective config without merging two documents in their head."""
        got = tp.check(DECLARED, {"EnvironUsed": "dev"})
        self.assertEqual(got.resolved, {"EnvironUsed": "dev", "InstanceCount": 1, "EnableBackups": True})

    def test_a_supplied_value_overrides_the_default_in_the_resolved_view(self):
        got = tp.check(DECLARED, {"EnvironUsed": "dev", "InstanceCount": 4})
        self.assertEqual(got.resolved["InstanceCount"], 4)


class TestAllowedValues(unittest.TestCase):
    def test_a_value_outside_the_allowed_set_is_a_fault(self):
        got = tp.check(DECLARED, {"EnvironUsed": "staging"})
        self.assertIn(tp.NOT_ALLOWED, problems(got))

    def test_the_allowed_options_are_listed(self):
        got = tp.check(DECLARED, {"EnvironUsed": "staging"})
        self.assertIn("'dev'", got.faults[0].detail)

    def test_an_allowed_value_passes(self):
        self.assertTrue(tp.check(DECLARED, {"EnvironUsed": "prod"}).ok)


class TestTypes(unittest.TestCase):
    def test_a_number_supplied_as_a_string_is_a_fault(self):
        """Frequently coerced rather than refused, which is how '3' becomes a silent surprise."""
        got = tp.check(DECLARED, {"EnvironUsed": "dev", "InstanceCount": "3"})
        self.assertIn(tp.WRONG_TYPE, problems(got))

    def test_a_bool_supplied_as_a_string_is_a_fault(self):
        """'false' as a string is truthy, so this one flips behaviour silently."""
        got = tp.check(DECLARED, {"EnvironUsed": "dev", "EnableBackups": "false"})
        self.assertIn(tp.WRONG_TYPE, problems(got))

    def test_a_bool_is_not_accepted_as_a_number(self):
        declared = [tp.Declared("Count", type="number")]
        self.assertIn(tp.WRONG_TYPE, problems(tp.check(declared, {"Count": True})))

    def test_correct_types_pass(self):
        got = tp.check(DECLARED, {"EnvironUsed": "dev", "InstanceCount": 3, "EnableBackups": False})
        self.assertTrue(got.ok)

    def test_an_unknown_declared_type_raises(self):
        """A type nobody wrote a check for is a type nobody is checking."""
        with self.assertRaises(ValueError) as caught:
            tp.check([tp.Declared("X", type="cidr")], {"X": "10.0.0.0/8"})
        self.assertIn("unknown declared type", str(caught.exception))

    def test_a_wrong_type_short_circuits_the_value_checks(self):
        """Reporting 'not in allowed values' for something of the wrong type is noise."""
        declared = [tp.Declared("Env", type="string", allowed_values=["dev"])]
        got = tp.check(declared, {"Env": 3})
        self.assertEqual(problems(got), {tp.WRONG_TYPE})


class TestPatterns(unittest.TestCase):
    def test_a_value_failing_the_pattern_is_a_fault(self):
        declared = [tp.Declared("Name", allowed_pattern=r"[a-z][a-z0-9-]{2,30}")]
        self.assertIn(tp.PATTERN, problems(tp.check(declared, {"Name": "Bad Name"})))

    def test_a_matching_value_passes(self):
        declared = [tp.Declared("Name", allowed_pattern=r"[a-z][a-z0-9-]{2,30}")]
        self.assertTrue(tp.check(declared, {"Name": "good-name"}).ok)

    def test_the_pattern_is_anchored(self):
        declared = [tp.Declared("Name", allowed_pattern=r"[a-z]+")]
        self.assertIn(tp.PATTERN, problems(tp.check(declared, {"Name": "abc123"})))


class TestSensitiveValues(unittest.TestCase):
    def test_a_sensitive_value_is_withheld_from_the_report(self):
        """A parameter report is read in CI logs."""
        declared = [tp.Declared("ApiToken", type="number")]
        got = tp.check(declared, {"ApiToken": "s3cr3t-token"}, sensitive=["ApiToken"])
        self.assertIn("<withheld>", got.faults[0].detail)
        self.assertNotIn("s3cr3t-token", got.faults[0].detail)

    def test_the_fault_is_still_reported(self):
        declared = [tp.Declared("ApiToken", type="number")]
        got = tp.check(declared, {"ApiToken": "x"}, sensitive=["ApiToken"])
        self.assertEqual([f.parameter for f in got.faults], ["ApiToken"])

    def test_a_non_sensitive_value_is_shown(self):
        got = tp.check(DECLARED, {"EnvironUsed": "staging"})
        self.assertIn("staging", got.faults[0].detail)


class TestReportShape(unittest.TestCase):
    def test_every_fault_is_reported_at_once(self):
        """One pull-request run, not one per parameter."""
        got = tp.check(
            DECLARED, {"InstanceCount": "3", "EnableBackups": "no", "Extra": 1}
        )
        self.assertEqual(
            problems(got), {tp.MISSING, tp.WRONG_TYPE, tp.UNDECLARED}
        )

    def test_faults_are_sorted_for_a_stable_diff(self):
        got = tp.check(DECLARED, {"ZExtra": 1, "AExtra": 1})
        self.assertEqual([f.parameter for f in got.faults][:2], ["AExtra", "EnvironUsed"])

    def test_by_problem_groups_them(self):
        got = tp.check(DECLARED, {"A": 1, "B": 2})
        self.assertEqual(got.by_problem()[tp.UNDECLARED], ["A", "B"])

    def test_a_clean_report_says_how_much_it_checked(self):
        got = tp.check(DECLARED, {"EnvironUsed": "dev"})
        self.assertIn("3 parameter(s) reconcile", got.summary)

    def test_an_empty_template_and_payload_reconcile(self):
        self.assertTrue(tp.check([], {}).ok)


if __name__ == "__main__":
    unittest.main()
