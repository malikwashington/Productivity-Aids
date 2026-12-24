"""Capability: a coverage figure that states its denominator and refuses the two ways a denominator
lies.

Design problem:
    "Coverage" is a ratio, and a ratio is only as honest as its denominator. In practice the denominator
    is whatever the measuring code happened to enumerate, and that lies in both directions at once:

    - **Too small, so coverage is overstated.** The denominator counts only the subjects the scanner
      found, so a subject it could not see is not counted as uncovered -- it is not counted at all. A
      glob that stopped matching, a module that fails to import, a tenant added after the enumerator was
      written: each silently *raises* the coverage figure, because it removes an uncovered item from the
      bottom of the fraction rather than adding one.
    - **Too large, so coverage is understated, and the figure gets dismissed.** The denominator counts
      subjects that are out of scope -- generated files, vendored code, retired modules -- so coverage
      sits at 60% and everyone learns the number is meaningless. A metric nobody believes is worse than
      none, because it occupies the place where a real one would go.

    The third failure is the one that makes both permanent: **a denominator the measured party
    controls**. When coverage is "of the things this run looked at", a run can raise its own score by
    looking at less. Nothing about the output reveals it; the percentage goes up.

    So a coverage figure needs three numbers, not one: the declared population, the covered subset, and
    the subjects that were neither -- unknown. The last is the one nobody reports, and it is the only
    one that distinguishes "90% covered" from "90% of what we managed to enumerate". And coverage must
    be computed against the *declared* population, so a subject that disappears from the scan becomes
    uncovered rather than vanishing.

Shape:
    Coverage(population, covered, uncovered, unknown, extra)
      .ratio / .honest_ratio / .describe()
    measure(*, declared, covered, observed=None) -> Coverage
    Unmeasurable                                  -- the population is empty or unstated

Deliberately not:
    - It does not discover the population. Declaring it is the point -- a derived population is one the
      measured party controls.
    - It does not decide a threshold. What coverage is acceptable is policy; `verdict_rollup` bands it.
    - It does not weight subjects. A weighted coverage needs a declared weight per subject, which is a
      bigger artifact with its own drift.
    - It does not exclude anything. A subject that should not count is removed from the declared
      population, in the source, where review sees it.

Evidence:
    Failure class 5 (asserting more than you know). Drawn from a survey listing, as separate findings in
    one system, "coverage denominators that lie in both directions", "a KPI whose denominator is however
    many results arrived", and "a ratio whose denominator the measured party controls".
"""
from __future__ import annotations

from typing import Iterable, List, NamedTuple, Optional, Sequence, Set

__all__ = ["Coverage", "Unmeasurable", "measure"]


class Unmeasurable(ValueError):
    """Coverage was requested over an empty or unstated population.

    Raised rather than returning 0% or 100%, both of which are defensible and neither of which is true.
    An empty population means the enumerator is broken or the scope is wrong, and either way the ratio
    carries no information.
    """


class Coverage(NamedTuple):
    """A coverage figure with everything needed to judge whether to believe it.

    `unknown` is the number that is normally missing: subjects in the declared population that the run
    neither covered nor even observed. A high `unknown` means the measurement did not happen, whatever
    the ratio says.

    `extra` is covered-but-not-declared: the measurement reached outside its own scope, which usually
    means the declared population is stale rather than that the coverage is a bonus.
    """

    population: int
    covered: int
    uncovered: List[str]
    unknown: List[str]
    extra: List[str]

    @property
    def ratio(self) -> float:
        """Covered over the DECLARED population -- so a subject that vanished counts against it."""
        return self.covered / self.population

    @property
    def honest_ratio(self) -> float:
        """The ratio treating every unknown subject as uncovered.

        The same as `ratio` when nothing is unknown, and lower when something is. Report both: the gap
        between them is exactly how much of the figure rests on subjects the run never saw.
        """
        return (self.population - len(self.uncovered) - len(self.unknown)) / self.population

    @property
    def measured(self) -> bool:
        """Whether every declared subject was at least observed."""
        return not self.unknown

    def describe(self) -> str:
        """A line that cannot be quoted as a bare percentage.

        Deliberately leads with the fraction rather than the percentage, because a fraction carries its
        denominator and a percentage does not -- and the denominator is the part that lies.
        """
        parts = [f"{self.covered}/{self.population} covered"]
        if self.unknown:
            parts.append(f"{len(self.unknown)} never observed")
        if self.extra:
            parts.append(f"{len(self.extra)} covered but not declared")
        return "; ".join(parts)


def measure(
    *,
    declared: Sequence[str],
    covered: Iterable[str],
    observed: Optional[Iterable[str]] = None,
) -> Coverage:
    """Coverage of `covered` against the `declared` population.

    `declared` is the population, stated in the source. Deriving it from whatever the run enumerated is
    the failure this exists to prevent: a run can then raise its own score by looking at less.

    `observed` is what the run actually examined, whether or not it covered them. Supplying it is what
    makes `unknown` meaningful -- without it, every declared subject is assumed to have been looked at,
    which is the optimistic assumption and usually the wrong one. Omit it only when the run genuinely
    visits every declared subject by construction.

    Raises Unmeasurable for an empty declared population, and ValueError for a duplicate in it, since a
    duplicate inflates the denominator by a subject that cannot be covered twice.
    """
    population = [str(subject) for subject in declared]
    if not population:
        raise Unmeasurable(
            "the declared population is empty; the enumerator is broken or the scope is wrong, and "
            "neither 0% nor 100% is a true answer"
        )
    unique: Set[str] = set(population)
    if len(unique) != len(population):
        repeated = sorted({s for s in population if population.count(s) > 1})
        raise ValueError(
            f"duplicate subject(s) in the declared population: {', '.join(repeated)}; "
            "each inflates the denominator by something that cannot be covered twice"
        )

    covered_set = {str(subject) for subject in covered}
    observed_set = unique if observed is None else {str(subject) for subject in observed}

    in_scope_covered = covered_set & unique
    return Coverage(
        population=len(unique),
        covered=len(in_scope_covered),
        uncovered=sorted((unique & observed_set) - in_scope_covered),
        unknown=sorted(unique - observed_set - in_scope_covered),
        extra=sorted(covered_set - unique),
    )
