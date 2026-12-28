import hashlib
import unittest

import _libpath  # noqa: F401
from ground_rules.errors import DuplicateName, InputError, Unsatisfied
from content_pins.version_lock import (
    ADDED,
    CHANGED_IN_PLACE,
    REMOVED,
    Item,
    assert_locked,
    check,
    lock_entries,
    updated,
)


def digest_of(content):
    return "sha256:" + hashlib.sha256(str(content).encode("utf-8")).hexdigest()


ITEMS = [
    Item("greeting", "1.0", "hello"),
    Item("greeting", "1.1", "hello there"),
    Item("farewell", "1.0", "bye"),
]


def locked():
    return lock_entries(ITEMS, digest_of=digest_of)


def entry(key, version):
    return Item(key, version, None).entry_id


class TheLockMakesTheVersionMeanSomething(unittest.TestCase):
    def test_entries_are_keyed_by_key_and_version(self):
        self.assertEqual(
            sorted(locked()),
            sorted([entry("farewell", "1.0"), entry("greeting", "1.0"), entry("greeting", "1.1")]),
        )

    def test_a_change_under_an_existing_version_is_an_error(self):
        # The defining property: a small correction with the version left alone
        # means every consumer pinned to that version receives different content.
        current = lock_entries(
            [Item("greeting", "1.0", "hello!"), ITEMS[1], ITEMS[2]], digest_of=digest_of
        )
        report = check(current, locked())
        self.assertFalse(report.ok)
        violation = report.of_kind(CHANGED_IN_PLACE)[0]
        self.assertEqual(violation.entry_id, entry("greeting", "1.0"))
        self.assertIn("Bump the version or revert", violation.detail)

    def test_the_violation_carries_both_digests(self):
        current = lock_entries(
            [Item("greeting", "1.0", "hello!"), ITEMS[1], ITEMS[2]], digest_of=digest_of
        )
        violation = check(current, locked()).of_kind(CHANGED_IN_PLACE)[0]
        self.assertNotEqual(violation.locked_digest, violation.current_digest)
        self.assertTrue(violation.locked_digest.startswith("sha256:"))

    def test_an_unchanged_lock_is_clean(self):
        report = check(locked(), locked())
        self.assertTrue(report.ok)
        self.assertEqual(report.unchanged, 3)


class OrdinaryChangesAreNotViolations(unittest.TestCase):
    def test_a_new_version_is_an_addition_not_an_error(self):
        # Lumping additions in with violations makes every ordinary change look
        # like one, and gets the check turned off.
        current = lock_entries(
            list(ITEMS) + [Item("greeting", "1.2", "hi")], digest_of=digest_of
        )
        report = check(current, locked())
        self.assertTrue(report.ok)
        self.assertEqual(report.of_kind(ADDED)[0].entry_id, entry("greeting", "1.2"))

    def test_a_deleted_version_is_reported_and_not_an_error(self):
        current = lock_entries(ITEMS[:2], digest_of=digest_of)
        report = check(current, locked())
        self.assertTrue(report.ok)
        self.assertEqual(report.of_kind(REMOVED)[0].entry_id, entry("farewell", "1.0"))
        self.assertIn("not a violation", report.of_kind(REMOVED)[0].detail)


class BuildingALock(unittest.TestCase):
    def test_one_identity_cannot_carry_two_contents(self):
        items = [Item("a", "1.0", "x"), Item("a", "1.0", "y")]
        with self.assertRaises(DuplicateName) as caught:
            lock_entries(items, digest_of=digest_of)
        self.assertIn("two contents", str(caught.exception))

    def test_the_same_identity_with_the_same_content_is_accepted_once(self):
        items = [Item("a", "1.0", "x"), Item("a", "1.0", "x")]
        self.assertEqual(len(lock_entries(items, digest_of=digest_of)), 1)

    def test_a_missing_key_or_version_is_refused(self):
        with self.assertRaises(InputError):
            lock_entries([Item("", "1.0", "x")], digest_of=digest_of)
        with self.assertRaises(InputError):
            lock_entries([Item("a", "", "x")], digest_of=digest_of)

    def test_the_digest_function_is_injected(self):
        seen = []
        lock_entries(
            [Item("a", "1.0", "x")], digest_of=lambda c: seen.append(c) or "d"
        )
        self.assertEqual(seen, ["x"])


class UpdatingNeverRewrites(unittest.TestCase):
    def test_a_new_entry_is_added(self):
        current = lock_entries(
            list(ITEMS) + [Item("greeting", "1.2", "hi")], digest_of=digest_of
        )
        merged = updated(current, locked())
        self.assertIn(entry("greeting", "1.2"), merged)
        self.assertEqual(len(merged), 4)

    def test_an_in_place_change_cannot_be_absorbed_by_a_refresh(self):
        # A lock that can be regenerated wholesale asserts nothing.
        current = lock_entries(
            [Item("greeting", "1.0", "hello!"), ITEMS[1], ITEMS[2]], digest_of=digest_of
        )
        with self.assertRaises(Unsatisfied) as caught:
            updated(current, locked())
        self.assertIn("bump the version or revert", str(caught.exception))

    def test_a_removed_entry_stays_in_the_lock(self):
        current = lock_entries(ITEMS[:2], digest_of=digest_of)
        merged = updated(current, locked())
        self.assertIn(entry("farewell", "1.0"), merged)

    def test_the_existing_lock_is_not_mutated(self):
        original = locked()
        snapshot = dict(original)
        updated(
            lock_entries(list(ITEMS) + [Item("c", "1.0", "z")], digest_of=digest_of),
            original,
        )
        self.assertEqual(original, snapshot)


class AssertLocked(unittest.TestCase):
    def test_raises_naming_the_entry(self):
        current = lock_entries(
            [Item("greeting", "1.0", "hello!"), ITEMS[1], ITEMS[2]], digest_of=digest_of
        )
        with self.assertRaises(Unsatisfied) as caught:
            assert_locked(current, locked())
        self.assertIn(entry("greeting", "1.0"), str(caught.exception))

    def test_an_intact_lock_does_not_raise(self):
        self.assertTrue(assert_locked(locked(), locked()).ok)


class Defects(unittest.TestCase):
    def test_b3_13_an_empty_current_against_a_lock_is_inconclusive(self):
        report = check({}, locked())
        self.assertFalse(report.ok)
        self.assertEqual(report.verdict, "inconclusive")
        self.assertEqual(len(report.of_kind(REMOVED)), 3)

    def test_r61_an_empty_current_against_an_empty_lock_is_inconclusive(self):
        report = check({}, {})
        self.assertFalse(report.ok)
        self.assertEqual(report.verdict, "inconclusive")
        with self.assertRaises(Unsatisfied):
            assert_locked({}, {})

    def test_b3_13_assert_locked_raises_for_an_empty_current(self):
        with self.assertRaises(Unsatisfied) as caught:
            assert_locked({}, locked())
        self.assertEqual(caught.exception.verdict, "inconclusive")

    def test_b3_13_a_partial_current_is_still_a_pass(self):
        current = lock_entries(ITEMS[:2], digest_of=digest_of)
        self.assertEqual(check(current, locked()).verdict, "pass")

    def test_the_entry_id_does_not_collide_on_an_at_sign(self):
        self.assertNotEqual(entry("a@1", "2"), entry("a", "1@2"))
        items = [Item("a@1", "2", "x"), Item("a", "1@2", "y")]
        self.assertEqual(len(lock_entries(items, digest_of=digest_of)), 2)

    def test_the_default_digest_is_the_canonical_one(self):
        lock = lock_entries([Item("a", "1", {"s": {"y", "x"}})])
        self.assertEqual(lock[entry("a", "1")], lock_entries([Item("a", "1", {"s": ["x", "y"]})])[entry("a", "1")])
        self.assertTrue(next(iter(lock.values())).startswith("sha256:"))

    def test_a_changed_in_place_report_has_a_fail_verdict(self):
        current = dict(locked(), **{entry("greeting", "1.0"): "sha256:other"})
        self.assertEqual(check(current, locked()).verdict, "fail")

    def test_a_lock_that_is_not_a_mapping_of_strs_is_an_input_error(self):
        with self.assertRaises(InputError):
            check({"a": 1}, {})
        with self.assertRaises(InputError):
            check(["a"], {})

    def test_a_lone_string_of_items_is_refused(self):
        with self.assertRaises(InputError):
            lock_entries("abc", digest_of=digest_of)


if __name__ == "__main__":
    unittest.main()
