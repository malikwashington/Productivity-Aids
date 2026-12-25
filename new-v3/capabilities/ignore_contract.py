"""An ignore list is a claim; the tracked index is the evidence. Compare them.

Capability
    Compare the paths a version-control index actually tracks against the
    patterns an ignore file claims to exclude, and flag tracked paths that are
    ignore-listed, secret-shaped, or editor lock files.

Design problem
    Configuration describing intent is not proof of state.  An ignore file says
    which paths are excluded; it does not say which paths are tracked, and the
    two disagree constantly -- because an ignore rule has no effect on a path
    that was already added.  Somebody adds a file, somebody else adds the rule
    that should have prevented it, and both are satisfied: the rule is present,
    and the file is still in every clone.

    Reviewing the ignore file finds nothing.  Reviewing the index finds it in a
    second, and nothing reviews the index, because the ignore file is the thing
    that looks like the control.

    Two adjacent classes are worth the same sweep, because they are found the
    same way and nobody looks for them either:

      * secret-shaped basenames.  The usual forbidden-paths list covers the
        dotted spellings of an environment file and misses a bare ``env``, a
        ``credentials``, a keystore, a registry configuration file.
      * editor lock files.  They are transient, they get committed by accident,
        and some of them abort a history-wide content scan -- so their presence
        silently disables a different control.

    The output must be safe to print, which means path and reason only.  A
    finding that quotes the content it found is a finding nobody can paste into a
    ticket.

Shape
    scan(tracked_paths, *, ignore_patterns=()) -> [Violation]
    parse_ignore(text) -> (patterns, negations)

    ``tracked_paths`` is the index, supplied by the caller.  Negated patterns are
    parsed and returned separately rather than applied, because a negation
    re-includes a path on purpose and treating it as an ignore rule would report
    every deliberately-tracked file.

Deliberately not
    Never reads file content, so the output is always safe to print.  Does not
    run a version-control command -- the index is passed in, which keeps this
    testable and keeps the subprocess decision with the caller.  Does not edit
    the ignore file or untrack anything.  Does not judge whether a secret-shaped
    name actually holds a secret.

Evidence
    Failure class 4 (identity in artifacts that outlive their access controls)
    and class 2.  Observed where a forbidden-paths list covered the dotted
    environment-file spellings and a bare ``env`` file survived every scan.
"""

from __future__ import annotations

import fnmatch
from pathlib import PurePosixPath
from typing import Iterable, NamedTuple, Sequence, Tuple

TRACKED_BUT_IGNORED = "tracked-but-ignore-listed"
SECRET_SHAPED = "secret-shaped-basename"
LOCK_FILE = "editor-lock-file"

SECRET_BASENAMES = frozenset(
    {
        "env",
        "credentials",
        "credential",
        "secrets",
        "secret",
        "id_rsa",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
        ".npmrc",
        ".netrc",
        ".pypirc",
        ".htpasswd",
    }
)

SECRET_SUFFIXES = (
    ".pem",
    ".key",
    ".pfx",
    ".jks",
    ".keystore",
    ".p12",
    ".ppk",
    ".kdbx",
)

# Lock files from office-suite editors.  Beyond being accidental commits, some
# tooling aborts a history-wide content scan on encountering them, so their
# presence silently disables a different control.
LOCK_PATTERNS = ("~$*", ".~lock.*", "*.swp", ".#*")


class Violation(NamedTuple):
    path: str
    reason: str
    kind: str


def parse_ignore(text: str) -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
    """Split an ignore file into patterns and negations.

    Negations are returned rather than applied: a negation re-includes a path on
    purpose, and treating it as an ignore rule would report every file the author
    deliberately tracked.
    """
    patterns = []
    negations = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("!"):
            negations.append(line[1:].strip())
        else:
            patterns.append(line)
    return tuple(patterns), tuple(negations)


def _matches(path: str, pattern: str) -> bool:
    cleaned = pattern.rstrip("/")
    if not cleaned:
        return False
    base = PurePosixPath(path).name
    if fnmatch.fnmatch(path, cleaned) or fnmatch.fnmatch(base, cleaned):
        return True
    if path.startswith(cleaned + "/"):
        return True
    # A bare directory name anywhere in the path, which is how most ignore files
    # are written.
    return "/" not in cleaned and cleaned in PurePosixPath(path).parts[:-1]


def _is_secret_shaped(base: str) -> bool:
    lowered = base.lower()
    if lowered in SECRET_BASENAMES:
        return True
    if lowered.startswith(".env") or lowered.endswith(".env"):
        return True
    return lowered.endswith(SECRET_SUFFIXES)


def scan(
    tracked_paths: Iterable[str],
    *,
    ignore_patterns: Sequence[str] = (),
    negations: Sequence[str] = (),
) -> Sequence[Violation]:
    """Compare the index against the ignore claim.

    Every finding carries a path and a reason and no content, so the whole result
    is safe to print into a ticket.
    """
    excused = tuple(negations)
    found = []

    for path in sorted(set(tracked_paths)):
        base = PurePosixPath(path).name

        if _is_secret_shaped(base):
            found.append(
                Violation(
                    path,
                    "the basename matches a credential-bearing shape; this is in every "
                    "clone and in the history",
                    SECRET_SHAPED,
                )
            )

        if any(fnmatch.fnmatch(base, pattern) for pattern in LOCK_PATTERNS):
            found.append(
                Violation(
                    path,
                    "an editor lock file is tracked; besides being accidental, it can "
                    "abort a history-wide content scan and silently disable it",
                    LOCK_FILE,
                )
            )

        if any(_matches(path, pattern) for pattern in excused):
            continue

        for pattern in ignore_patterns:
            if _matches(path, pattern):
                found.append(
                    Violation(
                        path,
                        "tracked, and the ignore file claims to exclude it via %r; an "
                        "ignore rule has no effect on a path already added" % pattern,
                        TRACKED_BUT_IGNORED,
                    )
                )
                break

    return tuple(found)


def assert_contract(
    tracked_paths: Iterable[str],
    *,
    ignore_patterns: Sequence[str] = (),
    negations: Sequence[str] = (),
) -> None:
    """Raise when the index and the ignore claim disagree."""
    found = scan(tracked_paths, ignore_patterns=ignore_patterns, negations=negations)
    if found:
        lines = "\n".join("  [%s] %s: %s" % (v.kind, v.path, v.reason) for v in found)
        raise ValueError("%d tracked path(s) contradict the ignore claim:\n%s" % (len(found), lines))
