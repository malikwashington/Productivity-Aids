"""Prove a harness will actually be found: tracked, not ignored, no personal paths.

Capability
    Check that the files a harness needs are tracked by version control, are not
    excluded by an ignore rule, and contain no path rooted in one person's home
    directory.

Design problem
    A harness -- a hook, a test runner, a gate script -- works for the person who
    wrote it and does not exist for anybody else.  Three causes, all of which
    leave the author's checkout working perfectly:

      * the file is untracked.  It runs locally and is absent from every clone,
        so the harness silently does not exist in CI or for colleagues.
      * the file is tracked *and* matched by an ignore rule.  It works today for
        whoever has it, and the next clean clone or the next tooling change drops
        it.  The combination is especially durable because each half looks fine
        on its own.
      * a path inside it is rooted in a home directory.  It resolves only on one
        machine, and the failure elsewhere is a confusing "file not found" rather
        than "this is somebody's personal path".

    All three are invisible from the inside, which is why the check has to be
    explicit rather than discovered by a colleague on their first day.

Shape
    check(required, *, tracked, ignore_patterns=(), contents=None) -> Report

    ``required`` names the paths the harness needs; ``tracked`` is the index.

Deliberately not
    Does not run a version-control command -- the index is supplied.  Does not
    read the filesystem.  Does not rewrite a path.  Does not judge whether the
    harness *works*, only whether it will be present to try.

Evidence
    Failure class 6 (trusting a channel that does not carry the guarantee).
    Observed where a harness was both tracked and ignore-listed, and where a
    runner path was rooted in one person's home directory.
"""

from __future__ import annotations

import fnmatch
import re
from pathlib import PurePosixPath
from typing import Iterable, Mapping, NamedTuple, Optional, Sequence, Tuple

UNTRACKED = "untracked"
TRACKED_AND_IGNORED = "tracked-and-ignored"
PERSONAL_PATH = "personal-home-path"

# Paths rooted in somebody's home directory, in the spellings that actually turn
# up in committed files.
HOME_PATH = re.compile(
    r"(?:(?<![\w/])~/)"  # ~/...
    r"|(?:/home/(?!runner\b|user\b)[A-Za-z0-9._-]+/)"
    r"|(?:/Users/[A-Za-z0-9._-]+/)"
    r"|(?:[A-Za-z]:[\\/]Users[\\/][A-Za-z0-9._-]+[\\/])"
)


class Finding(NamedTuple):
    kind: str
    path: str
    detail: str


class Report(NamedTuple):
    findings: Tuple[Finding, ...]
    checked: int

    @property
    def ok(self) -> bool:
        return not self.findings

    def of_kind(self, kind: str) -> Tuple[Finding, ...]:
        return tuple(f for f in self.findings if f.kind == kind)


def _matches(path: str, pattern: str) -> bool:
    cleaned = pattern.rstrip("/")
    if not cleaned:
        return False
    base = PurePosixPath(path).name
    if fnmatch.fnmatch(path, cleaned) or fnmatch.fnmatch(base, cleaned):
        return True
    if path.startswith(cleaned + "/"):
        return True
    return "/" not in cleaned and cleaned in PurePosixPath(path).parts[:-1]


def check(
    required: Sequence[str],
    *,
    tracked: Iterable[str],
    ignore_patterns: Sequence[str] = (),
    contents: Optional[Mapping[str, str]] = None,
) -> Report:
    """Check that every required path will be present, and carries no personal path.

    ``contents`` is optional; when supplied, each file's text is scanned for a
    home-rooted path.
    """
    if not required:
        raise ValueError(
            "no harness files were declared; a reachability check over nothing "
            "passes for every harness, including one that does not exist"
        )

    index = frozenset(tracked)
    findings = []

    for path in required:
        if path not in index:
            findings.append(
                Finding(
                    UNTRACKED,
                    path,
                    "required by the harness and not tracked; it runs for whoever has "
                    "it and does not exist in any other clone",
                )
            )
            continue

        matched = next((p for p in ignore_patterns if _matches(path, p)), None)
        if matched is not None:
            findings.append(
                Finding(
                    TRACKED_AND_IGNORED,
                    path,
                    "tracked and matched by ignore rule %r; each half looks fine on its "
                    "own, and the next clean clone or tooling change drops it" % matched,
                )
            )

    if contents:
        for path in sorted(contents):
            text = contents[path] or ""
            for index_, line in enumerate(text.splitlines(), start=1):
                match = HOME_PATH.search(line)
                if match:
                    findings.append(
                        Finding(
                            PERSONAL_PATH,
                            "%s:%d" % (path, index_),
                            "a path rooted in a home directory (%r) resolves on one "
                            "machine; elsewhere it fails as 'file not found' rather "
                            "than as somebody's personal path" % match.group(0),
                        )
                    )
                    break

    return Report(tuple(findings), len(required))


def assert_reachable(
    required: Sequence[str],
    *,
    tracked: Iterable[str],
    ignore_patterns: Sequence[str] = (),
    contents: Optional[Mapping[str, str]] = None,
) -> Report:
    """Raise when the harness will not be present for somebody else."""
    report = check(
        required, tracked=tracked, ignore_patterns=ignore_patterns, contents=contents
    )
    if report.findings:
        lines = "\n".join("  [%s] %s: %s" % (f.kind, f.path, f.detail) for f in report.findings)
        raise ValueError(
            "%d of %d harness path(s) will not be reachable:\n%s"
            % (len(report.findings), report.checked, lines)
        )
    return report
