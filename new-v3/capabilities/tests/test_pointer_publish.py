import unittest

from pointer_publish import (
    COMPLETE,
    INCOMPLETE,
    UNEXPECTED_MEMBER,
    BackwardsPointer,
    Pointer,
    advance,
    plan_publish,
    publish,
    retained_prefixes,
    verify_complete,
)

MEMBERS = ["part-0.json", "part-1.json"]


def prefix_for(revision):
    return "sets/%s" % revision


def planned(revision="rev-2", order_key=2):
    return plan_publish(revision, MEMBERS, prefix_for=prefix_for, order_key=order_key)


class RevisionAddressedPrefix(unittest.TestCase):
    def test_each_revision_writes_under_its_own_prefix(self):
        # A publish never writes over the set a consumer is currently reading.
        self.assertEqual(planned("rev-2").prefix, "sets/rev-2")
        self.assertNotEqual(planned("rev-2").prefix, planned("rev-3", 3).prefix)

    def test_the_member_paths_are_derived_from_the_prefix(self):
        self.assertEqual(
            planned().paths(), ("sets/rev-2/part-0.json", "sets/rev-2/part-1.json")
        )

    def test_a_publish_with_no_members_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            plan_publish("rev-2", [], prefix_for=prefix_for, order_key=2)
        self.assertIn("empty set", str(caught.exception))

    def test_a_repeated_member_is_refused(self):
        with self.assertRaises(ValueError):
            plan_publish("rev-2", ["a", "a"], prefix_for=prefix_for, order_key=2)

    def test_an_unnamed_revision_is_refused(self):
        with self.assertRaises(ValueError):
            plan_publish("", MEMBERS, prefix_for=prefix_for, order_key=2)

    def test_an_empty_prefix_is_refused(self):
        with self.assertRaises(ValueError):
            plan_publish("rev-2", MEMBERS, prefix_for=lambda r: "", order_key=2)


class CompletenessBeforeThePointer(unittest.TestCase):
    def test_a_complete_set_verifies(self):
        report = verify_complete(planned(), present=planned().paths())
        self.assertEqual(report.status, COMPLETE)

    def test_a_missing_member_is_incomplete(self):
        report = verify_complete(planned(), present=["sets/rev-2/part-0.json"])
        self.assertEqual(report.status, INCOMPLETE)
        self.assertEqual(report.missing, ("sets/rev-2/part-1.json",))

    def test_a_leftover_from_a_previous_attempt_is_reported(self):
        present = list(planned().paths()) + ["sets/rev-2/part-9.json"]
        report = verify_complete(planned(), present=present)
        self.assertEqual(report.status, UNEXPECTED_MEMBER)
        self.assertEqual(report.unexpected, ("sets/rev-2/part-9.json",))


class ThePointerNeverGoesBackwards(unittest.TestCase):
    def test_a_newer_revision_advances_the_pointer(self):
        current = Pointer("rev-1", "sets/rev-1", 1)
        self.assertEqual(advance(current, planned("rev-2", 2)).revision, "rev-2")

    def test_an_older_publish_finishing_last_is_refused(self):
        # The defining property: both publishes succeeded, and without an
        # ordering key nothing about the overwrite is an error.
        current = Pointer("rev-3", "sets/rev-3", 3)
        with self.assertRaises(BackwardsPointer) as caught:
            advance(current, planned("rev-2", 2))
        message = str(caught.exception)
        self.assertIn("rev-2", message)
        self.assertIn("rev-3", message)

    def test_two_publishes_claiming_the_same_position_are_refused(self):
        current = Pointer("rev-a", "sets/rev-a", 5)
        with self.assertRaises(BackwardsPointer) as caught:
            advance(current, planned("rev-b", 5))
        self.assertIn("cannot be ordered", str(caught.exception))

    def test_republishing_the_same_revision_at_the_same_position_is_allowed(self):
        current = Pointer("rev-2", "sets/rev-2", 2)
        self.assertEqual(advance(current, planned("rev-2", 2)).revision, "rev-2")

    def test_the_first_publish_has_no_predecessor_to_compare(self):
        self.assertEqual(advance(None, planned()).prefix, "sets/rev-2")


class ARefusalIsObservable(unittest.TestCase):
    def test_an_incomplete_publish_returns_a_refusal_rather_than_raising(self):
        # A refused publish nobody can see is indistinguishable from one that
        # never started.
        pointer, refusal = publish(None, planned(), present=["sets/rev-2/part-0.json"])
        self.assertIsNone(pointer)
        self.assertEqual(refusal.revision, "rev-2")
        self.assertIn("missing 1 member(s)", refusal.reason)

    def test_a_backwards_publish_returns_a_refusal(self):
        current = Pointer("rev-3", "sets/rev-3", 3)
        pointer, refusal = publish(current, planned("rev-2", 2), present=planned("rev-2", 2).paths())
        self.assertIsNone(pointer)
        self.assertIn("rev-3", refusal.reason)

    def test_a_good_publish_returns_a_pointer_and_no_refusal(self):
        pointer, refusal = publish(None, planned(), present=planned().paths())
        self.assertIsNone(refusal)
        self.assertEqual(pointer.revision, "rev-2")

    def test_an_unexpected_member_is_named_in_the_refusal(self):
        present = list(planned().paths()) + ["sets/rev-2/stray.json"]
        _, refusal = publish(None, planned(), present=present)
        self.assertIn("stray.json", refusal.reason)


class PreviousSetsAreRetained(unittest.TestCase):
    def test_the_two_newest_prefixes_are_retained_by_default(self):
        history = [
            Pointer("rev-1", "sets/rev-1", 1),
            Pointer("rev-3", "sets/rev-3", 3),
            Pointer("rev-2", "sets/rev-2", 2),
        ]
        self.assertEqual(retained_prefixes(history), ("sets/rev-3", "sets/rev-2"))

    def test_keeping_fewer_than_two_is_refused(self):
        # A publish that deletes the previous set cannot be rolled back.
        with self.assertRaises(ValueError) as caught:
            retained_prefixes([], keep=1)
        self.assertIn("roll back to", str(caught.exception))

    def test_a_longer_retention_is_allowed(self):
        history = [Pointer("r%d" % n, "sets/r%d" % n, n) for n in range(1, 6)]
        self.assertEqual(len(retained_prefixes(history, keep=4)), 4)


class NothingIsWritten(unittest.TestCase):
    def test_the_capability_performs_no_io(self):
        # Every function takes the observed state and returns a decision; there
        # is no writer, copier or deleter in the signature set.
        pointer, refusal = publish(None, planned(), present=planned().paths())
        self.assertIsNotNone(pointer)
        self.assertIsNone(refusal)


if __name__ == "__main__":
    unittest.main()
