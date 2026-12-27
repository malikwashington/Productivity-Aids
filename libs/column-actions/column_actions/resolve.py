"""column_actions.resolve: which action a column gets for one destination.

A column has parent classes; each class has a rule per destination, or none. The rules, in order:
  1. exactly one override for the destination wins (two raise);
  2. otherwise the strictest parent rule wins, and a parent with no rule counts as `drop`
     (fail closed) and is reported as a gap. When distinct actions share the strictest rank
     (mask keep_last vs keep_domain, generalize year vs month), neither is safe for the other's
     data, so the column gets the constant `redact` with source `tie:<class>,<class>`; identical
     actions merge;
  3. a column with no parents gets `unclassified`, the client policy's rule for such a column,
     and is kept when there is none.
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
            overrides: Sequence[Override] = (), unclassified: Optional[Mapping] = None) -> Resolution:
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
        if unclassified is None:
            return Resolution({"action": "keep"}, "unclassified", ())
        return Resolution(normalise(unclassified, where=f"unclassified, destination {destination}"),
                          "unclassified", ())
    candidates, gaps = [], []
    for name in sorted(parents):
        rule = parents[name]
        if rule is None:
            gaps.append(name)
            candidates.append((name, Resolution({"action": "drop"}, f"fail_closed:{name}", ())))
        else:
            candidates.append((name, Resolution(normalise(rule, where=f"class {name}, destination {destination}"),
                                                f"class:{name}", ())))
    top = min(rank(c.action) for _, c in candidates)
    tied = [(name, c) for name, c in candidates if rank(c.action) == top]
    best = tied[0][1]
    if any(c.action != best.action for _, c in tied[1:]):
        best = Resolution({"action": "redact"}, "tie:" + ",".join(name for name, _ in tied), ())
    return best._replace(gaps=tuple(gaps))


def explain(resolution: Resolution, *, column: str) -> str:
    """One line: `<column>: <action> from <source>[; gaps: ...]`."""
    line = f"{column}: {strictness_key(resolution.action)} from {resolution.source}"
    return line + (f"; gaps: {', '.join(resolution.gaps)}" if resolution.gaps else "")
