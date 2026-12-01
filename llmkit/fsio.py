"""Atomic JSON/text writes, a cross-process writer lock, and a write-root allowlist.

A bare open(path, "w") truncates the file before the first byte is written, so a crash
or a full disk mid-write destroys it. The writers here write a sibling temp file and
os.replace() it into place; readers see the old file or the new one, never half of one.

Atomic writes stop torn files but not lost updates. Two processes that each read a
store, merge, and write will silently drop the first one's work. Wrap the whole
read-merge-write in `single_writer(path)`.

Every writer refuses a destination outside the configured write roots, before it
creates a directory or opens anything. The list is an allowlist on purpose. A denylist
of paths to protect fails silently on whatever nobody thought to list; an allowlist
fails loudly, naming the path, the first time a new destination is used. This guards
against a mis-aimed write (a typo, an unexpanded variable, the wrong cwd); it is not a
security boundary, since any code can call open() itself.

    fsio.set_write_roots(["out", "runs"], files=["state.json"], base=PROJECT_ROOT)

Temp directories are always writable. `$FSIO_WRITE_ROOTS` (os.pathsep-separated) adds
roots for one run and can never remove the configured ones.

POSIX only (fcntl).
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import tempfile

__all__ = ["SingleWriterBusy", "WriteOutsideAllowlist", "ROOTS_ENV", "set_write_roots",
           "allowed_write_roots", "assert_write_allowed", "single_writer",
           "atomic_write_json", "atomic_write_text", "backup_once"]

ROOTS_ENV = "FSIO_WRITE_ROOTS"

# Suffixes fsio derives from a destination itself: `.tmp` for atomic writes, `.bak` for
# backup_once, `.lock` for single_writer. Each companion is checked in its own right (the
# temp file is where the bytes land), but an allowed bare file also allows its companions.
_COMPANION_SUFFIXES = (".tmp", ".bak", ".lock")

_config: dict = {"dirs": (), "files": (), "base": None}


class SingleWriterBusy(RuntimeError):
    """Another process holds the store's writer lock."""


class WriteOutsideAllowlist(PermissionError):
    """The destination resolves outside the allowed write roots. A PermissionError, so
    `except OSError` around a write still catches it."""


def set_write_roots(dirs=(), files=(), base: str | None = None) -> None:
    """Configure where this process may write. Replaces any earlier configuration.

    `dirs` are directories writable at any depth. `files` are single files allowed by
    exact name directly in `base`: use this for a state file at the project root rather
    than making the whole root writable, which would expose source and credentials.
    Relative entries resolve against `base`, or against the working directory at write
    time when `base` is None."""
    _config["dirs"] = tuple(dirs)
    _config["files"] = tuple(files)
    _config["base"] = base


def _real(path: str) -> str:
    """Absolute, symlinks and `..` resolved. The check must be on the real destination:
    `out/../../etc/hosts` and an `out` symlinked to /etc both look fine as strings."""
    return os.path.realpath(os.path.expanduser(path))


def _base() -> str:
    return _real(_config["base"] or os.getcwd())


def _scratch_roots() -> tuple[str, ...]:
    """Always writable. On macOS gettempdir() is a per-user /var/folders path, so /tmp
    is listed separately. A function so tests can override it."""
    return (tempfile.gettempdir(), "/tmp", "/var/tmp")


def allowed_write_roots() -> tuple[str, ...]:
    """Every directory fsio will write beneath, resolved. Read fresh on each call so a
    test can redirect roots through the environment alone."""
    base = _base()
    roots = [os.path.join(base, d) for d in _config["dirs"]]
    roots.extend(_scratch_roots())
    roots.extend(r.strip() for r in (os.environ.get(ROOTS_ENV) or "").split(os.pathsep)
                 if r.strip())
    seen, out = set(), []
    for r in roots:
        real = _real(r)
        if real not in seen:
            seen.add(real)
            out.append(real)
    return tuple(out)


def _under(dest: str, root: str) -> bool:
    # Whole components: a plain startswith would accept /tmp/out-evil as under /tmp/out.
    return dest == root or dest.startswith(root.rstrip(os.sep) + os.sep)


def _strip_companions(name: str) -> str:
    changed = True
    while changed:
        changed = False
        for suffix in _COMPANION_SUFFIXES:
            if name.endswith(suffix) and len(name) > len(suffix):
                name, changed = name[: -len(suffix)], True
    return name


def assert_write_allowed(path: str) -> str:
    """The resolved destination, or raise WriteOutsideAllowlist."""
    if not isinstance(path, str) or not path.strip():
        raise WriteOutsideAllowlist(f"fsio refuses to write to {path!r}: "
                                    "a write target must be a non-empty string")
    dest = _real(path)
    roots = allowed_write_roots()
    if any(_under(dest, root) for root in roots):
        return dest
    if (os.path.dirname(dest) == _base()
            and _strip_companions(os.path.basename(dest)) in _config["files"]):
        return dest

    hint = ("Nothing is configured: call fsio.set_write_roots(...) at startup."
            if not _config["dirs"] and not _config["files"] else
            "If the destination is right, add it with fsio.set_write_roots(...); for a "
            f"one-off run, set ${ROOTS_ENV}. If the path looks wrong, it probably is.")
    raise WriteOutsideAllowlist(
        f"fsio refuses to write outside the allowed write roots.\n"
        f"  requested:   {path}\n"
        f"  resolves to: {dest}\n"
        f"  roots:       {', '.join(roots)}\n"
        f"  root files:  {', '.join(_config['files']) or '(none)'} in {_base()}\n"
        f"  {hint}")


@contextlib.contextmanager
def single_writer(path: str, *, blocking: bool = False):
    """Hold an exclusive advisory lock on `{path}.lock` for a read-merge-write.

    Non-blocking by default: if another process holds the lock, raise SingleWriterBusy
    straight away. Two overlapping runs (cron and a terminal) are usually a mistake, and
    stopping loudly beats losing one run's results. blocking=True waits instead. The
    lock file stays after release; its presence means nothing."""
    lock_path = f"{path}.lock"
    assert_write_allowed(lock_path)
    os.makedirs(os.path.dirname(lock_path) or ".", exist_ok=True)
    fh = open(lock_path, "w")
    try:
        flags = fcntl.LOCK_EX if blocking else (fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            fcntl.flock(fh.fileno(), flags)
        except OSError as exc:
            raise SingleWriterBusy(f"another writer holds {lock_path}; "
                                   f"refusing to clobber {path}") from exc
        yield
    finally:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        finally:
            fh.close()


def _atomic_write(path: str, write) -> str:
    tmp = f"{path}.tmp"
    assert_write_allowed(path)
    assert_write_allowed(tmp)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as fh:
        write(fh)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    return path


def atomic_write_json(path: str, obj, indent: int = 2, sort_keys: bool = False) -> str:
    """Returns `path`. sort_keys=True gives stable diffs for version-controlled stores."""
    return _atomic_write(path, lambda fh: json.dump(obj, fh, indent=indent,
                                                    sort_keys=sort_keys, ensure_ascii=False))


def atomic_write_text(path: str, text: str) -> str:
    return _atomic_write(path, lambda fh: fh.write(text))


def backup_once(path: str, suffix: str = ".bak") -> str | None:
    """Copy an existing file to `path + suffix` before it is overwritten.

    Returns the backup path, or None when there was nothing to copy or the copy failed:
    a backup must not block the primary write. The allowlist check is the one thing that
    does raise, because a backup aimed outside the roots means the write after it is
    aimed there too."""
    bak = f"{path}{suffix}"
    tmp = f"{bak}.tmp"
    assert_write_allowed(bak)
    assert_write_allowed(tmp)
    if not os.path.exists(path):
        return None
    try:
        with open(path, "rb") as src, open(tmp, "wb") as dst:
            dst.write(src.read())
            dst.flush()
            os.fsync(dst.fileno())
        os.replace(tmp, bak)
        return bak
    except OSError:
        return None
