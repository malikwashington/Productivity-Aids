import unittest

from translation_ledger import (
    DROPPED,
    GUESSED,
    MAPPED,
    UNMAPPED,
    as_record,
    blockers,
    coverage,
    new,
    record,
    require_emittable,
)


def seeded():
    ledger = new("suite-a", "translator-2.1")
    ledger = record(ledger, "elem-1", target="target-1")
    ledger = record(ledger, "elem-2", target="target-2")
    return ledger


class FatesAreDistinguished(unittest.TestCase):
    def test_a_target_alone_is_a_mapping(self):
        ledger = record(new("s", "v"), "e", target="t")
        self.assertEqual(ledger.of_kind(MAPPED)[0].target, "t")

    def test_a_target_with_a_score_is_a_guess(self):
        ledger = record(new("s", "v"), "e", target="t", score=0.82, via="key-7")
        guess = ledger.of_kind(GUESSED)[0]
        self.assertEqual((guess.score, guess.via), (0.82, "key-7"))

    def test_a_reason_alone_is_a_drop(self):
        ledger = record(new("s", "v"), "e", reason="unsupported construct")
        self.assertEqual(ledger.of_kind(DROPPED)[0].reason, "unsupported construct")

    def test_neither_is_unmapped(self):
        self.assertEqual(len(record(new("s", "v"), "e").of_kind(UNMAPPED)), 1)

    def test_a_guess_must_record_what_it_matched_against(self):
        # A score with no matched key cannot be reviewed.
        with self.assertRaises(ValueError) as caught:
            record(new("s", "v"), "e", target="t", score=0.82)
        self.assertIn("cannot be reviewed", str(caught.exception))

    def test_a_score_outside_zero_to_one_is_refused(self):
        with self.assertRaises(ValueError):
            record(new("s", "v"), "e", target="t", score=1.4, via="k")

    def test_a_drop_with_a_blank_reason_is_refused(self):
        with self.assertRaises(ValueError):
            record(new("s", "v"), "e", reason="   ")

    def test_an_element_cannot_have_two_fates(self):
        with self.assertRaises(ValueError):
            record(record(new("s", "v"), "e", target="t"), "e", reason="x")


class RefuseToEmit(unittest.TestCase):
    def test_a_complete_translation_emits(self):
        require_emittable(seeded())

    def test_an_unmapped_element_blocks(self):
        ledger = record(seeded(), "elem-3")
        with self.assertRaises(ValueError) as caught:
            require_emittable(ledger)
        self.assertIn("unmapped: elem-3", str(caught.exception))

    def test_a_dropped_element_blocks_with_its_reason(self):
        ledger = record(seeded(), "elem-3", reason="no equivalent construct")
        self.assertIn("no equivalent construct", blockers(ledger)[0])

    def test_a_guess_blocks_until_signed_off(self):
        # The defining property: a fuzzy match is a proposal, not a translation,
        # and folding it into the mappings makes the output look complete.
        ledger = record(seeded(), "elem-3", target="target-3", score=0.82, via="key-7")
        self.assertIn("needs sign-off", blockers(ledger)[0])
        self.assertEqual(blockers(ledger, signed_off=("elem-3",)), ())

    def test_a_sign_off_does_not_clear_a_drop(self):
        # The drop still blocks, and the misdirected sign-off is reported too --
        # a sign-off list cannot authorise emitting something non-equivalent.
        ledger = record(seeded(), "elem-3", reason="no equivalent")
        found = blockers(ledger, signed_off=("elem-3",))
        self.assertEqual(len(found), 2)
        self.assertTrue(any(item.startswith("dropped: elem-3") for item in found))
        self.assertTrue(any("clears nothing" in item for item in found))

    def test_a_sign_off_does_not_clear_an_unmapped_element(self):
        ledger = record(seeded(), "elem-3")
        found = blockers(ledger, signed_off=("elem-3",))
        self.assertTrue(any(item.startswith("unmapped: elem-3") for item in found))

    def test_a_sign_off_for_an_element_with_no_proposal_is_itself_reported(self):
        self.assertIn("clears nothing", blockers(seeded(), signed_off=("elem-9",))[0])

    def test_the_failure_message_carries_the_ledger_summary(self):
        ledger = record(seeded(), "elem-3")
        with self.assertRaises(ValueError) as caught:
            require_emittable(ledger)
        self.assertIn("translator-2.1", str(caught.exception))


class LedgerIdentity(unittest.TestCase):
    def test_both_the_source_and_the_tool_version_are_required(self):
        with self.assertRaises(ValueError):
            new("", "v")
        with self.assertRaises(ValueError) as caught:
            new("s", "")
        self.assertIn("two different artifacts", str(caught.exception))

    def test_the_summary_counts_every_category(self):
        ledger = record(seeded(), "elem-3", reason="no equivalent")
        line = ledger.describe()
        self.assertIn("2 mapped", line)
        self.assertIn("1 dropped", line)


class Coverage(unittest.TestCase):
    def test_a_guess_is_not_counted_as_coverage(self):
        # Counting a proposal as coverage is the arithmetic that makes a partial
        # translation look complete.
        ledger = record(seeded(), "elem-3", target="target-3", score=0.9, via="k")
        self.assertAlmostEqual(coverage(ledger), 2 / 3)

    def test_an_empty_ledger_has_no_coverage_rather_than_zero(self):
        self.assertIsNone(coverage(new("s", "v")))

    def test_a_fully_mapped_ledger_is_complete(self):
        self.assertEqual(coverage(seeded()), 1.0)


class EvidenceRecord(unittest.TestCase):
    def test_every_category_is_present_even_when_empty(self):
        document = as_record(seeded())
        for key in (MAPPED, GUESSED, DROPPED, UNMAPPED):
            self.assertIn(key, document)
        self.assertEqual(document[DROPPED], {})

    def test_the_source_and_version_travel_with_the_record(self):
        document = as_record(seeded())
        self.assertEqual(document["source_id"], "suite-a")
        self.assertEqual(document["tool_version"], "translator-2.1")
        self.assertEqual(document["total"], 2)


if __name__ == "__main__":
    unittest.main()
