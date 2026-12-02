"""A per-run fingerprint: what a run ran against, and which of its stages completed.

One JSON file per run, `{runlog root}/manifests/{run_id}.json`, holding the git
revision and dirty flag, a sha256 of each named input (config files, prompts, a rubric),
the policy values in force, and a status per stage.

The fingerprint is captured once, by `begin()`, and never recomputed per stage. A
manifest describes one run; if a config file changes halfway through, that is a fact to
catch by diffing the stored fingerprint against today's, not something a later stage
should quietly overwrite so the run looks as if it ran entirely under the new value.

Unlike `runlog`, this module raises on every write failure. `require_stage()` decides
whether work may proceed from what this file says, and a writer that could silently
fail would let the gate read a stale record and wave through a stage that never ran.
Writes are atomic and serialized through `fsio`.

An input that cannot be read (no git, a missing file) is not a write failure: it is
recorded as `null` plus an `error` string on that block, so the manifest still writes
and the gap is visible instead of a plausible-looking value.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import subprocess
import threading
import time

from . import fsio, runlog

__all__ = ["SCHEMA_VERSION", "StageNotComplete", "manifests_dir", "manifest_path",
           "git_info", "file_sha256", "hash_inputs", "fingerprint", "begin", "stage", "read",
           "require_stage", "diff"]

SCHEMA_VERSION = 1
FINGERPRINT_KEYS = ("git", "inputs", "policy")

# Still in flight: a stage in one of these gets no `ended` stamp, so a stage that
# crashed mid-way stays visibly un-ended.
_RUNNING = frozenset({"running", "started", "in_progress"})


class StageNotComplete(RuntimeError):
    """A prerequisite stage is missing, or its status is not "ok"."""


def manifests_dir() -> str:
    return os.path.join(runlog.root(), "manifests")


def manifest_path(run_id: str) -> str:
    return os.path.join(manifests_dir(), f"{_valid_id(run_id)}.json")


def _valid_id(run_id) -> str:
    # The id becomes a filename; a separator or a dot-name would escape manifests/.
    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError(f"run_id must be a non-empty string, got {run_id!r}")
    rid = run_id.strip()
    if rid in (".", "..") or "/" in rid or "\\" in rid:
        raise ValueError(f"run_id must not contain a path separator: {run_id!r}")
    return rid


def _lock_target() -> str:
    # fsio never deletes lock files and there is one manifest per run, so a lock per
    # manifest would accumulate forever. All manifest writes share this one instead.
    return os.path.join(manifests_dir(), ".write")


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def git_info(repo: str | None = None) -> dict:
    """`{"rev": <full sha>, "dirty": bool}` for the repo at `repo` (default: the working
    directory). `dirty` means `git status --porcelain` printed anything. No git, not a
    repo, or no commits yet gives nulls plus an `error`; never raises."""
    def git(*args):
        return subprocess.run(["git", "-C", repo or ".", *args], capture_output=True,
                              text=True, timeout=30)

    def first_line(text):
        lines = (text or "").strip().splitlines()
        return lines[0].strip() if lines else ""

    try:
        rev = git("rev-parse", "HEAD")
        if rev.returncode != 0:
            return {"rev": None, "dirty": None,
                    "error": first_line(rev.stderr) or "git rev-parse HEAD failed"}
        status = git("status", "--porcelain")
        if status.returncode != 0:
            return {"rev": rev.stdout.strip(), "dirty": None,
                    "error": first_line(status.stderr) or "git status failed"}
        return {"rev": rev.stdout.strip(), "dirty": bool(status.stdout.strip())}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"rev": None, "dirty": None, "error": f"{type(exc).__name__}: {exc}"}


_CHUNK = 1 << 20

# A file whose mtime is this close to the moment it was hashed is not cached. A
# filesystem with coarse timestamps (1 s on HFS+, 2 s on FAT, some network mounts)
# gives a same-size rewrite in the same tick an identical stamp, and the cache would
# then return the old digest for new bytes.
_RACY_WINDOW_NS = 2 * 10**9

_digests: dict = {}
_digests_lock = threading.Lock()


def _stamp(path: str) -> tuple:
    st = os.stat(path)
    return st.st_size, st.st_mtime_ns, st.st_ino, st.st_dev


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_sha256(path, cache: bool = True) -> str:
    """Hex sha256 of a file's bytes, read in chunks. Raises OSError if unreadable.

    With `cache`, a digest is reused while the file's (size, mtime_ns, inode, device)
    is unchanged, so re-checking a large file that has not moved costs one stat. The
    file is stat'ed before and after hashing and the digest is only stored when the
    two agree, so a file rewritten mid-read is not cached against either version. A
    file modified within the last two seconds is hashed but not cached (see
    `_RACY_WINDOW_NS`). A writer that restores the old mtime on purpose (`touch -r`,
    some sync tools) will defeat the cache; pass `cache=False` where that matters.
    Safe to call from several threads."""
    absolute = os.path.abspath(os.fspath(path))
    if not cache:
        return _sha256_file(absolute)
    started = time.time_ns()
    try:
        before = _stamp(absolute)
    except OSError:
        with _digests_lock:
            _digests.pop(absolute, None)
        raise
    with _digests_lock:
        hit = _digests.get(absolute)
        if hit is not None and hit[0] == before:
            return hit[1]
        _digests.pop(absolute, None)
    value = _sha256_file(absolute)
    try:
        after = _stamp(absolute)
    except OSError:
        return value
    if before == after and before[1] < started - _RACY_WINDOW_NS:
        with _digests_lock:
            _digests[absolute] = (before, value)
    return value


def hash_inputs(inputs: dict) -> dict:
    """One block per named input. A `str` or path-like is a file: the sha256 of its bytes,
    with the path recorded as given. `bytes` are hashed directly (pass prompt text as
    `text.encode()`). Anything else is hashed as canonical JSON. Never raises.

    Files are always read in full rather than through the `file_sha256` cache: this is
    the record `diff` compares to catch a changed input, so it should never rest on a
    stat stamp, and it is taken once per run."""
    out = {}
    for name, value in inputs.items():
        if isinstance(value, (str, os.PathLike)):
            path = os.fspath(value)
            try:
                out[name] = {"path": path, "sha256": file_sha256(path, cache=False)}
            except OSError as exc:
                out[name] = {"path": path, "sha256": None,
                             "error": f"unreadable: {exc.strerror or exc}"}
            continue
        try:
            raw = value if isinstance(value, bytes) else json.dumps(
                value, sort_keys=True, separators=(",", ":")).encode("utf-8")
            out[name] = {"sha256": hashlib.sha256(raw).hexdigest()}
        except (TypeError, ValueError) as exc:
            out[name] = {"sha256": None, "error": f"not hashable as JSON: {exc}"}
    return out


def fingerprint(*, inputs: dict | None = None, policy: dict | None = None,
                repo: str | None = None) -> dict:
    """The fingerprint blocks as they would be recorded now. Pass the result to `diff`
    against a stored manifest to see what has moved since that run."""
    return {"git": git_info(repo), "inputs": hash_inputs(inputs or {}),
            "policy": dict(policy or {})}


def begin(run_id: str, *, inputs: dict | None = None, policy: dict | None = None,
          repo: str | None = None, extra: dict | None = None) -> dict:
    """Capture the fingerprint and write a fresh manifest for `run_id`. Returns it.

    `policy` is stored as given and must be JSON-serializable. `extra` is stored under
    its own key and is not part of the fingerprint. An existing manifest for the same
    id is copied to `.json.bak` and replaced with empty `stages`: stage results from an
    earlier attempt, possibly under a different fingerprint, must not satisfy a later
    `require_stage`. Raises on any write failure."""
    rid = _valid_id(run_id)
    doc = {"schema_version": SCHEMA_VERSION, "run_id": rid, "created_at": _now(),
           **fingerprint(inputs=inputs, policy=policy, repo=repo),
           "extra": dict(extra or {}), "stages": {}}
    json.dumps(doc)  # a non-serializable policy fails here, before anything is touched
    path = manifest_path(rid)
    with fsio.single_writer(_lock_target()):
        fsio.backup_once(path)
        fsio.atomic_write_json(path, doc)
    return doc


def stage(run_id: str, name: str, status: str, counts: dict | None = None) -> dict:
    """Record or update one stage's status. Returns the stage entry.

    `started` is stamped the first time the stage is seen and kept after that; `ended`
    is stamped whenever the status is not a running one. `counts`, when given, replaces
    the previous counts. Raises FileNotFoundError if `begin()` never ran for this id."""
    rid = _valid_id(run_id)
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"stage name must be a non-empty string, got {name!r}")
    if not isinstance(status, str) or not status.strip():
        raise ValueError(f"stage status must be a non-empty string, got {status!r}")
    if counts is not None and not isinstance(counts, dict):
        raise TypeError(f"counts must be a dict or None, got {type(counts).__name__}")
    name, status = name.strip(), status.strip()
    path = manifest_path(rid)
    read(rid)  # fail on a missing manifest before taking (and creating) the lock
    now = _now()
    with fsio.single_writer(_lock_target()):
        doc = read(rid)
        stages = doc.setdefault("stages", {})
        entry = stages.get(name) if isinstance(stages.get(name), dict) else {"started": now}
        entry["status"] = status
        entry.setdefault("started", now)
        entry["ended"] = None if status in _RUNNING else now
        if counts is not None:
            entry["counts"] = counts
        entry.setdefault("counts", {})
        stages[name] = entry
        fsio.atomic_write_json(path, doc)
    return entry


def read(run_id: str) -> dict:
    """The manifest for `run_id`. FileNotFoundError if there is none, ValueError if
    it is not a JSON object."""
    rid = _valid_id(run_id)
    path = manifest_path(rid)
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except FileNotFoundError:
        raise FileNotFoundError(f"no manifest for run {rid!r} at {path}; "
                                f"call manifest.begin({rid!r}) when the run starts") from None
    except ValueError as exc:
        raise ValueError(f"{path}: manifest is not valid JSON ({exc})") from exc
    if not isinstance(doc, dict):
        raise ValueError(f"{path}: manifest is {type(doc).__name__}, expected an object")
    return doc


def require_stage(run_id: str, name: str, *, hint: str = "") -> dict:
    """Return the entry for stage `name` if its status is "ok", else raise
    StageNotComplete. `hint` (say, the command that produces the stage) is appended to
    the message so the person reading it knows what to run."""
    suffix = f" Run: {hint}" if hint else ""
    try:
        doc = read(run_id)
    except (FileNotFoundError, ValueError) as exc:
        raise StageNotComplete(f"cannot check stage {name!r}: {exc}.{suffix}") from exc
    stages = doc.get("stages")
    entry = stages.get(name) if isinstance(stages, dict) else None
    if not isinstance(entry, dict):
        raise StageNotComplete(f"stage {name!r} has not run in run {run_id!r}.{suffix}")
    if entry.get("status") != "ok":
        raise StageNotComplete(f"stage {name!r} is {entry.get('status')!r}, not 'ok', "
                               f"in run {run_id!r}.{suffix}")
    return entry


def _flatten(value, prefix: str, out: dict) -> dict:
    if isinstance(value, dict):
        for key, sub in value.items():
            _flatten(sub, f"{prefix}.{key}" if prefix else str(key), out)
    else:
        out[prefix] = value
    return out


def diff(a, b) -> dict:
    """Fingerprint fields that differ between two runs, as `{dotted.path: (a, b)}`.

    `a` and `b` are run ids, manifests, or `fingerprint()` results. Only `git`, `inputs`
    and `policy` are compared. A field present on one side only shows None for the
    other, the same as a degraded input; the `error` field beside it says which."""
    docs = [read(x) if isinstance(x, str) else x for x in (a, b)]
    flat = [_flatten({k: d.get(k) for k in FINGERPRINT_KEYS}, "", {}) for d in docs]
    return {key: (flat[0].get(key), flat[1].get(key))
            for key in sorted(set(flat[0]) | set(flat[1]))
            if flat[0].get(key) != flat[1].get(key)}
