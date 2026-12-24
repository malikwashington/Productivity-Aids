"""Tests for parent_forest.

The defining behaviour: a cycle never resolves to a plausible-looking root, and a chain through one
raises rather than returning whatever the walk had. A suite over well-formed trees only would pass
against a capability that caps the depth and returns a wrong root -- which is the bug that silently
gives one subtree's totals to the wrong node.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import parent_forest as pf  # noqa: E402


class TestCyclesAreRefused(unittest.TestCase):
    def test_two_node_cycle_has_no_root(self):
        """The defining behaviour: None, never a guess."""
        forest = pf.Forest({"a": "b", "b": "a"})
        self.assertEqual(forest.cycles, frozenset({"a", "b"}))
        self.assertIsNone(forest.root_of["a"])
        self.assertIsNone(forest.root_of["b"])
        self.assertEqual(forest.roots, frozenset())

    def test_chain_through_a_cycle_raises(self):
        forest = pf.Forest({"a": "b", "b": "a"})
        with self.assertRaises(pf.CycleError):
            forest.chain("a")

    def test_nodes_under_a_cycle_also_have_no_root(self):
        """A node hanging off a ring inherits the ring's lack of a root."""
        forest = pf.Forest({"a": "b", "b": "a", "c": "a", "d": "c"})
        self.assertIsNone(forest.root_of["c"])
        self.assertIsNone(forest.root_of["d"])
        with self.assertRaises(pf.CycleError):
            forest.chain("d")

    def test_longer_ring_is_found_whole(self):
        forest = pf.Forest({"a": "b", "b": "c", "c": "a"})
        self.assertEqual(forest.cycles, frozenset({"a", "b", "c"}))

    def test_a_clean_tree_beside_a_cycle_still_resolves(self):
        """One bad ring must not cost the rest of the forest its roots."""
        forest = pf.Forest({"a": "b", "b": "a", "x": None, "y": "x"})
        self.assertEqual(forest.root_of["y"], "x")
        self.assertEqual(forest.chain("y"), ["x"])

    def test_self_parent_is_a_root_not_a_cycle(self):
        """The common export encoding for 'top'; it terminates, so it is not a ring."""
        forest = pf.Forest({"a": "a", "b": "a"})
        self.assertEqual(forest.cycles, frozenset())
        self.assertEqual(forest.roots, frozenset({"a"}))
        self.assertEqual(forest.root_of["b"], "a")


class TestOpenChains(unittest.TestCase):
    def test_absent_parent_is_recorded_not_smoothed_over(self):
        """A chain leaving the data is not the same fact as a chain ending."""
        forest = pf.Forest({"a": "missing", "b": None})
        self.assertEqual(forest.open_chains, frozenset({"a"}))
        self.assertEqual(forest.roots, frozenset({"a", "b"}))

    def test_a_real_root_is_not_an_open_chain(self):
        forest = pf.Forest({"a": None})
        self.assertEqual(forest.open_chains, frozenset())

    def test_self_parent_is_not_an_open_chain(self):
        forest = pf.Forest({"a": "a"})
        self.assertEqual(forest.open_chains, frozenset())


class TestChainsAndDepth(unittest.TestCase):
    def setUp(self):
        #   top -> mid -> leaf,  top -> other
        self.forest = pf.Forest(
            {"top": None, "mid": "top", "leaf": "mid", "other": "top"}
        )

    def test_chain_is_nearest_first_root_last(self):
        self.assertEqual(self.forest.chain("leaf"), ["mid", "top"])

    def test_a_root_has_an_empty_chain(self):
        self.assertEqual(self.forest.chain("top"), [])

    def test_depth_counts_parents(self):
        self.assertEqual(self.forest.depth("top"), 0)
        self.assertEqual(self.forest.depth("mid"), 1)
        self.assertEqual(self.forest.depth("leaf"), 2)

    def test_children_are_sorted(self):
        self.assertEqual(self.forest.children["top"], ["mid", "other"])
        self.assertNotIn("leaf", self.forest.children["top"])

    def test_unknown_node_raises_key_error(self):
        with self.assertRaises(KeyError):
            self.forest.chain("nobody")

    def test_every_node_resolves_to_the_one_root(self):
        self.assertEqual(
            {node: self.forest.root_of[node] for node in ("top", "mid", "leaf", "other")},
            {"top": "top", "mid": "top", "leaf": "top", "other": "top"},
        )


class TestSubtreeSizes(unittest.TestCase):
    def test_counts_fall_under_the_root(self):
        forest = pf.Forest({"t": None, "m": "t", "l": "m", "u": None})
        self.assertEqual(forest.subtree_sizes(), {"t": 3, "u": 1})

    def test_nodes_under_a_cycle_are_counted_under_no_root(self):
        """The totals coming to less than the input is the honest answer."""
        forest = pf.Forest({"a": "b", "b": "a", "t": None})
        self.assertEqual(forest.subtree_sizes(), {"t": 1})
        self.assertEqual(sum(forest.subtree_sizes().values()), 1)

    def test_a_subset_can_be_counted(self):
        forest = pf.Forest({"t": None, "m": "t", "l": "m", "u": None})
        self.assertEqual(forest.subtree_sizes(["l", "u"]), {"t": 1, "u": 1})

    def test_an_unknown_node_in_the_subset_is_ignored(self):
        forest = pf.Forest({"t": None})
        self.assertEqual(forest.subtree_sizes(["t", "nobody"]), {"t": 1})


class TestScale(unittest.TestCase):
    def test_a_deep_chain_does_not_recurse(self):
        """A recursive implementation dies here; this is the shape real hierarchies take."""
        depth = 20000
        parents = {"n0": None}
        parents.update({f"n{i}": f"n{i - 1}" for i in range(1, depth)})
        forest = pf.Forest(parents)
        self.assertEqual(forest.root_of[f"n{depth - 1}"], "n0")
        self.assertEqual(forest.depth(f"n{depth - 1}"), depth - 1)


class TestEmptyInput(unittest.TestCase):
    def test_an_empty_forest_is_not_an_error(self):
        forest = pf.Forest({})
        self.assertEqual(forest.roots, frozenset())
        self.assertEqual(forest.cycles, frozenset())
        self.assertEqual(forest.subtree_sizes(), {})


if __name__ == "__main__":
    unittest.main()
