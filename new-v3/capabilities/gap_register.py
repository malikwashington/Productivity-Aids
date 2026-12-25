"""A register of open gaps with never-reused identifiers and a strict answer round-trip.

Capability
    Mint monotonic identifiers for open items, accept answers back only against
    identifiers that are genuinely open, and refuse -- writing nothing -- when an
    answer names anything else.

Design problem
    Work is parcelled out as a numbered list and answers come back later, keyed
    by number.  Two failures follow, both of which corrupt the record silently:

      * the next identifier is computed as "one more than the highest on disk".
        Delete or archive the newest row and the next item reuses its identifier.
        Now two different things have worn the same id, and any answer referring
        to it is ambiguous forever.  A register needs a counter that only ever
        goes up, stored separately from the rows, because the rows are the thing
        that gets pruned.
      * an answer arrives for an id that is closed, struck, or was never issued.
        The tempting handling is to accept it anyway -- the content looks fine,
        and rejecting it loses work.  But an answer to a question nobody asked is
        not evidence about anything, and filing it under a closed row rewrites a
        settled record.  So that case must write *nothing at all* and say so, not
        write what it can and report a warning.

    Matching strictly by identifier rather than by restated text is the other
    half: text drifts between the asking and the answering, and matching on it
    quietly attaches an answer to the wrong row.

Shape
    Register(issued, rows, counter)  -- immutable; every operation returns a new one
    open_item(register, statement, *, owner) -> (register, item_id)
    answer(register, item_id, resolution) -> register   (raises on a closed id)
    strike(register, item_id, reason) -> register
    audit(register) -> [Defect]

Deliberately not
    Does not renumber, compact, or reuse.  Does not match an answer by text.
    Does not accept an answer for a struck or closed item, even a correct one.
    Does not store the counter inside the rows.  Does no I/O -- serialisation is
    the caller's, and the counter must be persisted with the rows.

Evidence
    Failure class 4 (destroying a record that outlives its context) and class 1
    (silent wrong result).  The identifier-reuse defect is observed: a max-plus-one
    scheme over the rows on disk reissued an identifier the week after a row was
    archived.
"""

from __future__ import annotations

from typing import Mapping, NamedTuple, Optional, Sequence, Tuple

OPEN = "open"
ANSWERED = "answered"
STRUCK = "struck"

_CLOSED = frozenset({ANSWERED, STRUCK})


class Item(NamedTuple):
    id: str
    statement: str
    owner: str
    status: str
    resolution: Optional[str] = None
    struck_reason: Optional[str] = None


class Register(NamedTuple):
    counter: int
    items: Tuple[Item, ...]
    prefix: str = "GAP"
    width: int = 4

    def by_id(self, item_id: str) -> Optional[Item]:
        for item in self.items:
            if item.id == item_id:
                return item
        return None

    def open_ids(self) -> Tuple[str, ...]:
        return tuple(item.id for item in self.items if item.status == OPEN)


class Defect(NamedTuple):
    item_id: str
    detail: str


class NotOpen(ValueError):
    """An answer named an identifier that is not open.  Nothing was written."""


def empty(prefix: str = "GAP", *, width: int = 4) -> Register:
    """A register with no rows and a counter at zero."""
    if not prefix:
        raise ValueError("a register needs an identifier prefix")
    if width < 1:
        raise ValueError("identifier width must be at least 1")
    return Register(counter=0, items=(), prefix=prefix, width=width)


def _format_id(prefix: str, number: int, width: int) -> str:
    return "%s-%0*d" % (prefix, width, number)


def open_item(
    register: Register,
    statement: str,
    *,
    owner: str,
) -> Tuple[Register, str]:
    """Mint the next identifier and add an open row.

    The counter advances from its own stored value, never from the highest
    identifier present in the rows, so pruning a row cannot reissue its id.
    """
    if not statement.strip():
        raise ValueError("an open item must state what is missing")
    if not owner.strip():
        raise ValueError(
            "an open item must name an owner; a gap with no owner is a note, not a gap"
        )

    number = register.counter + 1
    item_id = _format_id(register.prefix, number, register.width)
    if register.by_id(item_id) is not None:
        # Defensive: only reachable if a caller rebuilt a register with a counter
        # behind its own rows, which is exactly the corruption this prevents.
        raise ValueError(
            "identifier %s is already present; the counter is behind the rows, "
            "which is how an identifier gets reused" % item_id
        )

    item = Item(id=item_id, statement=statement.strip(), owner=owner.strip(), status=OPEN)
    return Register(counter=number, items=register.items + (item,)), item_id


def answer(register: Register, item_id: str, resolution: str) -> Register:
    """Record a resolution against an open identifier.

    Raises ``NotOpen`` and writes nothing when the identifier is unknown, struck
    or already answered.  Partial acceptance is not offered: an answer to a
    question nobody asked is not evidence about anything.
    """
    if not resolution.strip():
        raise ValueError("an answer must carry a resolution")

    item = register.by_id(item_id)
    if item is None:
        raise NotOpen(
            "%s was never issued by this register; nothing written. Open ids: %s"
            % (item_id, ", ".join(register.open_ids()) or "none")
        )
    if item.status in _CLOSED:
        raise NotOpen(
            "%s is %s, not open; nothing written -- filing an answer against a "
            "settled row rewrites the record" % (item_id, item.status)
        )

    replaced = item._replace(status=ANSWERED, resolution=resolution.strip())
    items = tuple(replaced if existing.id == item_id else existing for existing in register.items)
    return register._replace(items=items)


def strike(register: Register, item_id: str, reason: str) -> Register:
    """Strike an open item: it is no longer sought, and the row stays legible."""
    if not reason.strip():
        raise ValueError("striking an item must state why")

    item = register.by_id(item_id)
    if item is None:
        raise NotOpen("%s was never issued by this register; nothing written" % item_id)
    if item.status in _CLOSED:
        raise NotOpen("%s is already %s; nothing written" % (item_id, item.status))

    replaced = item._replace(status=STRUCK, struck_reason=reason.strip())
    items = tuple(replaced if existing.id == item_id else existing for existing in register.items)
    return register._replace(items=items)


def audit(register: Register) -> Sequence[Defect]:
    """Report rows whose status and content disagree."""
    defects = []
    seen = set()
    for item in register.items:
        if item.id in seen:
            defects.append(Defect(item.id, "the identifier appears more than once"))
        seen.add(item.id)

        if item.status == OPEN and (item.resolution or item.struck_reason):
            defects.append(
                Defect(item.id, "the row is open but already carries a resolution")
            )
        if item.status == ANSWERED and not item.resolution:
            defects.append(Defect(item.id, "the row is answered but carries no resolution"))
        if item.status == STRUCK and not item.struck_reason:
            defects.append(Defect(item.id, "the row is struck but carries no reason"))
        if item.status == STRUCK and item.resolution:
            defects.append(
                Defect(item.id, "a struck row still carries an answer, so it reads as active")
            )
        if item.status not in (OPEN, ANSWERED, STRUCK):
            defects.append(Defect(item.id, "unknown status %r" % item.status))

    highest = 0
    for item in register.items:
        tail = item.id.rsplit("-", 1)[-1]
        if tail.isdigit():
            highest = max(highest, int(tail))
    if highest > register.counter:
        defects.append(
            Defect(
                "<counter>",
                "the counter is %d but the rows reach %d; the next identifier would "
                "be reused" % (register.counter, highest),
            )
        )

    return tuple(defects)


def restore(
    counter: int, items: Sequence[Item], *, prefix: str = "GAP", width: int = 4
) -> Register:
    """Rebuild a register from persisted state, refusing a counter behind its rows.

    The counter must be persisted alongside the rows.  Deriving it from the rows
    on load is the identifier-reuse defect, reintroduced at the one moment it is
    hardest to see.
    """
    register = Register(counter=counter, items=tuple(items), prefix=prefix, width=width)
    defects = [d for d in audit(register) if d.item_id == "<counter>"]
    if defects:
        raise ValueError(defects[0].detail)
    return register


def summary(register: Register) -> Mapping[str, int]:
    counts = {OPEN: 0, ANSWERED: 0, STRUCK: 0}
    for item in register.items:
        if item.status in counts:
            counts[item.status] += 1
    return counts
