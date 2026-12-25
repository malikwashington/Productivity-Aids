import unittest

from gap_register import (
    ANSWERED,
    OPEN,
    STRUCK,
    Item,
    NotOpen,
    Register,
    answer,
    audit,
    empty,
    open_item,
    restore,
    strike,
    summary,
)


def seeded(count=3):
    register = empty()
    ids = []
    for index in range(count):
        register, item_id = open_item(
            register, "gap number %d" % index, owner="data-owner"
        )
        ids.append(item_id)
    return register, ids


class IdentifiersAreNeverReused(unittest.TestCase):
    def test_identifiers_are_zero_padded_and_sequential(self):
        _, ids = seeded(3)
        self.assertEqual(ids, ["GAP-0001", "GAP-0002", "GAP-0003"])

    def test_pruning_the_newest_row_does_not_reissue_its_identifier(self):
        # The defining property: a max-plus-one scheme over the rows on disk
        # reissues GAP-0003 here.  The counter is stored separately, so it does
        # not.
        register, _ = seeded(3)
        pruned = register._replace(items=register.items[:-1])
        pruned, next_id = open_item(pruned, "a new gap", owner="data-owner")
        self.assertEqual(next_id, "GAP-0004")

    def test_restoring_with_a_counter_behind_the_rows_is_refused(self):
        register, _ = seeded(2)
        with self.assertRaises(ValueError) as caught:
            restore(1, register.items)
        self.assertIn("would be reused", str(caught.exception))

    def test_restoring_with_a_sound_counter_works(self):
        register, _ = seeded(2)
        restored = restore(register.counter, register.items)
        self.assertEqual(restored.open_ids(), ("GAP-0001", "GAP-0002"))

    def test_the_prefix_and_width_are_configurable(self):
        register = empty("Q", width=2)
        _, item_id = open_item(register, "a question", owner="reviewer")
        self.assertEqual(item_id, "Q-01")


class AnswersMatchByIdentifierOnly(unittest.TestCase):
    def test_an_answer_against_an_open_identifier_is_recorded(self):
        register, ids = seeded(2)
        register = answer(register, ids[0], "resolved by widening the scope")
        item = register.by_id(ids[0])
        self.assertEqual(item.status, ANSWERED)
        self.assertEqual(item.resolution, "resolved by widening the scope")

    def test_the_statement_text_is_never_used_to_match(self):
        register, ids = seeded(2)
        with self.assertRaises(NotOpen):
            answer(register, "gap number 0", "x")


class AnAnswerToAClosedIdWritesNothing(unittest.TestCase):
    def test_an_unknown_identifier_is_refused(self):
        register, _ = seeded(1)
        with self.assertRaises(NotOpen) as caught:
            answer(register, "GAP-9999", "something")
        self.assertIn("never issued", str(caught.exception))

    def test_an_already_answered_identifier_is_refused(self):
        register, ids = seeded(1)
        register = answer(register, ids[0], "first answer")
        with self.assertRaises(NotOpen) as caught:
            answer(register, ids[0], "second answer")
        self.assertIn("rewrites the record", str(caught.exception))

    def test_a_struck_identifier_is_refused(self):
        register, ids = seeded(1)
        register = strike(register, ids[0], "no longer sought")
        with self.assertRaises(NotOpen):
            answer(register, ids[0], "late answer")

    def test_nothing_is_written_when_an_answer_is_refused(self):
        # The defining property: partial acceptance is not offered.
        register, ids = seeded(1)
        register = answer(register, ids[0], "first answer")
        before = register
        with self.assertRaises(NotOpen):
            answer(register, ids[0], "second answer")
        self.assertEqual(register, before)
        self.assertEqual(register.by_id(ids[0]).resolution, "first answer")


class Striking(unittest.TestCase):
    def test_a_struck_row_stays_legible_with_its_reason(self):
        register, ids = seeded(1)
        register = strike(register, ids[0], "superseded by a design change")
        item = register.by_id(ids[0])
        self.assertEqual(item.status, STRUCK)
        self.assertEqual(item.struck_reason, "superseded by a design change")
        self.assertIsNone(item.resolution)

    def test_striking_without_a_reason_is_refused(self):
        register, ids = seeded(1)
        with self.assertRaises(ValueError):
            strike(register, ids[0], "  ")


class RequiredFields(unittest.TestCase):
    def test_an_item_must_name_an_owner(self):
        with self.assertRaises(ValueError) as caught:
            open_item(empty(), "something is missing", owner="")
        self.assertIn("not a gap", str(caught.exception))

    def test_an_item_must_state_what_is_missing(self):
        with self.assertRaises(ValueError):
            open_item(empty(), "   ", owner="data-owner")

    def test_an_answer_must_carry_a_resolution(self):
        register, ids = seeded(1)
        with self.assertRaises(ValueError):
            answer(register, ids[0], "")


class Audit(unittest.TestCase):
    def test_a_clean_register_has_no_defects(self):
        register, ids = seeded(2)
        register = answer(register, ids[0], "done")
        register = strike(register, ids[1], "dropped")
        self.assertEqual(audit(register), ())

    def test_a_struck_row_still_carrying_an_answer_is_flagged(self):
        register = Register(
            counter=1,
            items=(Item("GAP-0001", "x", "data-owner", STRUCK, "an answer", "a reason"),),
        )
        details = " ".join(d.detail for d in audit(register))
        self.assertIn("reads as active", details)

    def test_an_answered_row_with_no_resolution_is_flagged(self):
        register = Register(counter=1, items=(Item("GAP-0001", "x", "o", ANSWERED),))
        self.assertIn("no resolution", audit(register)[0].detail)

    def test_a_duplicate_identifier_is_flagged(self):
        item = Item("GAP-0001", "x", "o", OPEN)
        self.assertIn("more than once", audit(Register(1, (item, item)))[0].detail)

    def test_an_unknown_status_is_flagged(self):
        register = Register(counter=1, items=(Item("GAP-0001", "x", "o", "pending"),))
        self.assertIn("unknown status", audit(register)[0].detail)


class Summary(unittest.TestCase):
    def test_counts_by_status(self):
        register, ids = seeded(3)
        register = answer(register, ids[0], "done")
        register = strike(register, ids[1], "dropped")
        self.assertEqual(summary(register), {OPEN: 1, ANSWERED: 1, STRUCK: 1})


if __name__ == "__main__":
    unittest.main()
