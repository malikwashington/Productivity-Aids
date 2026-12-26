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

    def test_explain(self):
        r = resolve.resolve({"internal": {"action": "keep"}, "financial": None, "health": None}, destination="release")
        self.assertEqual(resolve.explain(r, column="salary"),
                         "salary: drop from fail_closed:financial; gaps: financial, health")
        r = resolve.resolve({"a": {"action": "redact", "scope": "detected"}}, destination="release")
        self.assertEqual(resolve.explain(r, column="notes"), "notes: redact:detected from class:a")


if __name__ == "__main__":
    unittest.main()
