"""Capability: every parked thing cites an open row, in both directions -- so a deliberate omission is
distinguishable from an oversight, and a closed row cannot leave a marker behind.

Design problem:
    Work gets deliberately deferred, and the deferral is recorded twice: a marker in the code
    (`TODO`, `FIXME`, a stub that raises) and a row in a register (a decision log, an issue list, an
    open-questions table). Neither half refers to the other, so:

    - **A bare marker cannot be told from an oversight.** `# TODO: handle the multi-tenant case` might be
      a tracked decision with an owner and a date, or something somebody typed in 2023 and forgot. A
      reviewer has no way to tell, so all of them get treated the same way, which is to say ignored.
    - **A closed row leaves its markers behind.** The work was done, or the decision was reversed, and
      the markers stay -- now pointing at a resolved row. Anyone who follows one finds a closed ticket
      and concludes the marker is stale, which is right this time and trains them to assume it next time.
    - **A marker cites an id that does not exist.** A typo, a renumbering, a register that was split. The
      citation looks rigorous and resolves to nothing.

    Both directions are failures and that is the whole point: a marker citing an unknown id, and a marker
    citing a closed one. Checking only the first lets the register become a graveyard of closed rows with
    live markers pointing at them.

    One detail that is easy to leave out and makes the check worth running: the register parse needs its
    own floor. A register read with a changed table format yields zero rows, every id becomes "unknown",
    and the check either floods or -- if written the other way -- reports that every marker is fine
    because there is nothing to contradict it. A floor on the row count turns a format change into a
    loud failure instead of a silent one.

Shape:
    MARKER                                        -- the default pattern: TODO(ID-123)
    Register(rows)                                -- {id: status}
      .known / .open
    ParseTooThin                                  -- the register parse floor tripped
    parse_register(rows, *, floor) -> Register
    dangling(markers, register) -> list[str]
    find_markers(text, *, pattern=MARKER) -> list[tuple[int, str]]

Deliberately not:
    - It does not read files or walk a tree. Hand it text and rows; discovering either is per-project.
    - It does not parse an arbitrary register format. The row shape is the caller's, which is what lets
      this work against a Markdown table, a CSV, a tracker export or a YAML list.
    - It does not edit code or close rows.
    - It does not judge whether the omission was right. It establishes only that somebody decided.

Evidence:
    Failure class 5 (asserting more than you know). Drawn from a survey noting no marker-to-register gate
    existed in either direction anywhere in the estate -- while the register half, with a status
    vocabulary and bidirectional supersede links, already did. The embedded parse floor is noted there as
    the one place the original got it right.
"""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Mapping, NamedTuple, Sequence, Set, Tuple

__all__ = ["MARKER", "Register", "ParseTooThin", "parse_register", "dangling", "find_markers"]

#: `TODO(DEF-12)`, `FIXME(GH-4)`, `DEFER(ABC-999)`. The id is group 1.
MARKER = re.compile(r"\b(?:TODO|FIXME|DEFER|XXX|HACK)\(([A-Z][A-Z0-9]*-\d+)\)")

#: Status words that mean the row is settled. Compared case-insensitively against the status prefix, so
#: "done (2026-11)" and "Dropped - superseded" both read as closed.
CLOSED_PREFIXES = ("done", "dropped", "closed", "resolved", "withdrawn", "superseded")


class ParseTooThin(AssertionError):
    """The register parse produced fewer rows than the floor.

    An AssertionError because it reports that the *check* is broken, not the code: a changed table
    format yields zero rows, after which every marker looks unknown -- or, worse, every marker looks
    fine because nothing contradicts it.
    """


class Register(NamedTuple):
    """The parked-work register: every id, and which are still open."""

    rows: Dict[str, str]

    @property
    def known(self) -> Set[str]:
        return set(self.rows)

    @property
    def open(self) -> Set[str]:
        return {
            identifier
            for identifier, status in self.rows.items()
            if not str(status).strip().lower().startswith(CLOSED_PREFIXES)
        }


def parse_register(rows: Iterable[Tuple[str, str]], *, floor: int) -> Register:
    """Build a Register from `(id, status)` pairs, refusing a parse that produced too few.

    `floor` is the fewest rows a healthy register has. It is required and must be at least one: a
    register parsed to nothing is a format change, not a project with no deferred work, and the two have
    opposite responses.

    Raises ValueError on a duplicate id, because two rows for one id means the register has two answers
    about whether it is open.
    """
    if floor < 1:
        raise ValueError(
            f"floor must be at least 1, got {floor}; a register parsed to nothing is a format "
            "change, not a project with no deferred work"
        )
    table: Dict[str, str] = {}
    for identifier, status in rows:
        key = str(identifier).strip()
        if key in table:
            raise ValueError(
                f"{key} appears twice in the register; it would have two answers about being open"
            )
        table[key] = str(status)
    if len(table) < floor:
        raise ParseTooThin(
            f"parsed only {len(table)} register row(s), floor is {floor}; has the table format changed?"
        )
    return Register(rows=table)


def find_markers(text: str, *, pattern: "re.Pattern[str]" = MARKER) -> List[Tuple[int, str]]:
    """Every `(line number, cited id)` in `text`, in order. Line numbers start at 1."""
    found: List[Tuple[int, str]] = []
    for number, line in enumerate(str(text).splitlines(), 1):
        for identifier in pattern.findall(line):
            found.append((number, identifier))
    return found


def dangling(
    markers: Iterable[Tuple[str, int, str]],
    register: Register,
) -> List[str]:
    """Every marker that does not cite an open row, as `(where, line, id)` triples.

    Both directions are reported, because both are failures:

    - the cited id is not in the register at all -- the citation looks rigorous and resolves to nothing;
    - the cited id is in the register and closed -- the marker outlived its reason, and following it
      teaches the next reader that markers are stale.

    Returned sorted, so a report is stable between runs.
    """
    known = register.known
    live = register.open
    problems: List[str] = []

    for where, line, identifier in markers:
        if identifier not in known:
            problems.append(f"{where}:{line}: {identifier} is not in the register")
        elif identifier not in live:
            problems.append(
                f"{where}:{line}: {identifier} is closed; remove the marker or reopen the row"
            )
    return sorted(problems)


def unreferenced(markers: Iterable[Tuple[str, int, str]], register: Register) -> List[str]:
    """Open register rows that no marker cites, sorted.

    The third direction, and a weaker signal than the other two -- an open row with no marker may simply
    be work that has not started. Reported separately so a caller can warn rather than fail.
    """
    cited = {identifier for _where, _line, identifier in markers}
    return sorted(register.open - cited)
