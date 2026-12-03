"""Check an output against an independent reading of its input, and keep an honest record.

The technique this module serves: to check what an extractor, parser or model pulled
out of a document, write a second reader of the same document that shares no code
with the first (no imports, no helpers, ideally a different person or a different
approach), so a bug in a shared helper cannot pass its own check. Bring both sides to
one canonical form, plain JSON-like data with exactly one spelling for each thing
(sorted where order means nothing, numbers as one string form, whitespace collapsed),
and compare the SHA-256 of the two forms. Equal digests pass. Nothing is compared
field by field, so no field can be forgotten by the comparison. Only on a mismatch is
the structure walked, by `differences`, to say where the forms part. Pin the reader's
digests with `llmkit.pins`, so a check need not re-read every input, and a reader
that changes its mind shows up as a changed pin rather than a moving target.

What is here:

- `differences(a, b)` lists where two forms differ as paths ("rows[3].cells[1].text"),
  capped at `limit`. It is strict on type: 1 and True differ, 1 and 1.0 differ, a list
  and a tuple differ, because the digests of those differ too. NaN equals NaN, since
  both sides spell it the same way. A list of plain values (the words of a paragraph)
  is reported once, at its first differing index, with `window` neighbours either side,
  instead of once per shifted word.
- `same(a, b)` is `differences(a, b) == []`, cheaply.
- `brief(value)` caps how much of a value goes into one log line.
- `Listing` digests what a run read, so two runs can be shown to have read the same
  inputs.
- `met(checked, passed, unchecked)` is the pass rule: an empty run, or one that left
  anything unchecked, does not pass, however clean the rest looks.
- `new_run_folder(root)` makes a folder no earlier run has, and `run_entry(path)`
  appends one JSON line per run to a log, also when the run crashes.

Writes go through `fsio`, so the run folder's root must be a write root.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import math
import os

from . import fsio
from .pins import _append_line

__all__ = ["DEFAULT_LIMIT", "DEFAULT_WINDOW", "MAX_LOGGED_CHARS", "differences", "same",
           "brief", "Listing", "met", "new_run_folder", "run_entry"]

DEFAULT_LIMIT = 21       # one more than a reader wants, so "there were more" can be said
DEFAULT_WINDOW = 12
MAX_LOGGED_CHARS = 400
_CONTAINERS = (dict, list, tuple)


def brief(value, limit: int = MAX_LOGGED_CHARS):
    """`value` itself when short, else a stand-in, so one log line cannot carry a whole
    table or a page of prose. A long string keeps its first `limit` characters and says
    how long it was; a long dict, list or tuple becomes its kind and size."""
    if isinstance(value, str):
        if len(value) > limit:
            return value[:limit] + f"... ({len(value)} characters)"
    elif isinstance(value, _CONTAINERS):
        text = json.dumps(value, ensure_ascii=False, default=repr)
        if len(text) > limit:
            return f"({type(value).__name__} of {len(value)} items, {len(text)} characters)"
    return value


def _same_leaf(a, b) -> bool:
    if type(a) is not type(b):
        return False
    if isinstance(a, float) and math.isnan(a):
        return math.isnan(b)
    return a == b


def _sorted_keys(keys) -> list:
    try:
        return sorted(keys)
    except TypeError:                   # keys of mixed types, e.g. 1 and "1"
        return sorted(keys, key=lambda k: (type(k).__name__, repr(k)))


def _key_path(path: str, key) -> str:
    if isinstance(key, str):
        return f"{path}.{key}" if path else key
    return f"{path}[{key!r}]"


def _walk(a, b, path: str, found: list, limit: int, window: int) -> None:
    if type(a) is not type(b):
        found.append({"path": path, "a": brief(a), "b": brief(b)})
        return
    if isinstance(a, dict):
        for key in _sorted_keys(a.keys() | b.keys()):
            if len(found) >= limit:
                return
            here = _key_path(path, key)
            if key not in b:
                found.append({"path": here, "what": "only in a", "a": brief(a[key])})
            elif key not in a:
                found.append({"path": here, "what": "only in b", "b": brief(b[key])})
            else:
                _walk(a[key], b[key], here, found, limit, window)
        return
    if isinstance(a, (list, tuple)):
        if not any(isinstance(item, _CONTAINERS) for item in (*a, *b)):
            if len(a) == len(b) and all(map(_same_leaf, a, b)):
                return
            at = next((i for i, (x, y) in enumerate(zip(a, b)) if not _same_leaf(x, y)),
                      min(len(a), len(b)))
            shown = slice(max(0, at - window), at + window + 1)
            found.append({"path": f"{path}[{at}]", "a_length": len(a), "b_length": len(b),
                          "a": brief(list(a[shown])), "b": brief(list(b[shown]))})
            return
        if len(a) != len(b):
            found.append({"path": path, "what": "length", "a": len(a), "b": len(b)})
        for index, (x, y) in enumerate(zip(a, b)):
            if len(found) >= limit:
                return
            _walk(x, y, f"{path}[{index}]", found, limit, window)
        return
    if not _same_leaf(a, b):
        found.append({"path": path, "a": brief(a), "b": brief(b)})


def differences(a, b, path: str = "", limit: int = DEFAULT_LIMIT,
                window: int = DEFAULT_WINDOW) -> list:
    """Where `a` and `b` differ, in walk order (dict keys sorted), at most `limit` entries.

    Each entry has a "path" and the two sides as "a" and "b", cut down by `brief`.
    A key on one side only is {"what": "only in a"} or "only in b". Lists of unequal
    length whose items are containers give a {"what": "length"} entry and then compare
    the common prefix item by item. A list of plain values gives one entry at its first
    differing index, with "a_length", "b_length" and up to `window` items either side.

    Made for canonical forms, the plain data `json.loads` returns. A dict subclass and a
    dict are different types here, as are a list and a tuple."""
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError(f"limit must be a positive int, not {limit!r}")
    found: list = []
    _walk(a, b, path, found, limit, window)
    return found[:limit]


def same(a, b) -> bool:
    """Equal all the way down with the same types, as `differences` judges it."""
    return not differences(a, b, limit=1)


class Listing:
    """An order-sensitive digest of (key, sha256 of bytes) over what a run read.

    Add the inputs in a stable order (sorted keys) and two runs that read the same
    bytes under the same names get the same hexdigest. Keys are length-prefixed, so no
    choice of key text can make two different listings run together into one."""

    def __init__(self) -> None:
        self._digest = hashlib.sha256()
        self.count = 0

    def add(self, key: str, raw: bytes) -> None:
        name = key.encode("utf-8")
        self._digest.update(len(name).to_bytes(8, "big") + name + hashlib.sha256(raw).digest())
        self.count += 1

    def hexdigest(self) -> str:
        return self._digest.hexdigest()


def _count(name: str, value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a count, not {value!r}")
    return value


def met(checked: int, passed: int, unchecked: int, evidence=None) -> bool:
    """Whether a run passes: it checked something, everything it checked passed, and
    nothing it should have covered was left unchecked.

    `evidence` is an optional {name: count} of what the checked inputs contained (words,
    tagged values, table rows). A run over inputs that hold none of something has shown
    nothing about it, so any zero count fails the run too."""
    checked, passed = _count("checked", checked), _count("passed", passed)
    unchecked = _count("unchecked", unchecked)
    if passed > checked:
        raise ValueError(f"passed ({passed}) is more than checked ({checked})")
    counts = [_count(name, n) for name, n in (evidence or {}).items()]
    return checked > 0 and unchecked == 0 and passed == checked and all(counts)


def new_run_folder(root: str, now: dt.datetime | None = None) -> str:
    """Create and return `root/<UTC stamp>`, or `<stamp>-2`, `-3` ... when an earlier
    run already has that name. The folder is made with an exclusive mkdir, so two runs
    in the same second, or after the clock steps back, never share one. `now` must be
    timezone-aware; a naive time would be stamped Z without being UTC."""
    if now is None:
        now = dt.datetime.now(dt.timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    stamp = now.astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    fsio.assert_write_allowed(os.path.join(root, stamp))
    os.makedirs(root, exist_ok=True)
    n = 1
    while True:
        folder = os.path.join(root, stamp if n == 1 else f"{stamp}-{n}")
        fsio.assert_write_allowed(folder)
        try:
            os.mkdir(folder)
            return folder
        except FileExistsError:
            n += 1


@contextlib.contextmanager
def run_entry(path: str, **fields):
    """Yield a dict that is appended to the JSON Lines log at `path` when the block ends.

        with structdiff.run_entry("audit/runs.jsonl", run=folder_name) as entry:
            ...
            entry.update(status="completed", summary=summary)

    "status" starts as "crashed" and stays so unless the block changes it, so a run
    killed by an exception (KeyboardInterrupt included) still leaves its line, with an
    "error" naming the exception, which is re-raised. The destination is checked against
    the fsio write roots before the block runs, so a mis-aimed log fails before the work,
    not after. A torn last line in the log is not appended onto; the entry starts a
    fresh line. Values that are not JSON are written as their str()."""
    fsio.assert_write_allowed(path)
    entry = {"status": "crashed", **fields}
    try:
        yield entry
    except BaseException as error:
        entry["error"] = f"{type(error).__name__}: {str(error)[:300]}"
        raise
    finally:
        _append_line(path, json.loads(json.dumps(entry, default=str)))
