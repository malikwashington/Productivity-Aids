"""Incremental derived data: redo an item only when its input or the deriving code changed.

A derived record (text extracted from a raw file, a summary of a document) is current
when all three hold:

    status == "ok"  and  version == the current version  and
    derived_from == the sha256 of the input as it is recorded now

Everything else is redone on every run. A current item's input is not reread, so
damage to an input whose recorded sha256 has not changed shows up only when the item
is next redone. `version(...)` builds the version string from
the code's own version plus every threshold that can change an outcome: raising a
minimum length turns some "ok" results into "empty", so it must invalidate them too.

`rebuild(inputs, state, derive_fn, version)` does one pass. `inputs` maps each item key
to its input sha256 and is copied first: items that arrive while the run is going are
left for the next run, and the snapshot says exactly which items this run's numbers
cover. `state` maps key to record and is any mutable mapping: a dict loaded with
`load_state` and saved with `save_state`, or a wrapper over a database table.

`derive_fn(key, input_sha256)` returns an `Outcome`. Failures that belong to the item
(missing input, a parse it cannot do) are outcomes; anything else is a bug and
propagates, stopping the run. Records already updated stay updated, so save `state` in
a `finally`. The outcomes `absent`, `corrupt` and `error` say the verified input was
never read, so they say nothing about the content: the record keeps the output,
version and derived_from of its last good result and only its status and reason
change (it is no longer current, so the next run retries it). Any other non-ok status
("empty", "unsupported") is a judgement on the content and clears the output.

derive_fn should write an output file only when it returns "ok", and atomically.
A crash between that write and saving state leaves a new file beside a record that is
not current, which the next run redoes; the reverse order could leave a current record
over an old file that is never revisited.

`gate(counts_by_group, min_share)` is a per-group quality bar, compared as integers so
a share rounded for display cannot pass a group, and so one failing group cannot hide
in a pooled figure. `run_reported(build, path)` writes a report even when the run
dies, with verdict "aborted"; the exit codes are 0 pass, 1 fail, 2 not evaluated,
3 aborted.
"""
from __future__ import annotations

import datetime as dt
import decimal
import fractions
import json
import sys
import traceback
from collections.abc import Callable, Mapping, MutableMapping
from typing import Any, NamedTuple

from . import fsio

__all__ = ["OK", "KEEPS_LAST", "EXIT_CODES", "Outcome", "Run", "version", "is_current",
           "apply", "rebuild", "load_state", "save_state", "group_verdicts", "gate",
           "run_reported"]

OK = "ok"
KEEPS_LAST = frozenset({"absent", "corrupt", "error"})
EXIT_CODES = {"pass": 0, "fail": 1, "not_evaluated": 2, "aborted": 3}


class Outcome(NamedTuple):
    status: str
    reason: str | None = None
    output: Any = None     # JSON-able description of the result: a path, its sha256, a count


class Run(NamedTuple):
    counts: dict           # inputs, skipped_as_current, processed, by_status
    snapshot: dict         # key -> input sha256, as read at the start
    snapshot_utc: str
    discarded: dict        # key -> output of a last good result that no longer stands


def version(base: str, **thresholds) -> str:
    """`base` plus each threshold, sorted by name: version("p3", min_chars=200) is
    "p3/min_chars=200". Pass every setting that can move an item between outcomes."""
    if not isinstance(base, str) or not base:
        raise ValueError("base version must be a non-empty string")
    return "/".join([base] + [f"{k}={thresholds[k]}" for k in sorted(thresholds)])


def is_current(record: Mapping | None, version: str, input_sha256: str | None) -> bool:
    return (isinstance(record, Mapping) and input_sha256 is not None
            and record.get("status") == OK and record.get("version") == version
            and record.get("derived_from") == input_sha256)


def apply(record: Mapping | None, outcome: Outcome, version: str,
          input_sha256: str | None) -> dict:
    """The record after `outcome`. Pure; does not touch any file."""
    if outcome.status in KEEPS_LAST:
        return {**(record or {}), "status": outcome.status, "reason": outcome.reason}
    ok = outcome.status == OK
    return {"status": outcome.status, "reason": outcome.reason, "version": version,
            "derived_from": input_sha256 if ok else None,
            "output": outcome.output if ok else None}


def rebuild(inputs: Mapping[str, str | None], state: MutableMapping[str, dict],
            derive_fn: Callable[[str, str | None], Outcome], version: str, *,
            item_errors: tuple = (), on_record: Callable[[str, dict], None] | None = None
            ) -> Run:
    """Derive every item of `inputs` that is not current, updating `state` in place.

    `item_errors` lists exception types that belong to an item (say, a parser's own
    error) and become an "error" outcome; by default every exception propagates.
    `on_record(key, record)` runs after each update, e.g. to save every N items.
    Returns counts over the snapshot, and in `discarded` the outputs that a non-ok
    outcome cleared, for the caller to delete."""
    snapshot = dict(inputs)
    taken = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    todo = [key for key in sorted(snapshot)
            if not is_current(state.get(key), version, snapshot[key])]
    by_status: dict[str, int] = {}
    discarded = {}
    for key in todo:
        try:
            outcome = derive_fn(key, snapshot[key])
        except item_errors as exc:
            outcome = Outcome("error", f"{type(exc).__name__}: {exc}")
        if not isinstance(outcome, Outcome) or not isinstance(outcome.status, str):
            raise TypeError(f"derive_fn returned {outcome!r} for {key!r}, not an Outcome")
        old = state.get(key)
        new = apply(old, outcome, version, snapshot[key])
        if isinstance(old, Mapping) and old.get("output") is not None and new["output"] is None:
            discarded[key] = old["output"]
        state[key] = new
        by_status[outcome.status] = by_status.get(outcome.status, 0) + 1
        if on_record is not None:
            on_record(key, new)
    counts = {"inputs": len(snapshot), "skipped_as_current": len(snapshot) - len(todo),
              "processed": len(todo), "by_status": dict(sorted(by_status.items()))}
    return Run(counts, snapshot, taken, discarded)


def load_state(path: str) -> dict:
    """The state saved at `path`, or {} if there is none. A file that is not a JSON
    object raises ValueError rather than reading as empty, which would redo every item
    and forget the last good outputs."""
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except FileNotFoundError:
        return {}
    if not isinstance(doc, dict):
        raise ValueError(f"{path}: state is {type(doc).__name__}, expected an object")
    return doc


def save_state(path: str, state: Mapping) -> str:
    return fsio.atomic_write_json(path, dict(state), sort_keys=True)


def _share(value) -> fractions.Fraction:
    # A float goes through repr so 0.81 means 81/100, not the binary value just above
    # it: 486 of 600 is exactly 0.81 but 486 >= 0.81 * 600 is False in floats.
    if isinstance(value, bool):
        raise TypeError("min_share must be a number, not a bool")
    if isinstance(value, float):
        share = fractions.Fraction(repr(value))
    elif isinstance(value, (int, str, fractions.Fraction, decimal.Decimal)):
        share = fractions.Fraction(value)
    else:
        raise TypeError(f"min_share must be a number, not {type(value).__name__}")
    if not 0 <= share <= 1:
        raise ValueError(f"min_share must be between 0 and 1, not {value!r}")
    return share


def group_verdicts(counts_by_group: Mapping[str, tuple], min_share) -> dict:
    """{group: "pass" | "fail" | "not_evaluated"} from {group: (ok, total)}. A group
    with no items is not evaluated: nothing measured is not a pass."""
    share = _share(min_share)
    out = {}
    for group, pair in counts_by_group.items():
        ok, total = pair
        if any(type(n) is not int for n in (ok, total)) or not 0 <= ok <= total:
            raise ValueError(f"group {group!r}: need 0 <= ok <= total as ints, got {pair!r}")
        out[group] = ("not_evaluated" if total == 0 else
                      "pass" if ok * share.denominator >= share.numerator * total else "fail")
    return out


def gate(counts_by_group: Mapping[str, tuple], min_share) -> tuple[str, int]:
    """(verdict, exit code) over all groups: "fail" if any group fails, else
    "not_evaluated" if any group (or the whole mapping) is empty, else "pass"."""
    verdicts = set(group_verdicts(counts_by_group, min_share).values())
    verdict = ("fail" if "fail" in verdicts else
               "not_evaluated" if "not_evaluated" in verdicts or not verdicts else "pass")
    return verdict, EXIT_CODES[verdict]


def run_reported(build: Callable[[], dict], report_path: str, *,
                 describe: Callable[[], dict] | None = None, stream=None
                 ) -> tuple[dict, int]:
    """Run `build()`, write its report to `report_path`, return (report, exit code).

    `build` returns a JSON-able dict with a "verdict" from EXIT_CODES. If it raises
    (or returns no valid verdict), the traceback goes to `stream` (stderr) and the
    report becomes {"verdict": "aborted", "error": ...} plus whatever `describe()`
    adds, e.g. state counts after the failure; a failing `describe` is noted, not
    raised. The run still ends: the point is exit code 3 instead of 1, so a crash is
    not read as a missed threshold, and a report saying what stopped it.
    KeyboardInterrupt and SystemExit propagate. A report that cannot be written
    raises, except for an aborted one, which is printed instead."""
    stream = stream or sys.stderr
    try:
        report = build()
        if not isinstance(report, dict) or report.get("verdict") not in EXIT_CODES:
            raise ValueError(f"build() must return a dict with a verdict in "
                             f"{sorted(EXIT_CODES)}, got {report!r:.200}")
    except Exception as failure:
        traceback.print_exc(file=stream)
        extra = {}
        if describe is not None:
            try:
                extra = dict(describe())
            except Exception as exc:
                extra = {"describe_error": f"{type(exc).__name__}: {exc}"}
        report = {**extra, "verdict": "aborted",
                  "error": f"{type(failure).__name__}: {failure}"}
    try:
        fsio.atomic_write_json(report_path, report)
    except (OSError, TypeError, ValueError) as exc:
        if report["verdict"] != "aborted":
            raise
        print(f"report not written: {type(exc).__name__}: {exc}", file=stream)
        print(json.dumps(report, indent=2, default=str), file=stream)
    return report, EXIT_CODES[report["verdict"]]
