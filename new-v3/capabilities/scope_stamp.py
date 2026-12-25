"""Capability: stamp every row with the scope it was produced under, so a partial run cannot be
read as a complete one.

Design problem:
    A harvest, scan, inventory or audit can usually be narrowed -- one catalog instead of the whole
    estate, one region, one team, one date. The narrowing is a feature, and it creates a failure that
    is close to undetectable downstream.

    A narrowed run produces fewer rows. Fewer rows is also what a complete run over a small estate
    produces, and what a complete run that silently lost most of its input produces. The three are
    indistinguishable in the output, because rows carry what was found and nothing about what was
    looked at. So a report built on last night's one-schema debug run says the estate has 40 tables,
    a coverage metric computed from it says 100%, and a gap analysis finds no gaps -- all correct
    arithmetic over a population nobody declared.

    What makes this worse than an ordinary bug is who finds it. The person who ran the narrow scan
    knows; the dashboard three systems downstream does not, and neither does the person reading it six
    months later. There is no moment at which anyone is asked "was this the whole estate?".

    The fix is small and has to be structural: the scope is computed once, in one place, and the same
    object yields both the filter and a label stamped onto every row it produces. One place, because
    two callers deriving "the same" scope independently will differ eventually, and the difference
    will be invisible. And a label rather than a boolean, because the useful question is not "was this
    partial" but "at what grain" -- a schema-grain row and an estate-grain row support different
    claims.

    The last piece is refusing the claim. A narrowed scope must not be able to assert estate-wide
    coverage, and the cheapest way to guarantee that is to make the assertion go through the scope
    object, which knows it was narrowed.

Shape:
    Scope(dimensions)                 -- {dimension: declared values}; empty/absent means "all"
      .label        -> the narrowest dimension applied, or the widest grain name
      .narrowed     -> bool
      .stamp()      -> {"scope": label, "scope_filters": {...}} for every row
      .filters()    -> the declared narrowings, in declaration order
      .covers(dimension) -> bool           (within the declared filters; see covers())
      .claim_complete_over(dimension) -> None (raises ScopeTooNarrow)

Deliberately not:
    - It does not build SQL, predicates or queries. The dialect is the caller's; this owns the
      declaration and the label, which are the parts two callers get subtly different.
    - It does not know your dimension hierarchy's semantics beyond the order you declare it in. Order
      is the hierarchy -- widest first -- and stating it explicitly is cheaper than inferring it.
    - It does not stamp rows itself. It returns the stamp; merging it into rows is one dict update the
      caller already has a place for.
    - It does not validate that the declared values exist. A scope naming a catalog that is gone
      yields zero rows, correctly labelled -- which is exactly the outcome that is now diagnosable.

Evidence:
    Failure class 5 (asserting more than you know) and class 3 (an artifact that does not describe
    what it covers). Drawn from a metadata harvest whose single scope builder "turns 'whole metastore
    | one catalog | one schema' into a WHERE fragment, so no caller re-derives it and every builder
    scopes identically", and which also returns the scope label "so the row can say
    harvest_scope='SCHEMA' and a partial harvest is self-describing instead of looking complete".
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

__all__ = ["Scope", "ScopeTooNarrow"]


class ScopeTooNarrow(ValueError):
    """A completeness claim was made from a run that did not cover the population it claims.

    Raised rather than warned: the entire point is that this claim is the one nobody checks by hand,
    so it has to fail loudly at the moment it is made.
    """


class Scope:
    """What a run actually looked at.

    `dimensions` maps each dimension to the values the run was narrowed to. Declare them **widest
    first** -- that order is the hierarchy, and the label is taken from the narrowest dimension that
    carries values. A dimension mapped to None, an empty list, or omitted entirely means "all of it".

        Scope({"estate": None, "catalog": ["sales"], "schema": None})   -> label "catalog"
        Scope({"estate": None, "catalog": None, "schema": None})        -> label "estate"

    The widest dimension's name doubles as the label for an unnarrowed run, which is why it should be
    the name of the whole population ("estate", "tenant", "global") rather than something that reads
    oddly in a row.
    """

    def __init__(self, dimensions: Mapping[str, Optional[Iterable[Any]]]) -> None:
        if not dimensions:
            raise ValueError(
                "declare at least one dimension, widest first; a scope with no dimensions cannot "
                "describe what a run covered"
            )
        self._order: List[str] = list(dimensions)
        self._values: Dict[str, Tuple[Any, ...]] = {}
        for name in self._order:
            raw = dimensions[name]
            self._values[name] = () if raw is None else tuple(raw)

    # ------------------------------------------------------------------ description

    @property
    def narrowed(self) -> bool:
        """Whether any dimension was narrowed at all."""
        return any(self._values[name] for name in self._order)

    @property
    def label(self) -> str:
        """The grain this run was performed at: the narrowest dimension carrying values.

        For an unnarrowed run it is the widest dimension's name, so every row carries a positive
        statement about its grain rather than an absence that a consumer has to interpret.
        """
        for name in reversed(self._order):
            if self._values[name]:
                return name
        return self._order[0]

    def filters(self) -> Dict[str, Tuple[Any, ...]]:
        """The narrowings actually applied, in declaration order. Empty for a full run."""
        return {name: self._values[name] for name in self._order if self._values[name]}

    def values(self, dimension: str) -> Tuple[Any, ...]:
        """The values declared for `dimension`; empty means all of it."""
        if dimension not in self._values:
            raise KeyError(f"{dimension!r} is not a declared dimension of this scope")
        return self._values[dimension]

    def covers(self, dimension: str) -> bool:
        """Whether every member of `dimension` is represented, **within the declared filters**.

        The rule is one comparison: the run's grain must be no narrower than `dimension`. A run
        narrowed to one catalog has grain `catalog`, so it cannot speak for the whole estate, but it
        can speak for every schema inside the catalog it was given.

        That qualification -- "inside the catalog it was given" -- is exactly why `stamp()` carries the
        filters as well as the grain. A claim validated here is a claim about the scoped population,
        and a consumer that drops the filters has thrown away the qualification, not the claim.
        """
        if dimension not in self._values:
            raise KeyError(f"{dimension!r} is not a declared dimension of this scope")
        return self._order.index(self.label) <= self._order.index(dimension)

    # ------------------------------------------------------------------ use

    def stamp(self) -> Dict[str, Any]:
        """What to merge into every row this run produces.

        Two keys: the grain, and the narrowings behind it. The second matters because two runs at the
        same grain over different catalogs are not interchangeable, and a consumer combining them
        needs to be able to tell.
        """
        return {
            "scope": self.label,
            "scope_filters": {name: list(values) for name, values in self.filters().items()},
        }

    def claim_complete_over(self, dimension: str) -> None:
        """Assert that this run covered all of `dimension`, or raise ScopeTooNarrow.

        Call it before computing any coverage percentage, gap list, or "no findings" conclusion. Those
        are all statements about a population, and they are silently wrong when the population was not
        the one the reader assumes.
        """
        if not self.covers(dimension):
            raise ScopeTooNarrow(
                f"this run was scoped to {self.filters()} (grain: {self.label}), so it cannot support "
                f"a claim about all of {dimension!r}; narrow the claim or widen the run"
            )

    def __repr__(self) -> str:  # pragma: no cover - diagnostics only
        return f"Scope(label={self.label!r}, filters={self.filters()!r})"

    def __eq__(self, other: Any) -> bool:
        if not isinstance(other, Scope):
            return NotImplemented
        return self._order == other._order and self._values == other._values
