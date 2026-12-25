#!/usr/bin/env python3
"""Run every whole-repo check in one command and print one summary table.

Usage: python3 check_all.py [--root DIR] [--fail-on-skip] [--only STEP ...]

Steps, in order (names for --only):
  registry     build_registry.py --check
  path-lint    path_lint.py
  links        utilities/markdown-checks/check-body-links.py over the repo
  tests        every registered module with a tests/ folder, through
               devtools/run_tests.py --fail-on-resource-warning
  integration  new-new/_integration/run_all.py --no-write

Exit 0 when every step passed, 1 when any step failed or, with --fail-on-skip,
when any test was skipped. --root is the repo to check (default: this file's
folder); the tools always come from this file's folder.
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

RAN = re.compile(r"^Ran (\d+) tests? in", re.M)
SKIPPED = re.compile(r"\bskipped=(\d+)")
RUN_ALL_TOTAL = re.compile(r"^TOTAL\s+(\d+)\s+(\d+)\s+(\d+)\s", re.M)


class Result(NamedTuple):
    step: str
    ok: bool
    ran: Optional[int] = None
    skipped: int = 0
    detail: str = ""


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


def test_command(root: Path, name: str, module_dir: Path, audit: Path) -> List[str]:
    """The run_tests.py command for one module.

    A tests/ folder that is a package is imported relative to the repo root; any
    other is imported relative to itself (the `-t tests` the reports/* suites use)."""
    tests = module_dir / "tests"
    cmd = [sys.executable, "-B", str(HERE / "devtools" / "run_tests.py"), str(tests),
           "--fail-on-resource-warning", "-q", "--audit-dir", str(audit)]
    top = root if (tests / "__init__.py").is_file() else tests
    return cmd + ["-t", str(top)]


def tests_step(root: Path) -> List[Result]:
    registry = json.loads((root / "registry.json").read_text(encoding="utf-8"))["modules"]
    results = []
    with tempfile.TemporaryDirectory() as audit:
        for name in sorted(registry):
            module_dir = root / registry[name]["path"]
            if not (module_dir / "tests").is_dir():
                continue
            done = run(test_command(root, name, module_dir, Path(audit)), root,
                       module_dir if name in MODULE_ON_PATH else None)
            out = done.stdout + done.stderr
            ran = RAN.search(out)
            skipped = SKIPPED.search(out)
            results.append(Result("tests: " + name, done.returncode == 0,
                                  int(ran.group(1)) if ran else 0,
                                  int(skipped.group(1)) if skipped else 0,
                                  tail(out) if done.returncode else ""))
    return results


def integration_step(root: Path) -> Result:
    done = run([sys.executable, "-B", str(HERE / "new-new" / "_integration" / "run_all.py"),
                "--no-write"], root)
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
    registry_dir = HERE / "guardrails" / "registry"

    results: List[Result] = []
    if "registry" in wanted:
        results.append(simple_step("registry", [sys.executable, "-B", str(registry_dir / "build_registry.py"),
                                                "--root", str(root), "--check"], root))
    if "path-lint" in wanted:
        results.append(simple_step("path-lint", [sys.executable, "-B", str(registry_dir / "path_lint.py"),
                                                 "--root", str(root)], root))
    if "links" in wanted:
        results.append(simple_step("links", [sys.executable, "-B", str(HERE / "utilities" / "markdown-checks"
                                                                      / "check-body-links.py"), str(root)], root))
    if "tests" in wanted:
        results.extend(tests_step(root))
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
    skipped = sum(r.skipped for r in results)
    failed = [r.step for r in results if not r.ok]
    print(f"\n{len(failed)} step(s) failed, {skipped} test(s) skipped")
    if args.fail_on_skip and skipped:
        print("--fail-on-skip: tests were skipped")
        return 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
