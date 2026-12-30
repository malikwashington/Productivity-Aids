#!/usr/bin/env python3
"""run_all.py - run every kit module's tests, the cross-module integration tests and the
helper-copy drift check, and write one results table.

Answers "does the whole kit still work, together, right now?": each registered module whose
module.json is marked `"forge": true` (read from registry.json, wherever the module lives) is found,
its manifest `tests` command is run with `python -B` (no __pycache__, which would embed the local
path), any Node `*.test.js` files are run with `node --test` when node is on PATH, then this
module's tests/ and `golden-run drift` run against golden-drift.json next to this file.

Usage:
    python run_all.py                    # everything; writes out/RESULTS.md next to this file
    python run_all.py --only redact --only sanitize
    python run_all.py --no-integration --no-drift --no-write
    python run_all.py --timeout 900

Inputs:
    --only NAME       run only these modules (repeatable); integration and drift still run unless
                      switched off. A partial run never overwrites out/RESULTS.md
    --no-node         skip Node test files
    --no-integration  skip kit/system_tests_runner/tests
    --no-drift        skip the golden-run drift check
    --no-write        do not write out/RESULTS.md
    --timeout SECS    per-command timeout (default 600)

Outputs:
    A summary table on stdout (module, category, passed/failed/skipped, seconds), after
    each Python suite's row one `SKIP <module>\t<test>\t<reason>` line per skip its verbose
    output shows, then one `SKIP <module>\t(node) <test>\t<reason>` line per Node skip (the
    test and reason `(node)` and `node: reason not read` where the output did not show them),
    and before the table `SKIPS python=<n>`: the Python suites' skipped count from their own
    totals (Node skips are not in it). Also
    kit/system_tests_runner/out/RESULTS.md, with the same table plus the tail of any failing output.

Exit codes: 0 all green, 1 any test failure, error, timeout or drift, 2 bad input.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from _kitpath import _find_registry, resolve  # noqa: E402



def _kit_root():
    """The folder holding registry.json; HERE.parent when there is none or it cannot be found."""
    try:
        registry = _find_registry(HERE)
        if registry is not None:
            return registry.parent
    except Exception:
        pass
    return HERE.parent


KIT = _kit_root()
RAN_RE = re.compile(r"^Ran (\d+) tests? in", re.M)
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
TEST_HEAD_RE = re.compile(r"^(\S+ \([^()\s]+\))(?: \.\.\. |$)")
SKIP_STATUS_RE = re.compile(r"(?:^|\.\.\. )skipped ('.*'|\".*\")\s*$")
SUMMARY_RE = re.compile(r"^(OK|FAILED)(?: \((.*)\))?\s*$", re.M)
NODE_PASS_RE = re.compile(r"^(?:#|ℹ) pass (\d+)", re.M)
NODE_FAIL_RE = re.compile(r"^(?:#|ℹ) fail (\d+)", re.M)
NODE_SKIP_RE = re.compile(r"^(?:#|ℹ) skipped (\d+)", re.M)
# A skipped test in node --test's TAP reporter (`ok 2 - name # SKIP reason`) and its spec reporter
# (`﹣ name (0.1ms) # reason`); which one prints depends on the Node version and on stdout being a TTY.
NODE_TAP_SKIP_RE = re.compile(r"^\s*(?:not )?ok \d+ - (.*?) # SKIP\b ?(.*)$", re.I)
NODE_SPEC_SKIP_RE = re.compile(r"^\s*\ufe63 (.*?) \([\d.]+ms\)(?: # (.*))?$")
NODE_TEST = "(node)"
NODE_UNREAD = "node: reason not read"


def discover(only):
    """The registered modules whose manifest is marked `"forge": true` (the kit modules with tests)."""
    registry = _find_registry(HERE)
    if registry is None:
        raise LookupError("no registry.json at or above %s" % HERE)
    entries = json.loads(registry.read_text(encoding="utf-8"))["modules"]
    mods, marked = [], []
    for name in sorted(entries, key=lambda n: entries[n]["path"]):
        d = registry.parent / entries[name]["path"]
        try:
            m = json.loads((d / "module.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            m = {"_error": f"module.json unreadable: {e}"}
        if m.get("forge") is not True:
            continue
        marked.append(d.name)
        if only and d.name not in only:
            continue
        mods.append((d, m))
    if not marked:
        raise LookupError('no registered module is marked "forge": true in %s' % registry)
    return mods


def py_cmd(cmd: str):
    """Turn a manifest `tests` string into argv that uses this interpreter with -B."""
    parts = cmd.split()
    if not parts or parts[0] not in ("python", "python3", "py"):
        return None
    argv = [sys.executable, "-B"] + parts[1:]
    if "unittest" in argv and not {"-v", "--verbose"} & set(argv):
        # -v names each skipped test with its reason, which skip_lines reads.
        # (after `discover` when present: its own options must follow it)
        at = argv.index("discover") if "discover" in argv else argv.index("unittest")
        argv.insert(at + 1, "-v")
    return argv


def run(argv, cwd, timeout):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    t0 = time.monotonic()
    try:
        p = subprocess.run(argv, cwd=str(cwd), env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or ""), time.monotonic() - t0
    except subprocess.TimeoutExpired:
        return -1, f"TIMEOUT after {timeout}s", time.monotonic() - t0
    except OSError as e:
        return -2, f"could not start: {e}", time.monotonic() - t0


def parse_unittest(rc, out):
    ran = sum(int(n) for n in RAN_RE.findall(out))
    failed = skipped = 0
    for _, detail in SUMMARY_RE.findall(out):
        for kv in (detail or "").split(","):
            k, _, v = kv.strip().partition("=")
            if v.isdigit():
                if k in ("failures", "errors"):
                    failed += int(v)
                elif k == "skipped":
                    skipped += int(v)
    if rc != 0 and failed == 0:
        failed = 1  # crashed, import error, timeout: count it as a failure
    return max(ran - failed - skipped, 0), failed, skipped


def skip_lines(module: str, out: str) -> list[str]:
    """One `SKIP <module>\\t<test>\\t<reason>` line per test that `unittest -v` output reports as skipped."""
    lines, test = [], ""
    # A test's id line can be followed by a docstring line or stderr noise before its
    # status, so the id is remembered from the line that opens the test.
    for line in ANSI_RE.sub("", out).splitlines():
        head = TEST_HEAD_RE.match(line)
        if head:
            test = head.group(1)
        status = SKIP_STATUS_RE.search(line)
        if not status or not test:
            continue
        reason, test_id = status.group(1), test
        try:
            reason = ast.literal_eval(reason)
        except (ValueError, SyntaxError):
            pass
        clean = [re.sub(r"[\t\r\n]", " ", str(part)) for part in (module, test_id, reason)]
        lines.append("SKIP " + "\t".join(clean))
    return lines


def node_skip_lines(module: str, out: str, count: int) -> list[str]:
    """One `SKIP <module>\t(node) <test>\t<reason>` line per skip that node --test output shows,
    then `SKIP <module>\t(node)\tnode: reason not read` for each of the `count` skips its totals
    report that no line was read for, so every counted Node skip has a line."""
    found = []
    for line in ANSI_RE.sub("", out).splitlines():
        m = NODE_TAP_SKIP_RE.match(line) or NODE_SPEC_SKIP_RE.match(line)
        if m:
            found.append((f"{NODE_TEST} {m.group(1)}", (m.group(2) or "").strip() or "SKIP"))
    found += [(NODE_TEST, NODE_UNREAD)] * max(count - len(found), 0)
    return ["SKIP " + "\t".join(re.sub(r"[\t\r\n]", " ", part) for part in (module, test, reason))
            for test, reason in found]


def parse_node(rc, out):
    p = sum(int(n) for n in NODE_PASS_RE.findall(out))
    f = sum(int(n) for n in NODE_FAIL_RE.findall(out))
    s = sum(int(n) for n in NODE_SKIP_RE.findall(out))
    if rc != 0 and f == 0:
        f = 1
    return p, f, s


def clean_pycache(*roots: Path):
    for root in roots:
        for p in root.rglob("__pycache__"):
            shutil.rmtree(p, ignore_errors=True)


def scrub(text: str) -> str:
    """Replace local absolute paths so RESULTS.md never records where the kit lives."""
    for base, label in ((KIT, "<kit>"), (Path.home(), "<home>")):
        raw = str(base)
        forms = {raw, raw.replace("\\", "/"), base.as_posix(), raw.replace("\\", "\\\\")}
        for form in sorted(forms, key=len, reverse=True):
            text = text.replace(form, label)
    return text


def tail(text, n=40):
    lines = scrub(text).strip().splitlines()
    return "\n".join(lines[-n:])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--only", action="append", default=[])
    ap.add_argument("--no-node", action="store_true")
    ap.add_argument("--no-integration", action="store_true")
    ap.add_argument("--no-drift", action="store_true")
    ap.add_argument("--no-write", action="store_true")
    ap.add_argument("--timeout", type=int, default=600)
    a = ap.parse_args(argv)

    try:
        mods = discover(set(a.only))
    except LookupError as e:
        print(f"run_all: {e}", file=sys.stderr)
        return 2
    if a.only and len(mods) != len(set(a.only)):
        found = {d.name for d, _ in mods}
        print(f"unknown module(s): {', '.join(sorted(set(a.only) - found))}", file=sys.stderr)
        return 2
    node = None if a.no_node else shutil.which("node")
    rows, failures = [], []
    ran_in = [HERE]  # folders a suite ran in; their byte code is removed at the end
    py_skips = 0    # skips counted from the Python suites' own totals; check_all compares the SKIP lines to it

    for d, m in mods:
        cat = m.get("category", "?")
        if "_error" in m:
            rows.append((d.name, cat, 0, 1, 0, 0.0, "manifest"))
            failures.append((d.name, m["_error"]))
            continue
        argv = py_cmd(m.get("tests", ""))
        if argv is None:
            rows.append((d.name, cat, 0, 1, 0, 0.0, "no tests"))
            failures.append((d.name, f"unrunnable tests command: {m.get('tests')!r}"))
            continue
        ran_in.append(d)
        rc, out, secs = run(argv, d, a.timeout)
        p, f, s = parse_unittest(rc, out)
        py_skips += s
        kind = "py"
        node_skips = []
        if node:
            for js in sorted(d.rglob("*.test.js")):
                if {"fixtures", "node_modules", "templates"} & set(js.parts):
                    # templates/ hold tests for *generated* projects; they only run after rendering
                    continue
                nrc, nout, nsecs = run([node, "--test", str(js.relative_to(d))], d, a.timeout)
                np_, nf, ns = parse_node(nrc, nout)
                p, f, s, secs = p + np_, f + nf, s + ns, secs + nsecs
                node_skips += node_skip_lines(d.name, nout, ns)
                kind = "py+node"
                if nf:
                    failures.append((f"{d.name} ({js.name})", tail(nout)))
        if rc != 0:
            failures.append((d.name, tail(out)))
        rows.append((d.name, cat, p, f, s, secs, kind))
        print(f"{'FAIL' if f else 'ok  '} {d.name:28} {p:4} passed {f:3} failed {s:3} skipped  {secs:6.1f}s",
              flush=True)
        for line in skip_lines(d.name, out) + node_skips:
            print(line, flush=True)

    if not a.no_integration and (HERE / "tests").is_dir():
        rc, out, secs = run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-v"],
                            HERE, a.timeout)
        p, f, s = parse_unittest(rc, out)
        py_skips += s
        rows.append(("_integration", "integration", p, f, s, secs, "py"))
        if rc != 0:
            failures.append(("_integration", tail(out, 80)))
        print(f"{'FAIL' if f else 'ok  '} {'_integration':28} {p:4} passed {f:3} failed {s:3} skipped  {secs:6.1f}s")
        for line in skip_lines("_integration", out):
            print(line)

    drift_line = "not run"
    if not a.no_drift:
        gr = resolve("golden-run", start=HERE) / "golden_run.py"
        cfg = HERE / "golden-drift.json"
        if gr.is_file() and cfg.is_file():
            rc, out, secs = run([sys.executable, "-B", str(gr), "drift", "--config", str(cfg)], HERE, a.timeout)
            ok_groups = len(re.findall(r"^OK\s", out, re.M))
            bad_groups = len(re.findall(r"^(?:DRIFT|MISSING)\s", out, re.M))
            drift_line = ("clean" if rc == 0 else "DRIFT") + f" ({ok_groups} group(s) identical, {bad_groups} drifted)"
            rows.append(("_drift", "integration", 0 if rc else 1, 1 if rc else 0, 0, secs, "drift"))
            if rc != 0:
                failures.append(("_drift", tail(out)))
            print(f"{'FAIL' if rc else 'ok  '} {'_drift':28} {drift_line}")
        else:
            drift_line = "skipped (golden-run or golden-drift.json missing)"
            print(f"skip _drift: {drift_line}")

    clean_pycache(*ran_in)

    tp = sum(r[2] for r in rows)
    tf = sum(r[3] for r in rows)
    ts = sum(r[4] for r in rows)
    tsec = sum(r[5] for r in rows)
    print(f"SKIPS python={py_skips}")
    header = f"{'module':28} {'category':17} {'pass':>5} {'fail':>5} {'skip':>5} {'secs':>7}"
    print("\n" + header + "\n" + "-" * len(header))
    for r in rows:
        print(f"{r[0]:28} {r[1]:17} {r[2]:5} {r[3]:5} {r[4]:5} {r[5]:7.1f}")
    print("-" * len(header))
    print(f"{'TOTAL':28} {'':17} {tp:5} {tf:5} {ts:5} {tsec:7.1f}")
    print(f"node: {'used' if node else 'not found or disabled; *.test.js not run'}   drift: {drift_line}")

    if not a.no_write and not a.only:
        md = ["# new-new kit results", "",
              f"Generated by `kit/system_tests_runner/run_all.py` on {time.strftime('%Y-%m-%d %H:%M')} with "
              f"Python {sys.version.split()[0]}" + (", Node on PATH." if node else ", no Node."), "",
              f"**Totals:** {tp} passed, {tf} failed, {ts} skipped, {len(rows)} suites, {tsec:.0f}s. "
              f"**Drift:** {drift_line}.", "",
              "| module | category | passed | failed | skipped | seconds | runner |",
              "|---|---|---:|---:|---:|---:|---|"]
        for r in rows:
            md.append(f"| {r[0]} | {r[1]} | {r[2]} | {r[3]} | {r[4]} | {r[5]:.1f} | {r[6]} |")
        if failures:
            md += ["", "## Failures", ""]
            for name, text in failures:
                md += [f"### {name}", "", "```", text, "```", ""]
        md += ["", "Skips are tests that need a tool not present here (for example PowerShell, bash or "
               "Node) or a sibling module; see each module's README.", ""]
        out_dir = HERE / "out"
        out_dir.mkdir(exist_ok=True)
        (out_dir / "RESULTS.md").write_text("\n".join(md), encoding="utf-8")
        print("wrote kit/system_tests_runner/out/RESULTS.md")

    return 1 if tf else 0


if __name__ == "__main__":
    sys.exit(main())
