"""Slice a worklist into batch files, and decide which batches to launch next.

`split` writes `batch_000.json`, `batch_001.json`, ... contiguous from 0, always. The
planner derives its universe of work by globbing that directory, so a gap or a
leftover file from a longer earlier split is work that is silently skipped or
silently redone. Hand-cut batch directories get this wrong; that is the reason the
split is code.

`plan` is a pure function of (universe, done, launched, now): no clock, no disk. The
functions after it are the thin I/O half that feeds it from disk and persists its
launch state.

Shared vs self-contained batches. Every top-level worklist key other than the items
is shared context (instructions, schema, reference material), identical for every
batch:

  mode="shared"  the context is written once to `context.json`; each batch holds only
                 its items. Use this unless a batch must travel without its context.
  mode="self"    each batch inlines the whole context, so it is a complete unit, at
                 the cost of one copy of the context per batch. With a 90 KB context
                 and 175 batches that is ~16 MB of duplication.

`context.json` is as sensitive as the worklist it came from; write it somewhere with
the same protection.
"""
from __future__ import annotations

import fnmatch
import json
import math
import os
import re
import time

from . import fsio

__all__ = ["MODES", "MissingRunIdError", "batch_filename", "context_path", "split",
           "CHUNK", "MAX_ACTIVE", "GRACE", "DONE", "LAUNCH", "WAIT", "plan", "explain",
           "universe_from_disk", "done_from_disk", "load_launched", "save_launched",
           "window_stats"]

MODES = ("shared", "self")


class MissingRunIdError(ValueError):
    """The worklist has no usable run id. Batches stamped with it let whoever ingests
    the answers check they belong to this worklist and not a stale one, so a worklist
    without one is refused rather than split. Pass `id_key=None` to opt out."""


def batch_filename(index: int, prefix: str = "") -> str:
    """Zero-padded to 3 so `ls` sorts in order up to 999. Readers here parse the index
    rather than trusting sort order, so wider indices are still correct."""
    return f"{prefix}batch_{index:03d}.json"


def context_path(out_dir: str) -> str:
    return os.path.join(out_dir, "context.json")


def _batch_re(prefix: str):
    # A regex, not a split on "_": `batch_pids.json` or `r1_b90.json` alongside the
    # batches must be ignored, not crash the parse or be misread as an index.
    return re.compile(r"^" + re.escape(prefix) + r"batch_(\d+)\.json$")


def _scan(directory: str, prefix: str = "") -> set:
    pat = _batch_re(prefix)
    return {int(m.group(1)) for m in map(pat.match, os.listdir(directory)) if m}


def split(worklist: dict, *, batch_size: int, out_dir: str, mode: str = "shared",
          items_key: str = "requests", id_key: str | None = "run_id",
          context_keys=None, prune_stale: bool = False) -> list:
    """Write `worklist[items_key]` as batch files in `out_dir`; return their paths in
    index order.

    Each batch is `{id_key, batch_index, count, items_key}`, plus the context in self
    mode. Context is `context_keys` if given, otherwise every other top-level key; keys
    absent from the worklist are left out, not written as null. An empty item list
    writes nothing, not even `context.json`.

    Raises MissingRunIdError when `id_key` is set and the worklist has no non-blank
    string there. Raises FileExistsError, before writing anything, when `out_dir`
    already holds batches at an index this split will not overwrite (or a
    `context.json` in self mode): those would be read as current work. `prune_stale`
    deletes them instead."""
    if not isinstance(worklist, dict):
        raise TypeError(f"worklist must be a dict, got {type(worklist).__name__}")
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}, got {mode!r}")
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1:
        raise ValueError(f"batch_size must be an int >= 1, got {batch_size!r}")
    header = {}
    if id_key is not None:
        run_id = worklist.get(id_key)
        if not isinstance(run_id, str) or not run_id.strip():
            raise MissingRunIdError(f"worklist has no non-blank string {id_key!r}")
        header[id_key] = run_id
    items = worklist.get(items_key)
    if not isinstance(items, list):
        raise ValueError(f"worklist[{items_key!r}] must be a list, "
                         f"got {type(items).__name__}")

    n_batches = math.ceil(len(items) / batch_size)
    stale = []
    if os.path.isdir(out_dir):
        stale = [batch_filename(i) for i in sorted(_scan(out_dir)) if i >= n_batches]
        if mode == "self" and os.path.exists(context_path(out_dir)):
            stale.append("context.json")
    if stale:
        if not prune_stale:
            more = f" (+{len(stale) - 5} more)" if len(stale) > 5 else ""
            raise FileExistsError(
                f"{out_dir} holds files this split will not overwrite: "
                f"{', '.join(stale[:5])}{more}. A reader globbing the directory would "
                "take them for current work. Use a clean out_dir or prune_stale=True.")
        for name in stale:
            path = os.path.join(out_dir, name)
            fsio.assert_write_allowed(path)
            os.remove(path)

    if not items:
        return []

    if context_keys is None:
        skip = {items_key, id_key}
        context = {k: v for k, v in worklist.items() if k not in skip}
    else:
        context = {k: worklist[k] for k in context_keys if k in worklist}

    # Context first: a reader that finds a batch must be able to find its context.
    if mode == "shared":
        fsio.atomic_write_json(context_path(out_dir), {**header, **context})

    paths = []
    for index in range(n_batches):
        chunk = items[index * batch_size:(index + 1) * batch_size]
        doc = {**header, "batch_index": index, "count": len(chunk)}
        if mode == "self":
            doc.update(context)
        doc[items_key] = chunk          # last, so the header is readable with `head`
        paths.append(fsio.atomic_write_json(os.path.join(out_dir, batch_filename(index)),
                                            doc))
    return paths


#: Tuned on a fan-out of Claude Code subagents against session limits: a chunk per
#: tick, about 1.5 chunks outstanding (more re-tripped 529s), and a grace longer than
#: one chunk's runtime so in-flight work is not relaunched. Retune per transport.
CHUNK = 20
MAX_ACTIVE = 30
GRACE = 1800.0

DONE, LAUNCH, WAIT = "DONE", "LAUNCH", "WAIT"


def plan(*, universe: set, done: set, launched: dict, now: float, chunk: int = CHUNK,
         max_active: int = MAX_ACTIVE, grace: float = GRACE) -> tuple:
    """`(decision, batch_indices, updated_launched)` for this tick.

    DONE when every batch in the universe has landed; LAUNCH with the indices to run,
    `updated_launched` already stamping them at `now` (the caller persists it); WAIT
    when capacity is full or nothing is eligible. A batch launched within `grace` and
    not landed is active; after `grace` it is eligible again, which is how a launch that
    never landed is requeued. Inputs are not mutated.

    An empty universe raises rather than returning DONE: "nothing found to do" and
    "everything done" must not look the same."""
    if not isinstance(universe, (set, frozenset)) or not isinstance(done, (set, frozenset)):
        raise TypeError("universe and done must be sets of int batch indices")
    if not universe:
        raise ValueError("empty universe: refusing to plan; check the batches "
                         "directory (universe_from_disk) first")
    if chunk < 1 or max_active < 1 or grace < 0:
        raise ValueError("need chunk >= 1, max_active >= 1, grace >= 0")

    remaining = universe - done
    if not remaining:
        return DONE, [], dict(launched)
    # Only wanted batches count against capacity, so a stale launch entry for a batch
    # no longer in the universe cannot hold a slot for a whole grace period.
    active = {b for b, ts in launched.items() if b in remaining and now - ts < grace}
    eligible = sorted(b for b in remaining
                      if b not in launched or now - launched[b] >= grace)
    if eligible and len(active) < max_active:
        batch = eligible[:chunk]
        updated = dict(launched)
        updated.update((b, now) for b in batch)
        return LAUNCH, batch, updated
    return WAIT, [], dict(launched)


def explain(decision: str, batches: list, *, universe: set, done: set, launched: dict,
            now: float, grace: float = GRACE) -> str:
    """One log line for a `plan` result."""
    if decision == DONE:
        return DONE
    if decision == LAUNCH:
        return LAUNCH + " " + json.dumps(batches)
    remaining = universe - done
    active = sum(1 for b, ts in launched.items() if b in remaining and now - ts < grace)
    eligible = sum(1 for b in remaining if b not in launched or now - launched[b] >= grace)
    return (f"WAIT done={len(done)} active={active} eligible={eligible} "
            f"remaining={len(remaining)}")


def universe_from_disk(batches_dir: str, *, prefix: str = "") -> set:
    """Every batch index in `batches_dir`. A missing or batch-less directory raises,
    since an empty universe would otherwise read as finished."""
    if not os.path.isdir(batches_dir):
        raise FileNotFoundError(f"{batches_dir!r} is not a directory")
    found = _scan(batches_dir, prefix)
    if not found:
        raise ValueError(f"no {prefix}batch_NNN.json files in {batches_dir!r}; "
                         "the universe would be empty")
    return found


def done_from_disk(responses_dir: str, *, prefix: str = "") -> set:
    """Batch indices that have landed. `prefix` selects a pass, so a repeated pass
    (`r2_batch_007.json`) is tracked separately from the first. A missing directory is
    a cold start: nothing has landed yet."""
    if not os.path.isdir(responses_dir):
        return set()
    return _scan(responses_dir, prefix)


def _read_state(path: str) -> dict:
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as fh:
        raw = json.load(fh)
    if not isinstance(raw, dict) or not all(isinstance(v, dict) for v in raw.values()):
        raise ValueError(f"{path!r}: expected {{namespace: {{batch: epoch}}}}")
    return raw


def load_launched(path: str, *, namespace: str = "default") -> dict:
    """`{batch_index: last_launch_epoch}` for one pass. Launch state is per pass for
    the same reason `done` is: one pass's launch must not cover another's. A missing
    file is a cold start; a malformed one raises, because resetting it would relaunch
    work that is in flight."""
    table = _read_state(path).get(namespace, {})
    return {int(k): float(v) for k, v in table.items()}


def save_launched(path: str, launched: dict, *, namespace: str = "default") -> str:
    """Persist one namespace atomically, keeping the others. Holds the fsio writer lock
    across the read-merge-write so two passes ticking together do not drop each
    other's state."""
    with fsio.single_writer(path, blocking=True):
        doc = _read_state(path)
        doc[namespace] = {str(k): float(v) for k, v in sorted(launched.items())}
        return fsio.atomic_write_json(path, doc, sort_keys=True)


def _dig(obj, dotted: str):
    for part in dotted.split("."):
        if not isinstance(obj, dict) or part not in obj:
            return None
        obj = obj[part]
    return obj


def window_stats(landed_dir: str, since: float, *, window_seconds: float,
                 now: float | None = None, remaining: int = 0, prefix: str = "",
                 pattern: str | None = None, count_key: str | None = None) -> dict:
    """How much work landed in each budget window since `since`, and how many windows
    the `remaining` work needs at that rate.

    For subscription budgets that refresh on a schedule (a weekly cap, say): `since` is
    a window boundary and `window_seconds` the window length, both supplied by the
    caller because they belong to the plan, not the code. Each matching file in
    `landed_dir` is one unit landed at its mtime; `pattern` (fnmatch) selects other
    files than `{prefix}batch_NNN.json`, and `count_key` reads a dotted count out of
    each JSON file instead of counting files.

    The rate is the mean of completed windows, or the current window extrapolated if
    none is complete yet. `windows_to_completion` and `projected_completion_epoch` are
    None when nothing has landed: there is no rate, so no honest estimate."""
    if window_seconds <= 0:
        raise ValueError("window_seconds must be > 0")
    now = time.time() if now is None else now
    if now < since:
        raise ValueError(f"now ({now}) is before the window boundary ({since})")

    events = []
    if os.path.isdir(landed_dir):
        selects = ((lambda n: fnmatch.fnmatch(n, pattern)) if pattern
                   else _batch_re(prefix).match)
        for name in sorted(os.listdir(landed_dir)):
            full = os.path.join(landed_dir, name)
            if not os.path.isfile(full) or not selects(name):
                continue
            units = 1
            if count_key:
                try:
                    with open(full, encoding="utf-8") as fh:
                        val = _dig(json.load(fh), count_key)
                    units = int(val) if isinstance(val, (int, float)) else 0
                except (OSError, ValueError):
                    units = 0
            events.append((os.path.getmtime(full), units))

    cur = int((now - since) // window_seconds)
    buckets = [0] * (cur + 1)
    for ts, units in events:
        i = int((ts - since) // window_seconds) if ts >= since else -1
        if 0 <= i <= cur:          # a future-dated mtime opens no window
            buckets[i] += units

    cur_start = since + cur * window_seconds
    cur_end = cur_start + window_seconds
    fraction = min(1.0, max(0.0, (now - cur_start) / window_seconds))

    completed = buckets[:-1]
    if sum(completed) > 0:
        rate, basis = sum(completed) / len(completed), "completed_windows"
    elif buckets[cur] > 0 and fraction > 0:
        rate, basis = buckets[cur] / fraction, "extrapolated_current"
    else:
        rate, basis = None, None

    if rate and remaining > 0:
        # The window in progress can still absorb work before the budget refreshes.
        headroom = rate * (1.0 - fraction)
        if remaining <= headroom:
            windows, eta = round(remaining / rate, 3), now + remaining / rate * window_seconds
        else:
            extra = math.ceil((remaining - headroom) / rate)
            windows, eta = round((1.0 - fraction) + extra, 3), cur_end + extra * window_seconds
    elif rate:
        windows, eta = 0.0, None
    else:
        windows, eta = None, None

    return {
        "anchor": since, "window_seconds": window_seconds, "now": now,
        "current_window": {"index": cur, "start": cur_start, "end": cur_end,
                           "elapsed_s": now - cur_start, "remaining_s": cur_end - now,
                           "fraction_elapsed": fraction, "landed": buckets[cur]},
        "landed_total": sum(u for _, u in events),
        "landed_before_anchor": sum(u for ts, u in events if ts < since),
        "per_window": [{"index": i, "start": since + i * window_seconds,
                        "end": since + (i + 1) * window_seconds,
                        "landed": n, "partial": i == cur}
                       for i, n in enumerate(buckets)],
        "rate_per_window": rate, "rate_basis": basis, "remaining": remaining,
        "windows_to_completion": windows, "projected_completion_epoch": eta,
    }
