"""Capability: assert consumable capacity before the step that consumes it, and re-assert on update as
well as create.

Design problem:
    Some resources are consumed from a pool with a hard ceiling: rule slots in a gateway, IP addresses in
    a subnet, partitions in a topic, concurrent executions, policy attachments per role, columns per
    table, connections per instance. A step that creates one more is fine until the pool is full, and
    then it is not fine in the worst possible way -- partway through.

    What makes this different from an ordinary quota error is *when* it is discovered:

    - **The failure lands mid-operation.** Nine of twelve resources created, the tenth refused for
      capacity. The system is in a state nobody designed: partly migrated, partly not, with no transaction
      to roll back. Recovering means knowing which nine, which almost nobody records.
    - **The check runs on create and not on update.** This is the one that is always missing. An update
      that adds a rule, widens a range, or attaches another policy consumes capacity exactly as a create
      does, and the preflight was written for the create path because that is where the first incident
      happened.
    - **The headroom is measured against the wrong ceiling.** A limit that was raised by support, a
      per-account ceiling confused with a per-resource one, a soft limit read where the hard one binds.
      The preflight passes and the operation still fails, which teaches everyone to skip the preflight.
    - **Several things consume the same pool.** Each is individually within budget and together they are
      not, because each preflight measured only its own demand.

    So the preflight takes the ceiling as a declared input, sums *every* pending demand against current
    usage, and reports the shortfall rather than a boolean -- a shortfall is actionable ("you need four
    more slots") and a boolean is not.

Shape:
    Pool(name, limit, used)
      .free
    Demand(pool, amount, by)
    Shortfall(pool, limit, used, requested, over_by)
    preflight(pools, demands) -> list[Shortfall]
    ensure(pools, demands) -> None                -- raises OverCapacity

Deliberately not:
    - It does not read current usage or discover limits. Both are API calls, and a limit in particular
      must be declared so that an operator-raised ceiling is visible in review rather than inferred.
    - It does not reserve capacity. Reservation needs the provider's cooperation; this bounds the window,
      it does not remove it.
    - It does not distinguish create from update. That is the caller's call site -- the point is that both
      produce a Demand, so the same preflight covers both by construction.
    - It does not retry or wait for capacity to free up.

Evidence:
    Failure class 2 (a bound discovered too late to help). Named in a survey as "assert consumable
    capacity before the consuming step, and re-run it on update as well as create" -- alongside separate
    findings of "the deliverability cliff, and two capacity gates measuring different populations" and "a
    dashboard wired to the limit that no longer binds".
"""
from __future__ import annotations

from typing import Dict, Iterable, List, NamedTuple, Sequence

from ground_rules.errors import InputError, Unsatisfied
from ground_rules.require import require_count, require_sequence_not_str, require_unique_names
from ground_rules.verdict import from_counts

__all__ = ["Pool", "Demand", "Shortfall", "OverCapacity", "preflight", "ensure", "verdict"]


class Pool(NamedTuple):
    """One consumable pool, with its ceiling declared rather than discovered.

    `limit` is the ceiling that actually binds. Declaring it means a support-raised limit, a soft limit
    mistaken for a hard one, or a per-account ceiling confused with a per-resource one is visible in the
    source where review can catch it -- rather than being read from an API field whose meaning nobody
    checked.
    """

    name: str
    limit: int
    used: int = 0

    @property
    def free(self) -> int:
        """Remaining headroom, floored at zero. Already-over is reported as zero free, not negative."""
        return max(0, self.limit - self.used)


class Demand(NamedTuple):
    """How much of a pool one pending operation will consume.

    `by` names the operation, so a shortfall says which changes to drop or stage rather than only that
    there is one. An update that adds capacity produces a Demand exactly as a create does -- which is the
    whole reason both paths are covered.
    """

    pool: str
    amount: int
    by: str = ""


class Shortfall(NamedTuple):
    """A pool that the pending demands would exceed, and by how much."""

    pool: str
    limit: int
    used: int
    requested: int
    over_by: int
    by: List[str]

    def describe(self) -> str:
        who = f" ({', '.join(self.by)})" if any(self.by) else ""
        return (
            f"{self.pool}: {self.used} used + {self.requested} requested exceeds the limit of "
            f"{self.limit} by {self.over_by}{who}"
        )


class OverCapacity(Unsatisfied):
    """The pending work does not fit. `.shortfalls` says by how much, per pool."""

    def __init__(self, shortfalls: Sequence[Shortfall]) -> None:
        self.shortfalls = list(shortfalls)
        super().__init__(
            f"{len(self.shortfalls)} pool(s) would be exceeded: "
            + "; ".join(shortfall.describe() for shortfall in self.shortfalls)
        )


def preflight(pools: Iterable[Pool], demands: Iterable[Demand]) -> List[Shortfall]:
    """Every pool the pending demands would exceed, sorted by pool name.

    Demands against one pool are summed before comparing, which is the part a per-operation preflight
    misses: each change is individually within budget and together they are not.

    Raises InputError for a demand naming a pool that was not declared. An undeclared pool is the
    dangerous case -- it has no ceiling to check against, so skipping it silently is precisely how a
    preflight passes and the operation fails.
    """
    declared = require_unique_names(pools, what="pools", name_of=lambda pool: pool.name)
    by_name: Dict[str, Pool] = {}
    for pool in declared:
        if not isinstance(pool, Pool):
            raise InputError(f"pools must hold Pool entries, not {type(pool).__name__}")
        require_count(pool.limit, what=f"pool {pool.name!r} limit")
        require_count(pool.used, what=f"pool {pool.name!r} used")
        by_name[pool.name] = pool

    totals: Dict[str, int] = {}
    who: Dict[str, List[str]] = {}
    for demand in require_sequence_not_str(demands, what="demands"):
        if not isinstance(demand, Demand) or not isinstance(demand.pool, str):
            raise InputError(f"demands must hold Demand entries, not {type(demand).__name__}")
        if demand.pool not in by_name:
            raise InputError(
                f"demand on undeclared pool {demand.pool!r}; without a declared ceiling there is "
                "nothing to check it against, and skipping it is how a preflight passes and the "
                "operation fails"
            )
        require_count(demand.amount, what=f"demand on {demand.pool!r}")
        totals[demand.pool] = totals.get(demand.pool, 0) + demand.amount
        if demand.by:
            who.setdefault(demand.pool, []).append(demand.by)

    found: List[Shortfall] = []
    for name in sorted(totals):
        pool = by_name[name]
        requested = totals[name]
        over = pool.used + requested - pool.limit
        if over > 0:
            found.append(
                Shortfall(
                    pool=name,
                    limit=pool.limit,
                    used=pool.used,
                    requested=requested,
                    over_by=over,
                    by=sorted(who.get(name, [])),
                )
            )
    return found


def ensure(pools: Iterable[Pool], demands: Iterable[Demand]) -> None:
    """Raise OverCapacity if the pending work does not fit. Call it before the first write.

    Before the *first* write specifically: the value of a preflight is that it fails while the system is
    still in a designed state. Called between writes, it reports a shortfall with half the work already
    done, which is the situation it exists to avoid.
    """
    shortfalls = preflight(pools, demands)
    if shortfalls:
        raise OverCapacity(shortfalls)


def verdict(pools: Iterable[Pool], demands: Iterable[Demand]) -> str:
    """The preflight as one verdict: FAIL when any pool would be exceeded, PASS when every demand fits.

    No demands is INCONCLUSIVE, not PASS: nothing was checked, so nothing fits yet.
    """
    declared = require_unique_names(pools, what="pools", name_of=lambda pool: pool.name)
    asked = require_sequence_not_str(demands, what="demands")
    found = preflight(declared, asked)
    return from_counts(checked=len(asked), failed=len(found))
