"""Capability: build a forest from parent pointers in linear time, where a cycle is refused rather
than silently resolved.

Design problem:
    Hierarchies arrive as parent pointers, one row per node: reporting lines, category trees, account
    hierarchies, task dependencies, folder structures. Every consumer then needs the same four things
    -- the roots, each node's chain to its root, each root's subtree, and a straight answer about
    whether the data is even a forest.

    Written ad hoc, the walk is almost always quadratic (re-walking every ancestor for every node)
    and almost always wrong at the edges, which is where this data actually fails. Three of those
    edges matter, and a naive walk handles none of them:

    - **A cycle.** Two nodes each naming the other as parent, or any longer ring, has no root. A
      recursive walk runs until the stack dies; a `while` loop runs forever. Worse is the version that
      caps the depth and returns whatever it had, because that silently assigns a subtree to the
      wrong root -- and when the consumer is aggregating, the wrong root gets someone else's totals
      and nothing looks broken.
    - **A parent that is not in the data.** A chain that leaves the snapshot is not the same as a
      root, and conflating the two hides the truncation. It needs to be counted, not smoothed over.
    - **A node that is its own parent.** The common encoding for "top of the hierarchy" in exported
      data, and also what a bad join produces. It terminates a chain, but it is worth not confusing
      with a cycle of two.

    So: one pass that memoises, cycles detected as a set rather than a crash, nodes on or under a
    cycle having no root at all (None, never a guess), chains refusing to be computed through one,
    and truncated chains counted separately from real roots.

Shape:
    Forest(parent_of)            -- {node: parent or None}; built once, then queried
      .roots        frozenset    -- nodes with no parent in the data
      .cycles       frozenset    -- every node on a cycle of length 2 or more
      .root_of      dict         -- node -> its root, or None if on or under a cycle
      .children     dict         -- parent -> sorted list of direct children
      .open_chains  frozenset    -- nodes naming a parent the data does not hold
      .chain(node)  -> list      -- ancestors, nearest first, root last
      .depth(node)  -> int       -- 0 for a root
      .subtree_sizes(nodes)      -> {root: count} over the nodes given
    CycleError

Deliberately not:
    - It does not read, parse or validate rows. Hand it a mapping; extracting ids from whatever shape
      the source uses is the caller's, and this stays usable for any kind of hierarchy.
    - It does not decide what to do about a cycle, an open chain, or a lopsided forest. It reports
      them. Whether a 3% truncation rate refuses the run is policy, and a capability that picked a
      threshold here would be imposing one estate's judgement on every other.
    - It does not repair. No reparenting of orphans, no breaking of cycles at an arbitrary edge. A
      structure this wrong is a signal about the upstream source, and quietly fixing it destroys the
      signal.
    - It does not persist anything. Deriving the hierarchy from the raw rows on every read is what
      makes a bug here fixable by re-reading rather than by migrating stored chains.

Evidence:
    Failure class 1 (a silent wrong result). Drawn from a weekly reporting roll-up over an
    organisation snapshot, which recomputes every chain from raw rows each run and refuses to publish
    a week whose tree contains a loop -- because the roll-up attributes spend upward, so a wrong tree
    gives the wrong people a week's totals permanently.
"""
from __future__ import annotations

from typing import Dict, FrozenSet, Iterable, List, Mapping, Optional

__all__ = ["Forest", "CycleError"]


class CycleError(ValueError):
    """A chain was requested through a node that sits on or under a cycle.

    There is no answer to return: the node has no root. Raising is the point -- the alternative is a
    plausible-looking chain that stops wherever the walk gave up.
    """


class Forest:
    """A forest of parent pointers, with its roots, cycles and chains resolved in one pass.

    `parent_of` maps every node to its parent or to None. A parent that equals the node itself, or
    that the mapping does not contain, is treated as "no parent" -- so the node is a root -- but the
    second case is also recorded in `open_chains`, because a chain that leaves the data is not the
    same fact as a chain that ends.
    """

    def __init__(self, parent_of: Mapping[str, Optional[str]]) -> None:
        self.open_chains: FrozenSet[str] = frozenset(
            node
            for node, parent in parent_of.items()
            if parent is not None and parent != node and parent not in parent_of
        )
        #: The resolved pointers: self-parents and absent parents collapsed to None.
        self.parent_of: Dict[str, Optional[str]] = {
            node: (parent if parent is not None and parent != node and parent in parent_of else None)
            for node, parent in parent_of.items()
        }

        self.children: Dict[str, List[str]] = {}
        for node in sorted(self.parent_of):
            parent = self.parent_of[node]
            if parent is not None:
                self.children.setdefault(parent, []).append(node)

        self.cycles: FrozenSet[str] = self._find_cycles()
        self.root_of: Dict[str, Optional[str]] = self._find_roots()
        self.roots: FrozenSet[str] = frozenset(
            node for node, root in self.root_of.items() if root == node
        )

    # ------------------------------------------------------------------ construction

    def _find_cycles(self) -> FrozenSet[str]:
        """Every node on a cycle of length 2 or more, in one pass over each chain.

        `walked` records which starting node's walk first reached each node, so a chain that runs
        into previously-explored ground stops immediately. Coming back to a node that *this* walk
        already passed is the only thing that proves a cycle, and the ring is the path from that node
        onward.
        """
        walked: Dict[str, str] = {}
        looped: set = set()
        for start in self.parent_of:
            path: List[str] = []
            node: Optional[str] = start
            while node is not None and node not in walked:
                walked[node] = start
                path.append(node)
                node = self.parent_of[node]
            if node is not None and walked[node] == start:
                looped.update(path[path.index(node) :])
        return frozenset(looped)

    def _find_roots(self) -> Dict[str, Optional[str]]:
        """Each node's root, memoised; None for a node on or under a cycle."""
        root: Dict[str, Optional[str]] = {}
        for start in self.parent_of:
            path: List[str] = []
            node = start
            while node not in root and node not in self.cycles:
                parent = self.parent_of[node]
                if parent is None:
                    break
                path.append(node)
                node = parent
            found = root.get(node, None if node in self.cycles else node)
            for member in [*path, node]:
                root[member] = found
        return root

    # ------------------------------------------------------------------ queries

    def chain(self, node: str) -> List[str]:
        """The ancestors of `node`, nearest parent first and the root last. Empty for a root.

        Raises CycleError when `node` is on or under a cycle, because the walk has no end; raises
        KeyError for a node the forest does not hold.
        """
        if node not in self.parent_of:
            raise KeyError(node)
        if self.root_of[node] is None:
            raise CycleError(
                f"{node!r} sits on or under a cycle, so it has no root and no chain; "
                "the hierarchy is not a forest"
            )
        chain: List[str] = []
        parent = self.parent_of[node]
        while parent is not None:
            chain.append(parent)
            parent = self.parent_of[parent]
        return chain

    def depth(self, node: str) -> int:
        """How many parents sit above `node`; 0 for a root. Raises as chain() does."""
        return len(self.chain(node))

    def subtree_sizes(self, nodes: Optional[Iterable[str]] = None) -> Dict[str, int]:
        """How many of `nodes` fall under each root, keyed by root. Defaults to every node.

        Nodes on or under a cycle belong to no tree and are counted under no root, so the totals can
        come to less than the input -- which is the honest answer, and the number a caller needs to
        judge whether a forest is plausibly shaped (one dominant tree, or a thousand fragments
        suggesting the parent column did not load).
        """
        counted = self.parent_of if nodes is None else nodes
        sizes: Dict[str, int] = {}
        for node in counted:
            root = self.root_of.get(node)
            if root is not None:
                sizes[root] = sizes.get(root, 0) + 1
        return sizes
