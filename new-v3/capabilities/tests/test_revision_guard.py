"""Tests for revision_guard.

The defining behaviours: a stale write is refused (the lost update, prevented), a conflict is
distinguishable from a missing document, and two concurrent creations cannot both succeed. The
scenario test models two editors and fails against last-write-wins, which is the default behaviour of
every unguarded read-modify-write.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import revision_guard as rg  # noqa: E402


class FakeStore:
    """The smallest store that implements the guard correctly."""

    def __init__(self):
        self.revision = None
        self.value = None

    def read(self):
        return rg.Guarded(revision=self.revision or rg.NO_REVISION, value=self.value)

    def write(self, value, expected):
        rg.check(self.revision, expected)
        self.revision = rg.next_revision(expected)
        self.value = value
        return self.revision


class TestLostUpdateIsPrevented(unittest.TestCase):
    def test_two_editors_cannot_silently_overwrite_each_other(self):
        """The defining behaviour. Against last-write-wins, Ann's edit vanishes with no error."""
        store = FakeStore()
        store.write("original", rg.NO_REVISION)

        ann = store.read()
        bob = store.read()

        store.write("ann's edit", ann.revision)

        with self.assertRaises(rg.Conflict) as caught:
            store.write("bob's edit", bob.revision)

        self.assertEqual(store.value, "ann's edit", "Ann's change must survive")
        self.assertEqual(caught.exception.expected, 1)
        self.assertEqual(caught.exception.actual, 2)

    def test_bob_succeeds_after_re_reading(self):
        store = FakeStore()
        store.write("original", rg.NO_REVISION)
        ann = store.read()
        store.write("ann's edit", ann.revision)

        bob = store.read()
        store.write("bob's edit", bob.revision)
        self.assertEqual(store.value, "bob's edit")

    def test_a_stale_revision_is_refused_however_old(self):
        with self.assertRaises(rg.Conflict):
            rg.check(current=9, expected=3)

    def test_a_current_revision_is_allowed(self):
        self.assertIsNone(rg.check(current=3, expected=3))

    def test_the_conflict_reports_both_revisions(self):
        """A client that can see the gap can often resolve it without a human."""
        try:
            rg.check(current=5, expected=3)
        except rg.Conflict as exc:
            self.assertEqual((exc.expected, exc.actual), (3, 5))
            self.assertIn("re-read", str(exc))
        else:  # pragma: no cover
            self.fail("no conflict raised")


class TestConflictIsNotMissing(unittest.TestCase):
    def test_a_write_against_a_deleted_document_raises_missing(self):
        """The defining behaviour: reloading will not help, so it must not look retryable."""
        with self.assertRaises(rg.Missing):
            rg.check(current=None, expected=4)

    def test_missing_is_not_a_conflict(self):
        with self.assertRaises(rg.Missing) as caught:
            rg.check(current=None, expected=4)
        self.assertNotIsInstance(caught.exception, rg.Conflict)

    def test_conflict_is_not_missing(self):
        with self.assertRaises(rg.Conflict) as caught:
            rg.check(current=5, expected=4)
        self.assertNotIsInstance(caught.exception, rg.Missing)


class TestCreation(unittest.TestCase):
    def test_a_creation_is_a_write_at_revision_zero(self):
        self.assertIsNone(rg.check(current=None, expected=rg.NO_REVISION))
        self.assertEqual(rg.next_revision(rg.NO_REVISION), 1)

    def test_two_concurrent_creations_cannot_both_succeed(self):
        """The same bug wearing a different name."""
        store = FakeStore()
        store.write("first", rg.NO_REVISION)
        with self.assertRaises(rg.Conflict):
            store.write("second", rg.NO_REVISION)
        self.assertEqual(store.value, "first")

    def test_creating_over_an_existing_document_is_a_conflict_not_missing(self):
        with self.assertRaises(rg.Conflict):
            rg.check(current=1, expected=rg.NO_REVISION)


class TestRevisionSequence(unittest.TestCase):
    def test_revisions_are_gapless_and_monotonic(self):
        store = FakeStore()
        revisions = [store.write(f"v{i}", i) for i in range(5)]
        self.assertEqual(revisions, [1, 2, 3, 4, 5])

    def test_next_revision_is_one_past_the_base(self):
        self.assertEqual(rg.next_revision(7), 8)

    def test_a_negative_revision_is_refused(self):
        """Usually an uninitialised field rather than an intent."""
        with self.assertRaises(ValueError):
            rg.check(current=1, expected=-1)
        with self.assertRaises(ValueError):
            rg.next_revision(-1)


class TestGuardedValue(unittest.TestCase):
    def test_a_read_carries_the_revision_with_the_value(self):
        store = FakeStore()
        store.write("x", rg.NO_REVISION)
        got = store.read()
        self.assertEqual((got.revision, got.value), (1, "x"))

    def test_an_absent_document_reads_as_no_revision(self):
        self.assertEqual(FakeStore().read().revision, rg.NO_REVISION)


if __name__ == "__main__":
    unittest.main()
