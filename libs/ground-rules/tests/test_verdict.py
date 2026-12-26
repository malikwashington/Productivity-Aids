"""ground_rules.verdict: one closed vocabulary, worst wins, and nothing defaults to PASS."""
import unittest

import _libpath  # noqa: F401
from ground_rules import verdict as v
from ground_rules.errors import InputError, LoneString


class TestWorst(unittest.TestCase):
    def test_worst_empty_is_inconclusive(self):
        """Nothing judged is not a pass."""
        self.assertEqual(v.worst([]), v.INCONCLUSIVE)

    def test_worst_unknown_raises(self):
        for bad in (["ok"], [v.PASS, "PASS"], [None], [1]):
            with self.subTest(bad=bad), self.assertRaises(InputError):
                v.worst(bad)

    def test_worst_refuses_a_lone_string(self):
        with self.assertRaises(LoneString):
            v.worst("pass")

    def test_fail_outranks_unreadable(self):
        """A verdict that has proven a failure reports the failure."""
        self.assertEqual(v.worst([v.UNREADABLE, v.FAIL, v.PASS]), v.FAIL)
        self.assertEqual(v.worst([v.PASS, v.UNREADABLE, v.INCONCLUSIVE]), v.UNREADABLE)
        self.assertEqual(v.worst([v.PASS, v.INCONCLUSIVE]), v.INCONCLUSIVE)
        self.assertEqual(v.worst(iter([v.PASS, v.PASS])), v.PASS)

    def test_vocabulary_is_in_ascending_severity(self):
        self.assertEqual(v.VERDICTS, ("pass", "inconclusive", "unreadable", "fail"))


class TestFromCounts(unittest.TestCase):
    def test_from_counts_zero_checked_is_inconclusive(self):
        self.assertEqual(v.from_counts(checked=0, failed=0), v.INCONCLUSIVE)

    def test_from_counts_orders_fail_then_unreadable(self):
        self.assertEqual(v.from_counts(checked=3, failed=1, unreadable=1), v.FAIL)
        self.assertEqual(v.from_counts(checked=3, failed=0, unreadable=1), v.UNREADABLE)
        self.assertEqual(v.from_counts(checked=3, failed=0), v.PASS)
        self.assertEqual(v.from_counts(checked=0, failed=0, unreadable=2), v.UNREADABLE)

    def test_from_counts_refuses_non_counts(self):
        for bad in (dict(checked=float("nan"), failed=0), dict(checked=1, failed=-1),
                    dict(checked=True, failed=0), dict(checked=1, failed="0"), dict(checked=1.0, failed=0)):
            with self.subTest(bad=bad), self.assertRaises(InputError):
                v.from_counts(**bad)


class TestExitCode(unittest.TestCase):
    def test_exit_code_only_pass_is_zero(self):
        self.assertEqual(v.exit_code(v.PASS), 0)
        for other in (v.INCONCLUSIVE, v.UNREADABLE, v.FAIL):
            self.assertEqual(v.exit_code(other), 1)
        with self.assertRaises(InputError):
            v.exit_code("ok")


class TestVocabularyChecks(unittest.TestCase):
    def test_check_vocabulary_unmapped_state_raises(self):
        with self.assertRaises(InputError) as caught:
            v.check_vocabulary({"fresh": v.PASS}, states=["fresh", "stale"])
        self.assertIn("stale", str(caught.exception))

    def test_check_vocabulary_value_outside_verdicts_raises(self):
        with self.assertRaises(InputError):
            v.check_vocabulary({"fresh": "ok"}, states=["fresh"])

    def test_check_vocabulary_accepts_a_closed_mapping(self):
        v.check_vocabulary({"fresh": v.PASS, "stale-ok": v.PASS, "stale": v.FAIL}, states=("fresh", "stale"))

    def test_check_vocabulary_refuses_a_non_mapping_and_no_states(self):
        with self.assertRaises(InputError):
            v.check_vocabulary([("fresh", v.PASS)], states=["fresh"])
        with self.assertRaises(InputError):
            v.check_vocabulary({"fresh": v.PASS}, states=[])

    def test_check_permissive(self):
        v.check_permissive(frozenset({"allow"}), actions=["allow", "deny"])
        with self.assertRaises(InputError):
            v.check_permissive({"allow", "proceed"}, actions=["allow", "deny"])
        with self.assertRaises(LoneString):
            v.check_permissive("allow", actions=["allow", "deny"])
        with self.assertRaises(InputError):
            v.check_permissive(["allow"], actions=["allow", "deny"])


if __name__ == "__main__":
    unittest.main()
