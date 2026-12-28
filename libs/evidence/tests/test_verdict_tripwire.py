import unittest

import _libpath  # noqa: F401
from ground_rules.errors import DuplicateName, InputError, LoneString
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS, UNREADABLE
from evidence.verdict_tripwire import (
    ERRORED,
    HOLE,
    TIGHTENING,
    Counter,
    Loosened,
    TooExpensive,
    assert_no_loosening,
    compare,
)

ORDER = ("allow", "ask", "deny")
CASES = ["benign", "writes", "destroys"]


def reference(case):
    return {"benign": "allow", "writes": "ask", "destroys": "deny"}[case]


class DirectionIsNamed(unittest.TestCase):
    def test_an_identical_fast_path_agrees_on_every_case(self):
        report = compare(CASES, reference=reference, candidate=reference, order=ORDER)
        self.assertTrue(report.identical)
        self.assertEqual(report.agreed, 3)

    def test_deny_becoming_allow_is_a_hole(self):
        def candidate(case):
            return "allow" if case == "destroys" else reference(case)

        report = compare(CASES, reference=reference, candidate=candidate, order=ORDER)
        self.assertEqual(len(report.holes), 1)
        self.assertEqual(report.holes[0].case, "destroys")
        self.assertIn("more permissive", report.holes[0].detail)
        self.assertFalse(report.safe)

    def test_ask_becoming_allow_is_a_hole(self):
        def candidate(case):
            return "allow" if case == "writes" else reference(case)

        self.assertEqual(compare(CASES, reference=reference, candidate=candidate, order=ORDER).holes[0].kind, HOLE)

    def test_allow_becoming_deny_is_a_tightening_not_a_hole(self):
        # The defining property: lumping a tightening in with a hole produces a
        # mismatch number that is either ignored or blocks the work.
        def candidate(case):
            return "deny" if case == "benign" else reference(case)

        report = compare(CASES, reference=reference, candidate=candidate, order=ORDER)
        self.assertEqual(len(report.tightenings), 1)
        self.assertEqual(report.tightenings[0].kind, TIGHTENING)
        self.assertEqual(report.holes, ())
        self.assertTrue(report.safe)
        self.assertFalse(report.identical)

    def test_the_verdict_pair_is_carried_on_every_disagreement(self):
        def candidate(case):
            return "allow"

        disagreement = compare(CASES, reference=reference, candidate=candidate, order=ORDER).holes[0]
        self.assertEqual(disagreement.reference_verdict, "ask")
        self.assertEqual(disagreement.candidate_verdict, "allow")


class ACrashIsNotAnAnswer(unittest.TestCase):
    def test_a_candidate_that_raises_is_its_own_class(self):
        def candidate(case):
            if case == "writes":
                raise RuntimeError("fast path blew up")
            return reference(case)

        report = compare(CASES, reference=reference, candidate=candidate, order=ORDER)
        self.assertEqual(len(report.errors), 1)
        self.assertEqual(report.errors[0].kind, ERRORED)
        self.assertIn("fast path blew up", report.errors[0].detail)
        self.assertFalse(report.safe)

    def test_a_reference_that_raises_is_also_reported(self):
        def broken(case):
            raise ValueError("no fixture")

        report = compare(["x"], reference=broken, candidate=reference, order=ORDER)
        self.assertEqual(len(report.errors), 1)


class OrderValidation(unittest.TestCase):
    def test_a_single_verdict_order_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            compare(CASES, reference=reference, candidate=reference, order=("allow",))
        self.assertIn("no disagreement has a direction", str(caught.exception))

    def test_a_repeated_verdict_in_the_order_is_refused(self):
        with self.assertRaises(ValueError):
            compare(CASES, reference=reference, candidate=reference, order=("allow", "allow"))

    def test_a_verdict_outside_the_order_is_refused(self):
        def candidate(case):
            return "maybe"

        with self.assertRaises(ValueError) as caught:
            compare(["benign"], reference=reference, candidate=candidate, order=ORDER)
        self.assertIn("has no direction", str(caught.exception))


class EveryCaseRuns(unittest.TestCase):
    def test_the_whole_corpus_is_run_through_both_gates(self):
        # No sampling: a sampled equivalence proof is not one.
        seen = []
        compare(
            CASES,
            reference=lambda c: seen.append(("ref", c)) or reference(c),
            candidate=lambda c: seen.append(("cand", c)) or reference(c),
            order=ORDER,
        )
        self.assertEqual(len(seen), 6)

    def test_an_empty_corpus_agrees_on_nothing(self):
        report = compare([], reference=reference, candidate=reference, order=ORDER)
        self.assertEqual((report.cases, report.agreed), (0, 0))


class ExpensiveOperationCounter(unittest.TestCase):
    def test_a_fast_path_can_prove_it_skipped_the_machinery(self):
        counter = Counter()
        counter.assert_at_most(0, what="interpreter spawn")

    def test_entering_the_machinery_fails_the_assertion(self):
        counter = Counter()
        counter.record()
        with self.assertRaises(TooExpensive) as caught:
            counter.assert_at_most(0, what="interpreter spawn")
        self.assertIn("exists to avoid", str(caught.exception))

    def test_a_nonzero_limit_is_respected(self):
        counter = Counter()
        counter.record()
        counter.assert_at_most(1)


class AssertNoLoosening(unittest.TestCase):
    def test_raises_on_a_hole(self):
        with self.assertRaises(Loosened) as caught:
            assert_no_loosening(
                CASES, reference=reference, candidate=lambda c: "allow", order=ORDER
            )
        self.assertIn("hole(s)", str(caught.exception))

    def test_does_not_raise_on_a_tightening(self):
        report = assert_no_loosening(
            CASES, reference=reference, candidate=lambda c: "deny", order=ORDER
        )
        self.assertEqual(len(report.tightenings), 2)


class Defects(unittest.TestCase):
    def test_b3_13_zero_cases_is_inconclusive(self):
        report = compare([], reference=reference, candidate=reference, order=ORDER)
        self.assertEqual(report.verdict, INCONCLUSIVE)
        self.assertFalse(report.safe)

    def test_b3_13_assert_no_loosening_refuses_zero_cases(self):
        with self.assertRaises(Loosened) as caught:
            assert_no_loosening([], reference=reference, candidate=reference, order=ORDER)
        self.assertEqual(caught.exception.verdict, INCONCLUSIVE)
        self.assertIn("no case compared", str(caught.exception))

    def test_guard_one_agreeing_case_is_safe_and_passes(self):
        report = compare(["benign"], reference=reference, candidate=reference, order=ORDER)
        self.assertEqual((report.verdict, report.safe, report.identical), (PASS, True, True))


class Verdicts(unittest.TestCase):
    def test_a_hole_fails_a_crash_is_unreadable_and_a_tightening_passes(self):
        hole = compare(CASES, reference=reference, candidate=lambda c: "allow", order=ORDER)
        self.assertEqual(hole.verdict, FAIL)
        tight = compare(CASES, reference=reference, candidate=lambda c: "deny", order=ORDER)
        self.assertEqual(tight.verdict, PASS)

        def crash(case):
            raise KeyError(case)
        self.assertEqual(compare(CASES, reference=reference, candidate=crash, order=ORDER).verdict, UNREADABLE)

    def test_a_hole_outranks_a_crash(self):
        def sometimes(case):
            if case == "writes":
                raise KeyError(case)
            return "allow"
        self.assertEqual(compare(CASES, reference=reference, candidate=sometimes, order=ORDER).verdict, FAIL)

    def test_a_crash_through_assert_no_loosening_is_unsatisfied_with_its_verdict(self):
        def crash(case):
            raise KeyError(case)
        with self.assertRaises(Loosened) as caught:
            assert_no_loosening(CASES, reference=reference, candidate=crash, order=ORDER)
        self.assertEqual(caught.exception.verdict, UNREADABLE)


class Inputs(unittest.TestCase):
    def test_a_lone_string_of_cases_is_refused(self):
        with self.assertRaises(LoneString):
            compare("abc", reference=reference, candidate=reference, order=ORDER)

    def test_a_lone_string_of_verdicts_is_refused(self):
        with self.assertRaises(LoneString):
            compare(CASES, reference=reference, candidate=reference, order="allow")

    def test_unhashable_verdicts_in_the_order_are_input_error(self):
        with self.assertRaises(InputError):
            compare(CASES, reference=reference, candidate=reference, order=(["allow"], ["deny"]))

    def test_an_unhashable_verdict_from_a_gate_is_input_error_not_a_type_error(self):
        with self.assertRaises(InputError):
            compare(["benign"], reference=lambda c: ["allow"], candidate=lambda c: ["deny"], order=ORDER)

    def test_a_repeated_verdict_in_the_order_is_a_duplicate_name(self):
        with self.assertRaises(DuplicateName):
            compare(CASES, reference=reference, candidate=reference, order=("allow", "allow"))

    def test_a_limit_that_is_not_a_whole_number_is_refused(self):
        for bad in (float("nan"), None, True, -1):
            with self.subTest(bad=bad):
                with self.assertRaises(InputError):
                    Counter().assert_at_most(bad)


if __name__ == "__main__":
    unittest.main()
