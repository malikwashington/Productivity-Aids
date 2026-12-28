"""`python -m llmkit.provenance emit | judge | ingest`.

  emit    statements.json -> requests.json (the judge worklist) plus two sidecars:
          map.json (item id -> your ref; judges must never read it) and carried.json
          (verdicts reused from cache.json for unchanged statements).
  judge   requests.json -> responses_<k>.json through a model, k = 1..--runs.
          Or skip this step and have Claude Code subagents read requests.json and
          write responses_<k>.json themselves.
  ingest  responses_*.json -> report.json, a printed report and an exit code:
          worst verdict wins per item across runs; 1 when the --fail-on threshold
          is hit or any statement went unanswered.

Every file lives in --out-dir; give each gate run its own directory.
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import os
import sys

from .. import fsio
from .._kit import structured_output
from .core import (INSTRUCTIONS, RANK, RESPONSE_SCHEMA, build_worklist, join_verdicts,
                   leaked_terms, merge_runs, tally)

__all__ = ["main"]


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def _load(path: str, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _p(out_dir: str, name: str) -> str:
    return os.path.join(out_dir, name)


def cmd_emit(args) -> int:
    statements = _load(args.statements)
    if not isinstance(statements, list):
        print(f"ERROR: {args.statements} must hold a JSON list of statements", file=sys.stderr)
        return 2
    blind = []
    if args.blind_terms:
        with open(args.blind_terms, encoding="utf-8") as fh:
            blind = [t.strip() for t in fh if t.strip()]
    cache = {} if args.no_cache else _load(_p(args.out_dir, "cache.json"), {})
    try:
        items, mapping, carried = build_worklist(statements, cache)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    doc = {"generated_at": _now(), "instructions": INSTRUCTIONS,
           "response_schema": RESPONSE_SCHEMA, "count": len(items), "items": items}
    leaked = leaked_terms(doc, blind)
    if leaked:
        print(f"ERROR: blind terms appear in the worklist, refusing to write it: {leaked}",
              file=sys.stderr)
        return 1
    fsio.atomic_write_json(_p(args.out_dir, "requests.json"), doc)
    fsio.atomic_write_json(_p(args.out_dir, "map.json"), mapping)
    fsio.atomic_write_json(_p(args.out_dir, "carried.json"), carried)
    print(f"{len(mapping)} statement(s): {len(items)} to judge, {len(carried)} from cache "
          f"-> {_p(args.out_dir, 'requests.json')}")
    if items:
        print("Next: `judge`, or subagents that read requests.json (and nothing else) and "
              "write responses_<k>.json. Then `ingest`.")
    else:
        print("Nothing changed since the last judged pass; run `ingest` directly.")
    return 0


def cmd_judge(args) -> int:
    from ..runners import claude_cli
    from .judge import judge_items

    if not args.approval_ref:
        print("ERROR: judge sends the worklist to a model, so it needs a privacy decision: "
              "--approval-ref ID, and --privacy-policy PATH to redact (omit the policy only "
              "to opt out of redaction under that approval)", file=sys.stderr)
        return 2
    try:
        runner = claude_cli(model=args.model, privacy={"policy": args.privacy_policy,
                                                       "approval_ref": args.approval_ref})
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    doc = _load(_p(args.out_dir, "requests.json"))
    if doc is None:
        print("ERROR: no requests.json; run `emit` first", file=sys.stderr)
        return 2
    failed = False
    for k in range(args.first_run, args.first_run + args.runs):
        print(f"run {k}:")
        out, failures = judge_items(doc["items"], runner, chunk=args.chunk,
                                    workers=args.workers, attempts=args.attempts)
        path = fsio.atomic_write_json(_p(args.out_dir, f"responses_{k}.json"), out)
        print(f"  {len(out['responses'])}/{len(doc['items'])} answered -> {path}")
        failed = failed or bool(failures)
    return 1 if failed else 0


def cmd_ingest(args) -> int:
    mapping = _load(_p(args.out_dir, "map.json"))
    if mapping is None:
        print("ERROR: no map.json; run `emit` first", file=sys.stderr)
        return 2
    carried = _load(_p(args.out_dir, "carried.json"), {})
    paths = sorted(glob.glob(_p(args.out_dir, "responses_*.json")))
    runs = []
    so = structured_output()
    for path in paths:
        doc = _load(path)
        problems = so.validate(doc, RESPONSE_SCHEMA)
        if problems:
            # Kept anyway: merge_runs ignores malformed entries, and dropping the whole
            # file would discard the valid verdicts in it.
            print(f"  ! {os.path.basename(path)}: "
                  + "; ".join(f"{e['path']}: {e['message']}" for e in problems[:3]))
        runs.append(doc)

    results, unanswered, cache_updates = join_verdicts(mapping, merge_runs(runs), carried)
    if not args.no_cache:
        cache = _load(_p(args.out_dir, "cache.json"), {})
        cache.update(cache_updates)
        fsio.atomic_write_json(_p(args.out_dir, "cache.json"), cache)
    counts = tally(results)
    fsio.atomic_write_json(_p(args.out_dir, "report.json"), {
        "generated_at": _now(), "runs": len(paths), "counts": counts,
        "unanswered": unanswered, "results": results})

    print(f"PROVENANCE: {len(results)} answered over {len(paths)} run(s)\n")
    for r in results:
        if r["verdict"] == "supported" and not r.get("information_lost"):
            continue
        print(f"  [{r['ref']}] {r['verdict'].upper()}: {r['text'][:110]}")
        for c in r["claims"]:
            if c.get("status") != "supported":
                print(f"      - ({c.get('status')}) {c.get('claim', '')[:110]}")
        if r.get("information_lost"):
            print(f"      info lost: {r['information_lost'][:110]}")
    if unanswered:
        print(f"\n  ! {len(unanswered)} statement(s) unanswered by every run: {unanswered[:8]}")
    print(f"\nTotals: {counts['supported']} supported, {counts['stretch']} stretch, "
          f"{counts['unsupported']} unsupported, {counts['information_lost']} underselling.")

    if args.fail_on == "never":
        return 0
    bar = RANK[args.fail_on]
    failing = [r for r in results if RANK[r["verdict"]] >= bar]
    return 1 if failing or unanswered else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m llmkit.provenance",
                                 description="Source-entailment gate for generated text.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    e = sub.add_parser("emit", help="build the judge worklist")
    e.add_argument("--statements", required=True,
                   help='JSON list of {"ref", "text", "sources": [...]}')
    e.add_argument("--blind-terms", help="file of terms (one per line) the judge must not see")
    e.set_defaults(fn=cmd_emit)

    j = sub.add_parser("judge", help="answer the worklist with `claude --print`")
    j.add_argument("--runs", type=int, default=1, help="independent runs (worst wins)")
    j.add_argument("--first-run", type=int, default=1, help="number of the first run file")
    j.add_argument("--model")
    j.add_argument("--privacy-policy", metavar="PATH",
                   help="redaction policy file for destination llm; omit to opt out")
    j.add_argument("--approval-ref", metavar="ID",
                   help="id of the privacy decision (required to send anything)")
    j.add_argument("--chunk", type=int, default=20, help="statements per call")
    j.add_argument("--workers", type=int, default=4)
    j.add_argument("--attempts", type=int, default=3)
    j.set_defaults(fn=cmd_judge)

    i = sub.add_parser("ingest", help="merge runs, report, and set the exit code")
    i.add_argument("--fail-on", choices=["unsupported", "stretch", "never"],
                   default="unsupported")
    i.set_defaults(fn=cmd_ingest)

    for p in (e, j, i):
        p.add_argument("--out-dir", required=True)
    for p in (e, i):
        p.add_argument("--no-cache", action="store_true", help="ignore the verdict cache")

    args = ap.parse_args(argv)
    fsio.set_write_roots([args.out_dir])
    return args.fn(args)
