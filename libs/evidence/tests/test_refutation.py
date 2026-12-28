import unittest

import _libpath  # noqa: F401
from ground_rules.errors import DuplicateName, InputError, LoneString
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS
from evidence.refutation import (
    DEFAULTED,
    FALLS,
    REFUTED,
    STANDS,
    SURVIVED,
    Claim,
    adjudicate,
    adjudicate_all,
    not_refuted,
    refuted,
    unable,
    validate_claim,
)

HOLDS = Claim(id="c-1", statement="the bound is enforced", default=FALLS)
GENEROUS = Claim(id="c-2", statement="the bound is enforced", default=STANDS)


class Outcomes(unittest.TestCase):
    def test_a_successful_refutation_makes_the_claim_fall(self):
        ruling = adjudicate(HOLDS, refute=lambda c: refuted("the bound is never read"))
        self.assertEqual((ruling.verdict, ruling.basis), (FALLS, REFUTED))

    def test_a_failed_refutation_lets_the_claim_stand(self):
        ruling = adjudicate(HOLDS, refute=lambda c: not_refuted("every path reads it"))
        self.assertEqual((ruling.verdict, ruling.basis), (STANDS, SURVIVED))
        self.assertTrue(ruling.tested)


class TheDefaultIsDeclaredNotChosen(unittest.TestCase):
    def test_an_impossible_refutation_falls_back_to_the_declared_default(self):
        ruling = adjudicate(HOLDS, refute=lambda c: unable("the evidence is unreachable"))
        self.assertEqual((ruling.verdict, ruling.basis), (FALLS, DEFAULTED))
        self.assertIn("unreachable", ruling.reason)

    def test_the_same_situation_with_the_other_default_stands(self):
        ruling = adjudicate(GENEROUS, refute=lambda c: unable("no evidence"))
        self.assertEqual((ruling.verdict, ruling.basis), (STANDS, DEFAULTED))

    def test_a_defaulted_ruling_can_never_be_read_as_a_tested_one(self):
        # The defining property: a claim that stood because nothing could test it
        # is distinguishable from one that survived an attempt.
        defaulted = adjudicate(GENEROUS, refute=lambda c: unable("no evidence"))
        survived = adjudicate(GENEROUS, refute=lambda c: not_refuted("checked"))
        self.assertEqual(defaulted.verdict, survived.verdict)
        self.assertFalse(defaulted.tested)
        self.assertTrue(survived.tested)

    def test_an_undeclared_default_is_an_error(self):
        with self.assertRaises(ValueError) as caught:
            validate_claim(Claim("c-3", "x", default="probably"))
        self.assertIn("not a default", str(caught.exception))

    def test_a_claim_without_an_id_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_claim(Claim("", "x", default=FALLS))


class ACrashedRefuterProvedNothing(unittest.TestCase):
    def test_an_exception_becomes_unable_not_not_refuted(self):
        def boom(claim):
            raise RuntimeError("socket closed")

        ruling = adjudicate(HOLDS, refute=boom)
        self.assertEqual(ruling.basis, DEFAULTED)
        self.assertIn("RuntimeError", ruling.reason)
        self.assertIn("socket closed", ruling.reason)

    def test_a_refuter_returning_the_wrong_type_is_unable(self):
        ruling = adjudicate(HOLDS, refute=lambda c: True)
        self.assertEqual(ruling.basis, DEFAULTED)
        self.assertIn("not a refutation", ruling.reason)


class TheClaimReachesTheRefuter(unittest.TestCase):
    def test_the_refuter_is_handed_the_whole_claim(self):
        seen = []

        def record(claim):
            seen.append(claim.statement)
            return not_refuted("fine")

        adjudicate(HOLDS, refute=record)
        self.assertEqual(seen, ["the bound is enforced"])


class Batch(unittest.TestCase):
    def test_untested_claims_are_counted_separately_from_passing_ones(self):
        claims = [
            Claim("a", "x", default=STANDS),
            Claim("b", "y", default=STANDS),
            Claim("c", "z", default=FALLS),
        ]
        outcomes = {
            "a": not_refuted("checked"),
            "b": unable("no evidence"),
            "c": refuted("disproved"),
        }
        rulings, summary = adjudicate_all(claims, refute=lambda c: outcomes[c.id])
        self.assertEqual(summary.total, 3)
        self.assertEqual(summary.stands, 2)
        self.assertEqual(summary.falls, 1)
        self.assertEqual(summary.defaulted, 1)
        self.assertFalse(summary.fully_tested)
        self.assertEqual(len(rulings), 3)

    def test_a_fully_tested_batch_says_so(self):
        claims = [Claim("a", "x", default=FALLS)]
        _, summary = adjudicate_all(claims, refute=lambda c: not_refuted("checked"))
        self.assertTrue(summary.fully_tested)

    def test_an_empty_batch_is_not_fully_tested(self):
        _, summary = adjudicate_all([], refute=lambda c: not_refuted("x"))
        self.assertFalse(summary.fully_tested)


class Judgements(unittest.TestCase):
    def test_a_fallen_claim_fails_and_a_survivor_passes(self):
        self.assertEqual(adjudicate(HOLDS, refute=lambda c: refuted("broken")).judgement, FAIL)
        self.assertEqual(adjudicate(HOLDS, refute=lambda c: not_refuted("held")).judgement, PASS)

    def test_a_claim_that_stands_only_by_its_default_is_not_a_pass(self):
        got = adjudicate(GENEROUS, refute=lambda c: unable("no evidence"))
        self.assertEqual((got.verdict, got.basis), (STANDS, DEFAULTED))
        self.assertEqual(got.judgement, INCONCLUSIVE)

    def test_a_defaulted_fall_fails(self):
        self.assertEqual(adjudicate(HOLDS, refute=lambda c: unable("no evidence")).judgement, FAIL)

    def test_a_summary_fails_on_any_fall_and_passes_only_when_fully_tested(self):
        survive = lambda c: not_refuted("held")  # noqa: E731
        self.assertEqual(adjudicate_all([HOLDS], refute=survive)[1].judgement, PASS)
        self.assertEqual(adjudicate_all([GENEROUS], refute=lambda c: unable("x"))[1].judgement, INCONCLUSIVE)
        self.assertEqual(adjudicate_all([HOLDS], refute=lambda c: refuted("x"))[1].judgement, FAIL)
        self.assertEqual(adjudicate_all([], refute=survive)[1].judgement, INCONCLUSIVE)


class Inputs(unittest.TestCase):
    def test_a_lone_string_of_claims_is_refused(self):
        with self.assertRaises(LoneString):
            adjudicate_all("abc", refute=lambda c: not_refuted("x"))

    def test_two_claims_with_one_id_are_refused(self):
        twin = Claim(id=HOLDS.id, statement="another", default=FALLS)
        with self.assertRaises(DuplicateName):
            adjudicate_all([HOLDS, twin], refute=lambda c: not_refuted("x"))

    def test_a_value_that_is_not_a_claim_is_input_error(self):
        for item in (None, "c-1", ("c-1", "s", FALLS)):
            with self.subTest(item=item):
                with self.assertRaises(InputError):
                    adjudicate_all([item], refute=lambda c: not_refuted("x"))

    def test_a_refuter_that_is_not_callable_is_input_error(self):
        with self.assertRaises(InputError):
            adjudicate(HOLDS, refute=None)


if __name__ == "__main__":
    unittest.main()
