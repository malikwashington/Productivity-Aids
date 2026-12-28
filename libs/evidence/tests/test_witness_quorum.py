import unittest

import _libpath  # noqa: F401
from ground_rules.errors import DuplicateName, EmptyInput, InputError, LoneString
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS
from evidence.witness_quorum import (
    ARTIFACT,
    DISPUTED,
    EXIT_CODE,
    FAILURE,
    NotSettled,
    SELF_REPORTED,
    SETTLED,
    SUCCESS,
    UNKNOWN,
    UNWITNESSED,
    Witness,
    exit_code_witness,
    require_settled,
    settle,
)

SUBJECT = "sha256:abc123"


def full_set(subject=SUBJECT, outcome=SUCCESS):
    return [
        Witness(SELF_REPORTED, subject, outcome, "status file says ok"),
        Witness(EXIT_CODE, subject, outcome, "exit 0"),
        Witness(ARTIFACT, subject, outcome, "artifact names its subject"),
    ]


class ThreeIndependentKinds(unittest.TestCase):
    def test_all_three_kinds_agreeing_settles(self):
        settlement = settle(full_set(), subject=SUBJECT)
        self.assertEqual(settlement.status, SETTLED)
        self.assertEqual(settlement.kinds_present, (ARTIFACT, EXIT_CODE, SELF_REPORTED))

    def test_a_missing_kind_is_unwitnessed_not_settled(self):
        witnesses = [w for w in full_set() if w.kind != ARTIFACT]
        settlement = settle(witnesses, subject=SUBJECT)
        self.assertEqual(settlement.status, UNWITNESSED)
        self.assertIn(ARTIFACT, settlement.reason)

    def test_three_witnesses_of_one_kind_are_one_witness(self):
        # The defining property: three readings of the same status file are not a
        # quorum, and counting them as three is how a quorum gets faked.
        witnesses = [Witness(SELF_REPORTED, SUBJECT, SUCCESS, "read %d" % i) for i in range(3)]
        settlement = settle(witnesses, subject=SUBJECT)
        self.assertEqual(settlement.status, UNWITNESSED)
        self.assertEqual(settlement.kinds_present, (SELF_REPORTED,))

    def test_no_witnesses_at_all_is_unwitnessed(self):
        self.assertEqual(settle([], subject=SUBJECT).status, UNWITNESSED)

    def test_the_required_kinds_are_the_caller_s_to_name(self):
        witnesses = [Witness("probe", SUBJECT, SUCCESS), Witness("ledger", SUBJECT, SUCCESS)]
        settlement = settle(witnesses, subject=SUBJECT, required_kinds=("probe", "ledger"))
        self.assertTrue(settlement.ok)


class AgreementMustBeAboutTheSameSubject(unittest.TestCase):
    def test_a_witness_naming_another_subject_disputes(self):
        # The stale-artifact failure: the artifact proves something ran, and
        # names a previous run.
        witnesses = full_set()
        witnesses[2] = Witness(ARTIFACT, "sha256:older", SUCCESS, "from the last run")
        settlement = settle(witnesses, subject=SUBJECT)
        self.assertEqual(settlement.status, DISPUTED)
        self.assertIn("sha256:older", settlement.reason)
        self.assertIn("not agreement about this one", settlement.reason)

    def test_witnesses_agreeing_about_another_subject_entirely_still_disputes(self):
        settlement = settle(full_set("sha256:other"), subject=SUBJECT)
        self.assertEqual(settlement.status, DISPUTED)

    def test_a_settlement_without_a_subject_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            settle(full_set(), subject="")
        self.assertIn("quorum's clothes", str(caught.exception))

    def test_requiring_no_kinds_is_refused(self):
        with self.assertRaises(ValueError):
            settle(full_set(), subject=SUBJECT, required_kinds=())


class OneFailureOutranksEverything(unittest.TestCase):
    def test_a_single_failure_against_two_successes_disputes(self):
        witnesses = full_set()
        witnesses[1] = Witness(EXIT_CODE, SUBJECT, FAILURE, "exit 2")
        settlement = settle(witnesses, subject=SUBJECT)
        self.assertEqual(settlement.status, DISPUTED)
        self.assertIn("outranks any number of successes", settlement.reason)

    def test_an_unknown_outcome_is_not_a_passing_one(self):
        witnesses = full_set()
        witnesses[1] = Witness(EXIT_CODE, SUBJECT, UNKNOWN, "signalled")
        settlement = settle(witnesses, subject=SUBJECT)
        self.assertEqual(settlement.status, DISPUTED)
        self.assertIn("absent verdict", settlement.reason)

    def test_a_failure_outranks_an_unknown(self):
        witnesses = full_set()
        witnesses[0] = Witness(SELF_REPORTED, SUBJECT, UNKNOWN, "no status")
        witnesses[1] = Witness(EXIT_CODE, SUBJECT, FAILURE, "exit 2")
        self.assertIn("reports failure", settle(witnesses, subject=SUBJECT).reason)

    def test_an_unrecognised_outcome_word_disputes(self):
        witnesses = full_set()
        witnesses[0] = Witness(SELF_REPORTED, SUBJECT, "probably", "")
        settlement = settle(witnesses, subject=SUBJECT)
        self.assertEqual(settlement.status, DISPUTED)
        self.assertIn("unrecognised outcome", settlement.reason)


class ExitCodeWitness(unittest.TestCase):
    def test_zero_is_success(self):
        self.assertEqual(exit_code_witness(0, subject=SUBJECT).outcome, SUCCESS)

    def test_a_positive_code_is_a_failure(self):
        self.assertEqual(exit_code_witness(2, subject=SUBJECT).outcome, FAILURE)

    def test_a_signal_is_the_absence_of_a_verdict_not_a_failure(self):
        witness = exit_code_witness(-9, subject=SUBJECT)
        self.assertEqual(witness.outcome, UNKNOWN)
        self.assertIn("absence of a verdict", witness.detail)


class RequireSettled(unittest.TestCase):
    def test_raises_with_the_status_and_the_reason(self):
        with self.assertRaises(NotSettled) as caught:
            require_settled(full_set()[:2], subject=SUBJECT)
        self.assertIn(UNWITNESSED, str(caught.exception))
        self.assertEqual(caught.exception.result.status, UNWITNESSED)

    def test_returns_the_settlement_when_settled(self):
        self.assertTrue(require_settled(full_set(), subject=SUBJECT).ok)


class FailuresOutrankMissingKinds(unittest.TestCase):
    def test_R90_a_failure_with_a_missing_kind_is_disputed_not_unwitnessed(self):
        witnesses = [Witness(SELF_REPORTED, SUBJECT, SUCCESS), Witness(EXIT_CODE, SUBJECT, FAILURE, "exit 2")]
        settlement = settle(witnesses, subject=SUBJECT)
        self.assertEqual(settlement.status, DISPUTED)
        self.assertEqual(settlement.verdict, FAIL)
        self.assertIn("outranks", settlement.reason)

    def test_R90_a_witness_naming_another_subject_with_a_missing_kind_is_disputed(self):
        witnesses = [Witness(SELF_REPORTED, "other", SUCCESS), Witness(EXIT_CODE, SUBJECT, SUCCESS)]
        self.assertEqual(settle(witnesses, subject=SUBJECT).status, DISPUTED)

    def test_R90_a_missing_kind_with_only_successes_is_still_unwitnessed(self):
        witnesses = [Witness(SELF_REPORTED, SUBJECT, SUCCESS), Witness(EXIT_CODE, SUBJECT, SUCCESS)]
        self.assertEqual(settle(witnesses, subject=SUBJECT).status, UNWITNESSED)

    def test_R90_a_lone_failure_is_disputed(self):
        self.assertEqual(settle([Witness(EXIT_CODE, SUBJECT, FAILURE)], subject=SUBJECT).status, DISPUTED)


class InputsAndVerdicts(unittest.TestCase):
    def test_the_status_maps_to_a_verdict(self):
        self.assertEqual(settle(full_set(), subject=SUBJECT).verdict, PASS)
        self.assertEqual(settle(full_set("other"), subject=SUBJECT).verdict, FAIL)
        self.assertEqual(settle([], subject=SUBJECT).verdict, INCONCLUSIVE)

    def test_a_lone_string_of_witnesses_is_refused(self):
        with self.assertRaises(LoneString):
            settle("abc", subject=SUBJECT)

    def test_a_witness_that_is_not_a_witness_is_input_error(self):
        for item in (None, "abc", ("a", "b", "c", "d"), 5):
            with self.subTest(item=item):
                with self.assertRaises(InputError):
                    settle([item], subject=SUBJECT)

    def test_repeated_required_kinds_are_refused(self):
        with self.assertRaises(DuplicateName):
            settle(full_set(), subject=SUBJECT, required_kinds=(EXIT_CODE, EXIT_CODE))

    def test_no_required_kinds_is_empty_input(self):
        with self.assertRaises(EmptyInput):
            settle(full_set(), subject=SUBJECT, required_kinds=())

    def test_a_lone_string_of_required_kinds_is_refused(self):
        with self.assertRaises(LoneString):
            settle(full_set(), subject=SUBJECT, required_kinds="exit-code")

    def test_an_exit_code_that_is_not_a_whole_number_is_refused(self):
        for code in (float("nan"), float("inf"), True, "0", None, 1.5):
            with self.subTest(code=code):
                with self.assertRaises(InputError):
                    exit_code_witness(code, subject=SUBJECT)

    def test_a_whole_float_exit_code_is_read_as_that_integer(self):
        self.assertEqual(exit_code_witness(0.0, subject=SUBJECT).outcome, SUCCESS)
        self.assertEqual(exit_code_witness(3.0, subject=SUBJECT).outcome, FAILURE)


if __name__ == "__main__":
    unittest.main()
