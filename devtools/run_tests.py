"""Run a unittest suite and leave an audit trail of the run.

Appends one line to AUDIT/runs.jsonl for every run (when, at which commit, whether the
tree had uncommitted changes, how many tests ran and failed, whether it passed or was
interrupted) and one line to AUDIT/failures.jsonl for every test that failed or
errored, with its name and the traceback line that names the exception, paths in it
written relative to TOP_LEVEL_DIR. Commit both
files and a reader can see when a test started failing and when it stopped.

A run passes only when at least one test ran and was not skipped, every test passed,
and every test file under the start folder was loaded. Discovery silently skips a
test file in a folder with no __init__.py, or one whose name is not a valid module
name; such a file is reported as NOT LOADED and counts as a failure.

With --fail-on-resource-warning, a file, socket or connection a test leaves open fails
the run too, each logged as a failure of the test that was running when the leak was
seen (often a later one than the leaker: a leak in a reference cycle is only seen when
the collector runs). This is done in the process, not by grepping the output: such a
warning is raised while an object is finalized, so `-W error::ResourceWarning` cannot
turn it into a test error, and the run would still exit 0.

While the tests run, AUDIT/current-test.txt holds the id of the test that last started,
rewritten as each one starts and removed when the run ends. A run killed from outside
(a timeout) leaves it behind, naming the test that was running.

Standalone: copy this file into any project.

    python3 run_tests.py [START_DIR] [-t TOP_LEVEL_DIR] [--audit-dir DIR]
                         [--exclude PATHSPEC ...] [--fail-on-resource-warning] [-v | -q]

START_DIR defaults to `tests`, relative to the working directory. TOP_LEVEL_DIR (what
test modules are imported relative to) defaults to the git root above START_DIR, else
the working directory. The audit folder defaults to TOP_LEVEL_DIR/audit/tests.
Exit 0 when the run passed, 1 otherwise.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gc
import json
import os
import re
import subprocess
import sys
import unittest
import warnings
from pathlib import Path

FAILED_IMPORT = "unittest.loader._FailedTest."
EXCEPTION_LINE = re.compile(r"^[A-Za-z_][\w.]*(Error|Exception|Exit|Interrupt|Warning)\b")
MAX_MESSAGE_CHARS = 300
CURRENT_TEST = "current-test.txt"


def git(top: Path, *args: str) -> str | None:
    try:
        return subprocess.run(["git", "-C", str(top), *args], capture_output=True, text=True,
                              check=True, timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


def commit_state(top: Path, excludes: list[str]) -> dict:
    """The commit the run was made at, and whether anything under `top` differs from it,
    untracked files included. `excludes` are pathspecs left out of that question: the
    audit folder must be one, or every run would make the next one look uncommitted."""
    status = git(top, "status", "--porcelain", "--", ".", *(f":(exclude){p}" for p in excludes))
    return {"commit": git(top, "rev-parse", "--short", "HEAD"),
            "uncommitted_changes": None if status is None else bool(status)}


def test_ids(suite: unittest.TestSuite) -> list[str]:
    return [i for item in suite
            for i in (test_ids(item) if isinstance(item, unittest.TestSuite) else [item.id()])]


def not_loaded(start: Path, top: Path, suite: unittest.TestSuite) -> list[str]:
    """Test files under `start` that discovery never imported, relative to `top`.

    A file with no test in it (a helper named test_*.py) was still imported and is not
    listed. A file whose import failed is already a test error, under the id unittest
    gives it, and is not listed twice."""
    imported = {str(Path(m.__file__).resolve()) for m in list(sys.modules.values())
                if getattr(m, "__file__", None)}
    failed = {i[len(FAILED_IMPORT):] for i in test_ids(suite) if i.startswith(FAILED_IMPORT)}
    return [str(f.relative_to(top)) for f in sorted(start.rglob("test_*.py"))
            if str(f.resolve()) not in imported
            and ".".join(f.relative_to(top).with_suffix("").parts) not in failed]


def exception_line(trace: str) -> str:
    """The traceback line naming the exception. Lines after it are the assertion's own
    diff, so the last line is not it. With chained exceptions, the last one is."""
    # An exception class with an unusual name still starts at the margin.
    at_margin = [line for line in trace.strip().splitlines()
                 if line[:1].isalpha() and not line.startswith("Traceback")]
    lines = [line for line in at_margin if EXCEPTION_LINE.match(line)] or at_margin
    return lines[-1][:MAX_MESSAGE_CHARS] if lines else ""


def track_current_test(result: unittest.TestResult, path: Path) -> None:
    """Make `result` write each starting test's id to `path`, replacing what was there.
    The file is closed after each write, so a process killed mid-test leaves it whole."""
    start = result.startTest

    def start_test(test):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(test.id() + "\n", encoding="utf-8")
        except OSError:
            pass                    # a name for a hang is a help, not a reason to stop the run
        start(test)
    result.startTest = start_test


class LeakWatch:
    """Records every ResourceWarning raised while it is active, with the id of the test
    running at the time.

    Default warning filters ignore ResourceWarning, and the "default" action shows each
    one only once per code location, so the filter is set to "always" for the run. A
    warning an "error" filter turned into an exception inside a finalizer reaches
    sys.unraisablehook instead of showwarning, so that is watched too."""

    BEFORE = "(before the first test)"

    def __init__(self, result: unittest.TestResult):
        self.leaks: list[tuple[str, str]] = []
        self.current = self.BEFORE
        start = result.startTest

        def start_test(test):
            self.current = test.id()
            start(test)
        result.startTest = start_test

    def _seen(self, message) -> None:
        text = str(message).strip().splitlines()
        self.leaks.append((self.current, f"ResourceWarning: {text[0] if text else ''}"[:MAX_MESSAGE_CHARS]))

    def __enter__(self):
        self._catch = warnings.catch_warnings()
        self._catch.__enter__()
        warnings.simplefilter("always", ResourceWarning)
        show = warnings.showwarning

        def showwarning(message, category, *args, **kwargs):
            if issubclass(category, ResourceWarning):
                self._seen(message)
            show(message, category, *args, **kwargs)
        warnings.showwarning = showwarning
        self._hook = sys.unraisablehook

        def hook(unraisable):
            if unraisable.exc_type is not None and issubclass(unraisable.exc_type, ResourceWarning):
                self._seen(unraisable.exc_value)
            self._hook(unraisable)
        sys.unraisablehook = hook
        return self

    def __exit__(self, *exc):
        try:
            gc.collect()    # finalize what the last tests leaked in reference cycles
        finally:
            sys.unraisablehook = self._hook
            self._catch.__exit__(*exc)
        return False


def failure_rows(run: str, result: unittest.TestResult, skipped_files=(), leaks=()) -> list[dict]:
    rows = [{"run": run, "test": name, "kind": "not_loaded",
             "message": "discovery did not load this test file"} for name in skipped_files]
    rows += [{"run": run, "test": test, "kind": "resource_warning", "message": message}
             for test, message in leaks]
    for kind, items in (("failure", result.failures), ("error", result.errors),
                        ("unexpected_success", result.unexpectedSuccesses)):
        for item in items:
            test, trace = item if isinstance(item, tuple) else (item, "")
            rows.append({"run": run, "test": test.id(), "kind": kind, "message": exception_line(trace)})
    return rows


def append_lines(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    with path.open("a+b") as out:
        # A torn last line (a run killed mid-write) has no newline; appending onto it
        # would fuse it with this run's first line and lose both.
        out.seek(0, os.SEEK_END)
        if out.tell():
            out.seek(-1, os.SEEK_END)
            if out.read(1) != b"\n":
                text = "\n" + text
        out.write(text.encode("utf-8"))


def record(run: str, started: str, start_label: str, result: unittest.TestResult, audit: Path,
           state: dict, skipped_files=(), interrupted: bool = False, leaks=None, top: Path | None = None) -> bool:
    """Log the run and its failures; return whether the run passed. `leaks` is None
    when resource warnings were not watched, else the (test id, message) pairs seen.
    Paths under `top` in messages are written relative to it, so the log does not carry
    the machine's folder layout."""
    rows = failure_rows(run, result, skipped_files, leaks or ())
    if top is not None:
        for row in rows:
            row["message"] = row["message"].replace(f"{top}{os.sep}", "")
    executed = result.testsRun - len(result.skipped)
    # No test run at all is not a pass: an empty or all-skipped suite has shown nothing.
    passed = result.wasSuccessful() and executed > 0 and not rows and not interrupted
    append_lines(audit / "failures.jsonl", rows)
    append_lines(audit / "skips.jsonl", [{"run": run, "test": test.id(), "reason": str(reason)}
                                         for test, reason in result.skipped])
    append_lines(audit / "runs.jsonl", [{
        "run": run, "started": started, **state, "start_dir": start_label,
        "tests": result.testsRun, "failed": len(rows), "skipped": len(result.skipped),
        "passed": passed, "interrupted": interrupted,
        "resource_warnings": None if leaks is None else len(leaks)}])
    return passed


def default_top(start: Path) -> Path:
    probe = start if start.is_dir() else Path.cwd()
    root = git(probe, "rev-parse", "--show-toplevel")
    return Path(root).resolve() if root else Path.cwd().resolve()


def relative_or_absolute(path: Path, top: Path) -> str:
    try:
        return str(path.relative_to(top))
    except ValueError:
        return str(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("start_dir", nargs="?", default="tests",
                        help="folder of tests, relative to the working directory (default: tests)")
    parser.add_argument("-t", "--top-level-dir", type=Path,
                        help="folder test modules are imported relative to (default: the git root, else the working directory)")
    parser.add_argument("--audit-dir", type=Path,
                        help="where runs.jsonl, failures.jsonl and skips.jsonl go (default: TOP_LEVEL_DIR/audit/tests)")
    parser.add_argument("--exclude", action="append", default=[], metavar="PATHSPEC",
                        help="a path, relative to TOP_LEVEL_DIR, that does not count as an uncommitted change (repeatable)")
    parser.add_argument("--fail-on-resource-warning", action="store_true",
                        help="fail the run when a test leaves a file, socket or connection open")
    loud = parser.add_mutually_exclusive_group()
    loud.add_argument("-v", "--verbose", dest="verbosity", action="store_const", const=2, default=1)
    loud.add_argument("-q", "--quiet", dest="verbosity", action="store_const", const=0)
    args = parser.parse_args(argv)

    start = Path(args.start_dir).resolve()
    top = args.top_level_dir.resolve() if args.top_level_dir else default_top(start)
    audit = (args.audit_dir or top / "audit" / "tests").resolve()
    start_label = relative_or_absolute(start, top)
    excludes = list(args.exclude)
    try:
        excludes.append(str(audit.relative_to(top)))
    except ValueError:
        pass                        # outside the tree: git status cannot see it anyway
    now = dt.datetime.now(dt.timezone.utc)
    # Read before the tests run, so files a test leaves behind do not count.
    state = commit_state(top, excludes)

    result, skipped_files, interrupted = unittest.TestResult(), [], False
    watch = None
    try:
        if not start.is_dir():
            skipped_files = [f"{start_label} (folder not found)"]
        elif start != top and top not in start.parents:
            skipped_files = [f"{start_label} (not inside the top-level folder {top})"]
        else:
            try:
                suite = unittest.defaultTestLoader.discover(str(start), top_level_dir=str(top))
            except ImportError as error:    # the start folder is not a package, so nothing in it loads
                skipped_files = [f"{start_label} ({error})"]
            else:
                skipped_files = not_loaded(start, top, suite)
                runner = unittest.TextTestRunner(verbosity=args.verbosity)
                result = runner._makeResult()   # made here so a run cut short still has its results
                runner._makeResult = lambda: result
                track_current_test(result, audit / CURRENT_TEST)
                if args.fail_on_resource_warning:
                    watch = LeakWatch(result)
                    with watch:
                        runner.run(suite)
                else:
                    runner.run(suite)
    except KeyboardInterrupt:
        interrupted = True
    finally:
        try:
            (audit / CURRENT_TEST).unlink()
        except OSError:
            pass                    # never written (no test started), or already gone
        # Written whatever happened, so an interrupted or crashed run still leaves its line.
        leaks = None
        if args.fail_on_resource_warning:
            leaks = watch.leaks if watch else []
        passed = record(now.strftime("%Y%m%dT%H%M%S.%fZ"), now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        start_label, result, audit, state, skipped_files, interrupted, leaks, top)
    for name in skipped_files:
        print(f"NOT LOADED: {name}", file=sys.stderr)
    for test, message in leaks or ():
        print(f"LEAKED during {test}: {message}", file=sys.stderr)
    if interrupted:
        print("INTERRUPTED", file=sys.stderr)
    elif result.testsRun - len(result.skipped) == 0:
        print("FAILED: no test ran", file=sys.stderr)
    print(f"audit trail: {relative_or_absolute(audit, top)}/runs.jsonl")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
