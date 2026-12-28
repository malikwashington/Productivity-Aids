"""Make a parked experiment's isolation a test rather than a claim in prose.

Capability
    Extract the modules a source tree imports and assert that none of them is in a
    declared quarantined set -- so "this experiment is isolated" becomes something
    that fails when it stops being true.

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
    assert_isolated(files, *, quarantined) -> Report

    ``files`` maps a path to Python source.  ``quarantined`` names dotted modules,
    and an import breaches when its full dotted name is one of them or lies under
    one: ``pkg.experiments`` and ``pkg.experiments.helper`` do, ``pkg.experiments_v2``
    and a bare ``pkg`` do not (b1 D20).  ``from pkg import experiments`` is
    ``pkg.experiments``, because a from-import may name a submodule.  A Report
    carries the breaches with the path and line, because the finding is only
    actionable with the line.  Its verdict is FAIL on a breach, UNREADABLE when a
    file does not parse, and INCONCLUSIVE when no file was scanned: an isolation
    claim over nothing is not a pass.

Deliberately not
    Does not resolve an import to a real module -- a name that does not exist is
    still a declared dependency and still a breach of the claim.  Does not place
    a relative import, which needs the file's package.  Does not follow a dynamic
    import, an ``importlib`` call, or a string passed to a loader; the docstring
    says so, because an isolation claim that depends on this check is overstated
    by exactly that much.  Does not read the filesystem.  Does not relax for test
    files: a test importing a quarantined experiment is how the experiment becomes
    undeletable.

Evidence
    Failure class 5 (asserting more than you know).  Observed where a parked
    experiment's helpers had become a product dependency while the readme still
    described it as isolated.
"""

from __future__ import annotations

import ast
import re
from typing import Iterable, Iterator, List, Mapping, NamedTuple, Set, Tuple

from ground_rules.errors import EmptyInput, InputError, Unsatisfied
from ground_rules.require import require_names
from ground_rules.verdict import PASS, from_counts

from ._inputs import require_sources
from ._parse import Unparseable, parse_python

__all__ = ["Breach", "Report", "Breached", "imports_of", "check", "assert_isolated"]

_DOTTED = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$")


class Breach(NamedTuple):
    path: str
    line_number: int
    module: str          # the quarantined name the statement imports, or lies under
    statement: str


class Report(NamedTuple):
    breaches: Tuple[Breach, ...]
    modules_imported: Tuple[str, ...]      # top-level names, sorted
    files_parsed: int
    unparsed: Tuple[Tuple[str, str], ...]

    @property
    def verdict(self) -> str:
        return from_counts(checked=self.files_parsed, failed=len(self.breaches), unreadable=len(self.unparsed))

    @property
    def ok(self) -> bool:
        return self.verdict == PASS


class Breached(Unsatisfied):
    """The isolation claim does not hold: an import of a quarantined module, an unreadable file, or
    nothing scanned. `.result` is the Report."""


def _top_level(name: str) -> str:
    return (name or "").split(".")[0]


def _imported(node: ast.AST) -> Iterator[Tuple[str, Tuple[str, ...]]]:
    """(module, names under it that could be submodules) for an absolute import statement."""
    if isinstance(node, ast.Import):
        for alias in node.names:
            yield alias.name, ()
    elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
        yield node.module, tuple(a.name for a in node.names if a.name != "*")


def _under(name: str, quarantined: str) -> bool:
    return name == quarantined or name.startswith(quarantined + ".")


def _dotted_names(node: ast.AST) -> List[str]:
    """Every dotted name the statement reaches: the module, and each from-imported name under it."""
    found = []
    for module, names in _imported(node):
        found.append(module)
        found.extend("%s.%s" % (module, name) for name in names)
    return found


def _breaching(node: ast.AST, forbidden: Tuple[str, ...]) -> List[str]:
    """The quarantined names this statement imports, each once. A from-import is its module, and also
    each name it imports under that module, since a name may be a submodule."""
    hits: List[str] = []
    for quarantined in forbidden:
        if quarantined not in hits and any(_under(name, quarantined) for name in _dotted_names(node)):
            hits.append(quarantined)
    return hits


def imports_of(files: Mapping[str, str]) -> Set[str]:
    """Top-level module names imported anywhere in the supplied sources.

    A relative import (``from . import x``) is not a top-level name and is skipped: it cannot reach
    outside the package. A source that does not parse raises InputError naming the file, because a set
    built over fewer files than were supplied would read as complete, and no files at all is EmptyInput.
    """
    sources = require_sources(files)
    if not sources:
        raise EmptyInput("files is empty; there is no source to read imports from")
    found: Set[str] = set()
    for path, source in sorted(sources.items()):
        for node in ast.walk(parse_python(source, filename=path)):
            found |= {_top_level(name) for name in _dotted_names(node)} - {""}
    return found


def check(files: Mapping[str, str], *, quarantined: Iterable[str]) -> Report:
    """Find every import of a quarantined module, with its path and line.

    A file that does not parse is reported rather than skipped silently: an isolation claim cannot be
    made over source nobody could read. No quarantined names is an EmptyInput, since a check over an
    empty set passes on every tree.
    """
    sources = require_sources(files)
    forbidden = require_names(quarantined, what="quarantined")
    for name in forbidden:
        if not _DOTTED.match(name):
            raise InputError("quarantined names a dotted module, not %r" % (name,))

    breaches: List[Breach] = []
    imported: Set[str] = set()
    unparsed: List[Tuple[str, str]] = []
    parsed = 0

    for path in sorted(sources):
        source = sources[path]
        try:
            tree = parse_python(source, filename=path)
        except Unparseable as exc:
            unparsed.append((path, exc.detail))
            continue
        parsed += 1
        lines = source.splitlines()
        for node in ast.walk(tree):
            imported |= {_top_level(name) for name in _dotted_names(node)} - {""}
            for name in _breaching(node, forbidden):
                line_number = getattr(node, "lineno", 0)
                statement = lines[line_number - 1].strip() if 0 < line_number <= len(lines) else ""
                breaches.append(Breach(path, line_number, name, statement))

    return Report(tuple(breaches), tuple(sorted(imported)), parsed, tuple(unparsed))


def assert_isolated(files: Mapping[str, str], *, quarantined: Iterable[str]) -> Report:
    """Raise `Breached` unless the tree was scanned and nothing in it imports a quarantined module.

    This does not cover dynamic imports.  An isolation claim resting only on this check is overstated
    by exactly that much, and saying so is part of the claim.
    """
    report = check(files, quarantined=quarantined)
    if report.ok:
        return report

    lines = ["  %s: did not parse (%s)" % (path, error) for path, error in report.unparsed]
    for breach in report.breaches:
        lines.append("  %s:%d imports %s -- %s" % (breach.path, breach.line_number, breach.module, breach.statement))
    if not lines:
        lines.append("  no file was scanned, so nothing was shown to be isolated")
    raise Breached(
        "quarantine not shown: %d import(s) of %s across %d parsed file(s):\n%s"
        % (len(report.breaches), ", ".join(sorted(set(b.module for b in report.breaches))) or "nothing",
           report.files_parsed, "\n".join(lines)),
        verdict=report.verdict, result=report)
