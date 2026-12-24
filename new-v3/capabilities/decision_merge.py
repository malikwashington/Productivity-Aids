"""Capability: merge machine-generated proposals into a table a human has been making decisions in,
without ever overwriting a decision and without churning versions on fields nobody reviewed.

Design problem:
    A pipeline proposes and a person decides: candidate mappings a steward approves, suggested
    classifications someone confirms, inferred owners someone corrects. The pipeline then has to run
    again -- nightly, or whenever a source changes -- and that re-run is where this pattern is almost
    always implemented wrongly, in one of three ways.

    - **The re-run overwrites decisions.** The obvious implementation recomputes every row and writes
      it, which erases months of review in one scheduled job. Nobody notices immediately, because the
      overwritten values are *plausible* -- they are what the machine thinks -- so the damage surfaces
      weeks later as "didn't we fix this?".
    - **The re-run refuses to touch decided rows at all, and goes silent when the source changes
      underneath them.** Safer, and it quietly makes the table wrong in the opposite direction: a
      steward approved a mapping to a column that no longer exists, and the pipeline that knows this
      says nothing, because that row is off-limits. A human decision must be protected from being
      *changed*, not from being *challenged* -- so a changed source adds a new proposal beside the
      decision and flags the pair for review.
    - **Everything the pipeline writes creates a new version.** Including the fields the pipeline
      derives on every run from elsewhere -- a lookup refreshed from another system, a computed
      status, a denormalised label. Those change constantly and nobody reviewed them, so the row
      accumulates versions that mean nothing, every one of which arrives in someone's review queue.
      The cure is a fingerprint over only the fields that *came from the source and are under
      review*: derived fields are refreshed in place and are deliberately outside the fingerprint, so
      refreshing them never creates a version and never disturbs a decision.

    Put together: a row's identity is its key, its reviewability is its state, its version is driven
    by a fingerprint over reviewed source fields only, and a re-run is idempotent on unchanged input.
    That last property is what makes the pipeline safe to schedule -- and it is testable, which is why
    it is the first test.

Shape:
    PROPOSED / APPROVED / REJECTED / MANUAL          -- the default state vocabulary
    DECIDED                                         -- which of those a re-run must not change
    Row(key, state, fields, derived, fingerprint, version)
    Outcome(unchanged, refreshed, versioned, added, challenged)
    fingerprint_of(fields, reviewed) -> str
    merge(existing, proposals, *, reviewed, decided=DECIDED) -> (rows, Outcome)

Deliberately not:
    - It does not store or load anything. Rows in, rows out; the CSV, table or repository is the
      caller's, and keeping it out means the merge can be tested exhaustively without one.
    - It does not decide which fields are reviewed. That list is the review contract -- it says what a
      human is being asked to vouch for -- and inferring it would silently widen or narrow what an
      approval covers. It is required, not defaulted.
    - It does not resolve a challenge. When a source changes under a decided row, this records both
      and marks it; who wins is a human judgement, and automating it defeats the purpose.
    - It does not delete. A proposal that disappears from the source leaves its row alone, because a
      source that failed to produce a row is indistinguishable here from a row that was removed -- and
      deleting a steward's approved mapping on the strength of an empty extract is the worst available
      outcome.

Evidence:
    Failure class 1 (a silent wrong result) and class 4 (destroying human work with an automated
    write). Drawn from a knowledge-base reconciliation whose re-runs "never overwrite approved or
    manual rows, they add a new proposed version instead", and whose derived binding fields "are not
    part of the fingerprint, so they never add a version", and are "never changed on rows whose status
    is confirmed or exception".
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, FrozenSet, Hashable, Iterable, List, Mapping, NamedTuple, Sequence, Tuple

__all__ = [
    "PROPOSED",
    "APPROVED",
    "REJECTED",
    "MANUAL",
    "DECIDED",
    "Row",
    "Outcome",
    "fingerprint_of",
    "merge",
]

PROPOSED = "proposed"
APPROVED = "approved"
REJECTED = "rejected"
MANUAL = "manual"

#: The states a scheduled re-run must never change. Rejected is in here deliberately: re-proposing
#: something a human rejected, every night, is how a review queue becomes noise that gets ignored.
DECIDED: FrozenSet[str] = frozenset({APPROVED, REJECTED, MANUAL})


class Row(NamedTuple):
    """One row of the merged table.

    `fields` are the reviewed, source-derived values; `derived` are the ones the pipeline refreshes
    every run and nobody reviews. Keeping them in separate maps is what makes "refresh without
    versioning" expressible at all -- with one flat dict, every refresh looks like a change.
    """

    key: Hashable
    state: str
    fields: Mapping[str, Any]
    derived: Mapping[str, Any] = {}
    fingerprint: str = ""
    version: int = 1
    superseded_by: Any = None


class Outcome(NamedTuple):
    """What the merge did, by key, so a run can report rather than just finish.

    `challenged` is the one to surface loudly: those rows hold a human decision that the source no
    longer agrees with, and nothing else in the system will notice.
    """

    unchanged: List[Hashable]
    refreshed: List[Hashable]
    versioned: List[Hashable]
    added: List[Hashable]
    challenged: List[Hashable]

    @property
    def needs_review(self) -> List[Hashable]:
        return sorted(set(self.added) | set(self.versioned) | set(self.challenged), key=repr)


def fingerprint_of(fields: Mapping[str, Any], reviewed: Iterable[str]) -> str:
    """A digest over only the reviewed fields, so an unreviewed change cannot create a version.

    A field named in `reviewed` but absent from `fields` is hashed as absent rather than skipped, so
    "the source stopped providing this" is a change -- which it is, and one worth a review.
    """
    names = sorted(set(reviewed))
    payload = {name: fields.get(name, None) for name in names}
    compact = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(compact.encode("utf-8")).hexdigest()


def merge(
    existing: Iterable[Row],
    proposals: Iterable[Row],
    *,
    reviewed: Sequence[str],
    decided: FrozenSet[str] = DECIDED,
) -> Tuple[List[Row], Outcome]:
    """Fold `proposals` into `existing`, protecting decided rows. Returns the rows and what happened.

    For each proposed key:

    - **not present** -> added as PROPOSED.
    - **present, undecided, same fingerprint** -> unchanged, except that derived fields are refreshed
      in place. No version, because nothing under review moved.
    - **present, undecided, new fingerprint** -> replaced with the proposal at `version + 1`.
    - **present, decided, same fingerprint** -> derived fields refreshed in place. The decision stands
      and is not disturbed; this is the common case on a nightly run and must be cheap and silent.
    - **present, decided, new fingerprint** -> the decided row is kept exactly as it is, and the
      proposal is added beside it as a new PROPOSED row at the next version, with the decided row
      pointing at it through `superseded_by`. Reported as `challenged`.

    A decided row whose key is absent from `proposals` is passed through untouched -- see
    "Deliberately not" on why absence is not deletion.

    `reviewed` must be non-empty: a fingerprint over nothing is constant, which would make every
    source change look like no change at all.
    """
    if not list(reviewed):
        raise ValueError(
            "reviewed must name the fields under review; a fingerprint over no fields is constant, "
            "so every source change would read as no change"
        )

    rows: Dict[Hashable, Row] = {row.key: row for row in existing}
    extra: List[Row] = []
    unchanged: List[Hashable] = []
    refreshed: List[Hashable] = []
    versioned: List[Hashable] = []
    added: List[Hashable] = []
    challenged: List[Hashable] = []

    for proposal in proposals:
        key = proposal.key
        incoming = fingerprint_of(proposal.fields, reviewed)
        current = rows.get(key)

        if current is None:
            rows[key] = proposal._replace(
                state=PROPOSED, fingerprint=incoming, version=1, superseded_by=None
            )
            added.append(key)
            continue

        same = current.fingerprint == incoming
        is_decided = current.state in decided

        if same:
            if dict(current.derived) != dict(proposal.derived):
                rows[key] = current._replace(derived=dict(proposal.derived))
                refreshed.append(key)
            else:
                unchanged.append(key)
            continue

        if not is_decided:
            rows[key] = proposal._replace(
                state=PROPOSED,
                fingerprint=incoming,
                version=current.version + 1,
                superseded_by=None,
            )
            versioned.append(key)
            continue

        # Decided, and the source has moved. Keep the decision; put the new proposal beside it.
        next_version = current.version + 1
        rows[key] = current._replace(
            derived=dict(proposal.derived), superseded_by=next_version
        )
        extra.append(
            proposal._replace(
                state=PROPOSED, fingerprint=incoming, version=next_version, superseded_by=None
            )
        )
        challenged.append(key)

    merged = sorted(list(rows.values()) + extra, key=lambda row: (repr(row.key), row.version))
    return merged, Outcome(
        unchanged=sorted(unchanged, key=repr),
        refreshed=sorted(refreshed, key=repr),
        versioned=sorted(versioned, key=repr),
        added=sorted(added, key=repr),
        challenged=sorted(challenged, key=repr),
    )
