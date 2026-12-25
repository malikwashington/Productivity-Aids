"""Capability: build a graph from what a registry declares and what the tree actually contains, and
report the two gaps between them.

Design problem:
    Estates describe themselves twice. A registry declares what exists -- an apps registry, a service
    catalog, a module index, a docs table of contents -- and the tree contains what was actually
    built. Nobody reconciles the two, because each looks complete from inside: the registry lists
    everything, the tree builds cleanly, and the gap only shows up when somebody follows a link.

    Two gaps, and they are different findings with different owners:

    - **Declared but absent.** The registry names a thing that was never built, or that was removed
      without the registry being updated. Anything navigating by the registry hits it and gets
      nothing -- and because the registry is usually the *authoritative* list, the natural reading is
      "the tool is broken", not "the entry is stale". This is the coverage gap, and it belongs to
      whoever owns the plan.
    - **Referenced but unresolvable.** A built thing links to a target that does not exist -- a moved
      file, a renamed key, a typo in a cross-reference. This is the integrity gap, and it belongs to
      whoever owns the content.

    Keeping them apart matters because conflating them produces one undifferentiated list of
    "problems" that nobody can action, and because the fixes are opposite: one is resolved by
    building or de-registering, the other by correcting a link.

    Two structural rules make the crawl worth doing at all. Discover by shape, never by name -- a
    crawler with a hardcoded list of apps is a second registry that also goes stale, and the whole
    point is to stop maintaining those. And keep containment edges separate from associative ones:
    containment is the skeleton, it is a tree, and treating the two as one edge set means a cycle in
    the cross-references makes the skeleton untraversable.

Shape:
    Node(id, kind, exists)
    Edge(source, target, kind)
    CONTAINMENT / ASSOCIATIVE
    Graph(nodes, edges)
      .ghosts()            -> declared but never built
      .dangling()          -> edges whose target does not resolve
      .orphans()           -> built but contained by nothing
      .reachable_from(id)  -> containment closure
      .summary()           -> counts for a status line
    build(declared, present, links, *, kinds=None) -> Graph

Deliberately not:
    - It does not read a filesystem, parse frontmatter or crawl anything. Discovery is the caller's,
      because the shape it discovers by is the part that differs; this owns the reconciliation.
    - It does not rank or triage. A ghost in a retired division and a ghost in the flagship app are
      both ghosts here, and weighing them needs context this does not have.
    - It does not fix, create, or de-register. Both gaps have two valid resolutions and picking one
      is the owner's call.
    - It does not require the graph to be acyclic. Associative links legitimately form cycles -- a
      pair of documents referencing each other is good practice -- so only the containment closure is
      walked as a tree, and it stops on a repeat rather than assuming there is none.

Evidence:
    Failure class 3 (an artifact that does not describe reality) and class 1. Drawn from a federation
    crawler that discovers a knowledge estate by shape rather than by name -- "WITHOUT hardcoding a
    single app name" -- keeps containment and associative edges apart, and surfaces ghost nodes
    ("registered-but-not-yet-built") and dangling links ("a link whose target does not resolve") as
    coverage signal that costs nothing extra to produce.
"""
from __future__ import annotations

from typing import Dict, Hashable, Iterable, List, Mapping, NamedTuple, Optional, Set, Tuple

__all__ = ["CONTAINMENT", "ASSOCIATIVE", "Node", "Edge", "Graph", "build"]

#: The skeleton: parent contains child. A tree, and the thing navigation walks.
CONTAINMENT = "containment"
#: The web: one thing references another. May form cycles, and that is fine.
ASSOCIATIVE = "associative"


class Node(NamedTuple):
    """One thing. `exists` is False for a node only a registry or a link mentions."""

    id: Hashable
    kind: str = ""
    exists: bool = True


class Edge(NamedTuple):
    source: Hashable
    target: Hashable
    kind: str = ASSOCIATIVE


class Graph(NamedTuple):
    nodes: Dict[Hashable, Node]
    edges: Tuple[Edge, ...]

    # ------------------------------------------------------------------ the two gaps

    def ghosts(self) -> List[Hashable]:
        """Declared somewhere but never built: the coverage gap. Sorted."""
        return sorted(
            (node.id for node in self.nodes.values() if not node.exists), key=repr
        )

    def dangling(self) -> List[Edge]:
        """Edges whose target does not resolve to a built node: the integrity gap.

        An edge pointing at a ghost counts: following it gets you nothing, which is the user-visible
        symptom regardless of why the target is missing. The two gaps overlap here deliberately --
        they are the same absence seen from the plan's side and from the content's side.
        """
        return sorted(
            (
                edge
                for edge in self.edges
                if edge.target not in self.nodes or not self.nodes[edge.target].exists
            ),
            key=lambda edge: (repr(edge.source), repr(edge.target)),
        )

    def orphans(self) -> List[Hashable]:
        """Built, but no containment edge reaches them: in the tree and in nobody's index.

        The mirror of a ghost. A ghost is indexed and absent; an orphan is present and unindexed, so
        nothing navigating the registry will ever show it to anyone.
        """
        contained: Set[Hashable] = {
            edge.target for edge in self.edges if edge.kind == CONTAINMENT
        }
        parents: Set[Hashable] = {
            edge.source for edge in self.edges if edge.kind == CONTAINMENT
        }
        return sorted(
            (
                node.id
                for node in self.nodes.values()
                if node.exists and node.id not in contained and node.id not in parents
            ),
            key=repr,
        )

    # ------------------------------------------------------------------ traversal

    def children(self, node_id: Hashable) -> List[Hashable]:
        """Direct containment children, sorted."""
        return sorted(
            (edge.target for edge in self.edges if edge.kind == CONTAINMENT and edge.source == node_id),
            key=repr,
        )

    def reachable_from(self, node_id: Hashable) -> List[Hashable]:
        """Every node under `node_id` by containment, excluding itself, sorted.

        Walks iteratively and stops on a repeat. Containment should be a tree, but a registry with a
        copy-paste error can make it otherwise, and a crawler that recurses on trust dies on it.
        """
        seen: Set[Hashable] = set()
        queue: List[Hashable] = [node_id]
        while queue:
            current = queue.pop()
            for child in self.children(current):
                if child not in seen:
                    seen.add(child)
                    queue.append(child)
        seen.discard(node_id)
        return sorted(seen, key=repr)

    def summary(self) -> Dict[str, int]:
        """Counts for a status line. Printing these on a clean run is what makes a clean run evidence."""
        return {
            "nodes": len(self.nodes),
            "built": sum(1 for node in self.nodes.values() if node.exists),
            "ghosts": len(self.ghosts()),
            "edges": len(self.edges),
            "dangling": len(self.dangling()),
            "orphans": len(self.orphans()),
        }


def build(
    declared: Mapping[Hashable, str],
    present: Iterable[Hashable],
    links: Iterable[Edge],
    *,
    kinds: Optional[Mapping[Hashable, str]] = None,
) -> Graph:
    """Reconcile a registry against a tree and return the graph.

    `declared` maps each registry entry to its kind. `present` is what the tree actually contains --
    discovered by shape, not by reading the registry back, or the reconciliation compares the registry
    to itself and always agrees. `links` are the edges, each tagged CONTAINMENT or ASSOCIATIVE.

    A node present but undeclared is included and `exists` is True: the tree is evidence. A node
    declared but not present gets `exists` False -- a ghost. A link target that is neither declared
    nor present is added as a ghost too, so `dangling` can name it and `nodes` stays closed over
    every id the graph mentions.
    """
    present_set = set(present)
    kind_of = dict(kinds or {})
    nodes: Dict[Hashable, Node] = {}

    for node_id, kind in declared.items():
        nodes[node_id] = Node(id=node_id, kind=kind, exists=node_id in present_set)
    for node_id in present_set:
        if node_id not in nodes:
            nodes[node_id] = Node(id=node_id, kind=kind_of.get(node_id, ""), exists=True)

    edges = tuple(links)
    for edge in edges:
        for node_id in (edge.source, edge.target):
            if node_id not in nodes:
                nodes[node_id] = Node(
                    id=node_id, kind=kind_of.get(node_id, ""), exists=node_id in present_set
                )
    return Graph(nodes=nodes, edges=edges)
