"""Find exported symbols that no shipping code imports.

Capability
    Collect the names a set of modules defines at the top level and the names
    imported from those modules, and report the exports nothing outside tests
    uses -- distinguishing "used only by its own tests" from "used nowhere".

Design problem
    An exported symbol outlives its last caller.  The definition stays, its tests
    stay, and it reads as part of the interface -- so the next person extends it,
    documents it, or depends on it, all on the strength of its looking supported.

    Two distinctions decide whether this check is usable:

      * tests do not count as shipping use.  A function whose only importer is
        the test written beside it is the normal end state of a removed feature,
        and it is the case a plain unused-symbol scan calls live.
      * an export declared in ``__all__`` and defined nowhere is a separate
        finding.  It is not dead -- it is broken, and the import that reaches for
        it fails at import time, which is the worst moment.

    The check must also respect an explicit interface declaration.  A module that
    declares ``__all__`` has stated its exports, and a name outside that list
    being unused is not a finding: it was never offered.

Shape
    Module(path, defines, declares_all, imports_from)
    audit(modules, *, test_path_markers=("test",), public_only=True) -> Report

    ``imports_from`` maps a module path to the names imported from it, so the
    caller does the resolution and this does the bookkeeping.

Deliberately not
    Does not parse source or resolve an import graph -- the caller supplies both
    sides.  Does not delete.  Does not consider a dynamic lookup (``getattr`` on
    a module, an entry-point table, a plugin registry), which is why the result is
    a report and not an automatic removal.  Does not report private names unless
    asked.

Evidence
    Failure class 3 (evidence that does not describe what shipped).  Observed as
    exported helpers kept alive in every scan by the tests written beside them.
"""

from __future__ import annotations

from typing import Mapping, NamedTuple, Optional, Sequence, Tuple

UNUSED_EXPORT = "unused-export"
TEST_ONLY_EXPORT = "test-only-export"
DECLARED_NOT_DEFINED = "declared-not-defined"


class Module(NamedTuple):
    path: str
    defines: Tuple[str, ...]
    declares_all: Optional[Tuple[str, ...]] = None  # None means no __all__


class Finding(NamedTuple):
    kind: str
    module_path: str
    symbol: str
    importers: Tuple[str, ...]
    detail: str


class Report(NamedTuple):
    findings: Tuple[Finding, ...]
    symbols_examined: int

    @property
    def ok(self) -> bool:
        return not self.findings

    def of_kind(self, kind: str) -> Tuple[Finding, ...]:
        return tuple(f for f in self.findings if f.kind == kind)


def _is_test_path(path: str, markers: Sequence[str]) -> bool:
    lowered = path.lower()
    return any(marker.lower() in lowered for marker in markers)


def audit(
    modules: Sequence[Module],
    *,
    imports_from: Mapping[str, Mapping[str, Sequence[str]]],
    test_path_markers: Sequence[str] = ("test",),
    public_only: bool = True,
) -> Report:
    """Report exports nothing outside tests imports.

    ``imports_from`` maps an importing path to ``{module path: (names, ...)}``.
    """
    # Invert: module path -> symbol -> importing paths
    used: dict = {}
    for importer, targets in imports_from.items():
        for module_path, names in targets.items():
            for name in names:
                used.setdefault(module_path, {}).setdefault(name, []).append(importer)

    findings = []
    examined = 0

    for module in modules:
        defined = set(module.defines)

        if module.declares_all is not None:
            for name in module.declares_all:
                if name not in defined:
                    findings.append(
                        Finding(
                            DECLARED_NOT_DEFINED,
                            module.path,
                            name,
                            (),
                            "declared in __all__ and defined nowhere; the import that "
                            "reaches for it fails at import time",
                        )
                    )
            candidates = [name for name in module.declares_all if name in defined]
        else:
            candidates = sorted(defined)
            if public_only:
                candidates = [name for name in candidates if not name.startswith("_")]

        for symbol in candidates:
            examined += 1
            importers = tuple(sorted(used.get(module.path, {}).get(symbol, ())))
            shipping = tuple(p for p in importers if not _is_test_path(p, test_path_markers))
            tests = tuple(p for p in importers if _is_test_path(p, test_path_markers))

            if shipping:
                continue
            if tests:
                findings.append(
                    Finding(
                        TEST_ONLY_EXPORT,
                        module.path,
                        symbol,
                        tests,
                        "imported only by %s; this is the normal end state of a removed "
                        "feature, and a plain unused-symbol scan calls it live"
                        % ", ".join(tests),
                    )
                )
            else:
                findings.append(
                    Finding(
                        UNUSED_EXPORT,
                        module.path,
                        symbol,
                        (),
                        "exported and imported nowhere; it reads as part of the "
                        "interface, so the next person will extend it",
                    )
                )

    return Report(tuple(findings), examined)


def assert_no_dead_exports(
    modules: Sequence[Module],
    *,
    imports_from: Mapping[str, Mapping[str, Sequence[str]]],
    test_path_markers: Sequence[str] = ("test",),
    public_only: bool = True,
) -> Report:
    """Raise when an export has no shipping importer."""
    report = audit(
        modules,
        imports_from=imports_from,
        test_path_markers=test_path_markers,
        public_only=public_only,
    )
    if report.findings:
        lines = "\n".join(
            "  [%s] %s.%s: %s" % (f.kind, f.module_path, f.symbol, f.detail)
            for f in report.findings
        )
        raise ValueError(
            "%d of %d export(s) have no shipping importer:\n%s"
            % (len(report.findings), report.symbols_examined, lines)
        )
    return report
