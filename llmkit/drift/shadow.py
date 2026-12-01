"""Make a drift check unable to change the score store, and prove it did not.

A re-grade written back over the stored grade destroys what the check measures: the
re-grade becomes the new baseline, the next check compares the grader with its own last
output, and it reports clean forever, with no error and nothing missing to notice. So
"don't write the store" is not left to a flag. `guard` digests the named paths before
and after the block and raises if anything moved, which also catches writes made
through code the check cannot see (a subprocess, a callable someone injected).

It does not roll anything back. A drift tool that starts restoring files is a second
writer of the store; it fails loudly and leaves the evidence in place.
"""
from __future__ import annotations

import contextlib
import hashlib
import os

__all__ = ["ShadowViolation", "digest", "guard"]

_CHUNK = 1 << 20


class ShadowViolation(RuntimeError):
    """A guarded path changed while the drift check was running."""


def _file_digest(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(_CHUNK), b""):
            h.update(block)
    return "sha256:" + h.hexdigest()


def _dir_digest(path: str) -> str:
    """Relative path, size and mtime_ns of everything below `path`, not contents: a
    store of thousands of record files would make a content hash slow enough that people
    switch the guard off. Every normal write, including os.replace, moves the mtime."""
    h = hashlib.sha256()
    count = 0
    for base, dirs, files in os.walk(path):
        dirs.sort()
        for name in sorted(dirs + files):
            full = os.path.join(base, name)
            try:
                st = os.lstat(full)
                size, mtime = st.st_size, st.st_mtime_ns
            except OSError:
                size = mtime = -1
            rel = os.path.relpath(full, path)
            h.update(f"{rel}\x00{size}\x00{mtime}\x00".encode("utf-8", "replace"))
            count += 1
    return f"dir:{count}:" + h.hexdigest()


def digest(paths, *, root: str | None = None) -> dict:
    """`{path: digest}`. A missing path digests as "absent", so a check that creates a
    store is caught too."""
    out = {}
    for rel in paths:
        full = os.path.join(root, rel) if root else rel
        try:
            if os.path.isdir(full):
                out[rel] = _dir_digest(full)
            elif os.path.exists(full):
                out[rel] = _file_digest(full)
            else:
                out[rel] = "absent"
        except OSError as exc:
            out[rel] = f"unreadable:{exc.strerror or exc}"
    return out


@contextlib.contextmanager
def guard(paths, *, root: str | None = None):
    """Raise ShadowViolation on exit if any of `paths` (files or directories, relative
    to `root` when given) changed inside the block. Yields the before-digests so the
    caller can put the evidence in its report.

    Raises even when the block itself raised: a changed store is the more important
    fact. The block's exception is kept as the violation's __context__."""
    paths = list(paths or ())
    if not paths:
        raise ValueError("guard needs at least one path: a guard over nothing proves nothing")
    before = digest(paths, root=root)
    try:
        yield before
    finally:
        after = digest(paths, root=root)
        moved = [p for p in paths if before[p] != after[p]]
        if moved:
            detail = "; ".join(f"{p}: {before[p][:24]} -> {after[p][:24]}" for p in moved)
            raise ShadowViolation(
                f"shadow mode violated, a guarded store changed during the drift check: "
                f"{detail}. A re-grade written over the stored grade replaces the baseline "
                f"this check measures against. Nothing was rolled back; inspect the paths.")
