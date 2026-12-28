#!/usr/bin/env python3
"""Run every whole-repo check in one command and print one summary table.

Usage: python3 check_all.py [--root DIR] [--fail-on-skip] [--only STEP ...]

Steps, in order (names for --only):
  registry     build_registry.py --check
  path-lint    path_lint.py
  links        markdown-checks' check-body-links.py over the repo
  tests        every registered module with a tests/ folder (except integration,
               which is the next step), through devtools' run_tests.py
               --fail-on-resource-warning
  integration  integration's run_all.py --no-write

Exit 0 when every step passed, 1 when any step failed or, with --fail-on-skip,
when any test was skipped. --root is the repo to check (default: this file's
folder); the tools always come from this file's checkout, found by module name
in its registry.json.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import List, NamedTuple, Optional, Sequence

HERE = Path(__file__).resolve().parent
STEPS = ("registry", "path-lint", "links", "tests", "integration")
# Suites whose tests import their sources from the module folder, which the baseline
# command gets by running `unittest discover -s tests` with that folder as the working directory.
MODULE_ON_PATH = {"v3-capabilities"}
# Run by the integration step, so the tests step leaves it out.
INTEGRATION = "integration"

RAN = re.compile(r"^Ran (\d+) tests? in", re.M)
SKIPPED = re.compile(r"\bskipped=(\d+)")
RUN_ALL_TOTAL = re.compile(r"^TOTAL\s+(\d+)\s+(\d+)\s+(\d+)\s", re.M)


class Result(NamedTuple):
    step: str
    ok: bool
    ran: Optional[int] = None
    skipped: int = 0
    detail: str = ""
    warning: str = ""


def tool(name: str, rel: str) -> Path:
    """A file of module `name` in this checkout, found through this checkout's registry.json."""
    try:
        modules = json.loads((HERE / "registry.json").read_text(encoding="utf-8"))["modules"]
        return HERE / modules[name]["path"] / rel
    except (OSError, ValueError, KeyError) as exc:
        sys.exit("check_all: cannot find module %r in %s: %s" % (name, HERE / "registry.json", exc))


def run(cmd: Sequence[str], cwd: Path, extra_path: Optional[Path] = None):
    env = None
    if extra_path:
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(extra_path), env.get("PYTHONPATH")]))
    return subprocess.run(list(cmd), cwd=str(cwd), capture_output=True, text=True, env=env)


def tail(text: str, lines: int = 8) -> str:
    return "\n".join(text.strip().splitlines()[-lines:])


def simple_step(step: str, cmd: Sequence[str], root: Path) -> Result:
    done = run(cmd, root)
    out = done.stdout + done.stderr
    return Result(step, done.returncode == 0, detail=tail(out) if done.returncode else "")


def links_step(root: Path) -> Result:
    """The markdown link check, minus links inside a templates/ folder: those resolve
    inside the projects generated from them, not here."""
    script = tool("markdown-checks", "check-body-links.py")
    done = run([sys.executable, "-B", str(script), str(root)], root)
    out = done.stdout + done.stderr
    broken = [line for line in out.splitlines() if line.startswith("BROKEN")
              and "templates" not in line.split(" -> ")[0].replace("\\", "/").split("/")]
    other = [line for line in out.splitlines() if line.startswith(("MANGLED", "ERROR"))]
    ok = done.returncode in (0, 1) and not broken and not other
    if done.returncode not in (0, 1):
        return Result("links", False, detail=tail(out))
    return Result("links", ok, detail="\n".join(broken + other))


def read_known_leaks(root: Path, registry: dict) -> Optional[dict]:
    """Module names in the registry module's known-resource-leaks.txt, each with its reason.
    None when the file names a module that is not registered."""
    folder = registry["registry"]["path"] if "registry" in registry else "guardrails/registry"
    f = root / folder / "known-resource-leaks.txt"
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


def test_command(root: Path, name: str, module_dir: Path, audit: Path, watch_leaks: bool = True) -> List[str]:
    """The run_tests.py command for one module.

    A tests/ folder that is a package is imported relative to the repo root; any
    other is imported relative to itself (the `-t tests` the reports/* suites use)."""
    tests = module_dir / "tests"
    cmd = [sys.executable, "-B", str(tool("devtools", "run_tests.py")), str(tests),
           "-q", "--audit-dir", str(audit)]
    if watch_leaks:
        cmd.append("--fail-on-resource-warning")
    top = root if (tests / "__init__.py").is_file() else tests
    return cmd + ["-t", str(top)]


# 3.9 raises fewer ResourceWarnings than 3.10+, so a listed module can run clean on 3.9 and still
# leak on 3.10+. "It no longer leaks" is only enforced where the leak would have shown.
STRICT_LEAKS = sys.version_info >= (3, 10)


def all_skipped(out: str, ran: int, skipped: int) -> bool:
    """run_tests fails a suite where nothing ran, skipped tests included; that suite
    counts as skips here, not as a failure."""
    return ("FAILED: no test ran" in out and ran > 0 and skipped == ran
            and not any(m in out for m in ("LEAKED", "NOT LOADED", "FAILED (", "INTERRUPTED")))


def tests_step(root: Path) -> Optional[List[Result]]:
    registry = json.loads((root / "registry.json").read_text(encoding="utf-8"))["modules"]
    known = read_known_leaks(root, registry)
    if known is None:
        return None
    results = []
    with tempfile.TemporaryDirectory() as audit:
        for name in sorted(registry):
            module_dir = root / registry[name]["path"]
            if name == INTEGRATION or not (module_dir / "tests").is_dir():
                continue
            extra = module_dir if name in MODULE_ON_PATH else None

            def go(watch):
                done = run(test_command(root, name, module_dir, Path(audit), watch), root, extra)
                out = done.stdout + done.stderr
                ran = RAN.search(out)
                skipped = SKIPPED.search(out)
                ran, skipped = (int(ran.group(1)) if ran else 0), (int(skipped.group(1)) if skipped else 0)
                ok = done.returncode == 0 or all_skipped(out, ran, skipped)
                return ok, ran, skipped, out

            ok, ran, skipped, out = go(True)
            warning = ""
            if name in known:
                if ok and STRICT_LEAKS:
                    ok, out = False, "remove %s from known-resource-leaks.txt: it no longer leaks" % name
                elif ok:
                    warning = "known leak: %s (%s)" % (name, known[name])
                else:
                    ok, ran, skipped, out = go(False)
                    if ok:
                        warning = "known leak: %s (%s)" % (name, known[name])
            results.append(Result("tests: " + name, ok, ran, skipped, "" if ok else tail(out), warning))
    return results


def integration_step(root: Path) -> Result:
    done = run([sys.executable, "-B", str(tool(INTEGRATION, "run_all.py")), "--no-write"], root)
    out = done.stdout + done.stderr
    total = RUN_ALL_TOTAL.search(out)
    if not total:
        return Result("integration", False, detail=tail(out))
    passed, failed, skipped = (int(g) for g in total.groups())
    return Result("integration", done.returncode == 0, passed + failed, skipped,
                  tail(out) if done.returncode else "")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Run every whole-repo check.")
    parser.add_argument("--root", type=Path, default=HERE)
    parser.add_argument("--fail-on-skip", action="store_true",
                        help="exit 1 when any test was skipped")
    parser.add_argument("--only", nargs="+", choices=STEPS, metavar="STEP",
                        help="run only these steps: " + ", ".join(STEPS))
    args = parser.parse_args(argv)
    root = args.root.resolve()
    wanted = args.only or STEPS
    registry_dir = tool("registry", "")

    results: List[Result] = []
    if "registry" in wanted:
        results.append(simple_step("registry", [sys.executable, "-B", str(registry_dir / "build_registry.py"),
                                                "--root", str(root), "--check"], root))
    if "path-lint" in wanted:
        results.append(simple_step("path-lint", [sys.executable, "-B", str(registry_dir / "path_lint.py"),
                                                 "--root", str(root)], root))
    if "links" in wanted:
        results.append(links_step(root))
    if "tests" in wanted:
        found = tests_step(root)
        if found is None:
            return 2
        results.extend(found)
    if "integration" in wanted:
        results.append(integration_step(root))

    width = max([len(r.step) for r in results] + [4])
    print(f"{'step':<{width}}  result  {'ran':>6}  {'skipped':>7}")
    for r in results:
        ran = "-" if r.ran is None else str(r.ran)
        print(f"{r.step:<{width}}  {'ok' if r.ok else 'FAIL':<6}  {ran:>6}  {r.skipped:>7}")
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
    if args.fail_on_skip and skipped:
        print("--fail-on-skip: tests were skipped")
        return 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
