#!/usr/bin/env python3
"""Run every whole-repo check in one command and print one summary table.

Usage: python3 check_all.py [--root DIR] [--fail-on-skip] [--suite-timeout SECONDS] [--only STEP ...]
       python3 check_all.py --profile NAME [--profiles FILE] [--allowed-skips FILE] [--root DIR] [--only STEP ...]

Steps, in order (names for --only):
  registry     build_registry.py --check
  path-lint    path_lint.py
  links        markdown-checks' check-body-links.py over the repo
  tests        every registered module with a tests/ folder (except integration,
               which is the next step), through devtools' run_tests.py
               --fail-on-resource-warning
  integration  integration's run_all.py --no-write

Every command runs under a timeout: --suite-timeout SECONDS (default 600) for each
suite and each simple step, three times that for the integration step. When it
expires the command's whole process tree is killed and its row fails with a detail
starting `timed out after <N> s`. For a suite that detail goes on to name the test that
was running, read from the current-test.txt run_tests.py keeps in the suite's audit
folder: `timed out after <N> s in <test id>`, `...; no test had started`, or `...; the
run had finished` when run_tests.py ended but a process it started kept the output open.
Progress goes to stderr, one `[n/total] <step>:
started` line before each suite or step and one `[n/total] <step>: ok|FAIL (<s> s)`
line after it; the table on stdout is unchanged.

Exit 0 when every step passed, 1 when any step failed or, with --fail-on-skip,
when any test was skipped. --root is the repo to check (default: this file's
folder); the tools always come from this file's checkout, found by module name
in its registry.json. After the table, "skips by reason" counts the skips of
each suite by reason; every skip of the integration step counts under
`integration`, whichever module it came from.

--profile NAME runs one CI job as ci-profiles.json describes it: its steps
(--only narrows them) and, when its "suites" is a list, only those suites in
the tests step. Under a profile every skip must be allowed by a line of
allowed-skips.txt for that profile or for `*`, and fails otherwise
(--fail-on-skip is implied); a line for that profile that matched no skip of a
suite that ran fails too, and so does a suite in which no test executed. Under
"suites": "*" a suite that another profile lists by name is exempt from that
last rule: it must execute in that job, and is checked there. Both files
default to the registry module's folder under --root. Exit 2 for an unknown profile, a listed suite that is not
registered or has no tests/ folder, or a malformed line in either file.
"""
import argparse
import json
import os
import re
import math
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, List, NamedTuple, Optional, Sequence

HERE = Path(__file__).resolve().parent
STEPS = ("registry", "path-lint", "links", "tests", "integration")
# Suites whose tests import their sources from the module folder, which the baseline
# command gets by running `unittest discover -s tests` with that folder as the working directory.
MODULE_ON_PATH = {"v3-capabilities"}
# The integration step's name: the `steps` entry in ci-profiles.json, the suite field of the
# `* | integration |` lines in allowed-skips.txt, and the step's result rows.
INTEGRATION = "integration"
# The registry name of the module whose run_all.py the integration step runs; the tests step
# leaves that module out. Kept apart from INTEGRATION so renaming the module leaves the step's name alone.
RUNNER = "integration"

DEFAULT_TIMEOUT = 600.0     # seconds for one suite or simple step; the integration step gets 3 times this
INTEGRATION_FACTOR = 3
KILL_WAIT = 5.0             # after killing a tree, how long to wait for its output before giving up on it
MAX_TIMEOUT = 10 ** 7       # what the OS wait calls accept; a larger --suite-timeout is clamped to it

RAN = re.compile(r"^Ran (\d+) tests? in", re.M)
SKIPPED = re.compile(r"\bskipped=(\d+)")
RUN_ALL_TOTAL = re.compile(r"^TOTAL\s+(\d+)\s+(\d+)\s+(\d+)\s", re.M)
RUN_ALL_SKIPS = re.compile(r"^SKIPS python=(\d+)$")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
PROFILE_KEYS = {"os", "python", "pip", "steps", "suites"}
COMMAND_KEYS = {"os", "run", "node", "python", "pip"}


class Result(NamedTuple):
    step: str
    ok: bool
    ran: Optional[int] = None
    skipped: int = 0
    detail: str = ""
    warning: str = ""
    skips: tuple = ()                   # (test id, reason) of each skipped test
    executed: Optional[int] = None      # tests that ran and were not skipped, when known


def tool(name: str, rel: str) -> Path:
    """A file of module `name` in this checkout, found through this checkout's registry.json."""
    try:
        modules = json.loads((HERE / "registry.json").read_text(encoding="utf-8"))["modules"]
        return HERE / modules[name]["path"] / rel
    except (OSError, ValueError, KeyError) as exc:
        sys.exit("check_all: cannot find module %r in %s: %s" % (name, HERE / "registry.json", exc))


class Done(NamedTuple):
    """What a command left behind: subprocess.CompletedProcess's fields that check_all reads."""
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False
    timeout: float = 0.0


def _text(data) -> str:
    """Output as str: TimeoutExpired carries what was read so far, as bytes even in text mode."""
    if data is None:
        return ""
    return data.decode("utf-8", errors="replace") if isinstance(data, bytes) else data


def _kill_tree(proc: "subprocess.Popen") -> None:
    """Kill `proc` and everything it started, not only the direct child."""
    if sys.platform == "win32":
        try:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                           capture_output=True, timeout=KILL_WAIT)
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)     # the child leads its own session and group
        except OSError:
            pass
    try:
        proc.kill()         # the child itself, if the tree kill could not reach it
    except OSError:
        pass


def run(cmd: Sequence[str], cwd: Path, extra_path: Optional[Path] = None,
        timeout: Optional[float] = None) -> Done:
    """Run `cmd`, capturing its output. After `timeout` seconds kill its whole process
    tree and return what was captured with timed_out set; a grandchild that still holds
    the pipe open is given KILL_WAIT seconds and then left behind, never waited for."""
    env = None
    if extra_path:
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(extra_path), env.get("PYTHONPATH")]))
    own_group = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if sys.platform == "win32"
                 else {"start_new_session": True})
    proc = subprocess.Popen(list(cmd), cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, env=env, **own_group)
    wait = None if timeout is None else min(timeout, MAX_TIMEOUT)
    try:
        out, err = proc.communicate(timeout=wait)
        return Done(proc.returncode, out, err)
    except subprocess.TimeoutExpired:
        pass
    except BaseException:       # an interrupt: leave nothing running
        _kill_tree(proc)
        raise
    _kill_tree(proc)
    try:
        out, err = proc.communicate(timeout=KILL_WAIT)
    except subprocess.TimeoutExpired as late:
        out, err = _text(late.stdout), _text(late.stderr)
        if sys.platform != "win32":     # on Windows a reader thread holds these; closing would block
            for pipe in (proc.stdout, proc.stderr):
                try:
                    pipe.close()
                except OSError:
                    pass
    return Done(proc.poll() if proc.poll() is not None else -1, out, err, True, timeout)


TIMED_OUT = "timed out after "


def failure_text(out: str) -> str:
    """A failing suite's detail: its tail, unless `out` is already a timeout detail (detail_of's)."""
    return out if out.startswith(TIMED_OUT) else tail(out)


def detail_of(done: Done, where: str = "") -> str:
    """The failure detail for a command's output: its tail, led by the timeout when it timed
    out. `where` follows the timeout on its line (a suite's running_test())."""
    text = tail(done.stdout + done.stderr)
    if done.timed_out:
        return TIMED_OUT + "%g s%s%s" % (done.timeout, where, "\n" + text if text else "")
    return text


def running_test(audit: Path) -> str:
    """Where a timed-out suite was, from what run_tests.py left in its audit folder: the id
    in current-test.txt (rewritten as each test starts, removed when the run ends), else
    whether the run had ended (its runs.jsonl line is written after that removal)."""
    try:
        current = one_line((audit / "current-test.txt").read_text(encoding="utf-8", errors="replace"))
    except OSError:
        current = ""
    if current:
        return " in " + current
    return "; the run had finished" if (audit / "runs.jsonl").is_file() else "; no test had started"


class Progress:
    """`[n/total] <step>: started` and `[n/total] <step>: ok|FAIL (<s> s)` lines on stderr."""

    def __init__(self, total: int):
        self.total, self.n, self.began = total, 0, 0.0

    def _say(self, text: str) -> None:
        print("[%d/%d] %s" % (self.n, self.total, text), file=sys.stderr, flush=True)

    def start(self, name: str) -> None:
        self.n += 1
        self.began = time.monotonic()
        self._say("%s: started" % name)

    def finish(self, name: str, ok: bool) -> None:
        self._say("%s: %s (%.1f s)" % (name, "ok" if ok else "FAIL", time.monotonic() - self.began))


def seconds(text: str) -> float:
    """--suite-timeout's value: a positive, finite number."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError("%r is not a number of seconds" % text) from None
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError("%r is not a positive number of seconds" % text)
    return value


def tail(text: str, lines: int = 8) -> str:
    return "\n".join(text.strip().splitlines()[-lines:])


def simple_step(step: str, cmd: Sequence[str], root: Path, timeout: float = DEFAULT_TIMEOUT) -> Result:
    done = run(cmd, root, timeout=timeout)
    return Result(step, done.returncode == 0, detail=detail_of(done) if done.returncode else "")


def links_step(root: Path, timeout: float = DEFAULT_TIMEOUT) -> Result:
    """The markdown link check, minus links inside a templates/ folder: those resolve
    inside the projects generated from them, not here."""
    script = tool("markdown-checks", "check-body-links.py")
    done = run([sys.executable, "-B", str(script), str(root)], root, timeout=timeout)
    out = done.stdout + done.stderr
    if done.timed_out:
        return Result("links", False, detail=detail_of(done))
    broken = [line for line in out.splitlines() if line.startswith("BROKEN")
              and "templates" not in line.split(" -> ")[0].replace("\\", "/").split("/")]
    other = [line for line in out.splitlines() if line.startswith(("MANGLED", "ERROR"))]
    ok = done.returncode in (0, 1) and not broken and not other
    if done.returncode not in (0, 1):
        return Result("links", False, detail=tail(out))
    return Result("links", ok, detail="\n".join(broken + other))


def registry_folder(registry: dict) -> str:
    """The registry module's folder, relative to the root: where its data files live."""
    return registry["registry"]["path"] if "registry" in registry else "guardrails/registry"


def read_known_leaks(root: Path, registry: dict) -> Optional[dict]:
    """Module names in the registry module's known-resource-leaks.txt, each with its reason.
    None when the file names a module that is not registered."""
    f = root / registry_folder(registry) / "known-resource-leaks.txt"
    names = {}
    if f.is_file():
        for line in f.read_text(encoding="utf-8").splitlines():
            name, _, reason = line.partition("#")
            if name.strip():
                names[name.strip()] = reason.strip()
    unknown = sorted(n for n in names if n not in registry)
    if unknown:
        print("known-resource-leaks.txt names unregistered module(s): " + ", ".join(unknown),
              file=sys.stderr)
        return None
    return names


def one_line(reason: str) -> str:
    """A skip reason as it is compared and printed: each tab, CR and LF one space, ends trimmed."""
    return re.sub(r"[\t\r\n]", " ", reason).strip()


def _strings(value, may_be_empty: bool = False) -> bool:
    return (isinstance(value, list) and (may_be_empty or bool(value))
            and all(isinstance(v, str) and v.strip() for v in value))


def _profiles_problem(doc) -> Optional[str]:
    if not isinstance(doc, dict) or set(doc) != {"profiles", "commands"}:
        return 'the top level must be an object with exactly the keys "profiles" and "commands"'
    profiles, commands = doc["profiles"], doc["commands"]
    if not isinstance(profiles, dict) or not profiles:
        return '"profiles" must be a non-empty object'
    if not isinstance(commands, dict):
        return '"commands" must be an object'
    for name in list(profiles) + list(commands):
        if not NAME.match(name):
            return "%r is not a usable job name (letters, digits, '.', '_', '-')" % name
    if set(profiles) & set(commands):
        return "names used both as a profile and a command: " + ", ".join(sorted(set(profiles) & set(commands)))
    for name, prof in profiles.items():
        where = "profile %r" % name
        if not isinstance(prof, dict) or set(prof) != PROFILE_KEYS:
            return "%s must have exactly the keys %s" % (where, ", ".join(sorted(PROFILE_KEYS)))
        if not isinstance(prof["os"], str) or not prof["os"].strip():
            return '%s: "os" must be a non-empty string' % where
        if not _strings(prof["python"]):
            return '%s: "python" must be a non-empty list of version strings' % where
        if not _strings(prof["pip"], may_be_empty=True):
            return '%s: "pip" must be a list of package names' % where
        steps = prof["steps"]
        if not _strings(steps) or len(set(steps)) != len(steps) or not set(steps) <= set(STEPS):
            return '%s: "steps" must be a non-empty list of distinct steps from %s' % (where, ", ".join(STEPS))
        suites = prof["suites"]
        if suites != "*" and (not _strings(suites) or len(set(suites)) != len(suites)):
            return '%s: "suites" must be "*" or a non-empty list of distinct module names' % where
        if suites != "*" and "tests" not in steps:
            return '%s: a list of "suites" needs the "tests" step, which runs them' % where
    for name, command in commands.items():
        where = "command %r" % name
        if not isinstance(command, dict) or not {"os", "run"} <= set(command) <= COMMAND_KEYS:
            return '%s must have "os" and "run", and no keys but %s' % (where, ", ".join(sorted(COMMAND_KEYS)))
        if not _strings(command["run"]):
            return '%s: "run" must be a non-empty list of commands' % where
        for key in ("os", "node", "python"):
            if key in command and (not isinstance(command[key], str) or not command[key].strip()):
                return '%s: "%s" must be a non-empty string' % (where, key)
        if "pip" in command and not _strings(command["pip"], may_be_empty=True):
            return '%s: "pip" must be a list of package names' % where
    return None


def load_profiles(path: Path) -> dict:
    """ci-profiles.json, parsed: {"profiles": {name: profile}, "commands": {name: command}}.

    Raises ValueError, naming the file and the problem, when the file cannot be read or
    a key, type or step name is wrong. Whether a listed suite exists is not checked here:
    that needs the registry and the checkout (main does it)."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("%s: %s" % (path, exc)) from None
    problem = _profiles_problem(doc)
    if problem:
        raise ValueError("%s: %s" % (path, problem))
    return doc


class AllowedSkip(NamedTuple):
    """One line of allowed-skips.txt."""
    profile: str    # a profile name, or "*" for every profile
    suite: str      # a registered module name; "integration" for every skip of the integration step
    reason: str     # the skip's reason, or its start followed by "*"
    why: str
    line: str       # as written, for messages

    def allows(self, reason: str) -> bool:
        """Whether this line allows a skip with `reason` (as one_line gives it)."""
        if self.reason.endswith("*"):
            return reason.startswith(self.reason[:-1])
        return reason == self.reason


def _runs_suite(profile: dict, suite: str) -> bool:
    if suite == INTEGRATION:
        return "integration" in profile["steps"]
    return "tests" in profile["steps"] and (profile["suites"] == "*" or suite in profile["suites"])


def read_allowed_skips(path: Path, profiles: dict, registry: dict) -> Optional[List[AllowedSkip]]:
    """The lines of allowed-skips.txt, `<profile> | <suite> | <reason> | <why>`.

    `profiles` is load_profiles(...)["profiles"]; `registry` is registry.json's "modules".
    `#` starts a comment, so a reason holding `#` or `|` is listed by the start before
    that character, ending in `*`. None, after printing each bad line to stderr, when the
    file cannot be read, a line does not have four non-empty fields, its reason is a bare
    `*`, it names an unknown profile or an unregistered module, or its profile never runs
    that suite."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError) as exc:
        print("check_all: cannot read %s: %s" % (path, exc), file=sys.stderr)
        return None
    entries, bad = [], []
    for number, raw in enumerate(text.split("\n"), 1):
        body = one_line(raw.split("#", 1)[0])
        if not body:
            continue
        fields = [f.strip() for f in body.split("|")]
        problem = None
        if len(fields) != 4 or not all(fields):
            problem = "needs four non-empty fields: <profile> | <suite> | <reason> | <why>"
        elif fields[2] == "*":
            problem = "a reason of only * would allow every skip"
        elif fields[0] != "*" and fields[0] not in profiles:
            problem = "unknown profile %r" % fields[0]
        elif fields[1] != INTEGRATION and fields[1] not in registry:
            problem = "unregistered suite %r" % fields[1]
        elif fields[0] != "*" and not _runs_suite(profiles[fields[0]], fields[1]):
            problem = "profile %r does not run suite %r" % (fields[0], fields[1])
        if problem:
            bad.append("%s:%d: %s: %s" % (path.name, number, problem, raw.strip()))
        else:
            entries.append(AllowedSkip(*fields, line=body))
    for message in bad:
        print(message, file=sys.stderr)
    return None if bad else entries


def read_skips(audit: Path) -> tuple:
    """The (test id, reason) pairs run_tests.py wrote to AUDIT/skips.jsonl. A row that
    cannot be read counts as a skip with reason "(unreadable skips.jsonl row)", so it can
    only fail a profile, never vanish."""
    f = audit / "skips.jsonl"
    if not f.is_file():
        return ()
    skips = []
    for row in f.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            data = json.loads(row)
            skips.append((str(data["test"]), str(data["reason"])))
        except (ValueError, KeyError, TypeError):
            skips.append((row[:200], "(unreadable skips.jsonl row)"))
    return tuple(skips)


def executed_count(audit: Path) -> Optional[int]:
    """Tests that ran and were not skipped, from the one line run_tests.py wrote to
    AUDIT/runs.jsonl; None when that line is missing or unreadable."""
    try:
        rows = (audit / "runs.jsonl").read_text(encoding="utf-8").splitlines()
        if len(rows) != 1:
            return None
        run_row = json.loads(rows[0])
        return int(run_row["tests"]) - int(run_row["skipped"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def test_command(root: Path, name: str, module_dir: Path, audit: Path, watch_leaks: bool = True) -> List[str]:
    """The run_tests.py command for one module.

    A tests/ folder that is a package is imported relative to the module folder's
    parent when the module folder is itself a package, else relative to the repo
    root; any other tests/ folder is imported relative to itself (the `-t tests`
    the reports/* suites use)."""
    tests = module_dir / "tests"
    cmd = [sys.executable, "-B", str(tool("devtools", "run_tests.py")), str(tests),
           "-q", "--audit-dir", str(audit)]
    if watch_leaks:
        cmd.append("--fail-on-resource-warning")
    if not (tests / "__init__.py").is_file():
        top = tests
    elif (module_dir / "__init__.py").is_file():
        top = module_dir.parent
    else:
        top = root
    return cmd + ["-t", str(top)]


# 3.9 raises fewer ResourceWarnings than 3.10+, so a listed module can run clean on 3.9 and still
# leak on 3.10+. "It no longer leaks" is only enforced where the leak would have shown.
STRICT_LEAKS = sys.version_info >= (3, 10)


def all_skipped(out: str, ran: int, skipped: int) -> bool:
    """run_tests fails a suite where nothing ran, skipped tests included; that suite
    counts as skips here, not as a failure."""
    return ("FAILED: no test ran" in out and ran > 0 and skipped == ran
            and not any(m in out for m in ("LEAKED", "NOT LOADED", "FAILED (", "INTERRUPTED")))


def runnable(root: Path, registry: dict, name: str) -> bool:
    """Whether the tests step runs suite `name`: registered, with a tests/ folder, not the integration step's."""
    return name != RUNNER and name in registry and (root / registry[name]["path"] / "tests").is_dir()


def tests_step(root: Path, suites: Optional[List[str]] = None, timeout: float = DEFAULT_TIMEOUT,
               progress: Optional[Progress] = None) -> Optional[List[Result]]:
    """One Result per suite: every registered module with a tests/ folder, or only `suites`.
    Each suite's run gets `timeout` seconds; `progress` hears of each suite that runs."""
    registry = json.loads((root / "registry.json").read_text(encoding="utf-8"))["modules"]
    known = read_known_leaks(root, registry)
    if known is None:
        return None
    results = []
    with tempfile.TemporaryDirectory() as audits:
        for name in sorted(registry) if suites is None else suites:
            if not runnable(root, registry, name):
                if suites is not None:      # a suite asked for by name must not quietly vanish
                    results.append(Result("tests: " + name, False,
                                          detail="not registered or no tests/ folder: the suite did not run"))
                continue
            module_dir = root / registry[name]["path"]
            if progress:
                progress.start("tests: " + name)
            extra = module_dir if name in MODULE_ON_PATH else None

            def go(watch):
                # A folder of its own for each run, so skips.jsonl holds this run's skips only.
                audit = Path(tempfile.mkdtemp(dir=audits))
                done = run(test_command(root, name, module_dir, audit, watch), root, extra, timeout)
                out = done.stdout + done.stderr
                if done.timed_out:
                    return False, 0, 0, detail_of(done, running_test(audit)), (), None
                ran = RAN.search(out)
                skipped = SKIPPED.search(out)
                ran, skipped = (int(ran.group(1)) if ran else 0), (int(skipped.group(1)) if skipped else 0)
                ok = done.returncode == 0 or all_skipped(out, ran, skipped)
                return ok, ran, skipped, out, read_skips(audit), executed_count(audit)

            ok, ran, skipped, out, skips, executed = go(True)
            warning = ""
            if name in known:
                if ok and STRICT_LEAKS:
                    ok, out = False, "remove %s from known-resource-leaks.txt: it no longer leaks" % name
                elif ok:
                    warning = "known leak: %s (%s)" % (name, known[name])
                elif not out.startswith(TIMED_OUT):     # a hang is not a leak: no second run
                    ok, ran, skipped, out, skips, executed = go(False)
                    if ok:
                        warning = "known leak: %s (%s)" % (name, known[name])
            results.append(Result("tests: " + name, ok, ran, skipped, "" if ok else failure_text(out), warning,
                                  skips, executed))
            if progress:
                progress.finish("tests: " + name, ok)
    return results


def integration_step(root: Path, strict: bool = False, timeout: float = DEFAULT_TIMEOUT) -> Result:
    """run_all.py's totals, and its `SKIP <module>\t<test>\t<reason>` lines as skips.

    Those lines are read from the suites' verbose text and can miss or invent a skip,
    so with `strict` (under a profile) the step fails unless their number equals the
    `SKIPS python=<n>` count run_all.py prints from the suites' own totals."""
    done = run([sys.executable, "-B", str(tool(RUNNER, "run_all.py")), "--no-write"], root,
               timeout=timeout)
    out = done.stdout + done.stderr
    if done.timed_out:
        return Result("integration", False, detail=detail_of(done))
    total = RUN_ALL_TOTAL.search(out)
    if not total:
        return Result("integration", False, detail=tail(out))
    passed, failed, skipped = (int(g) for g in total.groups())
    lines = [line.rstrip("\r") for line in done.stdout.split("\n")]
    skips = []
    for line in lines:
        if line.startswith("SKIP "):
            fields = line[len("SKIP "):].split("\t", 2)
            skips.append((fields[1], fields[2]) if len(fields) == 3 else ("?", line[len("SKIP "):]))
    ok = done.returncode == 0
    detail = tail(out) if done.returncode else ""
    counts = [int(m.group(1)) for m in map(RUN_ALL_SKIPS.match, lines) if m]
    # A Node skip's line has a test field starting "(node)"; SKIPS python= counts Python skips only.
    python_skips = sum(1 for test, _ in skips if not test.startswith("(node)"))
    if strict and (len(counts) != 1 or counts[0] != python_skips):
        told = str(counts[0]) if len(counts) == 1 else "? (no single SKIPS python= line)"
        ok = False
        detail = "\n".join(filter(None, ["integration: %s skipped, %d reasons read" % (told, python_skips), detail]))
    return Result("integration", ok, passed + failed, skipped, detail, skips=tuple(skips))


def judge(results: List[Result], name: str, profiles: dict, allowed: List[AllowedSkip],
          asked: Sequence[str] = ()) -> List[Result]:
    """The results with profile `name`'s findings added: a skip no line allows, a line
    for this profile that matched no skip of a suite that ran, and a suite of the tests
    step in which no test executed. Under "suites": "*" a suite that another profile
    lists by name is exempt from the last: it must execute in that job, and is checked
    there. `asked` names the suites the tests step was asked to run: a line for one that
    produced no result (it has no tests/ folder) is unused too, and gets a failing row.
    Each finding is one line of its step's detail."""
    exempt = set()      # a listed profile runs only its listed suites, and each must execute
    if profiles[name]["suites"] == "*":
        exempt = {s for other, p in profiles.items() if other != name and p["suites"] != "*" for s in p["suites"]}
    used = set()
    findings = {}
    for r in results:
        if r.step != "integration" and not r.step.startswith("tests: "):
            continue
        suite = INTEGRATION if r.step == "integration" else r.step[len("tests: "):]
        found = findings.setdefault(r.step, [])
        for test, reason in r.skips:
            fits = [e for e in allowed if e.profile in (name, "*") and e.suite == suite and e.allows(one_line(reason))]
            used.update(fits)
            if not fits:
                found.append("skip not allowed for profile %s: %s  %s  %s" % (name, suite, test, one_line(reason)))
        if r.step != "integration" and suite not in exempt and not r.executed:
            found.append("no test executed in %s under profile %s" % (suite, name))
    for e in allowed:
        step = "integration" if e.suite == INTEGRATION else "tests: " + e.suite
        if e.profile == name and e not in used and (step in findings or e.suite in asked):
            if step not in findings:
                findings[step] = []
                results = results + [Result(step, True, detail="no tests/ folder: the suite did not run")]
            findings[step].append("remove from allowed-skips.txt: " + e.line)
    return [r._replace(ok=False, detail="\n".join(findings[r.step] + ([r.detail] if r.detail else [])))
            if findings.get(r.step) else r for r in results]


def profile_setup(root: Path, args) -> Optional[tuple]:
    """(profiles, allowed-skips lines, registry modules) for --profile, or None after printing why not."""
    try:
        registry = json.loads((root / "registry.json").read_text(encoding="utf-8"))["modules"]
        folder = root / registry_folder(registry)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print("check_all: cannot read %s: %s" % (root / "registry.json", exc), file=sys.stderr)
        return None
    try:
        profiles = load_profiles(args.profiles or folder / "ci-profiles.json")["profiles"]
    except ValueError as exc:
        print("check_all: %s" % exc, file=sys.stderr)
        return None
    if args.profile not in profiles:
        print("check_all: unknown profile %r; known: %s" % (args.profile, ", ".join(profiles)), file=sys.stderr)
        return None
    profile = profiles[args.profile]
    if profile["suites"] != "*":
        bad = [s for s in profile["suites"] if s == RUNNER or s not in registry
               or not (root / registry[s]["path"] / "tests").is_dir()]
        if bad:
            print("check_all: profile %r lists suite(s) that are not registered, have no tests/ folder, "
                  "or are the integration step's: %s" % (args.profile, ", ".join(bad)), file=sys.stderr)
            return None
    allowed = read_allowed_skips(args.allowed_skips or folder / "allowed-skips.txt", profiles, registry)
    return None if allowed is None else (profiles, allowed, registry)


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):    # a skip reason may not fit the console's code page
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(description="Run every whole-repo check.")
    parser.add_argument("--root", type=Path, default=HERE)
    parser.add_argument("--fail-on-skip", action="store_true",
                        help="exit 1 when any test was skipped")
    parser.add_argument("--only", nargs="+", choices=STEPS, metavar="STEP",
                        help="run only these steps: " + ", ".join(STEPS))
    parser.add_argument("--profile", metavar="NAME",
                        help="run CI job NAME of ci-profiles.json: unexplained skips, unused allowed-skips.txt "
                             "lines and a suite in which no test executed fail (under \"suites\": \"*\", a suite "
                             "another profile lists by name must execute there instead)")
    parser.add_argument("--profiles", type=Path, metavar="FILE",
                        help="ci-profiles.json to read (default: the registry module's, under --root)")
    parser.add_argument("--allowed-skips", type=Path, metavar="FILE",
                        help="allowed-skips.txt to read (default: the registry module's, under --root)")
    parser.add_argument("--suite-timeout", type=seconds, default=DEFAULT_TIMEOUT, metavar="SECONDS",
                        help="seconds each suite and simple step may run before its process tree is killed "
                             "and it fails (default %(default)g); the integration step gets three times this")
    args = parser.parse_args(argv)
    if args.profile is None and (args.profiles is not None or args.allowed_skips is not None):
        parser.error("--profiles and --allowed-skips need --profile")
    root = args.root.resolve()
    wanted = args.only or STEPS
    profile, profiles, allowed, registry = None, {}, [], {}
    if args.profile is not None:        # an empty --profile names no profile: exit 2, not a plain run
        setup = profile_setup(root, args)
        if setup is None:
            return 2
        profiles, allowed, registry = setup
        profile = profiles[args.profile]
        wanted = [s for s in profile["steps"] if s in wanted]
        if not wanted:
            print("check_all: profile %r runs none of the steps --only names" % args.profile, file=sys.stderr)
            return 2
    registry_dir = tool("registry", "")

    timeout = args.suite_timeout
    suite_list = None if profile is None or profile["suites"] == "*" else profile["suites"]
    total = sum(1 for s in ("registry", "path-lint", "links", "integration") if s in wanted)
    if "tests" in wanted:
        modules = json.loads((root / "registry.json").read_text(encoding="utf-8"))["modules"]
        total += sum(1 for n in (sorted(modules) if suite_list is None else suite_list)
                     if runnable(root, modules, n))
    progress = Progress(total)

    def step(name: str, go: Callable[[], Result]) -> Result:
        progress.start(name)
        result = go()
        progress.finish(name, result.ok)
        return result

    results: List[Result] = []
    if "registry" in wanted:
        results.append(step("registry", lambda: simple_step(
            "registry", [sys.executable, "-B", str(registry_dir / "build_registry.py"),
                         "--root", str(root), "--check"], root, timeout)))
    if "path-lint" in wanted:
        results.append(step("path-lint", lambda: simple_step(
            "path-lint", [sys.executable, "-B", str(registry_dir / "path_lint.py"),
                          "--root", str(root)], root, timeout)))
    if "links" in wanted:
        results.append(step("links", lambda: links_step(root, timeout)))
    if "tests" in wanted:
        found = tests_step(root, suite_list, timeout, progress)
        if found is None:
            return 2
        results.extend(found)
    if "integration" in wanted:
        results.append(step("integration", lambda: integration_step(
            root, strict=profile is not None, timeout=timeout * INTEGRATION_FACTOR)))
    if profile is not None:
        asked = []
        if "tests" in wanted:
            asked = [s for s in registry if s != RUNNER] if profile["suites"] == "*" else profile["suites"]
        results = judge(results, args.profile, profiles, allowed, asked)

    width = max([len(r.step) for r in results] + [4])
    print(f"{'step':<{width}}  result  {'ran':>6}  {'skipped':>7}")
    for r in results:
        ran = "-" if r.ran is None else str(r.ran)
        print(f"{r.step:<{width}}  {'ok' if r.ok else 'FAIL':<6}  {ran:>6}  {r.skipped:>7}")
    by_reason = {}
    for r in results:
        suite = INTEGRATION if r.step == "integration" else r.step[len("tests: "):]
        for _, reason in r.skips:
            by_reason[(suite, one_line(reason))] = by_reason.get((suite, one_line(reason)), 0) + 1
    if by_reason:
        print("\nskips by reason:")
        for (suite, reason), count in sorted(by_reason.items()):
            print(f"{suite}: {count} x {reason}")
    for r in results:
        if not r.ok and r.detail:
            print(f"\n--- {r.step} ---\n{r.detail}")
    for r in results:
        if r.warning:
            print("warning: " + r.warning)
    tests = [r for r in results if r.step.startswith("tests: ")]
    per_step = [("tests", sum(r.skipped for r in tests))] if tests else []
    per_step += [(r.step, r.skipped) for r in results if r.step == "integration"]
    skipped = sum(n for _, n in per_step)
    failed = [r.step for r in results if not r.ok]
    print(f"\n{len(failed)} step(s) failed; skipped: "
          + (", ".join(f"{k} {n}" for k, n in per_step) or "none run"))
    if args.fail_on_skip and skipped and profile is None:
        print("--fail-on-skip: tests were skipped")
        return 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
