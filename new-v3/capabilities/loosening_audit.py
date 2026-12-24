"""Capability: notice when a control was moved in the permissive direction, as a class distinct from
"something changed".

Design problem:
    Controls are numbers in configuration: a timeout, a retry count, a coverage threshold, a minimum
    test count, a failure budget, a worker count. Every one of them can be made weaker, and when it is,
    the change is invisible in exactly the two places anyone would look.

    - **In the diff**, a threshold moving from 80 to 50 is one changed line, formatted identically to
      a comment fix. Review sees a one-line config change on a busy pull request.
    - **In the log**, nothing happens at all. The weakened control does not fire, which is the point,
      and a control that does not fire produces no output. The build goes green, which is read as the
      change having been correct.

    So the loosening is the one category of change with no observer. And it accumulates: each
    individual relaxation is defensible in the moment -- the pipeline was flaky, the deadline was real,
    the threshold was blocking a release -- and nobody ever looks at the sequence. The timeout that
    went 5 → 15 → 30 → 90 minutes over a year was never once discussed as "we have stopped bounding
    this".

    Detecting it needs one piece of domain knowledge that cannot be inferred: **which direction is
    permissive**. Raising a timeout is a loosening; raising a coverage threshold is a tightening.
    Raising a retry count loosens; raising a minimum test count tightens. So each knob declares its
    permissive direction, and the declaration is the reviewable artifact -- it states what the project
    believes its controls are for.

    The point is not to forbid loosening. It is to make it an event with a name, so that someone said
    so on purpose. A change this reports and someone justified is a fine outcome; a change nobody
    noticed is the failure.

Shape:
    UP / DOWN                                     -- which direction is permissive
    Knob(name, permissive)
    Loosening(knob, before, after, where)
    audit(changes, knobs) -> list[Loosening]
    numbers_in(line) -> list[int]

    `changes` are (where, before_line, after_line) triples -- from a diff, two config snapshots, or
    anything else the caller can produce.

Deliberately not:
    - It does not run git, read a diff format, or touch the filesystem. Extracting before/after pairs
      is the caller's, which keeps this pure and testable and works for sources other than a diff.
    - It does not judge whether a loosening was justified. It requires that someone said so; the
      saying happens in review.
    - It does not know your knobs. The permissive direction is a declaration, and a built-in list
      would be wrong for half of any real project.
    - It does not detect a control being deleted outright, which is the strongest loosening of all.
      That is a presence check, and it belongs with whatever asserts the control exists.

Evidence:
    Failure class 2 (a bound that stops binding) and class 1. Drawn from a survey noting that nothing
    in the estate notices a knob moved permissive -- alongside separate findings of a timeout
    escalation ladder treated as the fix for latency, a gate unbound from the merge because the
    infrastructure was flaky, and five different disk floors of which three were failing.
"""
from __future__ import annotations

import re
from typing import Iterable, List, Mapping, NamedTuple, Optional, Sequence, Tuple

__all__ = ["UP", "DOWN", "Knob", "Loosening", "audit", "numbers_in"]

#: Larger is more permissive: a timeout, a retry count, a failure budget, an allowed skip count.
UP = "up"
#: Smaller is more permissive: a coverage threshold, a minimum test count, a required approval count.
DOWN = "down"

_NUMBER = re.compile(r"\d[\d_]*(?:\.\d+)?")


class Knob(NamedTuple):
    """One control and the direction in which it gets weaker.

    `name` is matched as a whole word, case-insensitively, against the changed line -- so `timeout`
    matches `timeout-minutes` only if that is declared too. Declaring the exact spellings is deliberate:
    a fuzzy match reports a `request_timeout` change as a CI-timeout loosening and the report stops
    being believed.
    """

    name: str
    permissive: str


class Loosening(NamedTuple):
    """One control moved the weak way."""

    knob: str
    before: float
    after: float
    where: str

    @property
    def factor(self) -> Optional[float]:
        """How many times weaker, when that is meaningful. None when `before` is zero.

        Useful for ranking: a timeout going 5 → 90 and one going 30 → 31 are both loosenings and only
        one is worth a conversation.
        """
        if self.before == 0:
            return None
        return abs(self.after / self.before)

    def describe(self) -> str:
        return f"{self.where}: {self.knob} {self.before:g} -> {self.after:g}"


def numbers_in(line: str, *, after: int = 0) -> List[float]:
    """Every number in a line at or after character `after`, underscores stripped.

    `after` exists so a value can be taken from beside the knob that owns it rather than from the
    start of the line -- which matters whenever two knobs share a line, and costs nothing when they
    do not.
    """
    text = str(line)
    return [
        float(match.group(0).replace("_", ""))
        for match in _NUMBER.finditer(text)
        if match.start() >= after
    ]


def audit(
    changes: Iterable[Tuple[str, str, str]],
    knobs: Sequence[Knob],
) -> List[Loosening]:
    """Report every change that moved a declared knob in its permissive direction.

    `changes` are `(where, before, after)`: a location label and the two versions of the line. The
    location is carried through untouched, so a caller can pass a commit, a path, a line number, or
    all three.

    A line is examined once per knob whose name it mentions, and the number compared is the first one
    *after that knob's name* on each side. Anchoring to the knob rather than to the start of the line
    is what lets two knobs share a line, and it still ignores a comment's year or a version string
    that precedes the value.

    A line where either side has no number is skipped: a knob that changed from a number to an
    expression, or to nothing, is a change this cannot read and must not guess at. Those are worth
    surfacing, which is why `audit` is deliberately not the only check you run on a config file.
    """
    by_name: Mapping[str, Knob] = {knob.name.lower(): knob for knob in knobs}
    if not by_name:
        raise ValueError(
            "declare at least one knob with its permissive direction; which way is weaker cannot be "
            "inferred from the number"
        )
    for knob in knobs:
        if knob.permissive not in (UP, DOWN):
            raise ValueError(
                f"knob {knob.name!r} declares permissive={knob.permissive!r}; expected UP or DOWN"
            )

    patterns = {
        name: re.compile(rf"\b{re.escape(name)}\b", re.IGNORECASE) for name in by_name
    }

    found: List[Loosening] = []
    for where, before_line, after_line in changes:
        for name, pattern in patterns.items():
            before_at = pattern.search(str(before_line))
            after_at = pattern.search(str(after_line))
            if not (before_at and after_at):
                continue
            before_values = numbers_in(before_line, after=before_at.end())
            after_values = numbers_in(after_line, after=after_at.end())
            if not before_values or not after_values:
                continue
            before, after = before_values[0], after_values[0]
            if before == after:
                continue
            weaker = after > before if by_name[name].permissive == UP else after < before
            if weaker:
                found.append(
                    Loosening(knob=by_name[name].name, before=before, after=after, where=where)
                )
    return found
