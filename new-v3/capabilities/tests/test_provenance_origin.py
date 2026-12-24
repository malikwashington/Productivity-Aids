"""Tests for provenance_origin.

The defining behaviours: a DEFAULT is not a claim, and an ABSENT value never wins a comparison against
one that was actually recorded. The second is the dangerous one — absent authority read as highest
authority turns "no restriction recorded" into "no restriction".

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import provenance_origin as po  # noqa: E402

S = po.Sourced


class TestADefaultIsNotAClaim(unittest.TestCase):
    def test_a_default_does_not_read_as_a_claim(self):
        """The defining behaviour: a consumer can decline to act on a fallback."""
        self.assertFalse(S("public", po.DEFAULT).is_claim)

    def test_an_inference_is_a_claim(self):
        self.assertTrue(S("public", po.INFERRED).is_claim)

    def test_a_declaration_and_an_attestation_are_claims(self):
        self.assertTrue(S("public", po.DECLARED).is_claim)
        self.assertTrue(S("public", po.ATTESTED).is_claim)

    def test_an_absence_is_not_a_claim(self):
        self.assertFalse(S(None, po.ABSENT).is_claim)

    def test_require_rejects_a_default(self):
        with self.assertRaises(ValueError) as caught:
            po.resolve([S("public", po.DEFAULT)], require=po.DECLARED)
        self.assertIn("must not be read as a claim", str(caught.exception))

    def test_require_accepts_a_higher_authority(self):
        got = po.resolve([S("secret", po.ATTESTED)], require=po.DECLARED)
        self.assertEqual(got.value, "secret")

    def test_without_require_a_default_may_win(self):
        self.assertEqual(po.resolve([S("public", po.DEFAULT)]).value, "public")


class TestAbsenceIsLowest(unittest.TestCase):
    def test_absent_never_beats_a_recorded_value(self):
        """The defining behaviour: 'no restriction recorded' must not become 'no restriction'."""
        got = po.most_authoritative([S(None, po.ABSENT), S("restricted", po.DEFAULT)])
        self.assertEqual(got.value, "restricted")

    def test_an_empty_candidate_list_is_absent_not_an_error(self):
        got = po.most_authoritative([])
        self.assertEqual(got.origin, po.ABSENT)
        self.assertFalse(got.is_claim)

    def test_absent_is_first_in_the_ordering(self):
        self.assertEqual(po.ORIGINS[0], po.ABSENT)

    def test_at_least_orders_correctly(self):
        self.assertTrue(S("x", po.ATTESTED).at_least(po.DECLARED))
        self.assertFalse(S("x", po.DEFAULT).at_least(po.INFERRED))
        self.assertTrue(S("x", po.DECLARED).at_least(po.DECLARED))


class TestPrecedence(unittest.TestCase):
    def test_the_highest_authority_wins(self):
        candidates = [
            S("from-default", po.DEFAULT),
            S("from-upstream", po.ATTESTED, by="registry"),
            S("from-rule", po.INFERRED),
        ]
        self.assertEqual(po.most_authoritative(candidates).value, "from-upstream")

    def test_a_lower_authority_does_not_win_by_being_last(self):
        """Rather than by whichever assignment happened last."""
        candidates = [S("attested", po.ATTESTED), S("default", po.DEFAULT)]
        self.assertEqual(po.most_authoritative(candidates).value, "attested")

    def test_an_unknown_origin_is_refused(self):
        with self.assertRaises(ValueError):
            po.most_authoritative([S("x", "guessed")])


class TestConflict(unittest.TestCase):
    def test_equal_authority_disagreement_raises(self):
        """Two owners of one fact, each correct from where it sits."""
        with self.assertRaises(po.Conflict) as caught:
            po.most_authoritative(
                [S("public", po.ATTESTED, by="registry"), S("secret", po.ATTESTED, by="catalog")]
            )
        self.assertEqual(caught.exception.origin, po.ATTESTED)
        self.assertEqual(sorted(caught.exception.by), ["catalog", "registry"])

    def test_the_sources_are_named_so_it_is_actionable(self):
        with self.assertRaises(po.Conflict) as caught:
            po.most_authoritative(
                [S("a", po.DECLARED, by="form"), S("b", po.DECLARED, by="api")]
            )
        self.assertIn("api", str(caught.exception))
        self.assertIn("form", str(caught.exception))

    def test_equal_authority_agreement_is_not_a_conflict(self):
        got = po.most_authoritative(
            [S("same", po.ATTESTED, by="a"), S("same", po.ATTESTED, by="b")]
        )
        self.assertEqual(got.value, "same")

    def test_a_lower_authority_disagreeing_is_not_a_conflict(self):
        got = po.most_authoritative([S("wins", po.ATTESTED), S("loses", po.DECLARED)])
        self.assertEqual(got.value, "wins")

    def test_unhashable_values_still_compare(self):
        with self.assertRaises(po.Conflict):
            po.most_authoritative(
                [S({"a": 1}, po.ATTESTED, by="x"), S({"a": 2}, po.ATTESTED, by="y")]
            )

    def test_equal_unhashable_values_agree(self):
        got = po.most_authoritative(
            [S({"a": 1}, po.ATTESTED, by="x"), S({"a": 1}, po.ATTESTED, by="y")]
        )
        self.assertEqual(got.value, {"a": 1})


class TestDescribe(unittest.TestCase):
    def test_it_names_the_origin_and_the_source(self):
        self.assertEqual(S("public", po.ATTESTED, by="registry").describe(),
                         "'public' (attested by registry)")

    def test_it_omits_an_empty_source(self):
        self.assertEqual(S("public", po.DEFAULT).describe(), "'public' (default)")


if __name__ == "__main__":
    unittest.main()
