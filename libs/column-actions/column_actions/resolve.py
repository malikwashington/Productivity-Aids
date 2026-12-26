"""column_actions.resolve: which action a column gets for one destination.

A column has parent classes; each class has a rule per destination, or none. The rules, in order:
  1. exactly one override for the destination wins (two raise);
  2. otherwise the strictest parent rule wins, and a parent with no rule counts as `drop`
     (fail closed) and is reported as a gap;
  3. a column with no parents is kept.
"""
from typing import Any, Mapping, NamedTuple, Optional, Sequence, Tuple

from .actions import ActionError, normalise, rank, strictness_key


class Override(NamedTuple):
    destination: str
    action: dict
    reason: str
    decision: Mapping[str, Any]


class Resolution(NamedTuple):
    action: dict
    source: str
    gaps: Tuple[str, ...]


def resolve(parents: Mapping[str, Optional[Mapping]], *, destination: str,
            overrides: Sequence[Override] = ()) -> Resolution:
    """Resolve one column. `parents` maps each class to its rule for `destination`, or None.

    An override leaves no gaps: it is a recorded decision for exactly this column and destination.
    """
    mine = [o for o in overrides if o.destination == destination]
    if len(mine) > 1:
        raise ActionError(f"{len(mine)} overrides for destination {destination}; keep exactly one")
    if mine:
        by = (mine[0].decision or {}).get("by")
        if not by:
            raise ActionError(f"override for destination {destination} has no decision.by")
        action = normalise(mine[0].action, where=f"override for destination {destination}")
        return Resolution(action, f"override:{by}", ())
    if not parents:
        return Resolution({"action": "keep"}, "unclassified", ())
    best, gaps = None, []
    for name in sorted(parents):
        rule = parents[name]
        if rule is None:
            gaps.append(name)
            candidate = Resolution({"action": "drop"}, f"fail_closed:{name}", ())
        else:
            candidate = Resolution(normalise(rule, where=f"class {name}, destination {destination}"),
                                   f"class:{name}", ())
        if best is None or rank(candidate.action) < rank(best.action):
            best = candidate
    return best._replace(gaps=tuple(gaps))


def explain(resolution: Resolution, *, column: str) -> str:
    """One line: `<column>: <action> from <source>[; gaps: ...]`."""
    line = f"{column}: {strictness_key(resolution.action)} from {resolution.source}"
    return line + (f"; gaps: {', '.join(resolution.gaps)}" if resolution.gaps else "")
