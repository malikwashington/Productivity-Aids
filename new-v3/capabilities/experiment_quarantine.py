"""Make a parked experiment's isolation a test rather than a claim in prose.

Capability
    Extract the top-level module names a source tree imports and assert that none
    of them is in a declared quarantined set -- so "this experiment is isolated"
    becomes something that fails when it stops being true.

Design problem
    An experiment is parked.  Everybody agrees it is not part of the product, and
    the agreement lives in a paragraph in a readme.  Then something small is
    borrowed from it -- a helper, a constant table, one function that happened to
    be the right shape -- and the experiment is now a dependency nobody declared.

    The prose does not change.  It still says the experiment is parked, which
    makes it worse than no documentation at all: a reader deciding whether the
    experiment can be deleted reads the paragraph, believes it, and deletes it.

    The check has to run from the *importing* side, over the whole tree that
    claims not to depend on the quarantined code, because that is the direction
    the dependency travels.  Checking the experiment's own imports proves nothing
    about who imports it.

Shape
    imports_of(files) -> {module}
    check(files, *, quarantined) -> Report
    assert_isolated(files, *, quarantined) -> None

    ``files`` maps a path to Python source.  A Report carries the breaches with
    the path and line that imported the quarantined name, because the finding is
    only actionable with the line.

Deliberately not
    Does not resolve an import to a real module -- a name that does not exist is
    still a declared dependency and still a breach of the claim.  Does not follow
    a dynamic import, an ``importlib`` call, or a string passed to a loader; the
    docstring says so, because an isolation claim that depends on this check is
    overstated by exactly that much.  Does not read the filesystem.  Does not
    relax for test files: a test importing a quarantined experiment is how the
    experiment becomes undeletable.

Evidence
    Failure class 5 (asserting more than you know).  Observed where a parked
    experiment's helpers had become a product dependency while the readme still
    described it as isolated.
"""

from __future__ import annotations

import ast
from typing import Iterable, Mapping, NamedTuple, Sequence, Set, Tuple


class Breach(NamedTuple):
    path: str
    line_number: int
    module: str
    statement: str


class Report(NamedTuple):
    breaches: Tuple[Breach, ...]
    modules_imported: Tuple[str, ...]
    files_parsed: int
    unparsed: Tuple[Tuple[str, str], ...]

    @property
    def ok(self) -> bool:
        return not self.breaches and not self.unparsed


def _top_level(name: str) -> str:
    return (name or "").split(".")[0]


def imports_of(files: Mapping[str, str]) -> Set[str]:
    """Top-level module names imported anywhere in the supplied sources.

    A relative import (``from . import x``) is not a top-level name and is
    skipped: it cannot reach outside the package, so it cannot reach a
    quarantined tree by this route.
    """
    found: Set[str] = set()
    for path in sorted(files):
        try:
            tree = ast.parse(files[path] or "", filename=path)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found |= {_top_level(alias.name) for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and not node.level:
                name = _top_level(node.module or "")
                if name:
                    found.add(name)
    return found


def check(files: Mapping[str, str], *, quarantined: Iterable[str]) -> Report:
    """Find every import of a quarantined module, with its path and line.

    A file that does not parse is reported rather than skipped silently: an
    isolation claim cannot be made over source nobody could read.
    """
    forbidden = frozenset(_top_level(name) for name in quarantined if name)
    if not forbidden:
        raise ValueError(
            "no quarantined modules were declared; an isolation check over an empty "
            "set passes on every tree"
        )

    breaches = []
    imported: Set[str] = set()
    unparsed = []
    parsed = 0

    for path in sorted(files):
        source = files[path] or ""
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError as exc:
            unparsed.append((path, str(exc)))
            continue
        parsed += 1
        lines = source.splitlines()

        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [_top_level(alias.name) for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and not node.level:
                top = _top_level(node.module or "")
                names = [top] if top else []
            else:
                continue

            imported |= set(names)
            for name in names:
                if name in forbidden:
                    line_number = getattr(node, "lineno", 0)
                    statement = (
                        lines[line_number - 1].strip()
                        if 0 < line_number <= len(lines)
                        else ""
                    )
                    breaches.append(Breach(path, line_number, name, statement))

    return Report(
        tuple(breaches), tuple(sorted(imported)), parsed, tuple(unparsed)
    )


def assert_isolated(files: Mapping[str, str], *, quarantined: Sequence[str]) -> Report:
    """Raise when anything in the tree imports a quarantined module.

    This does not cover dynamic imports.  An isolation claim resting only on this
    check is overstated by exactly that much, and saying so is part of the claim.
    """
    report = check(files, quarantined=quarantined)
    if report.ok:
        return report

    lines = []
    for path, error in report.unparsed:
        lines.append("  %s: did not parse (%s)" % (path, error))
    for breach in report.breaches:
        lines.append(
            "  %s:%d imports %s -- %s"
            % (breach.path, breach.line_number, breach.module, breach.statement)
        )
    raise ValueError(
        "quarantine breached: %d import(s) of %s across %d parsed file(s):\n%s"
        % (
            len(report.breaches),
            ", ".join(sorted(set(b.module for b in report.breaches))) or "nothing",
            report.files_parsed,
            "\n".join(lines),
        )
    )
