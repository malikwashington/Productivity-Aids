"""Capability: compare prefixed identifiers by what they denote, and refuse to compare one whose
prefix you cannot resolve.

Design problem:
    Identifiers in real systems are prefixed: `core:Account`, `catalog.schema.table`,
    `urn:x:thing`, a registry alias, a package name with a vendor prefix. The prefix is a short
    stand-in for a longer namespace, and the same namespace routinely has more than one stand-in --
    two source files bind different short names to it, a migration introduces a second prefix
    alongside the first, a tool emits its own.

    Then something compares identifiers across sources: a report checks which expected items are
    present, a validator checks that every reference resolves, a diff checks two inventories against
    each other. If the comparison is done on the written form, everything from the second prefix is
    absent. Not an error -- *absent*. The report says the items are missing, which is a plausible
    enough finding that it gets investigated as a data problem rather than a comparison problem, and
    the investigation has no reason to suspect the prefix, because both forms look correct in
    isolation.

    One decision makes this failure mode almost inevitable, and it is the one everybody makes: when a
    prefix is not in the map, pass the identifier through unchanged. It feels tolerant. What it
    actually does is convert every unregistered or misspelled prefix into a value that compares equal
    to nothing, which is exactly the silent-absence bug -- and it also means the comparison can never
    tell you *why* nothing matched. An unresolvable prefix has to raise: it is a gap in the prefix
    map, which is a thing a human can fix in a minute once told.

    Two details follow from the same reasoning. A bare name with no prefix at all is not the same
    thing as a prefixed one and must not be silently given a default namespace unless the caller
    declared one -- an implicit default is the same bug with a nicer face. And the expansion has to be
    the comparison key, not a normalisation applied to one side: comparing an expanded form against a
    written form reintroduces the mismatch in a place that looks like it was handled.

Shape:
    UnknownPrefix                                  -- carries .prefix
    split(name) -> (prefix | None, local)
    expand(name, prefixes, *, default=None) -> str
    same(left, right, prefixes, *, default=None) -> bool
    canonicalise(names, prefixes, *, default=None) -> dict[written, expanded]

    `prefixes` maps a prefix to its namespace. Several prefixes may map to one namespace -- that is
    the aliasing case this exists for.

Deliberately not:
    - It does not fetch, resolve over the network, or validate that a namespace exists. Whether a
      namespace is real is a different question from whether two identifiers denote the same thing.
    - It does not parse URLs, IRIs or ARNs structurally. The separator and the prefix map are the
      caller's; this handles the one rule that gets the comparison wrong.
    - It does not case-fold or otherwise normalise the local part. Case significance differs per
      system -- it matters in an ontology class name and not in a SQL identifier -- and guessing would
      merge two distinct things or split one.
    - It does not supply a default namespace. If bare names mean something in your data, say so with
      `default`, so the assumption is written down at the call site.

Evidence:
    Failure class 1 (a silent, plausible-looking wrong result). Drawn from an ontology-generation
    diagnostic whose anchor identifiers arrive from two source files under two namespaces, and whose
    report fields must use the canonical form "so they line up with what the passes actually emitted;
    comparing against a hardcoded prefix silently reported every match from the other namespace as
    missing".
"""
from __future__ import annotations

from typing import Dict, Iterable, Mapping, Optional, Tuple

__all__ = ["UnknownPrefix", "split", "expand", "same", "canonicalise"]


class UnknownPrefix(KeyError):
    """An identifier's prefix is not in the prefix map.

    Raised rather than passed through, because passing through turns a gap in the map into an
    identifier that matches nothing -- which reads as "the item is missing" and sends someone looking
    in the wrong place. `.prefix` names what to add to the map.
    """

    def __init__(self, prefix: str, name: str) -> None:
        self.prefix = prefix
        super().__init__(
            f"prefix {prefix!r} in {name!r} is not in the prefix map; add it rather than comparing "
            "the written form, which would match nothing and read as an absent item"
        )


def split(name: str, separator: str = ":") -> Tuple[Optional[str], str]:
    """Split `name` into its prefix and local part. The prefix is None when there is none.

    Splits on the *first* separator only, so a local part containing the separator survives intact.
    An empty prefix (a name starting with the separator) is treated as no prefix, which is the
    convention in most prefixed-name formats.
    """
    text = str(name)
    prefix, found, local = text.partition(separator)
    if not found or not prefix:
        return None, text if not found else local
    return prefix, local


def expand(
    name: str,
    prefixes: Mapping[str, str],
    *,
    default: Optional[str] = None,
    separator: str = ":",
) -> str:
    """The namespace-qualified form of `name`: its prefix replaced by the namespace it binds to.

    A bare name -- no prefix -- is returned unchanged unless `default` is given, in which case it is
    qualified with that namespace. Leaving it unchanged by default is deliberate: silently applying a
    namespace nobody declared is the same silent-absence bug with better manners.

    Raises UnknownPrefix when the prefix is not in the map.
    """
    prefix, local = split(name, separator)
    if prefix is None:
        return f"{default}{local}" if default is not None else local
    if prefix not in prefixes:
        raise UnknownPrefix(prefix, str(name))
    return f"{prefixes[prefix]}{local}"


def same(
    left: str,
    right: str,
    prefixes: Mapping[str, str],
    *,
    default: Optional[str] = None,
    separator: str = ":",
) -> bool:
    """Whether two written identifiers denote the same thing.

    Both sides are expanded before comparing. Expanding only one side -- normalising "the incoming
    value" against a hardcoded expected string -- is the mistake this replaces, and it fails in a way
    that looks handled.

    Raises UnknownPrefix if either side's prefix is unresolvable, so a typo in a prefix surfaces as a
    prefix problem rather than as a non-match.
    """
    return expand(left, prefixes, default=default, separator=separator) == expand(
        right, prefixes, default=default, separator=separator
    )


def canonicalise(
    names: Iterable[str],
    prefixes: Mapping[str, str],
    *,
    default: Optional[str] = None,
    separator: str = ":",
) -> Dict[str, str]:
    """Map each written name to its expanded form, for building a comparable index.

    Keeping the written form as the key is what lets a report say "`alt_anchor:Thing` is missing"
    rather than printing an expanded IRI nobody recognises, while still comparing on the expanded
    value. A report that can only speak in canonical form is accurate and unreadable.

    Raises UnknownPrefix on the first unresolvable name, naming it -- so one missing prefix
    registration does not come back as a hundred absent items.
    """
    return {
        str(name): expand(name, prefixes, default=default, separator=separator) for name in names
    }
