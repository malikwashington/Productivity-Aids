#!/usr/bin/env python3
"""The v3 test ledger: proof that no new-v3 capability test is lost while they move into libs.

Usage:
    python3 -B new-v3/v3_ledger.py build [--force]
    python3 -B new-v3/v3_ledger.py check [--final]
    python3 -B new-v3/v3_ledger.py set --old-id ID --new-id ID --status S [--note N] [--lib NAME]
    python3 -B new-v3/v3_ledger.py set --from-map FILE
    (every command also takes --root DIR and --ledger FILE)

The ledger is docs/superpowers/plans/v3-test-ledger.tsv, one row per test that
`unittest.defaultTestLoader.discover("new-v3/capabilities/tests")` found when it was built.
Columns: old_id, capability, lib, new_id, status, note.

Statuses: pending (not moved yet), moved (same body, import changed), rewritten (same assertion
against the surviving API), inverted (the test pinned a defect and now asserts the fix; the note names
the defect), deleted (only where the note cites a decision by Malik: it must contain the word
"decision" and the name "Malik").

`lib` is the registered module that holds `new_id`, looked up through registry.json, so a test that
moves into any registered module (not only one under libs/) is found. `set` fills it in by searching
every registered module's tests when --lib is not given. `new_id` is the test id as that module's own
discovery gives it: `-t <module>` when its tests/ folder is a package, `-t <module>/tests` otherwise.

`check` applies the four rules of the consolidation spec, section 4.2:
  1. every old_id is still in new-v3 (pending), or its new_id is present in a registered module
     (moved, rewritten, inverted), or it is deleted;
  2. the rows number exactly 2,735 and no new_id appears twice;
  3. every new_id passes, read from one unittest run per module;
  4. a deleted row cites a decision.
--final also requires that no row is pending.

Exit codes: 0 every rule holds, 1 a violation, 2 a malformed ledger or bad arguments.
This file is deleted in consolidation Task 26, after its final output is recorded.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

TOTAL = 2735
COLUMNS = ("old_id", "capability", "lib", "new_id", "status", "note")
STATUSES = ("pending", "moved", "rewritten", "inverted", "deleted")
HAS_NEW_ID = ("moved", "rewritten", "inverted")
V3_MODULE = "v3-capabilities"
LEDGER = Path("docs") / "superpowers" / "plans" / "v3-test-ledger.tsv"
# test_capabilities.py holds two capabilities' tests; its classes say which.
SPLIT_FILE = {"test_capabilities": {"TestWorst": "verdict_rollup", "TestBand": "verdict_rollup",
                                    "TestRollup": "verdict_rollup",
                                    "TestArtifactEvidence": "artifact_evidence"}}
DECISION = re.compile(r"\bdecision\b", re.I)
BY_MALIK = re.compile(r"\bMalik\b", re.I)


class Malformed(ValueError):
    """The ledger or a map file cannot be read as a ledger (exit 2)."""


class Row(NamedTuple):
    old_id: str
    capability: str
    lib: str
    new_id: str
    status: str
    note: str


# --- registry and suites -------------------------------------------------------------------------

def find_root(start: Path) -> Path:
    for folder in [start.resolve()] + list(start.resolve().parents):
        if (folder / "registry.json").is_file():
            return folder
    raise Malformed("no registry.json at or above %s" % start)


def registry_modules(root: Path) -> Dict[str, dict]:
    try:
        return json.loads((root / "registry.json").read_text(encoding="utf-8"))["modules"]
    except (OSError, ValueError, KeyError) as exc:
        raise Malformed("unreadable registry %s: %s" % (root / "registry.json", exc))


def module_dir(root: Path, modules: Dict[str, dict], name: str) -> Optional[Path]:
    if name not in modules:
        return None
    return root / modules[name]["path"]


def _test_ids(suite) -> List[Tuple[str, object]]:
    out = []
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            out.extend(_test_ids(item))
        else:
            out.append((item.id(), item))
    return out


def _suite_child(folder: Path, run: bool, out_file: Path) -> None:
    """Runs in a subprocess: discover one module's tests, optionally run them, write {id: status}."""
    tests = folder / "tests"
    top = folder if (tests / "__init__.py").is_file() else tests
    sys.path.insert(0, str(folder))
    suite = unittest.defaultTestLoader.discover(str(tests), top_level_dir=str(top))
    status = {test_id: "listed" for test_id, _ in _test_ids(suite)}
    if run:
        class Recorder(unittest.TestResult):
            def addSuccess(self, test):
                status[test.id()] = "pass"

            def addFailure(self, test, err):
                status[test.id()] = "fail"

            def addError(self, test, err):
                status[test.id()] = "error"

            def addSkip(self, test, reason):
                status[test.id()] = "skip"

            def addExpectedFailure(self, test, err):
                status[test.id()] = "expected-failure"

            def addUnexpectedSuccess(self, test):
                status[test.id()] = "unexpected-success"

            def addSubTest(self, test, subtest, err):
                if err is not None:
                    status[test.id()] = "fail"

        suite.run(Recorder())
    out_file.write_text(json.dumps(status), encoding="utf-8")


def suite_status(folder: Path, run: bool) -> Dict[str, str]:
    """{test id: status} for a module's tests, from a fresh interpreter so suites cannot collide."""
    if not (folder / "tests").is_dir():
        return {}
    with tempfile.TemporaryDirectory() as scratch:
        out_file = Path(scratch) / "status.json"
        cmd = [sys.executable, "-B", str(Path(__file__).resolve()), "_suite", str(folder),
               str(out_file)] + (["--run"] if run else [])
        done = subprocess.run(cmd, cwd=str(folder), capture_output=True, text=True)
        if done.returncode != 0 or not out_file.is_file():
            raise Malformed("could not load the tests of %s: %s" % (folder, done.stderr.strip()[-2000:]))
        return json.loads(out_file.read_text(encoding="utf-8"))


class Holders:
    """Finds which registered module holds a test id, loading each module's suite at most once."""

    def __init__(self, root: Path, run: bool):
        self.root, self.run = root, run
        self.modules = registry_modules(root)
        self.loaded: Dict[str, Dict[str, str]] = {}

    def status_in(self, name: str) -> Optional[Dict[str, str]]:
        folder = module_dir(self.root, self.modules, name)
        if folder is None:
            return None
        if name not in self.loaded:
            self.loaded[name] = suite_status(folder, self.run)
        return self.loaded[name]

    def search(self, test_id: str, skip: Sequence[str] = ()) -> Optional[str]:
        for name in sorted(self.modules):
            if name in skip or name == V3_MODULE:
                continue
            if not (self.root / self.modules[name]["path"] / "tests").is_dir():
                continue
            if test_id in (self.status_in(name) or {}):
                return name
        return None


# --- the ledger file ----------------------------------------------------------------------------

def capability_of(test_id: str) -> str:
    parts = test_id.split(".")
    module = parts[0]
    if module in SPLIT_FILE and len(parts) > 1 and parts[1] in SPLIT_FILE[module]:
        return SPLIT_FILE[module][parts[1]]
    return module[len("test_"):] if module.startswith("test_") else module


def read_ledger(path: Path) -> List[Row]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise Malformed("cannot read ledger %s: %s" % (path, exc))
    if not lines or tuple(lines[0].split("\t")) != COLUMNS:
        raise Malformed("%s: the header must be %s" % (path, "\\t".join(COLUMNS)))
    rows, seen = [], set()
    for number, line in enumerate(lines[1:], start=2):
        cells = line.split("\t")
        if len(cells) != len(COLUMNS):
            raise Malformed("%s:%d: %d columns, expected %d" % (path, number, len(cells), len(COLUMNS)))
        row = Row(*cells)
        if not row.old_id:
            raise Malformed("%s:%d: empty old_id" % (path, number))
        if row.status not in STATUSES:
            raise Malformed("%s:%d: unknown status %r (one of %s)" % (path, number, row.status,
                                                                     ", ".join(STATUSES)))
        if row.old_id in seen:
            raise Malformed("%s:%d: old_id %s appears twice" % (path, number, row.old_id))
        seen.add(row.old_id)
        rows.append(row)
    return rows


def write_ledger(path: Path, rows: Sequence[Row]) -> None:
    for row in rows:
        for cell in row:
            if "\t" in cell or "\n" in cell or "\r" in cell:
                raise Malformed("a cell holds a tab or a line break: %r" % cell)
    text = "\t".join(COLUMNS) + "\n" + "".join("\t".join(row) + "\n" for row in rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    scratch = path.with_name(path.name + ".tmp")
    scratch.write_text(text, encoding="utf-8")
    os.replace(str(scratch), str(path))


# --- commands -----------------------------------------------------------------------------------

def build(root: Path, ledger: Path, force: bool = False) -> Tuple[int, List[str]]:
    if ledger.exists() and not force:
        return 2, ["%s exists; build would reset every row to pending (pass --force to do it)" % ledger]
    folder = module_dir(root, registry_modules(root), V3_MODULE)
    if folder is None:
        return 2, ["module %s is not registered" % V3_MODULE]
    ids = list(suite_status(folder, run=False))
    broken = [i for i in ids if i.startswith("unittest.loader.")]
    if broken:
        return 2, ["a test file failed to load: %s" % ", ".join(broken)]
    write_ledger(ledger, [Row(i, capability_of(i), "", "", "pending", "") for i in ids])
    return 0, ["wrote %d rows to %s, all pending" % (len(ids), ledger)]


def check(root: Path, ledger: Path, *, final: bool = False, total: int = TOTAL) -> Tuple[int, List[str]]:
    rows = read_ledger(ledger)
    holders = Holders(root, run=True)
    v3_dir = module_dir(root, holders.modules, V3_MODULE)
    v3_ids = set(suite_status(v3_dir, run=False)) if v3_dir is not None else set()
    problems: List[str] = []
    notes: List[str] = []

    counts = {status: sum(1 for r in rows if r.status == status) for status in STATUSES}
    if len(rows) != total:
        problems.append("rule 2: %d rows, expected exactly %d" % (len(rows), total))
    seen_new: Dict[str, str] = {}
    for row in rows:
        if row.new_id:
            if row.new_id in seen_new:
                problems.append("rule 2: new_id %s appears twice (%s and %s)"
                                % (row.new_id, seen_new[row.new_id], row.old_id))
            seen_new.setdefault(row.new_id, row.old_id)

    for row in rows:
        here = row.old_id in v3_ids
        if row.status == "pending":
            if not here:
                problems.append("rule 1: %s is pending but no longer in new-v3, and has no new id"
                                % row.old_id)
            if row.new_id:
                problems.append("rule 1: %s is pending but names new id %s" % (row.old_id, row.new_id))
            continue
        if here:
            problems.append("rule 1: %s is %s but still in new-v3" % (row.old_id, row.status))
        if row.status == "deleted":
            if not (DECISION.search(row.note) and BY_MALIK.search(row.note)):
                problems.append("rule 4: %s is deleted without a note citing a decision by Malik"
                                % row.old_id)
            continue
        if not row.new_id:
            problems.append("rule 1: %s is %s with no new id" % (row.old_id, row.status))
            continue
        status = (holders.status_in(row.lib) or {}) if row.lib else {}
        holder = row.lib if row.new_id in status else None
        if holder is None:
            holder = holders.search(row.new_id, skip=[row.lib])
            if holder is not None:
                notes.append("note: %s is in module %s, not %s as the lib column says"
                             % (row.new_id, holder, row.lib or "(blank)"))
        if holder is None:
            problems.append("rule 1: %s: new id %s is in no registered module" % (row.old_id, row.new_id))
            continue
        result = holders.status_in(holder)[row.new_id]
        if result != "pass":
            problems.append("rule 3: %s (%s) did not pass: %s" % (row.new_id, holder, result))

    ledgered = {r.old_id for r in rows}
    for test_id in sorted(v3_ids - ledgered):
        problems.append("rule 1: %s is in new-v3 but not in the ledger" % test_id)
    if final and counts["pending"]:
        problems.append("final: %d rows are still pending" % counts["pending"])

    summary = "rows %d: %s" % (len(rows), ", ".join("%s %d" % (s, counts[s]) for s in STATUSES))
    lines = problems + notes + [summary, "%d violation(s)" % len(problems)]
    return (1 if problems else 0), lines


def _read_map(path: Path) -> List[Dict[str, str]]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise Malformed("cannot read map %s: %s" % (path, exc))
    if not lines:
        raise Malformed("%s is empty" % path)
    header = lines[0].split("\t")
    if not {"old_id", "new_id", "status"} <= set(header) or not set(header) <= {"old_id", "new_id", "status",
                                                                               "note", "lib"}:
        raise Malformed("%s: header needs old_id, new_id, status (and may add note, lib)" % path)
    out = []
    for number, line in enumerate(lines[1:], start=2):
        cells = line.split("\t")
        if len(cells) != len(header):
            raise Malformed("%s:%d: %d columns, expected %d" % (path, number, len(cells), len(header)))
        out.append(dict(zip(header, cells)))
    return out


def set_rows(root: Path, ledger: Path, changes: Sequence[Dict[str, str]]) -> Tuple[int, List[str]]:
    rows = read_ledger(ledger)
    index = {row.old_id: i for i, row in enumerate(rows)}
    holders = Holders(root, run=False)
    lines = []
    for change in changes:
        old_id, new_id, status = change["old_id"], change.get("new_id", ""), change["status"]
        note, lib = change.get("note", ""), change.get("lib", "")
        if old_id not in index:
            raise Malformed("no row with old_id %s" % old_id)
        if status not in STATUSES:
            raise Malformed("unknown status %r (one of %s)" % (status, ", ".join(STATUSES)))
        if status in HAS_NEW_ID:
            if not new_id:
                raise Malformed("%s: status %s needs a new id" % (old_id, status))
            if not lib:
                lib = holders.search(new_id) or ""
                if not lib:
                    raise Malformed("%s: new id %s is in no registered module; pass --lib" % (old_id, new_id))
            elif lib not in holders.modules:
                raise Malformed("%s: --lib %s is not a registered module" % (old_id, lib))
        else:
            new_id, lib = "", ""
        row = rows[index[old_id]]
        rows[index[old_id]] = row._replace(lib=lib, new_id=new_id, status=status, note=note)
        lines.append("%s -> %s %s %s" % (old_id, status, lib, new_id))
    write_ledger(ledger, rows)
    return 0, lines + ["updated %d row(s)" % len(changes)]


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["_suite"]:
        _suite_child(Path(argv[1]), "--run" in argv[3:], Path(argv[2]))
        return 0
    parser = argparse.ArgumentParser(description="Build, check and update the v3 test ledger.")
    parser.add_argument("--root", type=Path, default=None, help="repo root (default: the registry above this file)")
    parser.add_argument("--ledger", type=Path, default=None, help="ledger file (default: %s)" % LEDGER)
    sub = parser.add_subparsers(dest="command")
    p_build = sub.add_parser("build")
    p_build.add_argument("--force", action="store_true", help="overwrite an existing ledger")
    p_check = sub.add_parser("check")
    p_check.add_argument("--final", action="store_true", help="also require that no row is pending")
    p_set = sub.add_parser("set")
    p_set.add_argument("--old-id")
    p_set.add_argument("--new-id", default="")
    p_set.add_argument("--status", choices=STATUSES)
    p_set.add_argument("--note", default="")
    p_set.add_argument("--lib", default="", help="registered module holding the new id (default: searched)")
    p_set.add_argument("--from-map", type=Path, help="TSV with old_id, new_id, status[, note][, lib]")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    if args.command is None:
        parser.print_usage(sys.stderr)
        return 2
    try:
        root = (args.root or find_root(Path(__file__).parent)).resolve()
        ledger = args.ledger or root / LEDGER
        if args.command == "build":
            code, lines = build(root, ledger, args.force)
        elif args.command == "check":
            code, lines = check(root, ledger, final=args.final)
        else:
            if args.from_map is not None:
                if args.old_id or args.status:
                    raise Malformed("--from-map takes no --old-id or --status")
                changes = _read_map(args.from_map)
            elif args.old_id and args.status:
                changes = [{"old_id": args.old_id, "new_id": args.new_id, "status": args.status,
                            "note": args.note, "lib": args.lib}]
            else:
                raise Malformed("set needs --old-id and --status, or --from-map")
            code, lines = set_rows(root, ledger, changes)
    except Malformed as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    for line in lines:
        print(line, file=sys.stderr if code == 2 else sys.stdout)
    return code


if __name__ == "__main__":
    sys.exit(main())
