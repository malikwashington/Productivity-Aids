"""Every name in a routing list must resolve, or carry a status from a closed set.

Capability
    Check that each entry in a routing table points at something that exists, and
    that an entry which does not is explained by a machine-readable status from a
    declared vocabulary -- not by prose.

Design problem
    A routing table lists names and sends traffic, questions or work to them.
    Entries stop resolving: a target is renamed, moved, retired, or was aspirational
    from the start.  The router keeps listing them, and a request for one of them
    fails somewhere far away from the table.

    The usual mitigation is a status column, and it is written in prose: "coming
    soon", "see note", "being migrated", "not yet".  Prose does not gate.  Nobody
    can write a check over it, so nobody does, and a status column makes the
    table *look* maintained while carrying no enforceable claim at all.  Worse,
    an empty status cell reads as "fine" to a human and as nothing to a machine.

    So an unresolved entry needs a token from a closed vocabulary, and the
    vocabulary needs a rule about which tokens may excuse a missing target.  A
    token outside the set is a finding rather than a pass, because a typo in a
    status is how an entry stops being checked.

Shape
    Entry(name, target, status=None)
    check(entries, *, resolves, statuses=DEFAULT_STATUSES) -> Report

    ``resolves`` is a predicate the caller supplies -- it is what knows the tree,
    and keeping it out of here is what makes this testable without a filesystem.
    ``statuses`` maps each permitted token to whether it may excuse a missing
    target.

Deliberately not
    Does not touch the filesystem or a network -- resolution is injected.  Does
    not interpret prose.  Does not treat an empty status as any status.  Does not
    let a status excuse an entry whose target *does* resolve but whose status
    says it is retired: that contradiction is its own finding, because traffic is
    still being routed to something declared gone.

Evidence
    Failure class 2 (a bound that does not bind) and class 6.  Observed where a
    routing list carried a free-text status column and a third of its entries
    pointed at folders that had been renamed.
"""

from __future__ import annotations

from typing import Callable, Mapping, NamedTuple, Optional, Sequence, Tuple

UNRESOLVED = "unresolved"
UNKNOWN_STATUS = "unknown-status"
PROSE_STATUS = "prose-status"
CONTRADICTION = "contradiction"

LIVE = "live"
PLANNED = "planned"
RETIRED = "retired"
MOVED = "moved"

# token -> may it excuse a target that does not resolve
DEFAULT_STATUSES: Mapping[str, bool] = {
    LIVE: False,
    PLANNED: True,
    RETIRED: True,
    MOVED: True,
}

# A status that is really a sentence is not a status.
_PROSE_HINTS = (" ", "see ", "tbd", "soon", "note")


class Entry(NamedTuple):
    name: str
    target: str
    status: Optional[str] = None


class Defect(NamedTuple):
    kind: str
    name: str
    detail: str


class Report(NamedTuple):
    defects: Tuple[Defect, ...]
    resolved: int
    excused: int

    @property
    def ok(self) -> bool:
        return not self.defects

    def of_kind(self, kind: str) -> Tuple[Defect, ...]:
        return tuple(d for d in self.defects if d.kind == kind)


def _looks_like_prose(status: str) -> bool:
    lowered = status.strip().lower()
    return any(hint in lowered for hint in _PROSE_HINTS)


def check(
    entries: Sequence[Entry],
    *,
    resolves: Callable[[str], bool],
    statuses: Mapping[str, bool] = DEFAULT_STATUSES,
) -> Report:
    """Check every routing entry.

    ``resolves(target)`` answers whether the target exists.  Supplying it is the
    caller's job because only the caller knows what "exists" means here -- a
    folder, a registered handler, a reachable service.
    """
    if not statuses:
        raise ValueError("no status vocabulary was declared; every status would be unknown")

    defects = []
    resolved = 0
    excused = 0

    for entry in entries:
        target_exists = bool(resolves(entry.target))
        status = (entry.status or "").strip()

        if status and status not in statuses:
            kind = PROSE_STATUS if _looks_like_prose(status) else UNKNOWN_STATUS
            defects.append(
                Defect(
                    kind,
                    entry.name,
                    "status %r is not in the declared vocabulary (%s); a status "
                    "nobody can gate on makes the table look maintained while "
                    "carrying no claim" % (status, ", ".join(sorted(statuses))),
                )
            )
            continue

        if target_exists:
            if status and statuses[status] and status != MOVED:
                defects.append(
                    Defect(
                        CONTRADICTION,
                        entry.name,
                        "the target resolves and the status says %r; traffic is still "
                        "being routed to something declared gone" % status,
                    )
                )
                continue
            resolved += 1
            continue

        if not status:
            defects.append(
                Defect(
                    UNRESOLVED,
                    entry.name,
                    "target %r does not resolve and the entry carries no status; an "
                    "empty cell reads as fine to a person and as nothing to a machine"
                    % entry.target,
                )
            )
            continue

        if not statuses[status]:
            defects.append(
                Defect(
                    UNRESOLVED,
                    entry.name,
                    "target %r does not resolve and status %r does not excuse that"
                    % (entry.target, status),
                )
            )
            continue

        excused += 1

    return Report(tuple(defects), resolved, excused)


def assert_reachable(
    entries: Sequence[Entry],
    *,
    resolves: Callable[[str], bool],
    statuses: Mapping[str, bool] = DEFAULT_STATUSES,
) -> Report:
    """Raise when any entry neither resolves nor carries a status that excuses it."""
    report = check(entries, resolves=resolves, statuses=statuses)
    if report.defects:
        lines = "\n".join("  [%s] %s: %s" % (d.kind, d.name, d.detail) for d in report.defects)
        raise ValueError(
            "%d routing entry defect(s) (%d resolved, %d excused):\n%s"
            % (len(report.defects), report.resolved, report.excused, lines)
        )
    return report
