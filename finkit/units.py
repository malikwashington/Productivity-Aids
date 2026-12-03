"""The units an inline XBRL page declares, read without an XBRL library.

Every reported number names a unit by id (`unitRef="usd"`), and the id means
nothing until it is resolved: `usd` could be declared as `iso4217:USD`, as a
company's own `custom:USD`, or as USD per share. `read_units(page)` returns
unit id -> `Unit` for the declarations inside the page's ix:header.

What it handles, because real filings do all of it:
- Prefixes are resolved through the xmlns declarations in scope at the
  measure, so `iso4217:USD` and `currency:USD` are one measure when both
  prefixes name the ISO 4217 namespace. Prefixes compare without case, as
  html.parser lowercases attribute names.
- `xbrli:divide` with `unitNumerator` / `unitDenominator` (USD per share).
- Measures are sorted, so declaration order does not change a unit; repeated
  measures are kept.
- An id declared twice with different measures is kept with `conflict=True`
  and is never USD. An identical repeat is not a conflict.
- Some filings use the `ix:` prefix without declaring it; an undeclared
  `ix:header` still counts as the header.

Units outside the ix:header are ignored: only the header's declarations are
the ones a fact can refer to.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Dict, List, Optional, Tuple

__all__ = ["ISO4217", "XBRLI", "Measure", "Unit", "read_units"]

ISO4217 = "http://www.xbrl.org/2003/iso4217"
XBRLI = "http://www.xbrl.org/2003/instance"
_INLINE = {
    "http://www.xbrl.org/2008/inlineXBRL",
    "http://www.xbrl.org/2013/inlineXBRL",
}
_VOID = frozenset(
    "area base br col embed hr img input link meta param source track wbr".split()
)


@dataclass(frozen=True)
class Measure:
    namespace: str
    local: str


@dataclass(frozen=True)
class Unit:
    numerator: Tuple[Measure, ...]
    denominator: Tuple[Measure, ...]
    conflict: bool

    def label(self) -> str:
        """Local names only, e.g. "USD/shares"; for display, not comparison."""
        numerator = "*".join(measure.local for measure in self.numerator)
        if self.denominator:
            denominator = "*".join(measure.local for measure in self.denominator)
            return f"{numerator}/{denominator}"
        return numerator

    def is_usd(self) -> bool:
        """Exactly iso4217:USD: not a custom USD, not USD per share, not a conflict."""
        return (
            not self.conflict
            and not self.denominator
            and self.numerator == (Measure(ISO4217, "USD"),)
        )


def _expand(name: str, namespaces: Dict[str, str]) -> Tuple[str, str]:
    prefix, separator, local = name.partition(":")
    if not separator:
        return namespaces.get("", ""), prefix
    return namespaces.get(prefix.lower(), ""), local


@dataclass
class _Element:
    tag: str
    namespaces: Dict[str, str]
    in_header: bool
    unit_id: Optional[str]
    measures: List[Measure] = field(default_factory=list)
    measure_text: Optional[List[str]] = None
    denominator: List[Measure] = field(default_factory=list)
    divided: bool = False
    divide_owner: Optional["_Element"] = None
    is_divide_side: bool = False


class _UnitParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.elements: List[_Element] = []
        self.units: Dict[str, Unit] = {}

    def handle_starttag(self, tag, attrs) -> None:
        if tag in _VOID:
            return
        parent = self.elements[-1] if self.elements else None
        namespaces = parent.namespaces.copy() if parent else {}
        for name, value in attrs:
            if name == "xmlns" or name.startswith("xmlns:"):
                namespaces[name[6:]] = value or ""
        namespace, local = _expand(tag, namespaces)
        header = local == "header" and (
            namespace in _INLINE or (tag == "ix:header" and "ix" not in namespaces)
        )
        in_header = header or (parent is not None and parent.in_header)
        unit_id = None
        if in_header and (namespace, local) == (XBRLI, "unit"):
            unit_id = dict(attrs).get("id")
        element = _Element(tag, namespaces, in_header, unit_id)
        if parent and namespace == XBRLI:
            if local == "divide" and parent.unit_id:
                parent.divided = True
                parent.measures.clear()
                element.divide_owner = parent
            elif parent.divide_owner and local in {"unitnumerator", "unitdenominator"}:
                element.is_divide_side = True
                owner = parent.divide_owner
                # Shares the owner's list, so measures read under this side land on the unit.
                element.measures = owner.measures if local == "unitnumerator" else owner.denominator
            elif local == "measure" and (
                parent.is_divide_side or (parent.unit_id and not parent.divided)
            ):
                element.measure_text = []
        self.elements.append(element)

    def handle_data(self, data: str) -> None:
        if self.elements and self.elements[-1].measure_text is not None:
            self.elements[-1].measure_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self.elements) - 1, -1, -1):
            element = self.elements[index]
            if element.tag == tag:
                del self.elements[index:]
                break
        else:
            return
        if element.measure_text is not None:
            name = "".join(element.measure_text).strip()
            if name:
                namespace, local = _expand(name, element.namespaces)
                self.elements[-1].measures.append(Measure(namespace, local))
        if element.unit_id and (element.measures or element.divided):
            numerator = tuple(sorted(
                element.measures, key=lambda measure: (measure.namespace, measure.local)
            ))
            denominator = tuple(sorted(
                element.denominator, key=lambda measure: (measure.namespace, measure.local)
            ))
            first = self.units.get(element.unit_id)
            if first is None:
                self.units[element.unit_id] = Unit(numerator, denominator, False)
            elif not first.conflict and (first.numerator, first.denominator) != (numerator, denominator):
                self.units[element.unit_id] = Unit(first.numerator, first.denominator, True)


def read_units(page) -> Dict[str, Unit]:
    """Unit id -> unit, from the unit declarations in one page (bytes or str;
    bytes are decoded as UTF-8 with bad bytes replaced)."""
    if isinstance(page, bytes):
        page = page.decode("utf-8", errors="replace")
    parser = _UnitParser()
    parser.feed(page)
    parser.close()
    return parser.units
