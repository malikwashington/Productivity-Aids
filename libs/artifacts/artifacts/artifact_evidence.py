"""Capability: bind an evidence record to the exact bytes it describes.

Design problem:
    A report computed before the last pass that mutates an artifact describes a state of the world
    that no longer exists. If that report is the promotion criterion, promotion is decided on stale
    evidence -- and because nothing ties the report to the bytes, the error is invisible and repeats
    for as long as the pipeline ordering stands.

    The fix is not discipline about ordering, which decays. It is to make the report carry the
    digest of what it described, and to make a digest mismatch a hard failure at the moment of use.
    Then a mis-ordered pipeline fails loudly the first time instead of silently forever.

    Paths are recorded relative to a caller-supplied root, which also keeps the absolute path of
    whoever ran the generator -- and therefore their account name -- out of the artifact.

    The same rule holds on the way back in. A record is data somebody else may have written, so a
    path in it is resolved and has to land under the root; one that climbs out (`../../etc/hosts`,
    an absolute path, a symlink pointing outside) is a problem, never a file to hash.

Shape:
    digest(path)                        -> str (sha256 hex)
    seal(record, paths, root, now)      -> dict (a copy, with an "artifacts" block added)
    verify(record, root)                -> list[str] (mismatches; empty list means still accurate)
    require(record, root)               -> None (raises EvidenceMismatch on any mismatch)

    Verdict, for a caller that maps the list to one: no problems is PASS, the single `UNSEALED`
    problem is INCONCLUSIVE (a record that certifies nothing), any other problem is FAIL.

Deliberately not:
    - It does not decide the verdict. Whether the sealed record says pass or fail is none of its
      business; it only certifies which bytes the verdict was computed over.
    - It does not write anything. seal() returns a new dict; the caller serialises it.
    - It does not walk directories or glob. The caller states exactly which artifacts matter, because
      a capability that discovers its own inputs cannot be reasoned about.
    - It does not hash the record itself. The record is expected to change (a reviewer annotates it);
      the artifacts are not.

Evidence:
    Failure class 3 (evidence that does not describe what shipped) and class 4 (identity leaking into
    artifacts). Argued by the pattern-library entries `report-predates-the-artifact`,
    `rules-written-into-the-evidence` and `operator-identity-in-generated-output`.
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from ground_rules.canonical import bytes_digest
from ground_rules.errors import InputError, Unsatisfied
from ground_rules.require import require_nonempty

__all__ = ["EvidenceMismatch", "digest", "seal", "verify", "require", "ARTIFACTS_KEY", "UNSEALED", "STATES"]

ARTIFACTS_KEY = "artifacts"
#: The one problem `verify` gives a record with no artifacts block.
UNSEALED = "record carries no artifacts block, so it certifies nothing"
#: ARTIFACTS_KEY and UNSEALED are strings, not states of a judgement; see the verdict note above.
STATES = ()


class EvidenceMismatch(Unsatisfied):
    """The record no longer describes the bytes on disk."""

    def __init__(self, mismatches: List[str]) -> None:
        super().__init__("; ".join(mismatches), result=list(mismatches))
        self.mismatches = mismatches


def _path(value: object, what: str) -> Path:
    if not isinstance(value, (str, os.PathLike)):
        raise InputError("%s must be a path, not %s" % (what, type(value).__name__))
    return Path(value)


def digest(path: Path) -> str:
    """sha256 of a file as bare hex, the form a record stores.

    The bytes are read whole and hashed by `ground_rules.bytes_digest`, the one hashing rule, whose
    `sha256:` prefix is dropped so a record sealed before the move still verifies. A file is an
    artifact, not a stream; one too large to hold in memory is out of scope here.
    """
    target = _path(path, "path")
    try:
        data = target.read_bytes()
    except OSError as exc:
        raise InputError("cannot read %s: %s" % (target.name, exc.strerror or exc))
    return bytes_digest(data).split(":", 1)[1]


def _relative(path: Path, root: Path) -> str:
    """POSIX path relative to root. Raises InputError if it escapes -- never record an absolute path."""
    try:
        rel = path.resolve().relative_to(root.resolve())
    except ValueError:
        raise InputError(
            f"artifact is outside the declared root; record a path under {root} "
            "rather than an absolute path, which would disclose the operator"
        ) from None
    return rel.as_posix()


def seal(
    record: Dict[str, Any],
    paths: Iterable[Path],
    *,
    root: Path,
    now: Optional[str] = None,
) -> Dict[str, Any]:
    """Return a copy of `record` with an artifacts block binding it to these files.

    Call this AFTER the last pass that can mutate the artifacts -- that is the whole point. `now` is
    passed in rather than read from the clock so the result is reproducible and testable; omit it to
    record no timestamp at all.

    Raises EmptyInput on an empty artifact set, because a record sealed over nothing is exactly the
    silent-success failure this capability exists to prevent. Every other bad input is an InputError.
    """
    if not isinstance(record, Mapping):
        raise InputError("record must be a mapping, not %s" % type(record).__name__)
    if now is not None and not isinstance(now, str):
        raise InputError("now must be a string or None, not %s" % type(now).__name__)
    base = _path(root, "root")
    listed = [_path(p, "artifact path") for p in require_nonempty(paths, what="artifact paths")]

    artifacts: Dict[str, Dict[str, Any]] = {}
    for p in listed:
        if not p.is_file():
            raise InputError(f"not a file: {_relative(p, base) if p.exists() else p.name}")
        rel = _relative(p, base)
        artifacts[rel] = {"sha256": digest(p), "bytes": p.stat().st_size}

    sealed = dict(record)
    sealed[ARTIFACTS_KEY] = dict(sorted(artifacts.items()))
    if now is not None:
        sealed["sealed_at"] = now
    return sealed


def verify(record: Dict[str, Any], *, root: Path) -> List[str]:
    """Return human-readable mismatches between the record and the bytes under root.

    An empty list means the record still describes these exact bytes. An unsealed record is itself a
    mismatch -- "no artifacts block" is not the same as "nothing changed", and treating it as
    success would reintroduce the defect.

    The record is untrusted. An entry that is not an object, or whose path resolves outside `root`,
    is a problem and is never opened (b1 D14); the file a record names is read only if it is under
    the root the caller gave.
    """
    if not isinstance(record, Mapping):
        raise InputError("record must be a mapping, not %s" % type(record).__name__)
    base = _path(root, "root")
    artifacts = record.get(ARTIFACTS_KEY)
    if not isinstance(artifacts, Mapping) or not artifacts:
        return [UNSEALED]

    problems: List[str] = []
    resolved_root = base.resolve()
    for rel, expected in sorted(artifacts.items(), key=lambda item: str(item[0])):
        if not isinstance(rel, str) or not rel:
            problems.append(f"{rel!r}: an artifact path must be a non-empty string")
            continue
        if not isinstance(expected, Mapping):
            problems.append(f"{rel}: the entry is {type(expected).__name__}, not an object with sha256 and bytes")
            continue
        try:
            target = (base / rel).resolve()
            target.relative_to(resolved_root)
        except (ValueError, OSError):
            problems.append(f"{rel}: resolves outside the root, so it is not read")
            continue
        if not target.is_file():
            problems.append(f"{rel}: listed in the record but missing on disk")
            continue
        actual_size = target.stat().st_size
        if expected.get("bytes") != actual_size:
            problems.append(f"{rel}: size {actual_size} does not match recorded {expected.get('bytes')}")
            continue
        actual = digest(target)
        if actual != expected.get("sha256"):
            problems.append(f"{rel}: content changed since the record was sealed")
    return problems


def require(record: Dict[str, Any], *, root: Path) -> None:
    """verify(), but raise EvidenceMismatch instead of returning the problems.

    Use this at the promotion gate. A mismatch is a hard failure, not a warning: the report being
    acted on was computed over different bytes than the ones about to ship.
    """
    problems = verify(record, root=root)
    if problems:
        raise EvidenceMismatch(problems)
