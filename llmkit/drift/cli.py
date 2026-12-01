"""`python -m llmkit.drift spread | sample | compare` over JSON files.

  spread   records.json -> the free signal; --compare-to a previous spread result.
  sample   records.json -> sample.json, the stratified sample to re-grade.
  compare  sample.json + regraded.json -> verdict. Produce regraded.json with your own
           runner (a list of {"id", "grade", "dimensions"?, "fingerprint"}), or call
           `compare.check` from Python with a `regrade` callable instead.

Exit codes: 0 ok, 1 breach (only with --fail-on-breach), 2 unreadable or invalid input.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from .. import fsio
from . import compare as compare_mod
from . import sample as sample_mod
from . import shadow, spread as spread_mod
from .records import load_records

__all__ = ["main"]


def _cuts(text: str | None):
    if not text:
        return None
    try:
        return tuple(float(x) for x in text.split(","))
    except ValueError:
        raise ValueError(f"--cuts must be comma-separated numbers, got {text!r}") from None


def _write(path: str, doc: dict, inputs) -> None:
    real = os.path.realpath(path)
    if any(real == os.path.realpath(p) for p in inputs if p):
        raise ValueError(f"--out {path} is one of the input files; refusing to overwrite it")
    fsio.set_write_roots([os.path.dirname(real)])
    fsio.atomic_write_json(path, doc, sort_keys=True)
    print(f"wrote {path}")


def cmd_spread(args) -> int:
    doc = spread_mod.aggregate(load_records(args.records), spread_warn=args.spread_warn)
    stats = doc["max_spread"]
    print(f"spread: {doc['measured']} of {doc['records']} record(s) measured "
          f"({100 * doc['coverage']:.1f}%)")
    if doc["measured"]:
        print(f"  max spread  mean {stats['mean']}  median {stats['median']}  "
              f"p90 {stats['p90']}  max {stats['max']}")
        if doc["over_warn"] is not None:
            print(f"  above {doc['spread_warn']}: {doc['over_warn']} "
                  f"({100 * (doc['over_warn_rate'] or 0):.1f}%)")
    if doc["low_coverage"]:
        print(f"  LOW COVERAGE: needs >= {spread_mod.MIN_COVERAGE_N} measured and "
              f">= {spread_mod.MIN_COVERAGE_PCT:.0%} of records; reported, not concluded from")
    breach = False
    if args.compare_to:
        with open(args.compare_to, encoding="utf-8") as fh:
            movement = spread_mod.delta(json.load(fh), doc)
        doc["delta"] = movement
        print(f"  vs {args.compare_to}: comparable {movement['comparable']}")
        for line in movement["reasons"]:
            print(f"    ! {line}")
        for line in movement["breaches"]:
            print(f"    BREACH: {line}")
        breach = movement["breach"]
    if args.out:
        _write(args.out, doc, [args.records, args.compare_to])
    return 1 if breach and args.fail_on_breach else 0


def cmd_sample(args) -> int:
    doc = sample_mod.select(load_records(args.records), size=args.size, seed=args.seed,
                            cuts=_cuts(args.cuts) or sample_mod.DEFAULT_BAND_CUTS)
    print(f"sample: {len(doc['selected'])} of {doc['funnel']['eligible']} eligible "
          f"(seed {doc['seed']!r})")
    for label, quota in doc["quotas"].items():
        print(f"  {label:<14} {quota:>4} of {doc['available'][label]}")
    for note in doc["notes"]:
        print(f"  ! {note}")
    if args.out:
        _write(args.out, doc, [args.records])
    return 0


def cmd_compare(args) -> int:
    cuts = _cuts(args.cuts)
    if cuts is None:
        with open(args.stored, encoding="utf-8") as fh:
            raw = json.load(fh)
        cuts = (raw.get("cuts") if isinstance(raw, dict) else None) or sample_mod.DEFAULT_BAND_CUTS
    # The comparison only reads its inputs; the guard proves that.
    with shadow.guard([args.stored, args.regraded]):
        report = compare_mod.compare_grades(load_records(args.stored), load_records(args.regraded),
                                     cuts=cuts)
    control = report["stats"]["control"]
    print(f"compare: {report['answered']} of {report['requested']} re-graded"
          f"   missing {len(report['missing'])}   incomparable {len(report['incomparable'])}")
    if control["n"]:
        print(f"  unchanged inputs  n={control['n']}  mean delta {control['mean_delta']:+}  "
              f"mean |delta| {control['mean_abs_delta']}  band flips {control['band_flips']}")
    print(f"VERDICT: {report['verdict']}" + ("   (breach)" if report["breach"] else ""))
    for line in report["why"] + report["breaches"]:
        print(f"  {line}")
    for item in report["incomparable"][:10]:
        print(f"  ! {item['id']}: {'; '.join(item['reasons'])}")
    if args.out:
        _write(args.out, report, [args.stored, args.regraded])
    if not args.fail_on_breach or not report["breach"]:
        return 0
    return 0 if report["verdict"] == "INCONCLUSIVE" and args.allow_inconclusive else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m llmkit.drift",
                                 description="Does the grader still grade the way it used to?")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("spread", help="within-run self-disagreement (free)")
    s.add_argument("--records", required=True)
    s.add_argument("--spread-warn", type=float)
    s.add_argument("--compare-to", help="a previous `spread --out` result")
    s.add_argument("--fail-on-breach", action="store_true")
    s.set_defaults(fn=cmd_spread)

    p = sub.add_parser("sample", help="stratified sample to re-grade")
    p.add_argument("--records", required=True)
    p.add_argument("--size", type=int, default=sample_mod.DEFAULT_SIZE)
    p.add_argument("--seed", default="")
    p.add_argument("--cuts", help="band cut points, e.g. 40,60,80 (default 25,50,75)")
    p.set_defaults(fn=cmd_sample)

    c = sub.add_parser("compare", help="stored vs re-graded -> verdict")
    c.add_argument("--stored", required=True, help="the `sample --out` file")
    c.add_argument("--regraded", required=True)
    c.add_argument("--cuts", help="default: the sample's own cuts")
    c.add_argument("--fail-on-breach", action="store_true")
    c.add_argument("--allow-inconclusive", action="store_true",
                   help="with --fail-on-breach, do not fail on INCONCLUSIVE")
    c.set_defaults(fn=cmd_compare)

    for parser in (s, p, c):
        parser.add_argument("--out")
    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
