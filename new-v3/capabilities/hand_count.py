"""Find the numbers and the duplicated files somebody is maintaining by hand.

Capability
    Two narrow detectors for hand-maintained facts: files that are byte-identical
    under two roots, and integer literals in prose sitting next to a word that
    names a population the caller can recompute.

Design problem
    Some facts in a tree are maintained by a person retyping them.  They are
    correct the day they are written and decay from then on, and nothing fails
    when they do:

      * the same table, list or configuration kept in two places.  Both copies
        are correct today.  One of them will be edited alone, and nothing relates
        them, so the divergence surfaces as two systems disagreeing months later.
      * a number written in prose next to the thing it counts.  "The sixteen
        connectors below" is a claim about a list on the same page, and the list
        grows without the sentence.

    The second detector is **deliberately noisy and says so**.  Any integer near
    a population word is a candidate, and most candidates are not claims -- they
    are version numbers, thresholds, years, quantities of something else. A noisy
    cross-check that reports confidently is worse than no check, because people
    learn to dismiss its output wholesale and then miss the true positives too.
    So each finding carries a confidence and the caller decides what to surface,
    and a finding is only raised at all when the caller supplied a population
    this document could plausibly be counting.

Shape
    duplicate_files(trees, *, digest_of) -> [Duplicate]
    suspect_counts(text, *, populations, window=3) -> [Suspect]

    ``trees`` maps a root label to ``{relative path: content key}``.
    ``populations`` maps a population word to its current count.

Deliberately not
    Does not read the filesystem -- digests and contents are supplied.  Does not
    assert that a suspect number is wrong: it reports the number, the population
    it might be counting, and the current count, and leaves the judgement to a
    person.  Does not deduplicate or edit anything.  Does not present a
    low-confidence finding as a defect.

Evidence
    Failure class 3 (evidence that does not describe what shipped).  Observed as
    two configuration tables maintained byte-identically in two trees, and a
    specification carrying fourfold-stale counts of its own corpus.  Confidence
    in the prose half is low by construction, and recorded as low rather than
    dressed up.
"""

from __future__ import annotations

import re
from typing import Any, Mapping, NamedTuple, Sequence, Tuple

HIGH = "high"
LOW = "low"

_WORD_NUMBERS = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
}

_NUMBER = re.compile(
    r"\b(?P<digits>\d{1,6})\b|\b(?P<word>%s)\b" % "|".join(_WORD_NUMBERS),
    re.IGNORECASE,
)


class Duplicate(NamedTuple):
    path: str
    roots: Tuple[str, ...]
    digest: str
    confidence: str
    detail: str


class Suspect(NamedTuple):
    population: str
    stated: int
    actual: int
    line_number: int
    line: str
    confidence: str
    detail: str


def duplicate_files(
    trees: Mapping[str, Mapping[str, Any]],
) -> Sequence[Duplicate]:
    """Report every relative path that is byte-identical under two or more roots.

    ``trees`` maps a root label to ``{relative path: digest}``.  Equality of the
    supplied digests is the whole test, which is why this is the high-confidence
    half: two identical files under two roots are being maintained twice or not
    at all.
    """
    by_path = {}
    for root in sorted(trees):
        for path, digest in trees[root].items():
            by_path.setdefault(path, {}).setdefault(digest, []).append(root)

    found = []
    for path in sorted(by_path):
        for digest, roots in sorted(by_path[path].items(), key=lambda item: str(item[0])):
            if len(roots) > 1:
                found.append(
                    Duplicate(
                        path,
                        tuple(sorted(roots)),
                        str(digest),
                        HIGH,
                        "identical under %s; one copy will be edited alone and nothing "
                        "relates them" % ", ".join(sorted(roots)),
                    )
                )
    return tuple(found)


def suspect_counts(
    text: str,
    *,
    populations: Mapping[str, int],
    window: int = 3,
) -> Sequence[Suspect]:
    """Report integers in prose that sit within ``window`` words of a population name.

    Every finding is LOW confidence by construction: most integers near a noun
    are not counting it.  The caller decides what to surface, and presenting
    these as defects is how a cross-check earns its own dismissal.
    """
    if window < 1:
        raise ValueError("the window must be at least one word")
    if not populations:
        return ()

    lowered_populations = {name.lower(): count for name, count in populations.items()}
    found = []

    for index, line in enumerate((text or "").splitlines(), start=1):
        words = re.findall(r"[A-Za-z0-9_\-]+", line)
        lowered = [word.lower() for word in words]

        for position, word in enumerate(lowered):
            match = _NUMBER.fullmatch(word)
            if not match:
                continue
            if match.group("digits"):
                stated = int(match.group("digits"))
            else:
                stated = _WORD_NUMBERS[match.group("word").lower()]

            start = max(0, position - window)
            end = min(len(lowered), position + window + 1)
            for neighbour in lowered[start:position] + lowered[position + 1 : end]:
                actual = lowered_populations.get(neighbour)
                if actual is None:
                    continue
                if actual != stated:
                    found.append(
                        Suspect(
                            neighbour,
                            stated,
                            actual,
                            index,
                            line.strip(),
                            LOW,
                            "the prose states %d near %r and the population holds %d; "
                            "this detector is noisy by construction, so treat it as a "
                            "question rather than a finding" % (stated, neighbour, actual),
                        )
                    )
                break

    return tuple(found)
