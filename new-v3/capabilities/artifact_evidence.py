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

Shape:
    digest(path)                        -> str (sha256 hex)
    seal(record, paths, root, now)      -> dict (a copy, with an "artifacts" block added)
    verify(record, root)                -> list[str] (mismatches; empty list means still accurate)
    require(record, root)               -> None (raises EvidenceMismatch on any mismatch)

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

import hashlib
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

__all__ = ["EvidenceMismatch", "digest", "seal", "verify", "require", "ARTIFACTS_KEY"]

ARTIFACTS_KEY = "artifacts"
_CHUNK = 65536


class EvidenceMismatch(Exception):
    """The record no longer describes the bytes on disk."""

    def __init__(self, mismatches: List[str]) -> None:
        self.mismatches = mismatches
        super().__init__("; ".join(mismatches))


def digest(path: Path) -> str:
    """sha256 of a file, read in chunks so an arbitrarily large artifact costs constant memory."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(_CHUNK)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def _relative(path: Path, root: Path) -> str:
    """POSIX path relative to root. Raises ValueError if it escapes -- never record an absolute path."""
    try:
        rel = path.resolve().relative_to(root.resolve())
    except ValueError:
        raise ValueError(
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

    Raises ValueError on an empty artifact set, because a record sealed over nothing is exactly the
    silent-success failure this capability exists to prevent.
    """
    listed = list(paths)
    if not listed:
        raise ValueError("refusing to seal a record over zero artifacts")

    artifacts: Dict[str, Dict[str, Any]] = {}
    for p in listed:
        if not p.is_file():
            raise ValueError(f"not a file: {_relative(p, root) if p.exists() else p.name}")
        rel = _relative(p, root)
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
    """
    artifacts = record.get(ARTIFACTS_KEY)
    if not isinstance(artifacts, dict) or not artifacts:
        return ["record carries no artifacts block, so it certifies nothing"]

    problems: List[str] = []
    for rel, expected in sorted(artifacts.items()):
        target = root / rel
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
