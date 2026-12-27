import unittest

import _libpath  # noqa: F401
from ground_rules.errors import EmptyInput, InputError, LoneString, NonFinite
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS
from evidence.prefilter_parity import (
    LEAKING,
    NotProven,
    PROVEN,
    UNDERSAMPLED,
    assert_superset,
    check_parity,
)

ITEMS = ["a.py", "b.py", "c.md", "d.txt", "e.py", "f.cfg"]


def gate_flags_py_and_cfg(item):
    return item.endswith(".py") or item.endswith(".cfg")


def prefilter_py_only(item):
    return item.endswith(".py")


def prefilter_py_and_cfg(item):
    return item.endswith(".py") or item.endswith(".cfg")


class LeakIsFoundByRunningTheGateOnRejects(unittest.TestCase):
    def test_a_gate_positive_the_prefilter_excludes_is_a_leak(self):
        # The defining property: the gate runs on rejected items too, so the
        # finding the prefilter would have turned into a saving is visible.
        report = check_parity(ITEMS, prefilter=prefilter_py_only, gate=gate_flags_py_and_cfg)
        self.assertEqual(report.status, LEAKING)
        self.assertEqual([leak.item for leak in report.leaks], ["f.cfg"])
        self.assertIn("becomes a saving", report.leaks[0].detail)

    def test_the_report_names_how_many_positives_never_reach_the_gate(self):
        report = check_parity(ITEMS, prefilter=prefilter_py_only, gate=gate_flags_py_and_cfg)
        self.assertIn("1 of 4", report.reason)

    def test_a_true_superset_is_proven(self):
        report = check_parity(
            ITEMS, prefilter=prefilter_py_and_cfg, gate=gate_flags_py_and_cfg
        )
        self.assertTrue(report.ok)
        self.assertEqual(report.gate_positives, 4)


class OverAdmissionIsCostNotIncorrectness(unittest.TestCase):
    def test_admitting_more_than_the_gate_flags_still_proves(self):
        report = check_parity(
            ITEMS, prefilter=lambda item: True, gate=gate_flags_py_and_cfg
        )
        self.assertEqual(report.status, PROVEN)
        self.assertEqual(report.admitted, len(ITEMS))
        self.assertEqual(report.over_admitted, 2)


class SampleSizeIsPartOfTheClaim(unittest.TestCase):
    def test_a_sample_too_small_to_support_the_claim_is_not_proven(self):
        report = check_parity(
            ["a.py"],
            prefilter=prefilter_py_and_cfg,
            gate=gate_flags_py_and_cfg,
            min_sample=10,
        )
        self.assertEqual(report.status, UNDERSAMPLED)
        self.assertEqual(report.leaks, ())
        self.assertIn("10 were required", report.reason)

    def test_a_leak_outranks_an_undersized_sample(self):
        report = check_parity(
            ["f.cfg"], prefilter=prefilter_py_only, gate=gate_flags_py_and_cfg, min_sample=10
        )
        self.assertEqual(report.status, LEAKING)

    def test_the_sample_size_is_reported_with_the_verdict(self):
        report = check_parity(ITEMS, prefilter=prefilter_py_and_cfg, gate=gate_flags_py_and_cfg)
        self.assertEqual(report.sample_size, 6)
        self.assertIn("sample of 6", report.reason)

    def test_an_empty_sample_is_refused_rather_than_proven(self):
        # b2 D19: nothing was sampled, so nothing was proven; the old code answered PROVEN.
        with self.assertRaises(EmptyInput):
            check_parity([], prefilter=prefilter_py_only, gate=gate_flags_py_and_cfg)


class BothSidesAreRun(unittest.TestCase):
    def test_the_gate_sees_every_item_in_the_sample(self):
        seen = []

        def recording_gate(item):
            seen.append(item)
            return False

        check_parity(ITEMS, prefilter=prefilter_py_only, gate=recording_gate)
        self.assertEqual(seen, ITEMS)


class AssertSuperset(unittest.TestCase):
    def test_raises_on_a_leak(self):
        with self.assertRaises(NotProven) as caught:
            assert_superset(ITEMS, prefilter=prefilter_py_only, gate=gate_flags_py_and_cfg)
        self.assertIn("parity not proven", str(caught.exception))
        self.assertEqual(caught.exception.result.status, LEAKING)

    def test_raises_on_an_undersized_sample(self):
        with self.assertRaises(NotProven):
            assert_superset(
                ["a.py"],
                prefilter=prefilter_py_and_cfg,
                gate=gate_flags_py_and_cfg,
                min_sample=5,
            )

    def test_returns_the_report_when_proven(self):
        report = assert_superset(
            ITEMS, prefilter=prefilter_py_and_cfg, gate=gate_flags_py_and_cfg, min_sample=5
        )
        self.assertTrue(report.ok)


class Defects(unittest.TestCase):
    def test_b2_D19_zero_gate_positives_is_undersampled(self):
        # No positive means no leak was possible; "no leak found" is then not a proof.
        report = check_parity(ITEMS, prefilter=prefilter_py_only, gate=lambda item: False)
        self.assertEqual(report.status, UNDERSAMPLED)
        self.assertEqual(report.gate_positives, 0)
        self.assertFalse(report.ok)
        self.assertEqual(report.verdict, INCONCLUSIVE)

    def test_b2_D19_zero_positives_is_undersampled_even_with_a_minimum_met(self):
        report = check_parity(ITEMS, prefilter=lambda item: True, gate=lambda item: False, min_sample=2)
        self.assertEqual(report.status, UNDERSAMPLED)

    def test_b2_D19_one_positive_in_a_sample_with_no_minimum_proves(self):
        report = check_parity(["a.py"], prefilter=prefilter_py_only, gate=gate_flags_py_and_cfg)
        self.assertEqual((report.status, report.verdict), (PROVEN, PASS))

    def test_b2_D19_assert_superset_refuses_a_sample_with_no_positive(self):
        with self.assertRaises(NotProven) as caught:
            assert_superset(ITEMS, prefilter=prefilter_py_only, gate=lambda item: False)
        self.assertEqual(caught.exception.verdict, INCONCLUSIVE)

    def test_b2_D19_an_empty_sample_is_empty_input_even_through_assert_superset(self):
        with self.assertRaises(EmptyInput):
            assert_superset([], prefilter=prefilter_py_only, gate=gate_flags_py_and_cfg)


class Verdicts(unittest.TestCase):
    def test_a_leak_fails_and_a_proof_passes(self):
        leak = check_parity(ITEMS, prefilter=prefilter_py_only, gate=gate_flags_py_and_cfg)
        self.assertEqual(leak.verdict, FAIL)
        proof = check_parity(ITEMS, prefilter=prefilter_py_and_cfg, gate=gate_flags_py_and_cfg)
        self.assertEqual(proof.verdict, PASS)

    def test_a_lone_string_of_items_is_refused(self):
        with self.assertRaises(LoneString):
            check_parity("a.py", prefilter=prefilter_py_only, gate=gate_flags_py_and_cfg)

    def test_a_minimum_that_is_not_a_whole_number_is_refused(self):
        for bad in (float("nan"), float("inf"), True, "5", -1):
            with self.subTest(bad=bad):
                with self.assertRaises(InputError):
                    check_parity(ITEMS, prefilter=prefilter_py_only, gate=gate_flags_py_and_cfg, min_sample=bad)

    def test_a_filter_that_is_not_callable_is_input_error(self):
        with self.assertRaises(InputError):
            check_parity(ITEMS, prefilter=None, gate=gate_flags_py_and_cfg)

    def test_a_nan_minimum_is_refused_even_when_a_leak_would_be_found(self):
        with self.assertRaises(NonFinite):
            check_parity(["f.cfg"], prefilter=prefilter_py_only, gate=gate_flags_py_and_cfg,
                         min_sample=float("nan"))


if __name__ == "__main__":
    unittest.main()
