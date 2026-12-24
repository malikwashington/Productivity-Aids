"""Tests for issue_catalogue.

The defining behaviours: an undeclared code cannot be constructed, user wording carries no interpolation
slot, and a non-error carries no HTTP status. The last is the asymmetry that stops an explanation from
failing the request it was explaining.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import issue_catalogue as ic  # noqa: E402

DECLARATIONS = {
    "LOOKS_LIKE_PERCENT": ic.Declared(
        ic.ERROR, "This looks like a percentage. Rates are entered as ratios.", 422
    ),
    "REQUIRED_FIELD_MISSING": ic.Declared(ic.ERROR, "A required field is missing.", 422),
    "UNUSUAL_VALUE": ic.Declared(ic.WARNING, "This value is unusual but allowed."),
    "EMPTY_RESULT": ic.Declared(ic.INFO, "No results, because no rows matched."),
    "FUTURE_CHECK": ic.Declared(ic.ERROR, "Reserved.", 422, reserved=True),
}


def catalogue():
    return ic.Catalogue(DECLARATIONS)


class TestOnlyDeclaredCodesExist(unittest.TestCase):
    def test_an_undeclared_code_cannot_be_built(self):
        """The defining behaviour: a typo becomes a loud failure, not a silent fall-through."""
        with self.assertRaises(ic.UndeclaredCode) as caught:
            catalogue().raise_for("INVALID_RANGE")
        self.assertEqual(caught.exception.code, "INVALID_RANGE")

    def test_the_error_lists_what_is_declared(self):
        with self.assertRaises(ic.UndeclaredCode) as caught:
            catalogue().raise_for("NOPE")
        self.assertIn("LOOKS_LIKE_PERCENT", str(caught.exception))

    def test_a_declared_code_builds(self):
        issue = catalogue().raise_for("LOOKS_LIKE_PERCENT", path="conventions.discount_rate")
        self.assertEqual(issue.code, "LOOKS_LIKE_PERCENT")
        self.assertEqual(issue.path, "conventions.discount_rate")

    def test_a_reserved_code_cannot_be_raised(self):
        with self.assertRaises(ValueError) as caught:
            catalogue().raise_for("FUTURE_CHECK")
        self.assertIn("reserved", str(caught.exception))

    def test_it_is_a_key_error_so_existing_handlers_catch_it(self):
        self.assertTrue(issubclass(ic.UndeclaredCode, KeyError))


class TestSeverityComesFromTheDeclaration(unittest.TestCase):
    def test_the_call_site_cannot_choose_severity(self):
        """The same condition must not be a warning in one path and an error in another."""
        issue = catalogue().raise_for("UNUSUAL_VALUE")
        self.assertEqual(issue.severity, ic.WARNING)
        self.assertFalse(issue.blocks)

    def test_an_error_blocks(self):
        self.assertTrue(catalogue().raise_for("REQUIRED_FIELD_MISSING").blocks)

    def test_info_never_blocks(self):
        self.assertFalse(catalogue().raise_for("EMPTY_RESULT").blocks)

    def test_blocking_filters(self):
        cat = catalogue()
        issues = [cat.raise_for("UNUSUAL_VALUE"), cat.raise_for("REQUIRED_FIELD_MISSING")]
        self.assertEqual([issue.code for issue in cat.blocking(issues)], ["REQUIRED_FIELD_MISSING"])


class TestWordingIsALiteral(unittest.TestCase):
    def test_an_interpolation_slot_is_refused_at_declaration(self):
        """Otherwise an input value ends up in every log that copies the message."""
        with self.assertRaises(ValueError) as caught:
            ic.Catalogue({"X": ic.Declared(ic.ERROR, "value {amount} is out of range", 422)})
        self.assertIn("interpolation slot", str(caught.exception))

    def test_percent_s_is_also_refused(self):
        with self.assertRaises(ValueError):
            ic.Catalogue({"X": ic.Declared(ic.ERROR, "value %s is bad", 422)})

    def test_detail_travels_separately(self):
        issue = catalogue().raise_for("LOOKS_LIKE_PERCENT", path="r", supplied=8, expected="ratio")
        self.assertEqual(issue.detail, {"supplied": 8, "expected": "ratio"})
        self.assertNotIn("8", issue.message)

    def test_empty_wording_is_refused(self):
        with self.assertRaises(ValueError):
            ic.Catalogue({"X": ic.Declared(ic.ERROR, "   ", 422)})


class TestStatusAsymmetry(unittest.TestCase):
    def test_a_non_error_with_a_status_is_refused(self):
        """The defining behaviour: an explanation must not be able to fail its own request."""
        with self.assertRaises(ValueError) as caught:
            ic.Catalogue({"X": ic.Declared(ic.INFO, "Just so you know.", 200)})
        self.assertIn("non-error must carry no HTTP status", str(caught.exception))

    def test_a_warning_with_a_status_is_refused(self):
        with self.assertRaises(ValueError):
            ic.Catalogue({"X": ic.Declared(ic.WARNING, "Careful.", 400)})

    def test_status_for_returns_the_first_blocking_status(self):
        cat = catalogue()
        issues = [cat.raise_for("UNUSUAL_VALUE"), cat.raise_for("REQUIRED_FIELD_MISSING")]
        self.assertEqual(cat.status_for(issues), 422)

    def test_status_for_is_none_when_nothing_blocks(self):
        """Deciding that no problem means success is the handler's."""
        cat = catalogue()
        self.assertIsNone(cat.status_for([cat.raise_for("UNUSUAL_VALUE")]))

    def test_status_for_an_empty_list_is_none(self):
        self.assertIsNone(catalogue().status_for([]))


class TestReconciliation(unittest.TestCase):
    def test_a_code_raised_but_not_declared_is_reported(self):
        got = ic.reconcile(catalogue(), raised={"MYSTERY"}, explained=set(DECLARATIONS))
        self.assertTrue(any("MYSTERY" in problem and "not declared" in problem for problem in got))

    def test_a_code_declared_but_never_raised_is_reported(self):
        got = ic.reconcile(catalogue(), raised={"LOOKS_LIKE_PERCENT"}, explained=set(DECLARATIONS))
        self.assertTrue(any("UNUSUAL_VALUE" in problem and "never raised" in problem for problem in got))

    def test_a_reserved_code_is_exempt_from_never_raised(self):
        got = ic.reconcile(catalogue(), raised=set(DECLARATIONS) - {"FUTURE_CHECK"},
                           explained=set(DECLARATIONS))
        self.assertFalse(any("FUTURE_CHECK" in problem and "never raised" in problem for problem in got))

    def test_a_code_with_no_explanation_is_reported(self):
        got = ic.reconcile(catalogue(), raised=set(DECLARATIONS), explained={"LOOKS_LIKE_PERCENT"})
        self.assertTrue(any("no user-facing explanation" in problem for problem in got))

    def test_an_explanation_for_a_nonexistent_code_is_reported(self):
        got = ic.reconcile(catalogue(), raised=set(DECLARATIONS), explained=set(DECLARATIONS) | {"GHOST"})
        self.assertTrue(any("GHOST" in problem and "cannot occur" in problem for problem in got))

    def test_a_fully_reconciled_catalogue_is_clean(self):
        live = set(DECLARATIONS) - {"FUTURE_CHECK"}
        self.assertEqual(ic.reconcile(catalogue(), raised=live, explained=set(DECLARATIONS)), [])


class TestCatalogueGuards(unittest.TestCase):
    def test_an_empty_catalogue_is_refused(self):
        with self.assertRaises(ValueError):
            ic.Catalogue({})

    def test_an_unknown_severity_is_refused(self):
        with self.assertRaises(ValueError):
            ic.Catalogue({"X": ic.Declared("critical", "Bad.", 500)})

    def test_codes_are_exposed(self):
        self.assertEqual(catalogue().codes, set(DECLARATIONS))


if __name__ == "__main__":
    unittest.main()
