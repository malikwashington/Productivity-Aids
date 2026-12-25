"""Capability: carry a prior blocking finding into a later run with the burden inverted -- it survives
at its original severity unless positively disproved.

Design problem:
    A review, scan or assessment runs again on changed input. Done statelessly, it re-derives
    everything from scratch, and a finding that was confirmed as blocking last time simply does not
    reappear -- because the scanner is non-deterministic, because the file it cited was not read this
    time, because a sampling window moved, or because the model behind it answered differently. The
    finding is gone from the report, and nothing anywhere says it was ever there. The next reader
    concludes it was fixed.

    This is the default behaviour of almost every re-assessment, and it is the wrong default in one
    specific way: the burden of proof sits on *re-finding* the problem rather than on *showing it was
    resolved*. For a blocking finding that is backwards. Absence of the finding is not evidence that
    the problem is gone; it is evidence that this run did not report it, which has many causes and
    only one of them is a fix.

    Inverting the burden needs a discrimination finer than "is it still there", and the useful axis is
    the quoted evidence:

    - **The quote is still in the file.** Still present. Nothing to argue about.
    - **The quote is gone and the file was changed since.** Fixed. Someone edited the cited location
      and the evidence no longer exists there -- the ordinary shape of a real fix.
    - **The quote is gone and the file was NOT changed.** Needs a human. The evidence vanished without
      anyone touching the file, which means the quote was wrong, the file moved, or the extraction
      changed. None of those is a fix.
    - **The file was not read this run at all.** Needs a human. Absence is not disproof, and a file
      outside this run's scope says nothing about the finding inside it.

    And the severity does not decay. A finding that survives, survives at the severity it was given,
    because re-scoring it downward on a later run with less evidence is how a blocking finding becomes
    a note and then nothing.

Shape:
    STILL_PRESENT / FIXED / NEEDS_HUMAN / NOT_CARRIED
    Finding(id, severity, file, quote)
    Outcome(id, state, severity, reason)
    carry_forward(prior, current_text, touched, *, blocking=("critical","high")) -> list[Outcome]
    unresolved(outcomes) -> list[Outcome]

Deliberately not:
    - It does not scan, quote or find anything. It takes the prior verdict and the current text; the
      assessment that produced either is the caller's.
    - It does not merge with this run's new findings. Combining the carried set with the fresh set is
      the caller's, and keeping them apart is what makes "carried" visible as a category in the report.
    - It does not expire a finding. A dismissal that never expires is its own failure, but how long a
      waiver lasts is policy and belongs beside the waiver.
    - It does not re-score. Severity is carried unchanged, deliberately.

Evidence:
    Failure class 5 (asserting more than you know) and class 1. Drawn from a survey of a review
    harness where "a re-assessment on new input is stateless, so a previously confirmed blocking
    finding silently disappears", alongside a dismissal that never expired -- and from the observation
    that nothing in the estate persisted a finding across runs at all.
"""
from __future__ import annotations

from typing import Iterable, List, Mapping, NamedTuple, Optional, Sequence

__all__ = [
    "STILL_PRESENT",
    "FIXED",
    "NEEDS_HUMAN",
    "NOT_CARRIED",
    "Finding",
    "Outcome",
    "carry_forward",
    "unresolved",
]

#: The quoted evidence is still on disk.
STILL_PRESENT = "still-present"
#: The quote is gone and the cited file was changed. The ordinary shape of a real fix.
FIXED = "fixed"
#: Cannot be decided mechanically. Never silently closed.
NEEDS_HUMAN = "needs-human"
#: Below the blocking bar, so not subject to the inverted burden.
NOT_CARRIED = "not-carried"


class Finding(NamedTuple):
    """One finding from an earlier verdict.

    `quote` is the exact text the finding cited. It is what makes this mechanism work: an id alone
    cannot be checked against the current state, and a line number moves.
    """

    id: str
    severity: str
    file: str
    quote: str


class Outcome(NamedTuple):
    """What became of one carried finding, with the reason stated for the report."""

    id: str
    state: str
    severity: str
    reason: str

    @property
    def open(self) -> bool:
        """Whether this finding still blocks: still present, or undecidable."""
        return self.state in (STILL_PRESENT, NEEDS_HUMAN)


def carry_forward(
    prior: Iterable[Finding],
    current_text: Mapping[str, str],
    touched: Mapping[str, bool],
    *,
    blocking: Sequence[str] = ("critical", "high"),
) -> List[Outcome]:
    """Decide each prior finding's fate against the current state.

    `current_text` maps a path to its text *as read this run*. A path absent from the map was not
    read -- which is different from a path that was read and is empty, and the difference is the whole
    point: the first yields NEEDS_HUMAN, the second can yield FIXED.

    `touched` says whether any commit since the earlier verdict's head changed that path. It is what
    separates a real fix from a quote that evaporated.

    `blocking` names the severities subject to the inverted burden, compared case-insensitively.
    Anything below it is reported as NOT_CARRIED rather than dropped, so the report can say how many
    findings were out of scope instead of leaving a reader to wonder.

    Raises ValueError for a finding with no quote: the mechanism has nothing to check, and silently
    returning NEEDS_HUMAN for it would hide a defect in whatever produced the finding.
    """
    bar = {str(level).lower() for level in blocking}
    outcomes: List[Outcome] = []

    for finding in prior:
        if not str(finding.quote or "").strip():
            raise ValueError(
                f"finding {finding.id!r} carries no quote, so nothing can be checked against the "
                "current state; fix the assessment that produced it"
            )

        if str(finding.severity).lower() not in bar:
            outcomes.append(
                Outcome(finding.id, NOT_CARRIED, finding.severity, "below the blocking bar")
            )
            continue

        text: Optional[str] = current_text.get(finding.file)
        if text is None:
            outcomes.append(
                Outcome(
                    finding.id,
                    NEEDS_HUMAN,
                    finding.severity,
                    "the cited file was not read this run; absence is not disproof",
                )
            )
        elif finding.quote in text:
            outcomes.append(
                Outcome(
                    finding.id,
                    STILL_PRESENT,
                    finding.severity,
                    "the quoted evidence is still on disk",
                )
            )
        elif touched.get(finding.file):
            outcomes.append(
                Outcome(
                    finding.id,
                    FIXED,
                    finding.severity,
                    "the quote is gone and the cited file was changed",
                )
            )
        else:
            outcomes.append(
                Outcome(
                    finding.id,
                    NEEDS_HUMAN,
                    finding.severity,
                    "the quote is gone but the cited file was never touched; verify by hand",
                )
            )
    return outcomes


def unresolved(outcomes: Iterable[Outcome]) -> List[Outcome]:
    """The carried findings that still block: still present, or undecidable.

    FIXED is excluded and NOT_CARRIED is excluded; everything else is open. A run with a non-empty
    result here has not cleared its prior verdict, regardless of what this run's own scan found.
    """
    return [outcome for outcome in outcomes if outcome.open]
