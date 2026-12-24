"""Tests for link_graph.

The defining behaviours: a declared-but-unbuilt entry is a ghost, a link to a missing target is
dangling, and the two are reported separately because they have different owners and opposite fixes.
Plus the orphan: built, indexed by nobody, invisible to anything navigating the registry.

    python3 -m unittest discover -s new-v3/capabilities/tests -t .
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import link_graph as lg  # noqa: E402


class TestGhosts(unittest.TestCase):
    def test_declared_but_not_built_is_a_ghost(self):
        """The defining behaviour: the registry is authoritative, so this reads as 'tool broken'."""
        graph = lg.build(
            declared={"app-a": "app", "app-b": "app"}, present=["app-a"], links=[]
        )
        self.assertEqual(graph.ghosts(), ["app-b"])

    def test_a_built_entry_is_not_a_ghost(self):
        graph = lg.build(declared={"app-a": "app"}, present=["app-a"], links=[])
        self.assertEqual(graph.ghosts(), [])

    def test_present_but_undeclared_counts_as_built(self):
        """The tree is evidence; an unlisted thing exists whether the registry knows or not."""
        graph = lg.build(declared={}, present=["app-x"], links=[])
        self.assertEqual(graph.ghosts(), [])
        self.assertTrue(graph.nodes["app-x"].exists)


class TestDanglingLinks(unittest.TestCase):
    def test_a_link_to_a_missing_target_is_dangling(self):
        """The defining behaviour: the integrity gap, owned by whoever owns the content."""
        graph = lg.build(
            declared={"a": "file"},
            present=["a"],
            links=[lg.Edge("a", "gone", lg.ASSOCIATIVE)],
        )
        self.assertEqual([edge.target for edge in graph.dangling()], ["gone"])

    def test_a_link_to_a_ghost_is_also_dangling(self):
        """Following it gets you nothing, whatever the reason -- that is the user-visible symptom."""
        graph = lg.build(
            declared={"a": "file", "b": "file"},
            present=["a"],
            links=[lg.Edge("a", "b", lg.ASSOCIATIVE)],
        )
        self.assertEqual(len(graph.dangling()), 1)
        self.assertEqual(graph.ghosts(), ["b"])

    def test_a_resolving_link_is_not_dangling(self):
        graph = lg.build(
            declared={"a": "file", "b": "file"},
            present=["a", "b"],
            links=[lg.Edge("a", "b")],
        )
        self.assertEqual(graph.dangling(), [])

    def test_the_two_gaps_are_reported_separately(self):
        """Opposite fixes: build-or-deregister versus correct-the-link."""
        graph = lg.build(
            declared={"built": "file", "never_built": "file"},
            present=["built"],
            links=[lg.Edge("built", "typo")],
        )
        self.assertEqual(graph.ghosts(), ["never_built", "typo"])
        self.assertEqual([edge.target for edge in graph.dangling()], ["typo"])

    def test_dangling_edges_are_sorted_for_a_stable_report(self):
        graph = lg.build(
            declared={"a": "f"},
            present=["a"],
            links=[lg.Edge("a", "z"), lg.Edge("a", "b")],
        )
        self.assertEqual([edge.target for edge in graph.dangling()], ["b", "z"])


class TestOrphans(unittest.TestCase):
    def test_a_built_node_contained_by_nothing_is_an_orphan(self):
        """The mirror of a ghost: present and unindexed, so nothing ever shows it to anyone."""
        graph = lg.build(
            declared={"root": "dir", "child": "file"},
            present=["root", "child", "stray"],
            links=[lg.Edge("root", "child", lg.CONTAINMENT)],
        )
        self.assertEqual(graph.orphans(), ["stray"])

    def test_a_root_is_not_an_orphan(self):
        graph = lg.build(
            declared={"root": "dir", "child": "file"},
            present=["root", "child"],
            links=[lg.Edge("root", "child", lg.CONTAINMENT)],
        )
        self.assertEqual(graph.orphans(), [])

    def test_an_associative_link_does_not_rescue_an_orphan(self):
        """Being referenced is not being indexed; navigation walks containment."""
        graph = lg.build(
            declared={},
            present=["a", "stray"],
            links=[lg.Edge("a", "stray", lg.ASSOCIATIVE)],
        )
        self.assertEqual(graph.orphans(), ["a", "stray"])

    def test_a_ghost_is_not_also_an_orphan(self):
        graph = lg.build(declared={"never": "app"}, present=[], links=[])
        self.assertEqual(graph.orphans(), [])


class TestTraversal(unittest.TestCase):
    def setUp(self):
        self.graph = lg.build(
            declared={},
            present=["l1", "l2", "app", "layer", "file"],
            links=[
                lg.Edge("l1", "l2", lg.CONTAINMENT),
                lg.Edge("l2", "app", lg.CONTAINMENT),
                lg.Edge("app", "layer", lg.CONTAINMENT),
                lg.Edge("layer", "file", lg.CONTAINMENT),
                lg.Edge("file", "app", lg.ASSOCIATIVE),
            ],
        )

    def test_the_containment_closure_is_walked(self):
        self.assertEqual(self.graph.reachable_from("l1"), ["app", "file", "l2", "layer"])

    def test_associative_edges_are_not_followed(self):
        self.assertEqual(self.graph.children("file"), [])

    def test_a_leaf_reaches_nothing(self):
        self.assertEqual(self.graph.reachable_from("file"), [])

    def test_an_associative_cycle_does_not_break_the_skeleton(self):
        """A pair of documents referencing each other is good practice, not a defect."""
        graph = lg.build(
            declared={},
            present=["a", "b"],
            links=[lg.Edge("a", "b", lg.ASSOCIATIVE), lg.Edge("b", "a", lg.ASSOCIATIVE)],
        )
        self.assertEqual(graph.dangling(), [])
        self.assertEqual(graph.reachable_from("a"), [])

    def test_a_containment_cycle_terminates(self):
        """A registry with a copy-paste error can make one; a trusting crawler dies on it."""
        graph = lg.build(
            declared={},
            present=["a", "b"],
            links=[lg.Edge("a", "b", lg.CONTAINMENT), lg.Edge("b", "a", lg.CONTAINMENT)],
        )
        self.assertEqual(graph.reachable_from("a"), ["b"])


class TestSummary(unittest.TestCase):
    def test_the_summary_counts_everything_a_status_line_needs(self):
        graph = lg.build(
            declared={"built": "app", "ghost": "app"},
            present=["built", "stray"],
            links=[lg.Edge("built", "missing")],
        )
        self.assertEqual(
            graph.summary(),
            {"nodes": 4, "built": 2, "ghosts": 2, "edges": 1, "dangling": 1, "orphans": 2},
        )

    def test_a_clean_estate_summarises_cleanly(self):
        graph = lg.build(
            declared={"a": "app"}, present=["a", "b"], links=[lg.Edge("a", "b", lg.CONTAINMENT)]
        )
        self.assertEqual(graph.summary()["ghosts"], 0)
        self.assertEqual(graph.summary()["dangling"], 0)
        self.assertEqual(graph.summary()["orphans"], 0)

    def test_an_empty_estate_is_not_an_error(self):
        graph = lg.build(declared={}, present=[], links=[])
        self.assertEqual(graph.summary()["nodes"], 0)


class TestNodeClosure(unittest.TestCase):
    def test_every_id_the_graph_mentions_is_a_node(self):
        graph = lg.build(declared={}, present=["a"], links=[lg.Edge("a", "unknown")])
        self.assertIn("unknown", graph.nodes)
        self.assertFalse(graph.nodes["unknown"].exists)

    def test_kinds_are_carried(self):
        graph = lg.build(declared={"a": "app"}, present=["a"], links=[])
        self.assertEqual(graph.nodes["a"].kind, "app")


if __name__ == "__main__":
    unittest.main()
