"""Join a thing's own manifest against its row in a publishing catalog.

Capability
    Compare the fields a package declares about itself against the fields a
    separate catalog publishes about it, in both directions, and count the rows
    that cannot be checked at all rather than dropping them.

Design problem
    The same record exists twice: once in the thing's own manifest, once as a row
    in the catalog that advertises it.  Conventions reliably name one of the two
    as authoritative, and reliably check only that one.  Three classes of defect
    live in the gap:

      * a field that differs.  The catalog says version 2.1, the manifest says
        2.0, and which one a consumer believes depends on which one it read.
      * a row with no manifest.  The catalog advertises something that does not
        exist in the tree.  A discovery rule of the form "a folder with a
        manifest is a module" makes this invisible from the manifest side,
        because the thing simply is not a module.
      * a manifest with no row.  The thing exists and is not advertised, which is
        a shipping failure that no consumer can report, because consumers only
        see the catalog.

    And a fourth, which is why the unverifiable count has to be printed: some
    rows legitimately point at something outside the tree.  Those cannot be
    checked here, and silently excluding them turns "we checked 12 of 40" into
    "we checked everything".

Shape
    compare(manifests, catalog, *, fields, external=()) -> Report

    ``manifests`` and ``catalog`` map a name to a field mapping.  A Report
    carries mismatches, rows with no manifest, manifests with no row, and the
    unverifiable count, each as its own sequence.

Deliberately not
    Does not name either side authoritative -- a mismatch is reported as a
    mismatch, with both values, because choosing a winner here is the decision
    that produced the drift.  Does not read files.  Does not reconcile or write.
    Does not exclude an unverifiable row from the totals.

Evidence
    Failure class 3 (evidence that does not describe what shipped).  Observed
    where a catalog row and the package it advertised disagreed on a version for
    several releases, with both sides individually validated and green.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, NamedTuple, Sequence, Tuple

MISMATCH = "mismatch"
ROW_WITHOUT_MANIFEST = "row-without-manifest"
MANIFEST_WITHOUT_ROW = "manifest-without-row"
FIELD_ABSENT = "field-absent"


class Defect(NamedTuple):
    kind: str
    name: str
    field: str
    manifest_value: Any
    catalog_value: Any
    detail: str


class Report(NamedTuple):
    defects: Tuple[Defect, ...]
    checked: int
    unverifiable: Tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.defects

    def of_kind(self, kind: str) -> Tuple[Defect, ...]:
        return tuple(d for d in self.defects if d.kind == kind)

    def describe(self) -> str:
        return (
            "%d name(s) checked, %d unverifiable (declared external), %d defect(s)"
            % (self.checked, len(self.unverifiable), len(self.defects))
        )


def compare(
    manifests: Mapping[str, Mapping[str, Any]],
    catalog: Mapping[str, Mapping[str, Any]],
    *,
    fields: Sequence[str],
    external: Iterable[str] = (),
) -> Report:
    """Compare both sides over the declared fields.

    ``external`` names catalog rows that legitimately have no in-tree manifest.
    They are counted and reported, never skipped: a coverage number that excludes
    what it could not check is the defect this exists to prevent.
    """
    if not fields:
        raise ValueError(
            "no fields were declared for comparison; a parity check over no fields "
            "passes on every pair"
        )

    external_names = frozenset(external)
    defects = []
    checked = 0

    for name in sorted(set(manifests) | set(catalog)):
        in_manifest = name in manifests
        in_catalog = name in catalog

        if in_catalog and not in_manifest:
            if name in external_names:
                continue  # counted below, via the unverifiable sequence
            defects.append(
                Defect(
                    ROW_WITHOUT_MANIFEST,
                    name,
                    "",
                    None,
                    None,
                    "the catalog advertises this and the tree has no manifest for it; "
                    "a discovery rule keyed on the manifest cannot see this at all",
                )
            )
            continue

        if in_manifest and not in_catalog:
            defects.append(
                Defect(
                    MANIFEST_WITHOUT_ROW,
                    name,
                    "",
                    None,
                    None,
                    "the thing exists and is not advertised; no consumer can report "
                    "this, because consumers only see the catalog",
                )
            )
            continue

        checked += 1
        mine = manifests[name]
        theirs = catalog[name]
        for field in fields:
            has_mine = field in mine
            has_theirs = field in theirs
            if not has_mine or not has_theirs:
                defects.append(
                    Defect(
                        FIELD_ABSENT,
                        name,
                        field,
                        mine.get(field),
                        theirs.get(field),
                        "the field is declared for comparison and is missing from %s"
                        % ("the manifest" if not has_mine else "the catalog row"),
                    )
                )
                continue
            if mine[field] != theirs[field]:
                defects.append(
                    Defect(
                        MISMATCH,
                        name,
                        field,
                        mine[field],
                        theirs[field],
                        "the manifest says %r and the catalog says %r; which one a "
                        "consumer believes depends on which one it read"
                        % (mine[field], theirs[field]),
                    )
                )

    unverifiable = tuple(sorted(n for n in external_names if n in catalog and n not in manifests))
    return Report(tuple(defects), checked, unverifiable)


def assert_parity(
    manifests: Mapping[str, Mapping[str, Any]],
    catalog: Mapping[str, Mapping[str, Any]],
    *,
    fields: Sequence[str],
    external: Iterable[str] = (),
) -> Report:
    """Raise on any defect, with the unverifiable count in the message."""
    report = compare(manifests, catalog, fields=fields, external=external)
    if report.defects:
        lines = "\n".join(
            "  [%s] %s%s: %s"
            % (d.kind, d.name, "." + d.field if d.field else "", d.detail)
            for d in report.defects
        )
        raise ValueError("%s\n%s" % (report.describe(), lines))
    return report
