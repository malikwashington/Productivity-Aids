"""Tests for review_hash.

The defining behaviours: reformatting must NOT revoke an approval (or approvals get rubber-stamped in
bulk, which is worse than no gate), a substantive edit must revoke it, and an approval must not be
transplantable to another scope. A suite that only hashed the bytes would pass against
`sha256(json.dumps(doc))`, which is the version a formatter breaks.

    python3 -B -m unittest discover -s libs/content-pins/tests -t libs/content-pins

review_hash was merged into content_pins.approval: the review digest is `digest_of(...,
collapse_whitespace=True)` and `unchanged` is a state_of comparison, so `rh` below maps the old calls.
"""
from __future__ import annotations

import unittest

import _libpath  # noqa: F401
from content_pins import approval as _approval


class rh:
    """review_hash's two calls over the merged approval module."""

    @staticmethod
    def review_digest(content, *, scope, drop=()):
        return _approval.digest_of(content, scope=scope, drop=drop, collapse_whitespace=True)

    @staticmethod
    def unchanged(digest, content, *, scope, drop=()):
        state = _approval.state_of(_approval.Mark(digest), content, scope=scope, drop=drop,
                                   collapse_whitespace=True)
        return state.state == _approval.APPROVED


CONTRACT = {
    "name": "orders",
    "description": "All confirmed orders.",
    "columns": [{"name": "id", "type": "string"}, {"name": "total", "type": "decimal"}],
}


class TestCosmeticChangesDoNotRevoke(unittest.TestCase):
    def setUp(self):
        self.approved = rh.review_digest(CONTRACT, scope="prod")

    def test_reordered_keys_keep_the_approval(self):
        """The defining behaviour: a formatter must not revoke forty approvals at once."""
        reordered = {
            "columns": CONTRACT["columns"],
            "description": CONTRACT["description"],
            "name": CONTRACT["name"],
        }
        self.assertTrue(rh.unchanged(self.approved, reordered, scope="prod"))

    def test_reflowed_whitespace_keeps_the_approval(self):
        reflowed = dict(CONTRACT, description="  All   confirmed\n  orders.  ")
        self.assertTrue(rh.unchanged(self.approved, reflowed, scope="prod"))

    def test_a_dropped_cosmetic_key_keeps_the_approval(self):
        annotated = dict(CONTRACT, last_edited_by="someone")
        self.assertTrue(
            rh.unchanged(
                rh.review_digest(CONTRACT, scope="prod", drop=["last_edited_by"]),
                annotated,
                scope="prod",
                drop=["last_edited_by"],
            )
        )

    def test_a_dropped_key_is_removed_at_every_depth(self):
        nested = {
            "a": {"keep": 1, "note": "x"},
            "b": [{"keep": 2, "note": "y"}],
        }
        clean = {"a": {"keep": 1}, "b": [{"keep": 2}]}
        self.assertEqual(
            rh.review_digest(nested, scope="s", drop=["note"]), rh.review_digest(clean, scope="s")
        )


class TestSubstantiveChangesRevoke(unittest.TestCase):
    def setUp(self):
        self.approved = rh.review_digest(CONTRACT, scope="prod")

    def test_a_changed_type_revokes(self):
        changed = {
            **CONTRACT,
            "columns": [{"name": "id", "type": "int"}, {"name": "total", "type": "decimal"}],
        }
        self.assertFalse(rh.unchanged(self.approved, changed, scope="prod"))

    def test_a_removed_column_revokes(self):
        changed = dict(CONTRACT, columns=[{"name": "id", "type": "string"}])
        self.assertFalse(rh.unchanged(self.approved, changed, scope="prod"))

    def test_a_reordered_list_revokes(self):
        """Column, step and precedence order is part of the meaning even when key order is not."""
        changed = dict(CONTRACT, columns=list(reversed(CONTRACT["columns"])))
        self.assertFalse(rh.unchanged(self.approved, changed, scope="prod"))

    def test_a_reworded_description_revokes(self):
        """Collapsing whitespace is not the same as ignoring the text."""
        changed = dict(CONTRACT, description="All orders, confirmed or not.")
        self.assertFalse(rh.unchanged(self.approved, changed, scope="prod"))

    def test_a_declared_but_blank_value_differs_from_an_absent_one(self):
        blank = dict(CONTRACT, owner="")
        self.assertNotEqual(
            rh.review_digest(blank, scope="prod"), rh.review_digest(CONTRACT, scope="prod")
        )

    def test_a_key_not_in_drop_still_counts(self):
        annotated = dict(CONTRACT, last_edited_by="someone")
        self.assertFalse(rh.unchanged(self.approved, annotated, scope="prod"))


class TestScopeIsBound(unittest.TestCase):
    def test_an_approval_cannot_be_transplanted_to_another_scope(self):
        """The defining behaviour: a dev sign-off must not satisfy the production gate."""
        approved_for_dev = rh.review_digest(CONTRACT, scope="dev")
        self.assertFalse(rh.unchanged(approved_for_dev, CONTRACT, scope="prod"))

    def test_the_same_content_and_scope_matches(self):
        self.assertTrue(
            rh.unchanged(rh.review_digest(CONTRACT, scope="prod"), CONTRACT, scope="prod")
        )

    def test_a_composite_scope_works(self):
        scope = ("prod", "tenant-a")
        self.assertTrue(rh.unchanged(rh.review_digest(CONTRACT, scope=scope), CONTRACT, scope=scope))
        self.assertFalse(
            rh.unchanged(rh.review_digest(CONTRACT, scope=scope), CONTRACT, scope=("prod", "tenant-b"))
        )

    def test_an_empty_scope_is_refused(self):
        """An unscoped approval is the transplantable kind, so the choice must be explicit."""
        for empty in (None, "", (), [], {}):
            with self.assertRaises(ValueError):
                rh.review_digest(CONTRACT, scope=empty)

    def test_global_is_an_acceptable_explicit_scope(self):
        self.assertTrue(
            rh.unchanged(rh.review_digest(CONTRACT, scope="global"), CONTRACT, scope="global")
        )


class TestNoApproval(unittest.TestCase):
    def test_an_empty_digest_is_not_a_match(self):
        """'Never approved' and 'approved then changed' both mean the gate is unsatisfied."""
        for empty in ("", "   ", None):
            self.assertFalse(rh.unchanged(empty, CONTRACT, scope="prod"))

    def test_a_whitespace_padded_digest_still_matches(self):
        digest = rh.review_digest(CONTRACT, scope="prod")
        self.assertTrue(rh.unchanged(f"  {digest}\n", CONTRACT, scope="prod"))


class TestCanonicalForm(unittest.TestCase):
    def test_mapping_keys_are_sorted(self):
        self.assertEqual(rh.review_digest({"b": 1, "a": 2}, scope="s"), rh.review_digest({"a": 2, "b": 1}, scope="s"))

    def test_list_order_is_preserved(self):
        self.assertNotEqual(rh.review_digest([3, 1, 2], scope="s"), rh.review_digest([1, 2, 3], scope="s"))

    def test_strings_are_whitespace_normalised(self):
        self.assertEqual(rh.review_digest("  a \n b  ", scope="s"), rh.review_digest("a b", scope="s"))

    def test_non_string_scalars_pass_through(self):
        digests = {rh.review_digest({"n": value}, scope="s") for value in (1, "1", 1.5, True, None, "", "x")}
        self.assertEqual(len(digests), 7)

    def test_int_and_float_are_unified(self):
        """b3 9: the canonical form is ground_rules.canonical, which reads an integral float as the
        int, so 1 and 1.0 digest alike. A contract that must tell them apart declares the type."""
        self.assertEqual(
            rh.review_digest({"v": 1}, scope="s"), rh.review_digest({"v": 1.0}, scope="s")
        )

    def test_the_digest_is_stable_across_runs(self):
        self.assertEqual(
            rh.review_digest(CONTRACT, scope="prod"), rh.review_digest(CONTRACT, scope="prod")
        )


if __name__ == "__main__":
    unittest.main()
