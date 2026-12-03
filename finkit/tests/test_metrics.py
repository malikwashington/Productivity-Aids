from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from finkit import metrics

BUNDLED = metrics.load()


def tagged(**extra):
    return dict({"kind": "duration", "unit": "USD", "rule": "first", "candidates": ["us-gaap:A"]}, **extra)


class BundledDefinitions(unittest.TestCase):
    def test_the_bundled_file_loads_and_validates(self):
        self.assertEqual(len(BUNDLED), 18)
        self.assertEqual(metrics.tagged(BUNDLED) | {
            "ebitda", "ebitda_margin", "free_cash_flow", "operating_margin", "revenue_growth"}, set(BUNDLED))

    def test_no_tag_answers_two_metrics(self):
        owners = {}
        for name, definition in BUNDLED.items():
            tags = list(definition.get("candidates", []))
            for part in definition.get("parts", []):
                tags.extend(part["candidates"])
            for tag in tags:
                self.assertEqual(owners.setdefault(tag, name), name, tag)

    def test_known_definitions_are_as_curated(self):
        self.assertEqual(BUNDLED["revenue"]["candidates"][0], "us-gaap:Revenues")
        self.assertTrue(BUNDLED["operating_income"]["statement_required"])
        self.assertEqual(BUNDLED["depreciation_amortization"]["rule"], "largest")
        self.assertEqual(BUNDLED["ebitda"]["fallback"]["when_missing"], "operating_income")

    def test_load_reads_another_path(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "m.json"
            path.write_text(json.dumps({"x": tagged()}), encoding="utf-8")
            self.assertEqual(metrics.load(path), {"x": tagged()})


class Validation(unittest.TestCase):
    def assert_refused(self, definitions, message):
        with self.assertRaisesRegex(ValueError, message):
            metrics.validate(definitions)

    def test_a_tag_in_two_metrics_is_refused(self):
        self.assert_refused({"a": tagged(), "b": tagged()}, "duplicate candidate 'us-gaap:A'")

    def test_a_part_tag_owned_by_another_metric_is_refused(self):
        parts = [{"candidates": ["us-gaap:A"]}, {"candidates": ["us-gaap:C"]}]
        self.assert_refused({"a": tagged(), "b": tagged(candidates=["us-gaap:B"], parts=parts)}, "duplicate candidate")

    def test_a_calculated_input_must_be_a_tagged_metric(self):
        self.assert_refused({"a": tagged(), "c": {"kind": "calculated", "unit": "USD", "rule": "sum",
                                                  "plus": ["a", "missing"]}}, "input 'missing'")
        self.assert_refused({"a": tagged(), "c": {"kind": "calculated", "unit": "USD", "rule": "sum", "plus": ["a"]},
                             "d": {"kind": "calculated", "unit": "USD", "rule": "sum", "plus": ["c"]}}, "input 'c'")

    def test_shape_errors(self):
        cases = [
            ([], "JSON object"),
            ({"a": {"kind": "duration"}}, "missing unit"),
            ({"a": tagged(kind="flow")}, "invalid kind"),
            ({"a": tagged(rule="sum")}, "invalid rule"),
            ({"a": tagged(candidates=[])}, "nonempty list"),
            ({"a": tagged(positive="yes")}, "positive must be a boolean"),
            ({"a": tagged(label={"accept": [], "reject": []})}, "label.accept must be a non-empty list"),
            ({"a": tagged(label={"accept": ["("], "reject": []})}, "invalid pattern"),
            ({"a": tagged(statements=["notes"])}, "statements must be"),
            ({"a": tagged(statement_required=True)}, "statement_required needs statements"),
            ({"a": tagged(parts=[{"candidates": ["us-gaap:B"]}])}, "at least two parts"),
            ({"a": tagged(parts=[{"candidates": ["us-gaap:B"]}, {"candidates": ["us-gaap:C"], "rule": "x"}])},
             "parts must be objects"),
        ]
        for definitions, message in cases:
            with self.subTest(message=message):
                self.assert_refused(definitions, message)

    def test_calculated_shape_errors(self):
        base = {"kind": "calculated", "unit": "ratio"}
        cases = [
            (dict(base, rule="ratio", plus=["a"]), "needs an over input"),
            (dict(base, rule="ratio", plus=["a"], over=["a"]), "places must be a whole number"),
            (dict(base, rule="ratio", plus=["a"], over=["a"], places=True), "places must be a whole number"),
            (dict(base, rule="growth", places=2), "'of' must be a metric name"),
            (dict(base, rule="sum"), "needs a plus or minus"),
            (dict(base, rule="sum", plus=["a"], candidates=["x"]), "cannot have candidates"),
            (dict(base, rule="sum", plus=["a"], fallback={"basis": "b", "label": "l", "when_missing": "zz",
                                                         "plus": ["a"]}), "when_missing must be an input"),
            (dict(base, rule="ratio", plus=["a"], over=["a"], places=2,
                  fallback={"basis": "b", "label": "l", "when_missing": "a", "plus": ["a"]}),
             "fallback needs the inputs"),
        ]
        for definition, message in cases:
            with self.subTest(message=message):
                self.assert_refused({"a": tagged(), "c": definition}, message)

    def test_a_valid_set_is_returned_unchanged(self):
        definitions = {"a": tagged(), "c": {"kind": "calculated", "unit": "ratio", "rule": "growth", "of": "a",
                                            "places": 4}}
        self.assertIs(metrics.validate(definitions), definitions)

    def test_the_bundled_file_with_one_change_is_refused(self):
        broken = copy.deepcopy(BUNDLED)
        broken["cash"]["candidates"].append("us-gaap:Assets")
        self.assert_refused(broken, "duplicate candidate 'us-gaap:Assets'")


class Parts(unittest.TestCase):
    def test_parts_inherit_kind_unit_and_sign_and_pick_the_first_tag(self):
        parts = metrics.part_definitions(BUNDLED["depreciation_amortization"])
        self.assertEqual([part["candidates"][0] for part in parts], ["us-gaap:Depreciation", "us-gaap:AdjustmentForAmortization"])
        for part in parts:
            self.assertEqual((part["kind"], part["unit"], part["positive"], part["rule"]), ("duration", "USD", True, "first"))

    def test_a_metric_without_parts_has_none(self):
        self.assertEqual(metrics.part_definitions(BUNDLED["revenue"]), [])


def fact(tag, value, filing="f1", period_end="2025-12-31", **extra):
    return dict({"tag": tag, "value": value, "filing": filing, "period_end": period_end}, **extra)


class Refusals(unittest.TestCase):
    def test_each_cause(self):
        positive = tagged(positive=True)
        self.assertIsNone(metrics.refusal(positive, "5"))
        self.assertEqual(metrics.refusal(positive, "0"), "wrong sign")
        self.assertEqual(metrics.refusal(positive, "-5"), "wrong sign")
        self.assertIsNone(metrics.refusal(tagged(), "-5"))
        self.assertEqual(metrics.refusal(tagged(), "5", unit_ok=False), "wrong unit")
        self.assertEqual(metrics.refusal(tagged(), "5", conflict=True), "conflict")

    def test_conflict_outranks_wrong_sign_outranks_wrong_unit(self):
        self.assertEqual(metrics.refusal(tagged(positive=True), "-5", conflict=True, unit_ok=False), "conflict")
        self.assertEqual(metrics.refusal(tagged(positive=True), "-5", unit_ok=False), "wrong sign")
        self.assertEqual(metrics.strongest_refusal(["wrong unit", "wrong sign"]), "wrong sign")
        self.assertEqual(metrics.strongest_refusal(["wrong unit", "conflict", "wrong sign"]), "conflict")
        self.assertIsNone(metrics.strongest_refusal([]))


class Pick(unittest.TestCase):
    FIRST = tagged(candidates=["us-gaap:A", "us-gaap:B"])
    LARGEST = tagged(candidates=["us-gaap:A", "us-gaap:B"], rule="largest")

    def test_first_takes_the_best_ranked_tag_whatever_the_order(self):
        picks, refused = metrics.pick([fact("us-gaap:B", "9"), fact("us-gaap:A", "1")], self.FIRST)
        self.assertEqual([p["value"] for p in picks], ["1"])
        self.assertEqual(refused, [])

    def test_largest_takes_the_largest_value(self):
        picks, _ = metrics.pick([fact("us-gaap:A", "1"), fact("us-gaap:B", "9")], self.LARGEST)
        self.assertEqual([p["tag"] for p in picks], ["us-gaap:B"])

    def test_one_pick_per_filing_and_period_and_unknown_tags_are_ignored(self):
        facts = [fact("us-gaap:A", "1"), fact("us-gaap:A", "2", filing="f2"),
                 fact("us-gaap:A", "3", period_end="2024-12-31"), fact("us-gaap:Z", "4")]
        picks, _ = metrics.pick(facts, self.FIRST)
        self.assertEqual(sorted(p["value"] for p in picks), ["1", "2", "3"])

    def test_a_tie_keeps_the_earlier_fact(self):
        picks, _ = metrics.pick([fact("us-gaap:A", "1", id=1), fact("us-gaap:A", "1", id=2)], self.FIRST)
        self.assertEqual([p["id"] for p in picks], [1])

    def test_refused_facts_are_listed_with_their_cause(self):
        definition = tagged(positive=True)
        picks, refused = metrics.pick([fact("us-gaap:A", "-1")], definition)
        self.assertEqual((picks, [r["cause"] for r in refused]), ([], ["wrong sign"]))

    def test_a_failed_label_falls_through_to_the_next_tag_under_first(self):
        definition = dict(self.FIRST, label={"accept": ["x"], "reject": []})
        verdicts = {"us-gaap:A": {"ok": False, "cause": "label mismatch", "label": "Other"},
                    "us-gaap:B": {"ok": True, "cause": None, "label": "Revenue"}}
        picks, refused = metrics.pick([fact("us-gaap:A", "1"), fact("us-gaap:B", "2")], definition,
                                      lambda f: verdicts[f["tag"]])
        self.assertEqual([p["tag"] for p in picks], ["us-gaap:B"])
        self.assertEqual([(r["tag"], r["cause"], r["label"]) for r in refused], [("us-gaap:A", "label mismatch", "Other")])

    def test_under_largest_only_the_largest_is_label_checked(self):
        definition = dict(self.LARGEST, label={"accept": ["x"], "reject": []})
        checked = []

        def check(f):
            checked.append(f["tag"])
            return {"ok": False, "cause": "not in statement", "label": "Segment"}

        picks, refused = metrics.pick([fact("us-gaap:A", "1"), fact("us-gaap:B", "9")], definition, check)
        self.assertEqual((picks, checked), ([], ["us-gaap:B"]))
        self.assertEqual(refused[0]["cause"], "not in statement")

    def test_the_label_check_is_skipped_without_a_label_rule(self):
        picks, _ = metrics.pick([fact("us-gaap:A", "1")], self.FIRST, lambda f: self.fail("checked"))
        self.assertEqual(len(picks), 1)


class Restatements(unittest.TestCase):
    def test_a_later_filing_with_another_value_is_a_restatement(self):
        picks = [fact("us-gaap:A", "100", filing="10-K 2024"),
                 fact("us-gaap:A", "100.0", filing="10-K 2025"),
                 fact("us-gaap:A", "96", filing="10-K 2026"),
                 fact("us-gaap:A", "50", filing="10-K 2025", period_end="2025-12-31x")]
        found = metrics.restatements(picks)
        self.assertEqual(found["2025-12-31"]["original"]["filing"], "10-K 2024")
        self.assertEqual([p["filing"] for p in found["2025-12-31"]["restated_in"]], ["10-K 2026"])
        self.assertEqual(found["2025-12-31x"]["restated_in"], [])


if __name__ == "__main__":
    unittest.main()
