"""Atomic JSON/text/bytes writes, a cross-process writer lock, and a write-root allowlist.

A bare open(path, "w") truncates the file before the first byte is written, so a crash
or a full disk mid-write destroys it. The writers here write a uniquely named sibling
temp file, fsync it and os.replace() it into place; readers see the old file or the new
one, never half of one. Two concurrent writers each get their own temp file, and a
failed write removes its temp file before the error propagates. A writer killed outright
(SIGKILL, power loss) can still leave one behind: `clean_temp(directory)` removes those.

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
import re
import secrets
import stat
import tempfile
import time

__all__ = ["SingleWriterBusy", "LockFileUnsafe", "WriteOutsideAllowlist", "ROOTS_ENV",
           "set_write_roots", "allowed_write_roots", "assert_write_allowed",
           "single_writer", "atomic_write_json", "atomic_write_text", "atomic_write_bytes",
           "backup_once", "is_temp_name", "clean_temp"]

ROOTS_ENV = "FSIO_WRITE_ROOTS"

# Suffixes fsio derives from a destination itself: `.bak` for backup_once, `.lock` for
# single_writer. An allowed bare file also allows these companions and its temp files.
_COMPANION_SUFFIXES = (".bak", ".lock")

# Temp files are `{destination name}.fsio-{12 hex}.tmp`: unique per write, so writers
# never share one, and distinctive enough that clean_temp deletes only files fsio made.
_TEMP_NAME = re.compile(r"(?P<dest>.+)\.fsio-[0-9a-f]{12}\.tmp")

_LOCK_CONTENT = re.compile(rb"(PID [0-9]+\n)?")

_config: dict = {"dirs": (), "files": (), "base": None}


class SingleWriterBusy(RuntimeError):
    """Another process holds the store's writer lock."""


class LockFileUnsafe(RuntimeError):
    """The lock path is a symlink, a hard link, not a regular file, or holds something
    other than a PID line. single_writer truncates the lock file, so it refuses rather
    than overwrite a file it does not own."""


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
        temp = _TEMP_NAME.fullmatch(name)
        if temp:
            name, changed = temp.group("dest"), True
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
    naming the holder's PID straight away. Two overlapping runs (cron and a terminal)
    are usually a mistake, and stopping loudly beats losing one run's results.
    blocking=True waits instead.

    The holder writes `PID n` into the lock file and empties it on release. The file
    itself stays: every contender must flock the same inode, and deleting it would let
    a late arrival lock a fresh file while another process still holds the old one.
    Raises LockFileUnsafe if the lock path is a symlink or a hard link, or holds
    anything but a PID line, since taking the lock truncates it."""
    lock_path = f"{path}.lock"
    assert_write_allowed(lock_path)
    os.makedirs(os.path.dirname(lock_path) or ".", exist_ok=True)
    # No O_TRUNC: a contender that fails to get the lock must not wipe the holder's PID.
    try:
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW
                     | getattr(os, "O_CLOEXEC", 0), 0o644)
    except OSError as exc:
        if os.path.islink(lock_path):
            raise LockFileUnsafe(f"lock path is a symlink: {lock_path}") from exc
        raise
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise LockFileUnsafe(f"lock path is not a plain file with one link: {lock_path}")
        flags = fcntl.LOCK_EX if blocking else (fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            fcntl.flock(fd, flags)
        except OSError as exc:
            holder = os.pread(fd, 64, 0).decode("ascii", "replace").strip()
            raise SingleWriterBusy(f"another writer ({holder or 'PID unknown'}) holds "
                                   f"{lock_path}; refusing to clobber {path}") from exc
        try:
            if not _LOCK_CONTENT.fullmatch(os.pread(fd, 64, 0)):
                raise LockFileUnsafe(f"{lock_path} holds something other than a PID; "
                                     "is it really a lock file?")
            os.ftruncate(fd, 0)
            os.pwrite(fd, f"PID {os.getpid()}\n".encode("ascii"), 0)
            try:
                yield
            finally:
                os.ftruncate(fd, 0)   # before unlocking, so no new holder's PID is lost
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _open_temp(path: str) -> tuple[int, str]:
    """Create the temp file beside `path`. Not tempfile.mkstemp: it creates mode 0600,
    which os.replace would carry onto the destination; O_CREAT with 0o666 lets the
    umask decide, as a plain open() would."""
    directory, name = os.path.split(path)
    for _ in range(100):
        tmp = os.path.join(directory, f"{name}.fsio-{secrets.token_hex(6)}.tmp")
        assert_write_allowed(tmp)
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                         | getattr(os, "O_CLOEXEC", 0), 0o666)
        except FileExistsError:
            continue
        return fd, tmp
    raise FileExistsError(f"no free temp name beside {path}")


def _atomic_write(path: str, data: bytes) -> str:
    assert_write_allowed(path)
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp = _open_temp(path)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    # The rename is durable only once the directory entry is; a failure here does not
    # undo the write, so it is not raised.
    with contextlib.suppress(OSError):
        dir_fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    return path


def atomic_write_json(path: str, obj, indent: int = 2, sort_keys: bool = False) -> str:
    """Returns `path`. sort_keys=True gives stable diffs for version-controlled stores.
    The object is serialized before anything is created, so an unserializable value
    leaves no file behind."""
    text = json.dumps(obj, indent=indent, sort_keys=sort_keys, ensure_ascii=False)
    return _atomic_write(path, text.encode("utf-8"))


def atomic_write_text(path: str, text: str) -> str:
    return _atomic_write(path, text.encode("utf-8"))


def atomic_write_bytes(path: str, data: bytes) -> str:
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError(f"atomic_write_bytes needs bytes, not {type(data).__name__}")
    return _atomic_write(path, bytes(data))


def backup_once(path: str, suffix: str = ".bak") -> str | None:
    """Copy an existing file to `path + suffix` before it is overwritten.

    Returns the backup path, or None when there was nothing to copy or the copy failed:
    a backup must not block the primary write. The allowlist check is the one thing that
    does raise, because a backup aimed outside the roots means the write after it is
    aimed there too."""
    bak = f"{path}{suffix}"
    assert_write_allowed(bak)
    if not os.path.exists(path):
        return None
    try:
        with open(path, "rb") as src:
            data = src.read()
        return _atomic_write(bak, data)
    except OSError:
        return None


def is_temp_name(name: str) -> bool:
    """True for a file name fsio's atomic writers create and normally remove."""
    return bool(_TEMP_NAME.fullmatch(os.path.basename(name)))


def clean_temp(directory: str, *, min_age_seconds: float = 3600.0) -> list[str]:
    """Delete fsio temp files left in `directory` (not below it) by killed writers.

    Only files at least `min_age_seconds` old are removed: a younger one may belong to
    a write still in progress in another process. Pass 0 while holding the
    `single_writer` lock that every writer of this directory takes. Symlinks and
    anything that is not a regular file are left alone. Returns the removed paths; a
    missing directory returns []."""
    try:
        names = sorted(os.listdir(directory))
    except FileNotFoundError:
        return []
    now = time.time()
    removed = []
    for name in names:
        if not is_temp_name(name):
            continue
        path = os.path.join(directory, name)
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            continue  # its writer finished meanwhile
        if not stat.S_ISREG(info.st_mode) or now - info.st_mtime < min_age_seconds:
            continue
        assert_write_allowed(path)
        try:
            os.unlink(path)
        except FileNotFoundError:
            continue
        removed.append(path)
    return removed
