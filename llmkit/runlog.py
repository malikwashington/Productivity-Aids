"""An append-only JSONL journal of what each run did, and a markdown summary of one run.

Every event from every run goes into one file, `{root}/journal.jsonl`, and is never
rewritten. Anything per-run (filtered lists, the report) is derived from it on demand.

`event` and its `ok`/`failed`/`error` shorthands never raise: a full disk or a bad
directory prints one warning to stderr and the caller carries on. A journal exists to
explain a run, so it must never be the reason a run fails. Anything that gates work
belongs in `manifest`, which raises instead.

The root is `$LLMKIT_RUNLOG_DIR`, else `runlog` under the working directory, read on
every call so tests can redirect it through the environment. Writes go through the
`fsio` allowlist, so configure a root for it.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys

from . import fsio

__all__ = ["DIR_ENV", "RUN_ID_ENV", "root", "journal_path", "run_id", "event", "ok",
           "failed", "error", "read", "latest_run_id", "report"]

DIR_ENV = "LLMKIT_RUNLOG_DIR"
RUN_ID_ENV = "LLMKIT_RUN_ID"
OUTCOMES = ("ok", "failed", "error")

_minted: str | None = None


def root() -> str:
    return os.environ.get(DIR_ENV) or "runlog"


def journal_path() -> str:
    return os.path.join(root(), "journal.jsonl")


def run_id() -> str:
    """`$LLMKIT_RUN_ID` if set, else a UTC timestamp minted once per process.

    Export the variable from whatever launches a multi-process run so every step
    journals (and fingerprints) under the same id."""
    global _minted
    env = os.environ.get(RUN_ID_ENV)
    if env:
        return env
    if _minted is None:
        _minted = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return _minted


def event(stage: str, kind: str, data: dict | None = None, outcome: str = "ok") -> None:
    """Append one event to the journal. Never raises."""
    try:
        line = json.dumps({
            "ts": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
            "run_id": run_id(),
            "stage": stage,
            "outcome": outcome,
            "kind": kind,
            "data": data or {},
        }, default=str) + "\n"  # an odd value in `data` should not cost the event
        path = fsio.assert_write_allowed(journal_path())
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # One write() per line on an O_APPEND file, so concurrent writers interleave
        # whole lines rather than fragments.
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line)
    except Exception as exc:
        print(f"runlog: event {stage}/{kind} not recorded: {type(exc).__name__}: {exc}",
              file=sys.stderr)


def ok(stage: str, kind: str, data: dict | None = None) -> None:
    event(stage, kind, data, "ok")


def failed(stage: str, kind: str, data: dict | None = None) -> None:
    """The step ran and its result was rejected (bad model output, a failed check)."""
    event(stage, kind, data, "failed")


def error(stage: str, kind: str, data: dict | None = None) -> None:
    """The step could not run (an exception, missing input, a transport failure)."""
    event(stage, kind, data, "error")


def read(run: str | None = None) -> list[dict]:
    """Journal events in append order, for one run id or for all runs when `run` is
    None. A missing journal reads as empty; corrupt lines are skipped."""
    try:
        fh = open(journal_path(), encoding="utf-8")
    except FileNotFoundError:
        return []
    events = []
    with fh:
        for line in fh:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict) and (run is None or e.get("run_id") == run):
                events.append(e)
    return events


def latest_run_id() -> str | None:
    """The run id of the last event appended, or None for an empty journal."""
    for e in reversed(read()):
        if e.get("run_id"):
            return e["run_id"]
    return None


def report(run: str | None = None) -> str:
    """Markdown for one run (default: the latest): event counts per stage and outcome,
    then every failed or errored event, so a silent failure is one glance away."""
    rid = run or latest_run_id() or "unknown"
    events = read(rid)
    counts: dict[str, dict[str, int]] = {}
    for e in events:
        per = counts.setdefault(str(e.get("stage", "?")), dict.fromkeys(OUTCOMES, 0))
        outcome = e.get("outcome", "ok")
        per[outcome] = per.get(outcome, 0) + 1

    lines = [f"# Run `{rid}`", "", f"{len(events)} events.", "",
             "| stage | ok | failed | error |", "|---|---|---|---|"]
    for stage in sorted(counts):
        c = counts[stage]
        lines.append(f"| {stage} | {c['ok']} | {c['failed']} | {c['error']} |")
    lines += ["", "## Failures and errors", ""]
    bad = [e for e in events if e.get("outcome") != "ok"]
    if not bad:
        lines.append("None.")
    for e in bad:
        lines.append(f"- **{e.get('outcome')}** `{e.get('stage')}/{e.get('kind')}` "
                     f"({e.get('ts', '')}): {json.dumps(e.get('data', {}), default=str)}")
    return "\n".join(lines) + "\n"
