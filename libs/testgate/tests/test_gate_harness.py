import unittest

import _libpath  # noqa: F401
from ground_rules.errors import InputError, Unsatisfied
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS
from testgate.gate_harness import (
    BAD_EXIT_CODE,
    CRASHED,
    WRONG_DECISION,
    Case,
    Report,
    prove_suite_can_fail,
    run_cases,
    sweep_garbage,
)

CASES = [
    Case("benign", {"command": "report"}, "allow"),
    Case("write", {"command": "load"}, "ask"),
    Case("destroy", {"command": "drop"}, "deny"),
]

REAL = {"report": (0, "allow"), "load": (0, "ask"), "drop": (2, "deny")}


def real_gate(record, gate_path, config_path):
    return REAL[record["command"]]


def broken_gate(record, gate_path, config_path):
    return (0, "allow")


def dispatching(record, gate_path, config_path):
    if gate_path == "/opt/broken-gate":
        return broken_gate(record, gate_path, config_path)
    return real_gate(record, gate_path, config_path)


class DrivingTheGate(unittest.TestCase):
    def test_a_correct_gate_passes_every_case(self):
        report = run_cases(CASES, invoke=real_gate)
        self.assertTrue(report.ok)
        self.assertEqual(report.ran, 3)

    def test_a_wrong_decision_is_reported_with_both_verdicts(self):
        report = run_cases(CASES, invoke=broken_gate)
        failure = report.failures[0]
        self.assertEqual(failure.kind, WRONG_DECISION)
        self.assertIn("expected 'ask'", " ".join(f.detail for f in report.failures))

    def test_a_crash_is_not_a_decision(self):
        def crashing(record, gate_path, config_path):
            raise RuntimeError("gate blew up")

        report = run_cases(CASES, invoke=crashing)
        self.assertEqual(report.failures[0].kind, CRASHED)
        self.assertIn("not a decision", report.failures[0].detail)

    def test_an_empty_case_set_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            run_cases([], invoke=real_gate)
        self.assertIn("proves nothing", str(caught.exception))


class TheGatePathIsOverridable(unittest.TestCase):
    def test_the_gate_path_reaches_the_invoker(self):
        # Overriding only the configuration is the usual halfway house: the same
        # binary reads it either way.
        seen = []

        def recording(record, gate_path, config_path):
            seen.append((gate_path, config_path))
            return real_gate(record, gate_path, config_path)

        run_cases(CASES, invoke=recording, gate_path="/opt/gate", config_path="/etc/g.json")
        self.assertEqual(seen[0], ("/opt/gate", "/etc/g.json"))

    def test_the_gate_path_is_reported_with_the_result(self):
        report = run_cases(CASES, invoke=real_gate, gate_path="/opt/gate")
        self.assertIn("/opt/gate", report.describe())

    def test_the_suite_can_be_shown_to_fail_against_a_broken_copy(self):
        # A suite that passes against any implementation is indistinguishable
        # from one that tests nothing.
        prove_suite_can_fail(
            CASES, invoke=dispatching, broken_gate_path="/opt/broken-gate"
        )

    def test_a_suite_that_passes_against_the_broken_copy_is_rejected(self):
        with self.assertRaises(Unsatisfied) as caught:
            prove_suite_can_fail(
                CASES, invoke=real_gate, broken_gate_path="/opt/broken-gate"
            )
        self.assertIn("does not distinguish", str(caught.exception))

    def test_a_broken_gate_path_is_required_for_the_proof(self):
        with self.assertRaises(ValueError):
            prove_suite_can_fail(CASES, invoke=real_gate, broken_gate_path="")


class GarbageSweep(unittest.TestCase):
    def test_exit_codes_inside_the_vocabulary_pass(self):
        def tolerant(sample, gate_path, config_path):
            return (2, "deny")

        report = sweep_garbage(["", "{", None], invoke=tolerant)
        self.assertTrue(report.ok)

    def test_an_exit_code_outside_the_vocabulary_is_reported(self):
        def odd(sample, gate_path, config_path):
            return (1, "")

        report = sweep_garbage(["{"], invoke=odd)
        self.assertEqual(report.failures[0].kind, BAD_EXIT_CODE)
        self.assertIn("[0, 2]", report.failures[0].detail)

    def test_a_crash_on_malformed_input_is_reported(self):
        def crashing(sample, gate_path, config_path):
            raise ValueError("cannot parse")

        report = sweep_garbage(["{"], invoke=crashing)
        self.assertEqual(report.failures[0].kind, CRASHED)
        self.assertIn("no decision", report.failures[0].detail)

    def test_the_permitted_codes_are_configurable(self):
        def odd(sample, gate_path, config_path):
            return (1, "")

        self.assertTrue(sweep_garbage(["{"], invoke=odd, permitted_codes=(1,)).ok)

    def test_an_empty_sample_set_is_refused(self):
        with self.assertRaises(ValueError):
            sweep_garbage([], invoke=real_gate)

    def test_no_permitted_codes_is_refused(self):
        with self.assertRaises(ValueError):
            sweep_garbage(["{"], invoke=real_gate, permitted_codes=())


class VerdictsAndInputs(unittest.TestCase):
    def test_the_report_verdict_comes_from_its_counts(self):
        self.assertEqual(run_cases(CASES, invoke=real_gate).verdict, PASS)
        self.assertEqual(run_cases(CASES, invoke=broken_gate).verdict, FAIL)
        self.assertEqual(Report((), 0, None).verdict, INCONCLUSIVE)
        self.assertFalse(Report((), 0, None).ok)

    def test_a_suite_that_passes_the_broken_copy_is_unsatisfied_with_the_report(self):
        with self.assertRaises(Unsatisfied) as caught:
            prove_suite_can_fail(CASES, invoke=real_gate, broken_gate_path="/opt/broken-gate")
        self.assertEqual(caught.exception.verdict, FAIL)
        self.assertTrue(caught.exception.result.ok)

    def test_bad_input_is_an_input_error_and_nothing_else(self):
        for bad in ([], (), "benign", None, {"a": 1}, [("benign", {}, "allow")], [CASES[0], "x"]):
            with self.subTest(cases=bad):
                with self.assertRaises(InputError):
                    run_cases(bad, invoke=real_gate)
        for bad in ([], "{", None, {"a": 1}):
            with self.subTest(samples=bad):
                with self.assertRaises(InputError):
                    sweep_garbage(bad, invoke=real_gate)
        with self.assertRaises(InputError):
            run_cases(CASES, invoke=None)
        with self.assertRaises(InputError):
            run_cases([Case("", {}, "allow")], invoke=real_gate)

    def test_permitted_codes_are_whole_non_negative_numbers(self):
        for bad in ((-1,), (True,), ("2",), (1.5,), "02"):
            with self.subTest(codes=bad):
                with self.assertRaises(InputError):
                    sweep_garbage(["{"], invoke=real_gate, permitted_codes=bad)

    def test_an_invoker_that_returns_the_wrong_shape_is_a_crash_not_a_decision(self):
        report = run_cases(CASES, invoke=lambda record, gate_path, config_path: "allow")
        self.assertEqual({f.kind for f in report.failures}, {CRASHED})


if __name__ == "__main__":
    unittest.main()
