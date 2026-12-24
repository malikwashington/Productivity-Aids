"""Find cross-references whose target exists but does not reference back.

Capability
    Given a directed graph of declared references, report the edges that resolve
    but are not reciprocated, and the edges that do not resolve at all, as two
    distinct classes.

Design problem
    A set of documents, records or nodes cross-reference each other, and the only
    check anybody writes is "does the target exist".  That check passes on the
    failure that actually matters: A names B, B exists, and B does not name A.
    The link reads as a relationship in one direction and as nothing in the
    other, so whichever side you arrive from determines what you believe about
    the graph.  Walking from A you see a pair; walking from B you see an orphan.

    A dangling edge and a one-way edge need separate classes.  A dangling edge is
    a typo someone fixes in a minute.  A one-way edge means two nodes disagree
    about whether they are related, which is a content question with an owner.

Shape
    audit(edges, *, symmetric=(), directed=()) -> Report

    ``edges`` maps a node id to the relations it declares, each relation being
    ``{relation_name: (target_id, ...)}``.  ``symmetric`` names the relations
    that must be answered by the *same* relation.  ``directed`` names the pairs
    ``(forward, inverse)`` that must be answered by their stated inverse, so
    ``supersedes``/``superseded_by`` is checked without demanding that a node
    supersede the thing that superseded it.

Deliberately not
    Does not create the missing back-reference.  A back-reference is a claim
    about the other node, and writing it silently turns an open disagreement into
    a fabricated agreement.  Does not read files or follow anything over a
    network.  Does not treat a relation it was not told about as needing
    reciprocity.

Evidence
    Failure class 1 (a silent wrong result) and class 5 (asserting more than you
    know).  Observed in link graphs where existence checks were green while a
    third of the edges were visible from one side only.
"""

from __future__ import annotations

from typing import Iterable, Mapping, NamedTuple, Sequence, Tuple

DANGLING = "dangling"
ONE_WAY = "one-way"


class Defect(NamedTuple):
    kind: str
    source: str
    relation: str
    target: str
    detail: str


class Report(NamedTuple):
    defects: Tuple[Defect, ...]
    checked_edges: int

    @property
    def ok(self) -> bool:
        return not self.defects

    def of_kind(self, kind: str) -> Tuple[Defect, ...]:
        return tuple(d for d in self.defects if d.kind == kind)


def _targets(graph: Mapping[str, Mapping[str, Sequence[str]]], node: str, relation: str):
    relations = graph.get(node) or {}
    return tuple(relations.get(relation) or ())


def audit(
    edges: Mapping[str, Mapping[str, Sequence[str]]],
    *,
    symmetric: Iterable[str] = (),
    directed: Iterable[Tuple[str, str]] = (),
) -> Report:
    """Audit reciprocity over the relations the caller declared.

    Relations not named in ``symmetric`` or ``directed`` are left alone: a graph
    has one-directional relations on purpose, and demanding reciprocity of all of
    them produces noise that gets the whole check turned off.
    """
    expectations = [(name, name) for name in symmetric]
    expectations.extend((forward, inverse) for forward, inverse in directed)

    defects = []
    checked = 0

    for source in sorted(edges):
        for forward, answering in expectations:
            for target in _targets(edges, source, forward):
                checked += 1
                if target not in edges:
                    defects.append(
                        Defect(
                            DANGLING,
                            source,
                            forward,
                            target,
                            "the target is not a node in this graph",
                        )
                    )
                    continue
                if source not in _targets(edges, target, answering):
                    defects.append(
                        Defect(
                            ONE_WAY,
                            source,
                            forward,
                            target,
                            "%s exists but does not answer with %s -> %s; the two nodes "
                            "disagree about whether they are related"
                            % (target, answering, source),
                        )
                    )

    return Report(tuple(defects), checked)


def assert_reciprocal(
    edges: Mapping[str, Mapping[str, Sequence[str]]],
    *,
    symmetric: Iterable[str] = (),
    directed: Iterable[Tuple[str, str]] = (),
) -> None:
    """Raise when any declared relation is dangling or one-way."""
    report = audit(edges, symmetric=symmetric, directed=directed)
    if report.defects:
        lines = "\n".join(
            "  [%s] %s --%s--> %s: %s" % (d.kind, d.source, d.relation, d.target, d.detail)
            for d in report.defects
        )
        raise ValueError(
            "%d of %d declared edge(s) are not reciprocated:\n%s"
            % (len(report.defects), report.checked_edges, lines)
        )
