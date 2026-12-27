"""column_actions.resolve: one override, else strictest parent rule, a missing rule counting as drop."""
import unittest

import _libpath  # noqa: F401
from column_actions import resolve
from column_actions.actions import ActionError


class TestResolve(unittest.TestCase):
    def test_missing_rule_beats_keep(self):
        r = resolve.resolve({"internal": {"action": "keep"}, "financial": None}, destination="release")
        self.assertEqual((r.action["action"], r.source, r.gaps), ("drop", "fail_closed:financial", ("financial",)))

    def test_strictest_parent_wins(self):
        r = resolve.resolve({"a": {"action": "mask"}, "b": {"action": "hmac"}}, destination="dev_copy")
        self.assertEqual(r.action["action"], "hmac")
        self.assertEqual((r.source, r.gaps), ("class:b", ()))

    def test_detected_redact_loses_to_generalize(self):
        r = resolve.resolve({"a": {"action": "redact", "scope": "detected"}, "b": {"action": "generalize", "how": "year"}},
                            destination="release")
        self.assertEqual(r.source, "class:b")

    def test_tied_masks_with_different_params_escalate_to_redact(self):
        # R38: keep_last and keep_domain share a rank; class-name order must not pick which one leaks
        for names in (("card", "email"), ("email", "card")):
            parents = {names[0]: {"action": "mask", "keep_last": 4}, names[1]: {"action": "mask", "keep_domain": True}}
            with self.subTest(names=names):
                r = resolve.resolve(parents, destination="release")
                self.assertEqual(r.action, {"action": "redact"})
                self.assertEqual(r.source, "tie:card,email")
                self.assertEqual(r.gaps, ())

    def test_tied_generalize_year_and_month_escalate_to_redact(self):
        r = resolve.resolve({"a": {"action": "generalize", "how": "month"}, "b": {"action": "generalize", "how": "year"}},
                            destination="release")
        self.assertEqual((r.action, r.source), ({"action": "redact"}, "tie:a,b"))

    def test_identical_tied_actions_merge(self):
        r = resolve.resolve({"a": {"action": "mask", "keep_last": 4}, "b": {"action": "mask", "keep_last": 4}},
                            destination="release")
        self.assertEqual((r.action, r.source), ({"action": "mask", "keep_last": 4}, "class:a"))

    def test_a_stricter_parent_still_beats_a_tie(self):
        r = resolve.resolve({"a": {"action": "mask", "keep_last": 4}, "b": {"action": "mask", "keep_domain": True},
                             "c": {"action": "null"}}, destination="release")
        self.assertEqual((r.action, r.source), ({"action": "null"}, "class:c"))

    def test_override_for_destination_wins(self):
        overrides = [resolve.Override("release", {"action": "keep"}, "public figure", {"by": "dpo", "ticket": "PRIV-7"}),
                     resolve.Override("dev_copy", {"action": "null"}, "other destination", {"by": "x"})]
        r = resolve.resolve({"financial": {"action": "drop"}}, destination="release", overrides=overrides)
        self.assertEqual((r.action, r.source, r.gaps), ({"action": "keep"}, "override:dpo", ()))

    def test_two_overrides_for_one_destination_raise(self):
        overrides = [resolve.Override("release", {"action": "keep"}, "a", {"by": "dpo"}),
                     resolve.Override("release", {"action": "mask"}, "b", {"by": "cto"})]
        with self.assertRaisesRegex(ActionError, "2 overrides for destination release"):
            resolve.resolve({"financial": {"action": "drop"}}, destination="release", overrides=overrides)

    def test_override_without_a_decider_raises(self):
        with self.assertRaisesRegex(ActionError, "decision.by"):
            resolve.resolve({}, destination="release",
                            overrides=[resolve.Override("release", {"action": "keep"}, "a", {})])

    def test_bad_parent_rule_raises(self):
        with self.assertRaisesRegex(ActionError, "class pii, destination release: unknown action 'tokenize'"):
            resolve.resolve({"pii": {"action": "tokenize"}}, destination="release")

    def test_no_parents_is_unclassified_keep(self):
        r = resolve.resolve({}, destination="release")
        self.assertEqual((r.action, r.source, r.gaps), ({"action": "keep"}, "unclassified", ()))

    def test_no_parents_takes_the_unclassified_rule(self):
        r = resolve.resolve({}, destination="release", unclassified="drop")
        self.assertEqual((r.action, r.source, r.gaps), ({"action": "drop"}, "unclassified", ()))
        r = resolve.resolve({}, destination="release", unclassified={"action": "mask", "keep_last": 2})
        self.assertEqual((r.action, r.source), ({"action": "mask", "keep_last": 2}, "unclassified"))
        r = resolve.resolve({}, destination="release", unclassified=None)
        self.assertEqual((r.action, r.source), ({"action": "keep"}, "unclassified"))

    def test_unclassified_rule_is_normalised(self):
        with self.assertRaisesRegex(ActionError, "unclassified"):
            resolve.resolve({}, destination="release", unclassified={"action": "shred"})

    def test_unclassified_rule_does_not_touch_classes_or_overrides(self):
        r = resolve.resolve({"a": {"action": "keep"}}, destination="release", unclassified="drop")
        self.assertEqual((r.action, r.source), ({"action": "keep"}, "class:a"))
        r = resolve.resolve({"a": None}, destination="release", unclassified="keep")
        self.assertEqual((r.action["action"], r.gaps), ("drop", ("a",)))
        o = resolve.Override("release", {"action": "keep"}, "reviewed", {"by": "dpo"})
        r = resolve.resolve({}, destination="release", overrides=[o], unclassified="drop")
        self.assertEqual((r.action, r.source), ({"action": "keep"}, "override:dpo"))

    def test_explain(self):
        r = resolve.resolve({"internal": {"action": "keep"}, "financial": None, "health": None}, destination="release")
        self.assertEqual(resolve.explain(r, column="salary"),
                         "salary: drop from fail_closed:financial; gaps: financial, health")
        r = resolve.resolve({"a": {"action": "redact", "scope": "detected"}}, destination="release")
        self.assertEqual(resolve.explain(r, column="notes"), "notes: redact:detected from class:a")


if __name__ == "__main__":
    unittest.main()
