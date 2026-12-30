# Known-Defects Pass Implementation Plan (version 3)

> **For agentic workers:** REQUIRED SUB-SKILL: Use verified-subagent-development to implement this plan, one atom at a time, in the order of the "Run order" list. Each atom is a task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Each known defect that is pinned by a test is fixed by a change small enough to judge on its own, or is left pinned on purpose with the reason written down.

**Architecture:** The plan is a list of atoms. An atom is one behaviour change in one source file, pinned by tests in one test file: expected failures that exist today, or (for three atoms) a test the atom writes first. Two atoms change tests only (AL-A-01 deletes its pinned test; SP-TWIN turns a passing twin into an expected failure). Atoms run one at a time, in one worktree, in the order of the numbered "Run order" list. Every code atom gets its own implementer, its own reviewer, its own blind adversary and its own librarian review, four different agents (a tests-only or DOC atom gets an implementer and a reviewer), and the controller runs the atom's checks itself: no agent verifies its own work. The implementer, the reviewer and the adversary see only the atom's Brief and the atom's diff; the Controller notes stay with the controller. An atom ends green or reverted, both defined below. The run stops for Malik at the end of every wave.

**Tech Stack:** Python 3.9 and 3.14, each in a venv with openpyxl, numpy and sqlglot; the modules' own unittest suites; a bash check helper written from this plan; the repository's CI workflow (six jobs, Windows included).

**Spec:** the pinned tests themselves (each test's docstring states the wanted behaviour), inventoried in the "Atoms" section below; `next-steps_analysis.md` ("Recommended sequence" row 3: "resolve known defects"); README.md "Open questions" 7 and 8. Run record of how each defect was found: `Productivity-Aids-worktrees/reliability-run-record/2026-12-28-reliability/`. Version 2 applies the two reviews in `.superpowers/sdd/defects-atoms/` (plan-review-process.md, plan-review-facts.md) as the controller decided on them. Version 3 applies, from the same folder: the independent verification of version 2 (verify-plan-v2.md), Malik's answers to the held-atom questions (OWNER-ANSWERS.md, 2026-12-30), and the independent check of commit 64426fe (verify-docs.md, below "the origin check"), which ran the 19731de tests against 15a6e0f's code.

**Branch:** `fix/defects`, cut from `ci/verification` at the commit that holds this plan, in the worktree `/Users/malik/Documents/Productivity-Aids-worktrees/defects`. After the last wave it is merged into `ci/verification` locally. Nothing is merged to master by this plan.

## What is in and what is out

- **126 code atoms** in **28 source files**, from 163 pinned expected-failure tests, one pinned skip (GB-01) and three README notes (MC-01, PR-01, AL-L-01, each of which writes its test first). Plus **1 tests-only atom**, SP-TWIN (Malik's answer 13): it changes no source file and turns one passing test into an expected failure. With the three new tests and SP-TWIN's test the atoms carry **167 tests** (the Index's Tests column). Sizes of the 126 code atoms: 82 small (a few lines), 27 medium (one function), 17 large (a design choice, named in the atom); SP-TWIN is small. Plus **5 documentation atoms**: DOC-01 and one DOC atom per wave (DOC-W1 to DOC-W4). The Index has 132 rows.
- **States.** 109 positions in the run order: 102 code atoms that change a source file, 2 tests-only atoms (AL-A-01, whose pinned test is deleted by Malik's answer 1, and SP-TWIN), and the 5 DOC atoms. 2 wait on a question for Malik (LE-03, XL-11: question 14). 15 stay pinned on purpose, with the reason recorded. 1 is not atomic and needs its own plan. 5 moved to the consolidation plan's Task B1. Malik answered questions 1 to 13 on 2026-12-30 (`.superpowers/sdd/defects-atoms/OWNER-ANSWERS.md`); his answers are final and are applied in "Held atoms" and in each block.
- **Origin**, one of these values, each judged against 15a6e0f (the commit on master that `fix/reliability` was cut from; "master" below):
  - `worse than master`: the pinned test passes at 15a6e0f and fails now, shown by a run against 15a6e0f (the origin line cites the run);
  - `not on master`: the code or feature the test exercises does not exist at 15a6e0f;
  - `same as master`: 15a6e0f gives the same wrong outcome for the same input, or a worse one;
  - `unsettled`: the evidence does not settle it; the origin line names the check that would.
  A run-record class is not an origin. `FIX_REGRESSION` means "held at d844713, the commit before the audit round", which says nothing about master. `NEW_CODE` means `not on master` only where the code is absent at 15a6e0f. A reading of 15a6e0f's code does not show `worse than master`; a run does. Version 2 turned `FIX_REGRESSION` and `NEW_CODE` into "introduced"; the origin check showed four such labels false (XL-12, RA-02, AL-A-01, AL-A-02: master gives the wrong outcome there too; for RA-02 the probe is a single rebuild, since its own test cannot run at 15a6e0f) and ran DP-07's test at 15a6e0f, where version 2 had only a reading. So version 3 re-derived every label that said "introduced" from the atom's own evidence and the origin check. The `same as master` labels kept from version 2 rest on the evidence in each block (a run for some, a reading of 15a6e0f's code for others). Over the 127 code and tests-only atoms: 25 `worse than master`, 24 `not on master`, 75 `same as master`, 3 `unsettled` (RN-01, LC-04, LE-C-03).
- **Effect.** fail-open: the tool approves, sends, certifies, publishes, deletes or leaks what it must not. The atoms that the facts review called "possibly fail-open" were decided one by one; each has one line of reason in its effect line.
- **Waves.** Wave 1 = fail-open and (`worse than master` or `not on master`). Wave 2 = fail-open and (`same as master` or `unsettled`). Wave 3 = not fail-open and (`worse than master` or `not on master`). Wave 4 = the rest. **Wave 1: 8 code atoms. Wave 2: 29 code atoms and 1 tests-only atom (AL-A-01). Wave 3: 28 code atoms and 1 tests-only atom (SP-TWIN). Wave 4: 37 code atoms.** Three atoms run one wave earlier than their labels give, because an atom of that wave runs after them: RR-03 (from 3 to 2), AL-A-02 (from 2 to 1), AL-S-05 (from 4 to 3). Each wave ends with its DOC atom (wave 1 also with DOC-01).
- **Out**, with the reason:
  - the 11 money-rule seam tests in `new-new/_integration/tests/test_seam_money_rule.py`: consolidation plan Task B1 turns them into passing tests;
  - the 20 capabilities in `new-v3/`: consolidation plan Part A;
  - README question 7's dq-assert bullet: already fixed at 72903af (pinned by the passing `test_sample_hidden_when_classified_on_other_object`); DOC-01 removes the line;
  - `new-new/ci-entrypoint/tests/test_ci_gaps.py :: GapTests.test_agent_loop_approval_file_flake`, an unconditional `@unittest.skip` that pins a flake in agent-loop's own tests (agent-loop's test reads the approval file while it is being written). It is a test-harness flake, not a defect of a tool's behaviour, and no pinned test states a wanted behaviour for it; its allowlist lines (`* | ci-entrypoint | belongs to agent-loop:*`, `* | integration | belongs to agent-loop:*`) stay;
  - README question 7's last two bullets: "SQLite recon: the README documents the type-affinity limit; the code does not handle it" and "Matching a column classified under a different object (X2)". README.md:105 recommends keeping both parked; neither has a pinned test. DOC-01 marks them "parked" in place.

## Global Constraints

- **One atom, one source file.** The implementer changes the atom's source file and the atom's test file, and nothing else. In the test file it removes the expected-failure decorator from the atom's pinned tests without changing their bodies; changes the passing tests the Brief names, exactly as the Brief says; and adds the tests the adversary's reproduced proofs become. Named exceptions, each stated in its Brief: OP-01 also rewrites one passing test in llm-eval's test file; CI-05 also rewrites one passing test in ci-entrypoint's `tests/test_ci.py` (Malik's answer 5); MC-01, PR-01 and AL-L-01 first write their own pinned test; RA-05 narrows its pinned test in a tests-only first commit (Malik's answer 10); AL-A-01 and SP-TWIN change the test file only (Malik's answers 1 and 13). `README.md`, module READMEs, `next-steps_analysis.md`, `guardrails/registry/allowed-skips.txt` and the comment at `xlkit/cells.py:140-142` are changed only by the DOC atoms. A fix that needs another file stops and reports; the controller holds the atom and records it.
- **One atom at a time, one worktree.** No two implementers run at once. Each atom starts from the head the previous atom left.
- **What each seat sees.** The implementer, the reviewer and the adversary get the atom's Brief (with the full source of its pinned tests and of every passing test the Brief says to change, pasted in by pre-flight), this section, and the trust boundary. The reviewer and the adversary also get the diff. Nobody gets the Controller notes, another atom's block, the run record or an earlier finding. The librarian's inputs are in "How one atom runs", Step 6.
- **What blocks** is defined in its own section below. In short: a regression the atom's diff caused, or proof that the wanted behaviour still does not hold for an input of the same kind as the pinned test's.
- **Smallest change.** The fix is the smallest change that makes the wanted behaviour hold. It adds no check for an input the trust boundary lists as trusted, and no check the Brief does not name. Owner-ruled exceptions (Malik, 2026-12-30): AL-S-05 (an in-process dict subclass, answer 4), AL-A-04 and AL-A-05 (decision files written by the trusted approvals writer, answer 2); each Brief says so. A check the audit round removed comes back only where the Brief says so, and only as far as it says.
- **A passing test that asserts the defect.** Malik, 2026-12-30: a passing test that asserts a defect's present outcome is an anti-pattern for tests. Where a Brief names such a twin, it is rewritten to assert only the property it protects, in the atom's first commit (tests only), and it must pass at that commit; the controller runs it there (Step 3). RC-04's twin is the known case. The serving-path twin (`StatedValueKnownLimits.test_contradictions_outside_the_word_list_are_still_read_as_the_value`) is converted instead, by Malik's answer 13, into an expected failure of the wanted reading: that is atom SP-TWIN. An implementer who finds another reports it instead of changing it.
- **Owner-ruled inversions.** XL-12, CI-06 and CI-05 invert passing tests by Malik's rulings (2026-12-30; CI-05 by answer 5). Those test changes go in the fix commit and are reverted with it.
- **Another atom's pin turns green.** An unexpected success fails the suite. If an atom's fix makes another atom's pinned test pass, the implementer removes that test's decorator in the same commit and names it in the commit message and the report. The other atom is not skipped: it becomes "verify only" (see "How one atom runs").
- **Checks.** Each atom's checks are the lines in its Brief, run as written from the worktree root on both venvs (the helper runs both). No whole-repository run locally; CI is the whole-repository gate. Run Python with `-B`. Python floor 3.9, standard library only in the tools.
- **No agent verifies its own work.** Malik, 2026-12-30: "No agent can verify its own output/work." Applied throughout this plan:
  - An implementer's own test runs are a claim, not a check. The controller runs the atom's check commands itself (Step 3).
  - The controller runs, and records the output of, every check that would otherwise rest on its author alone: the "now" check at the base (Step 1), every tests-only commit at that commit (Step 3), and every revert commit ("Green or reverted"). A reviewer agent also reads each tests-only atom's commit (AL-A-01, SP-TWIN).
  - The reviewer, the adversary and the librarian are each a different agent from the implementer and from each other.
  - None of them is resumed to judge a fix round of a finding it raised in a way that would make it judge its own earlier judgement without the diff in front of it: the re-review reads the fix diff, and a fresh adversary attacks each new head.
  - The pre-flight baseline is taken by the controller, not by an implementer.
  - A DOC atom is reviewed by an agent that did not write it.
  - The final review is done by an agent that took no earlier part in the plan.
  - This revision of the plan is itself verified by an agent other than its author, before pre-flight starts.
  - The controller does not verify work it did itself (the close-out merge): another agent checks it.
- **Failures and the library.** Every failure of a seat goes to a librarian when it happens (one background librarian per failure). Library files are written only by a librarian, commits to the library included.
- **Pushes.** `fix/defects` is pushed at the end of each wave for the CI run, and wave 4 is pushed twice: once after position 107, and once more, after that run is green, with GB-01 and DOC-W4 alone (a failed GB-01 fix hangs the Windows job for 45 minutes, so it does not hold up the rest of the wave). Malik's go-ahead for these pushes is asked once, before the first. Nothing else is pushed.
- **Commit messages.** Fix: `fix(<module>): <the atom's title> (<ID>)`. Tests-only commits (first commits and the tests-only atoms): `test(<module>): <what> (<ID>)`. Revert: `revert(<module>): <ID> reverted; <what was tried>`. A pinned test that is deleted, renamed or rewritten is named in the message.

## Trust boundary

Written to `<workspace>/threat-model.md` in pre-flight, from the reliability plan's boundary (run record, `threat-model.md`): untrusted are the files the tools read, configuration files, command-line arguments and environment variables, a provider's reply after JSON parsing, and the timing and order of ordinary events; trusted are objects the caller's own code builds, code that reaches past the public interface, anyone who can already write the folder or file that grants the thing guarded, and names a person asserts about themselves.

## Check commands

The worktree is `/Users/malik/Documents/Productivity-Aids-worktrees/defects` (below: the worktree root). The plan's workspace is `.superpowers/sdd/2026-12-30-known-defects/` inside it (git-ignored), the folder `sdd-workspace docs/superpowers/plans/2026-12-30-known-defects.md` prints. Every check line runs from the worktree root, as written.

**Interpreters.** Two venvs inside the workspace, built in pre-flight:

- `.superpowers/sdd/2026-12-30-known-defects/venv314` from `python3` (3.14.8)
- `.superpowers/sdd/2026-12-30-known-defects/venv39` from `/usr/bin/python3` (3.9.6)

each with `openpyxl numpy sqlglot` installed, so optional-dependency tests run instead of skipping (RR-07's test runs only with openpyxl).

**The helper `chk`.** Pre-flight writes this file to `.superpowers/sdd/2026-12-30-known-defects/bin/chk` and makes it executable. It runs one module's suite, or part of it, on both venvs, and exits 0 only when every run ended OK and, with `--skips`, each run reported exactly the named number of skipped tests.

```bash
#!/usr/bin/env bash
# chk - run one module's unittest suite (or a part of it) on the plan's two interpreters.
# Run from anywhere inside the worktree. Exit 0 only when every run ended OK and, with
# --skips, each run reported exactly the named number of skipped tests.
#
# Usage: chk [--py 314|39] [--skips N314/N39] MOD [unittest arguments, e.g. -k NAME]
set -u
W=$(git rev-parse --show-toplevel) || exit 2
S=$W/.superpowers/sdd/2026-12-30-known-defects
pys="$S/venv314/bin/python $S/venv39/bin/python"
want=""
while :; do
  case "${1:-}" in
    --py) case "${2:-}" in 314) pys="$S/venv314/bin/python" ;; 39) pys="$S/venv39/bin/python" ;; *) echo "chk: --py 314|39" >&2; exit 2 ;; esac; shift 2 ;;
    --skips) want=$2; shift 2 ;;
    *) break ;;
  esac
done
mod=${1:?usage: chk [--py 314|39] [--skips N314/N39] MOD [-k NAME]...}; shift

disc() { # disc DIR START TOP [args]: unittest discover from DIR; TOP "-" means no -t
  local d=$1 s=$2 t=$3; shift 3
  if [ "$t" = - ]; then (cd "$W/$d" && "$PY" -B -m unittest discover -s "$s" "$@")
  else (cd "$W/$d" && "$PY" -B -m unittest discover -s "$s" -t "$t" "$@"); fi
}
render() { # prints the rendered rag-app project folder, or nothing when the render failed
  (cd "$W" && "$PY" -B new-new/project-forge/demo.py --recipe rag-app --keep) >"$log.render" 2>&1 || { cat "$log.render" >&2; return 1; }
  sed -n 's/^  rag-app ([a-z]*) -> //p' "$log.render"
}
inproject() { # inproject UNITTEST-ARGS...: render, run in the rendered project, remove it
  local p; p=$(render) || return 1
  (cd "$p" && "$PY" -B -m unittest "$@"); local r=$?
  rm -rf "$(dirname "$p")"; return $r
}

rc=0
log=$(mktemp)
for PY in $pys; do
  v=$("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])')
  echo "== chk $mod on $v"
  case $mod in
    RR) disc . reports/report-registry/tests reports/report-registry/tests "$@" ;;
    RC) disc . reports/reference-compare/tests reports/reference-compare/tests "$@" ;;
    RN) disc . new-new/recon/tests new-new/recon/tests "$@" ;;
    XL) disc . xlkit/tests . "$@" ;;
    DP) disc . new-new/deploy-promote/tests new-new/deploy-promote/tests "$@" ;;
    CI) disc . new-new/ci-entrypoint/tests new-new/ci-entrypoint/tests "$@" ;;
    RL) disc new-new/rag-lite tests - "$@" ;;
    LC) disc new-new/llm-client tests - "$@" ;;
    OP) disc libs/outbound-privacy tests - "$@" ;;
    LE) disc new-new/llm-eval tests - "$@" ;;
    DQ) disc new-new/dq-assert tests - "$@" ;;
    WR) disc new-new/workflow-runner tests - "$@" ;;
    MC) disc new-new/mask-clone tests - "$@" ;;
    PR) disc new-new/prompt-registry tests - "$@" ;;
    LK) disc . llmkit/tests . "$@" ;;
    AL) disc new-new/agent-loop tests - "$@" ;;
    LA) disc new-new/llm-audit tests - "$@" ;;
    CH) disc claude-hooks tests - "$@" ;;
    REG) disc guardrails/registry tests - "$@" ;;
    INT) disc new-new/_integration tests - "$@" ;;
    RUNALL) (cd "$W/new-new/_integration" && "$PY" -B -m unittest tests.test_run_all_skips "$@") ;;
    RAG) inproject tests.test_rag "$@" ;;
    SP) inproject tests.test_serve_path "$@" ;;
    RAGALL) inproject discover -s tests "$@" ;;
    DEMO) (cd "$W" && "$PY" -B new-new/project-forge/demo.py --recipe rag-app) ;;
    MATRIX) (cd "$W" && "$PY" -B guardrails/registry/ci_matrix.py --check) ;;
    PROFILE) (cd "$W" && "$PY" -B check_all.py --profile core "$@") ;;
    *) echo "chk: unknown module $mod" >&2; exit 2 ;;
  esac >"$log" 2>&1
  r=$?
  cat "$log"
  [ $r -eq 0 ] || rc=1
  if [ -n "$want" ]; then
    n=$(grep -Eo 'skipped=[0-9]+' "$log" | tail -n 1 | grep -Eo '[0-9]+'); n=${n:-0}
    case $v in 3.14) w=${want%/*} ;; *) w=${want#*/} ;; esac
    if [ "$n" != "$w" ]; then echo "chk: $n skipped on $v, the plan names $w"; rc=1; fi
  fi
done
rm -f "$log" "$log.render"
exit $rc
```

**The counter `xfcount`.** Pre-flight writes this file to `.superpowers/sdd/2026-12-30-known-defects/bin/xfcount`. It counts the expected-failure tests in test files by reading their source, so the controller can check one number per atom (see "Green or reverted").

```python
#!/usr/bin/env python3
"""xfcount - count the expected-failure tests in test files, by reading their source.

Usage: xfcount FILE...   (paths from the worktree root; prints "<count> <file>" per file)

A test counts when a decorator of it names expectedFailure (conditional decorators
included), or when it is generated by a module-level factory whose inner test is so
decorated (the setattr loop over Class.BROKEN in new-new/llm-eval/tests/test_llm_eval.py).
"""
import ast
import sys

def xf(dec):
    return "expectedFailure" in ast.unparse(dec)

def count(path):
    tree = ast.parse(open(path, encoding="utf-8").read())
    n, classes, factories = 0, {}, set()
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            classes[node.name] = node
            n += sum(1 for f in node.body
                     if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(map(xf, f.decorator_list)))
        elif isinstance(node, ast.FunctionDef) and any(
                isinstance(f, ast.FunctionDef) and f is not node and any(map(xf, f.decorator_list))
                for f in ast.walk(node)):
            factories.add(node.name)
    for loop in tree.body:
        if not (isinstance(loop, ast.For) and any(name in ast.unparse(loop) for name in factories)):
            continue
        cls = classes[ast.unparse(loop.iter).split(".")[0]]
        attrs = {ast.unparse(a.targets[0]): a.value for a in cls.body if isinstance(a, ast.Assign)}
        rows = list(ast.literal_eval(attrs["ROWS"]))
        for v in attrs["BROKEN"].values:
            n += len(rows) if ast.unparse(v) == "list(ROWS)" else len(ast.literal_eval(v))
    return n

for p in sys.argv[1:]:
    print(count(p), p)
```

**Module codes.** What `chk <MOD>` runs, and the baseline on the two venvs at 9c8650d (taken 2026-12-30 while writing this plan; pre-flight takes it again and compares). "Skips" is the `--skips` value the check lines use; a module without one must report no skip.

| MOD | Runs | 3.14 | 3.9 | Skips |
|---|---|---|---|---|
| RR | `discover -s reports/report-registry/tests -t reports/report-registry/tests` from the root | 102 run, xf 11 | same | none |
| RC | `discover -s reports/reference-compare/tests -t reports/reference-compare/tests` | 57, xf 7 | same | none |
| RN | `discover -s new-new/recon/tests -t new-new/recon/tests` | 73, xf 2 | same | none |
| XL | `discover -s xlkit/tests -t .` from the root (reliability ruling 23) | 134, xf 27 | same | none |
| DP | `discover -s new-new/deploy-promote/tests -t new-new/deploy-promote/tests` | 91, skip 1, xf 8 | 91, skip 2, xf 8 | `1/2` (SuffixSpellingTest pins for 3.9 behaviour) |
| CI | `discover -s new-new/ci-entrypoint/tests -t new-new/ci-entrypoint/tests` | 63, skip 1, xf 7 | same | `1/1` (GapTests.test_agent_loop_approval_file_flake) |
| RL | `cd new-new/rag-lite && discover -s tests` | 67, xf 3 | same | none |
| LC | `cd new-new/llm-client && discover -s tests` | 138, xf 6 | same | none |
| OP | `cd libs/outbound-privacy && discover -s tests` | 32, xf 2 | same | none |
| LE | `cd new-new/llm-eval && discover -s tests` | 200, xf 24 | same | none |
| DQ | `cd new-new/dq-assert && discover -s tests` | 34, xf 2 | same | none |
| WR | `cd new-new/workflow-runner && discover -s tests` | 97, xf 8 | 97, skip 1, xf 7 | `0/1` (WR-04's test needs 3.14) |
| MC | `cd new-new/mask-clone && discover -s tests` | 51 | same | none |
| PR | `cd new-new/prompt-registry && discover -s tests` | 25 | same | none |
| LK | `discover -s llmkit/tests -t .` from the root | 582, skip 3, xf 5 | same | `3/3` (MCP stand-in tests need the optional mcp and uvicorn packages) |
| AL | `cd new-new/agent-loop && discover -s tests` | 175, xf 23 | 175, xf 22 | none (AL-S-12's pin is an expected failure only where the int-digit limit exists) |
| LA | `cd new-new/llm-audit && discover -s tests` | 27, xf 1 | same | none |
| CH | `cd claude-hooks && discover -s tests` | 106, skip 13 | same | `13/13` (tests that need PowerShell) |
| REG | `cd guardrails/registry && discover -s tests` | 141, xf 2 | same | none |
| INT | `cd new-new/_integration && discover -s tests` | 109, xf 18 (11 money seam, 7 run_all) | same | none |
| RUNALL | `cd new-new/_integration && unittest tests.test_run_all_skips` | 20, xf 7 | same | none |
| RAG | render the rag-app project, then `unittest tests.test_rag` in it | (part of RAGALL) | | none |
| SP | render, then `unittest tests.test_serve_path` in it | (part of RAGALL) | | none |
| RAGALL | render, then `discover -s tests` in it | 70, xf 17 | same | none |
| DEMO | `demo.py --recipe rag-app` (renders, runs the project's lint and test stages, verifies; exit 0 is PASS) | PASS | PASS | none |
| MATRIX | `guardrails/registry/ci_matrix.py --check` | exit 0 | exit 0 | none |

**The rendered rag-app project.** The template's tests (`new-new/project-forge/templates/rag-app/tests/`) cannot run in place. `chk RAG`, `chk SP` and `chk RAGALL` render a fresh project with `demo.py --recipe rag-app --keep` on each interpreter after every edit, run the tests inside it, and remove it. The rag-app recipe vendors ci-entrypoint, llm-client (with outbound-privacy), rag-lite, redact, llm-eval and prompt-registry, so atoms in those modules also run `chk DEMO`.

**llmkit.** llmkit's tests run from the root with `-t .` (`chk LK`), never from inside llmkit.

**Which lines an atom runs.** The first line runs the atom's pinned tests by name (`-k`); it never allows a skip. Then the module's suite, the suites of the modules that list the atom's module in `depends_on` (registry.json: recon for reference-compare; llmkit for llm-client; llm-client, llm-eval and llmkit for outbound-privacy; agent-loop and rag-lite for llmkit), `chk DEMO` for vendored modules, llm-audit's suite where agent-loop's audit events are read there, and `chk INT` (the `_integration` seam tests) for every code atom.

**Windows-only atoms.** CI-08 and GB-01 can be verified only by the CI job `windows`. Their local lines check the POSIX half; the job's result at their push (CI-08: wave 4's first push; GB-01: its second) is part of their checks, and they close as "green pending CI" until it arrives.

## Pre-flight

Done once, by the controller, before position 1. Each step's output is saved in the workspace. Pre-flight starts only after an agent other than this plan's author has verified this revision of the plan (its coverage of the expected-failure tests, its run order against the "after" lines, and its counts against the Index) and the controller has its report.

- [ ] **P1. Worktree.** `git -C /Users/malik/Documents/Productivity-Aids-worktrees/verification worktree add ../defects -b fix/defects ci/verification`. The worktree lives until the close-out merge, then is removed (`git worktree remove`); the branch is kept.
- [ ] **P2. Workspace.** From the worktree root: `bash ~/.claude/skills/verified-subagent-development/scripts/sdd-workspace docs/superpowers/plans/2026-12-30-known-defects.md` prints `.../defects/.superpowers/sdd/2026-12-30-known-defects`.
- [ ] **P3. Venvs.** `python3 -m venv <workspace>/venv314 && /usr/bin/python3 -m venv <workspace>/venv39`, then `<venv>/bin/python -m pip install openpyxl numpy sqlglot` for each.
- [ ] **P4. Helpers.** Write `bin/chk` and `bin/xfcount` from the text in "Check commands"; `chmod +x` both.
- [ ] **P5. Rendered project.** `chk RAGALL` and `chk DEMO` once; both must pass (this proves the render recipe works on both interpreters).
- [ ] **P6. Trust boundary.** Write `<workspace>/threat-model.md` from the section above.
- [ ] **P7. Baseline**, taken by the controller itself (not by an implementer, and not copied from this plan's table or from the author's own runs while writing it). Run `chk <MOD>` for every row of the module-codes table and save each output to `<workspace>/baseline/<MOD>.log`. Run `xfcount` over every test file that holds an expected failure (`git grep -l expectedFailure -- '*.py' ':!new-v3' | xargs <workspace>/bin/xfcount`) and save it to `<workspace>/baseline/xfcount.txt`: 174 in total (163 in this plan's atoms, 11 money seam). Any difference from the module-codes table or from 174 stops the run for Malik.
- [ ] **P8. CI at the base.** The latest CI run of the base commit is green on all six jobs (or a new run is made after Malik's go-ahead to push).
- [ ] **P9. Briefs.** For each atom in the run order, write `<workspace>/task-<ID>-brief.md`: the atom's heading, its Brief part, the full source of each pinned test and of each passing test the Brief says to change (copied from the test file at the base), this plan's Global Constraints, and the path of `threat-model.md`. Write `<workspace>/task-<ID>-notes.md` from its Controller notes; no seat gets that file. The skill's `adversary-package` script finds `task-<ID>-brief.md` by that name. Also write `<workspace>/task-<ID>-checks.txt`: the Brief's check lines, one per line, as written (`allow-skips:` prefixes included), which `run-checks` reads in Steps 1 and 3.
- [ ] **P10. Ledger.** `<workspace>/progress.md` starts with the run order, question 14 and Malik's answers to questions 1 to 13 (OWNER-ANSWERS.md), and the baseline counts.
- [ ] **P11. Conflict table.** The controller writes `<workspace>/conflicts.md` from the blocks: every pair of atoms that share a function (the "same function as" lines), every "after" edge with the waves of both ends, and every test file that more than one running atom changes. The run order already respects the edges; the table is what the controller reads before a revert ("Held after a revert") and what the final review gets.
- [ ] **P12. L designs.** Before an L atom is dispatched, the controller (most capable tier) reads the atoms that share its function and writes in `task-<ID>-notes.md` a ruling for each design choice that binds another atom. Where the ruling limits what the fix may be, it goes into the Brief as a design constraint, as RA-02's does ("Only a compare-before-replace ... can pass"), and the controller adds it to `task-<ID>-brief.md`. RC-01 is ruled this way before position 2: its rule for an ambiguous legacy key also decides RC-06 and RN-02. The ruling is recorded in the ledger.

## How one atom runs

- [ ] **Step 1: Brief and base run.** The controller records BASE (the current head) in the ledger and confirms `task-<ID>-brief.md` and `task-<ID>-checks.txt` exist. Then, itself, at BASE: it runs `run-checks` on the checks file and records the result (the `-k` line reports the pinned tests as expected failures; the other lines pass); and it removes the pinned tests' expected-failure decorators in the working tree, runs the `-k` line, records that the failure matches the Brief's "now", and restores the file (`git checkout -- <test file>`). A mismatch stops the atom before dispatch, and the controller checks the Brief. For an atom whose test is written first (MC-01, PR-01, AL-L-01; its `-k` line reports `Ran 0 tests` at BASE, which is recorded as such) or narrowed first (RA-05), the "now" run happens at its tests-only commit instead (Step 3). For the tests-only atoms, see "Tests-only atoms" below.
- [ ] **Step 2: Implementer** (its own agent; mid tier for S and M, the most capable tier for L). It runs the atom's pinned tests with their decorators removed and checks that the failure matches the Brief's "now" line (a mismatch stops it: it reports, and the controller checks the Brief); this run is a claim, and Step 1's run is the record. An atom with a twin, a test written first or a narrowed pinned test (RA-05) makes that tests-only commit first. Then it makes the change, may run the check lines for its own use, commits, and writes `<workspace>/task-<ID>-report.md`. Its own test runs and the outputs in its report are a claim, not a check: nothing in the atom's verdict rests on them. The report states in one sentence the rule the fix implements, and shows one input that the atom's title covers but the pinned test does not use, with the command and its output; the reviewer runs that command again rather than trusting the output shown.
- [ ] **Step 3: Checks**, run by the controller itself at the atom's head (the implementer's runs do not count): the Brief's check lines through the skill's `run-checks` on `task-<ID>-checks.txt`, plus the count check (`xfcount <the atom's test file>` against the base; see "Green or reverted"). If the atom has a tests-only first commit, the controller also runs, at that commit (`git checkout --detach <sha>`, then back to the head), and records: a rewritten twin's `-k` line, which must pass; a test written first (MC-01, PR-01, AL-L-01) or narrowed (RA-05), with its decorator removed in the working tree and restored after, which must fail with the Brief's "now". A skipped pinned test is not a pass. A result caused by the environment (a missing venv, a dirty tree) is fixed by the controller and does not count as a fix round.
- [ ] **Step 4: Reviewer** (its own agent, mid tier or above; not the implementer, the adversary or the librarian): the Brief (with the pinned tests' source), the report, the review package from `review-package` for `BASE..HEAD`, `threat-model.md` and this plan's Global Constraints. Spec questions: do the pinned tests pass for the reason the Brief states; does the report's rule hold for the report's extra input (the reviewer runs that input itself); is the fix keyed to the test's literal values (a constant, a special case for the test's input) instead of the wanted behaviour; is anything changed that the Brief does not name. Quality: the usual.
- [ ] **Step 5: Adversary** (its own Codex process, blind, a fresh one for every head it attacks; not the implementer, the reviewer or the librarian): the package from `adversary-package` (the Brief, the diff, `threat-model.md`), and one instruction added to it: "Try inputs that the atom's title and wanted line cover but the pinned tests do not use." Its proofs are run and classified against BASE by the controller with `run-checks --proofs` and `classify-proofs`; the adversary's own account of its proofs is a claim, not a result.
- [ ] **Step 6: Librarian** (Malik, 2026-12-30: each fix needs librarian review). After the adversary and before the atom closes, one librarian (an agent that is not the implementer, the reviewer or the adversary of this atom) is given the atom's Brief, the head commit's sha, the diff `BASE..HEAD` and the names of the tests that now pass. It returns: the anti-pattern entry the defect is a case of (an existing one, or a new entry it writes), whether the fix is that entry's counter, and the status `seen, fix at <sha>`. It does not mark anything countered or countered in part at this step; those marks are written at the end of the wave (see "Close-out"). If the librarian says the fix does not make the wanted behaviour hold, the controller treats it exactly as an adversary finding under "What blocks": it needs a reproducible case, which the controller runs itself. An opinion that the fix is not the library's preferred counter is recorded in the ledger and does not open a round. The next atom may start while this reply is pending; the wave is not closed until every reply is in.
- [ ] **Step 7: Close.** Green needs: checks PASS (the controller's own run), the count check right, review clean, no blocking adversary finding, and the librarian's reply. One ledger line: `<ID>: green at <sha>; library <entry> seen`. Otherwise a fix round (at most two after the first attempt) or the revert; the ledger says `<ID>: reverted to <base>; <what was tried>`. After each close the controller applies the stop rule (see "Budget and stop rule").

**A fix round** is the implementer again (a new agent with the Brief, the blocking findings and the current diff), then Steps 3 to 6 on the new head: the controller runs the checks itself; the re-review reads the fix diff (previous head to new head) and the findings it answers, so a reviewer that raised a finding judges the fix with the diff in front of it, never its own earlier judgement alone; a fresh adversary attacks the new head; a new librarian reviews the round. None of these is the round's implementer. A round that breaks something that held at the previous head is not patched: the atom is reverted. A `FIX_REGRESSION` ends the atom: it is reverted. If a late librarian reply opens a fix round for an earlier atom, the controller finishes the atom in progress first, then runs that round on the current head; a revert of the earlier atom that conflicts with later commits in the same file stops the run for Malik.

**Verify only.** An atom whose pinned tests were closed by another atom's commit (see "Another atom's pin turns green" in Global Constraints) gets no implementer. Its reviewer and its adversary run against its own Brief and the commit that closed it (the diff of that commit), and its librarian runs as in Step 6. None of the three may be an agent that took part in the closing atom (its implementer, reviewer, adversary or librarian), and the controller runs the verify-only atom's check commands itself. If they find that the wanted behaviour does not hold, the atom gets the usual fix rounds from that head.

**DOC atoms** get checks and a review only: there is no code to attack and no fix to counter. A DOC atom is written by one agent and reviewed by another agent that did not write it; the controller runs its check lines itself.

**Tests-only atoms** (AL-A-01, SP-TWIN) change one test file and no source file. An implementer agent makes the one commit the Brief describes. The controller runs the module's suite line at BASE and at the commit, and the Brief's own check of the commit, and records the output (the author's runs do not count). A reviewer agent that did not write the commit reads it against the Brief: only the named test changed, and as the Brief says. No adversary and no librarian: there is no fix to attack or to counter. If the check or the review fails, the commit is redone once by a new implementer agent; a second failure stops the run for Malik.

## What blocks

An atom's "wanted" line is its requirement. A finding (from the adversary, the reviewer, the librarian or the final review) blocks the atom when either holds:

- **(a)** the atom's diff caused it: a regression against the atom's base (`REGRESSION`, `FIX_REGRESSION` or `NEW_CODE` from `classify-proofs`, or a test that passed at the base and fails at the head); or
- **(b)** it shows that the wanted behaviour still does not hold for an input of the same kind as the pinned test's: the fix handled the test's literal input only. This applies when the input comes from the untrusted side of the trust boundary and ordinary use reaches it, and also for the atoms Malik released although their input is on the trusted side (AL-S-05, AL-A-04, AL-A-05): for them, an input of the same kind as the pinned test's blocks whichever side it is on. Such a finding is `SAME_AT_BASE` by construction (every atom fixes something that is wrong at its base); it blocks all the same.

The reviewer is given the pinned tests' bodies and checks that the fix is not keyed to the test's literal values. Any other finding that is the same at the base is recorded as `<ID>: pre-existing`, gets an expected-failure test (the memory rule "tests cover every gap found"), and does not block. A finding that needs a trusted input does not block and is recorded.

## Green or reverted

- **Green**: as in Step 7.
- **Rounds.** At most two fix rounds after the first attempt. Then the atom is reverted. This departs from the skill (five rounds, and parking) on purpose: Phase 1's fix rounds added regressions at a steady rate. Cost: an atom that a third round would have closed is reverted and stays pinned. The controller records this as a ruling in the ledger at pre-flight.
- **Reverted** means all of this, in one commit `revert(<module>): <ID> reverted; <what was tried>`, written by an implementer agent (a new one, not the atom's); the controller runs the atom's check lines and the count check on it and records the output:
  - the source file goes back to its content at the atom's base;
  - the atom's pinned tests get their expected-failure decorator back;
  - the pinned tests of other atoms that this atom's commits closed ("Another atom's pin turns green") get their expected-failure decorator back too; each such atom loses its verify-only result and runs at its own position in the run order, or, if that position has passed, is listed as `<ID>: held, after reverted <ID>`;
  - tests added from adversary proofs stay in the test file, as expected failures, each with a docstring that names the atom;
  - a twin rewritten to its property-only form stays rewritten (it passed at its tests-only commit, before the source changed), and RA-05's narrowed pinned test stays narrowed, as an expected failure;
  - owner-ruled inversions (XL-12, CI-06, CI-05) go back with the fix;
  - a test written first by MC-01, PR-01 or AL-L-01 stays, as an expected failure.
- **Held after a revert.** A later atom in the run order whose "after" names the reverted atom is held (ledger: `<ID>: held, after reverted <ID>`); the others run.
- **The count check, after every atom.** `xfcount <the atom's test file>` at the head minus the same at the atom's base must equal: minus the atom's test count for a green atom (0 for a reverted one, closed pins included: the revert restores them), minus the pins of other atoms that this atom's commit closed (green only), plus the adversary-proof tests added as expected failures. Exceptions: for MC-01, PR-01 and AL-L-01 (the test is written first, so BASE has none) the expected change is 0 when green and +1 when reverted; AL-A-01: −1 (its pinned test is deleted); SP-TWIN: +1 (a passing test becomes an expected failure); GB-01: 0 (its pin is a skip, not an expected failure). Any other change is a finding against the atom. (For OP-01, also the llm-eval test file, and for CI-05, also ci-entrypoint's `tests/test_ci.py`: no change.)

## When a CI run is red

The wave's push runs the six CI jobs. If a job is red:

- The controller reads the failing suite and test, maps it to the wave's atoms by file (latest first), and reproduces it locally with `chk` where it can.
- The atom that caused it gets one fix round (Steps 2 to 6) or is reverted. Then the branch is pushed again.
- The wave is not closed until CI is green. A failure the controller cannot map to an atom, or a second red run in one wave, stops the run for Malik. Wave 4's two pushes count separately for this rule.
- GB-01 and CI-08 close as "green pending CI" and become green or reverted on their push's run: CI-08 on wave 4's first push, GB-01 on its second. A failed GB-01 fix hangs the Windows job until its timeout (45 minutes) rather than failing; that is why GB-01 and DOC-W4 go in a push of their own, after the rest of wave 4 is green.

## Budget and stop rule

Each code atom costs four agent runs on its first attempt (implementer, reviewer, adversary, librarian), and four more per fix round (implementer, reviewer, adversary, the failure librarian). A verify-only atom costs three. A DOC atom costs two (its writer and its reviewer), and so does a tests-only atom (its implementer and its reviewer). The estimate below assumes 40% of atoms need one fix round and 15% a second; the fix-round rates are a guess (Phase 2 had 3 of 7 code tasks never green).

| Wave | Code atoms | First attempts | Fix rounds, expected (at most) | DOC and tests-only runs | Expected agent runs (at most) |
|---|---:|---:|---:|---:|---:|
| 1 | 8 | 32 | 18 (64) | 4 (DOC-01, DOC-W1) | 54 (100) |
| 2 | 29 | 116 | 64 (232) | 4 (DOC-W2, AL-A-01) | 184 (352) |
| 3 | 28 | 112 | 62 (224) | 4 (DOC-W3, SP-TWIN) | 178 (340) |
| 4 | 37 | 148 | 81 (296) | 2 (DOC-W4) | 231 (446) |
| Final review and its fix wave | | | | | 10 to 30 |
| **Total** | **102** | **408** | **225 (816)** | **14** | **about 657 to 677 (at most about 1,268)** |

Expected fix rounds are 0.55 × the code atoms × 4 runs, rounded; at most, two rounds of four runs each. About a quarter of the runs are Codex adversary runs. If question 14 releases LE-03 and XL-11, each adds four runs on its first attempt.

**Stop rule.** The controller stops and reports to Malik at the end of every wave, with the counts (agent runs, Codex runs, green, reverted, held, verify-only). Inside a wave it stops and reports when more than a third of the wave's atoms closed so far were reverted.

## Run order

Atoms run in this order, one at a time. The order respects every atom's "after" line and every dependency the reviews found: XL-07, XL-08 and XL-09 after XL-10; XL-02 after XL-01; RC-03 after RC-01 and RC-06; DP-05 after DP-01; DP-08 after DP-07; AL-A-03 after AL-A-02; AL-A-07 after AL-S-10; AL-S-03 after AL-S-01; AL-S-04 after AL-S-05; LE-C-05 after LE-C-04; CI-05 after CI-04; RA-05 after RA-12; SP-TWIN before SP-02. DP-03 (after DP-08) stays pinned and is not in the list. A module's atoms are kept together inside each wave. Where an "after" line would put an atom before its prerequisite's wave, the prerequisite moves to the earlier wave and the list says so ("moved from wave N").

**Wave 1**

1. RC-02: a row marked key_format 1 is read as a legacy row, not as format 2
2. RC-01: a format 2 row copied into a seven-column ledger (key_format dropped) approves only the key it was made for (after RC-02)
3. CM-02: a profile name written twice in ci-profiles.json is exit 2
4. RA-04: a rebuild does not make a private corpus document world-readable
5. LK-01: statements "7" and 7 do not share one verdict
6. WR-02: a python step's own non-null idempotency_key argument reaches the target as written
7. AL-A-02: an approval whose ref is the non-JSON token NaN is not a decision (moved from wave 2: AL-A-03 runs after it)
8. AL-A-03: an approval file whose ref is 0 does not leave an approved action rated as unapproved in the SIEM (after AL-A-02)
9. DOC-01: README open question 7 lists only what is still open
10. DOC-W1: documents match the head after wave 1

**Wave 2**

11. RR-03: a returned `Straße` is the same column as a declared `STRASSE` (moved from wave 3: RR-01 runs after it)
12. RR-01: a declared `id`,`ID` pair returned swapped (`ID`,`id`) is refused, not certified (after RR-03)
13. RR-04: a driver that returns fewer column types than columns is refused
14. RC-06: an old recon file fed to reference-compare never tags a different difference
15. XL-01: `Workbook.value` and `Workbook.formula` resolve `$B$1`-style and lower-case references
16. XL-03: cells and rows without an `r` attribute are placed by their position
17. XL-04: two cells at one address are a ValueError naming the address (after XL-03)
18. XL-12: an unlinked, uncached data-table cell on a covered sheet is reported uncached (owner decision 2026-12-30)
19. DP-07: an evidence ledger whose last line was unterminated is not certified as recorded
20. DP-01: `--who "ops "` is still the deployer: `ops` cannot approve
21. DP-06: a full-width or small commercial at (U+FF20, U+FE6B) before a time is read as the "@" separator
22. CI-01: an explicit `--config` that does not exist is refused even with `--preset`
23. RA-02: two overlapping builds cannot republish a withdrawn document
24. RA-01: a rebuild under a live write-ahead log does not bring a withdrawn document back
25. RA-03: an empty source with an invalid redaction config fails and keeps the previous index
26. LC-01: an address split across two text blocks of one message is not sent on the anthropic adapter
27. LK-02: under a privacy policy, a system prompt given through extra_args is redacted
28. LE-01: a card cut short by an overlapping detection does not show its digits in the preview
29. LE-02: an IBAN cut by an overlapping phone detection is redacted whole in the preview (after LE-01)
30. LE-C-04: gate, diff and baseline refuse a results file with malformed rows or no rows (exit 2), and gate never passes on one
31. LE-C-05: baseline refuses a results file holding NaN or Infinity, and writes nothing (after LE-C-04; Malik's answer 8)
32. DQ-01: an "unclassified here" row for `sales..orders_view` does not clear the column on `sales.orders_view`
33. WR-01: a python target whose import raises SystemExit does not escape the run
34. AL-S-01: cached reads and cache writes count toward max_tokens
35. AL-S-02: a 1-hour cache write counts toward max_tokens, and counts once (after AL-S-01)
36. AL-S-03: the anthropic adapter counts a 5-minute and a 1-hour cache write when no aggregate is given (after AL-S-01; answer 3)
37. AL-A-01: tests only: AL-A-01's pinned test is deleted, the timeout stays as it is today (answer 1)
38. AL-A-04: a decision file left by an earlier identical request does not approve a new one (answer 2)
39. AL-A-05: the same irreversible call twice in one step needs two approvals (answer 2)
40. LA-01: a CSV export cell that begins with = + - @ is written so a spreadsheet does not evaluate it
41. DOC-W2: documents match the head after wave 2

**Wave 3**

42. RR-02: a column declared `DECIMAL (18,2)` (space before the bracket) matches a returned `DECIMAL`
43. RC-03: a repeated difference tagged once without key_format and once with key_format 2 keeps both tags (after RC-01, RC-06)
44. RC-05: when an earlier file was cut by --max-diffs, the tool says why a difference is unclassified (after RC-03)
45. XL-13: the workbook dump does not print an uncached data-table cell as a bare `=`
46. DP-08: a ledger rotated while the record is written still counts as recorded (after DP-07)
47. DP-05: the gate note names both the deployer and the committer when they approve with trailing spaces (after DP-01)
48. CI-04: `"needs": null` in this host's override of an unselected stage is no needs
49. CI-05: with --no-deps, an unknown stage in this host's override needs does not stop the run (after CI-04; answer 5)
50. RA-10: a staging folder that cannot be made is a "build failed" message, exit 1
51. RA-07: an interrupt in main's two unguarded windows is reported before it is re-raised (after RA-10)
52. RA-08: an interrupt inside finish's own inspection is reported before it is re-raised
53. RA-11: a clean-up error after a verified publish still exits 0, naming the leftover
54. RA-12: a set-aside folder that clean-up could not remove is named (after RA-11)
55. RA-05: a later successful build removes the stale fixed-name temporary index `.rag.sqlite.tmp` (after RA-12; answer 10, narrowed)
56. SP-TWIN: tests only: the passing twin in StatedValueKnownLimits becomes an expected failure of the wanted reading (answer 13; before SP-02)
57. SP-02: a policy sentence inside an HTML comment is not a stated value
58. SP-03: a struck-through policy sentence does not support the old period
59. RL-01: one folder named in two letter cases is one root, not a collision
60. RL-03: a binary file does not collide with a text file of the same name
61. LE-C-01: EVAL.md renders from a run manifest written before the cost object existed
62. LE-C-06: calibrate reads a labelled row whose output is an empty array, as at the base
63. DQ-02: a whole name quoted two ways clears its own unclassified column
64. WR-04: on Python 3.14 a target with a TYPE_CHECKING-only annotation still runs
65. WR-05: a write step whose target module is missing fails without review
66. WR-06: a write step whose arguments the target does not accept fails without review
67. WR-07: a write cmd step whose binary does not exist fails without review
68. AL-S-05: the audited tokens equal what the loop counted, for a dict subclass that serves its counts through keys() and [] (moved from wave 4: AL-S-04 runs after it; answer 4)
69. AL-S-04: an audit event's token counts can be read by llm-audit's report even when the usage was malformed (after AL-S-05; answer 4)
70. AL-S-10: a call whose tool body ran is not logged budget_stopped when run_tool then fails
71. DOC-W3: documents match the head after wave 3

**Wave 4**

72. RR-05: SHORT, BYTE and DEC are declarable types (each alias name is a known type)
73. RR-06: a report whose id, name or output is not a string is a ReportError
74. RR-07: notes that is a list or dict is refused before any SQL on the xlsx export, and leaves no file
75. RR-08: on a blocked report, the blocked reason wins over a duplicate filter
76. RR-09: filters that is not a dict is a ReportError (after RR-08)
77. RR-10: a column pick that is not a list of strings is a ReportError (after RR-09)
78. RR-11: params that is not a dict is a ReportError (after RR-10)
79. RC-04: a negative --max-diffs is bad input (exit 2, an [ERROR] naming --max-diffs)
80. RN-01: a bool key part is written as the rows lib renders it (`true`, not `True`)
81. XL-02: a link written `Inputs!$B$2` covers cell B2 (it is not also listed unmapped) (after XL-01)
82. XL-05: a cell whose address is in another row than its `<row>` is a ValueError naming it (after XL-03)
83. XL-06: a shared-formula follower whose master was not read is a ValueError naming the cell
84. XL-10: the workbook CLI exits 2 (not a traceback, exit 1) on a ValueError from the reader
85. XL-07: a missing or malformed workbook.xml or relationships part is a ValueError naming the part (after XL-10)
86. XL-08: a malformed sharedStrings part is a ValueError naming the part (after XL-10)
87. XL-09: a shared-string index past the table is a ValueError (after XL-10)
88. DP-02: the evidence record stores who and committer stripped
89. DP-04: `ledger` and `evidence_ledger` naming one file is a config error
90. CI-06: a cycle only this host's override makes names the OS in the error (owner decision 2026-12-30)
91. CI-07: malformed config values give a config error (exit 2), not a traceback
92. CI-03: a deeply nested unused value with a preset does not stop the empty-stage check
93. CI-02: no JSON document makes ci.py raise (seeded fuzz) (after CI-07, CI-03)
94. CI-08: on Windows, `--reports-dir "  "` is a "cannot be created" config error (exit 2), not a traceback
95. RA-09: an out folder that cannot be made is a "build failed" message, exit 1
96. RL-02: a root listed twice is indexed and counted once (after RL-01)
97. LC-02: a required package that fails to import leaves sys.path as it was
98. LC-03: pricing, spend and promptcache are the registry's modules, not whatever was imported first under that name
99. LC-04: a pickled Client subclass keeps its __slots__ values
100. OP-01: a policy whose llm rule is hmac is refused when the gate is loaded, naming the key
101. WR-08: an exception message holding a lone surrogate still records needs_review
102. MC-01: a mask-clone run that refuses, or only previews, leaves no new target database file
103. PR-01: a stale lock entry is not reported as "file sha X differs from lock X" when the shas are equal
104. AL-S-11: a refusal that carries tool calls logs them
105. AL-A-06: a file approver's timeout that is not a finite number is a config error
106. AL-A-07: a tool call that a handler makes through run_tool has its outcome record (after AL-S-10)
107. AL-L-01: a module load that fails leaves sys.modules as it was

Positions 72 to 107 are wave 4's first push. GB-01 and DOC-W4 run only after that push's CI run is green, and go in a second push of their own:

108. GB-01: guard-bash refuses a huge brace range quickly on Windows (Git bash) too
109. DOC-W4: documents match the head after wave 4

**Moves.** Three atoms run one wave earlier than their labels give, because an atom of that wave runs after them on the same lines: RR-03 (worse than master, refuses valid input: wave 3 by its labels) runs in wave 2 before RR-01; AL-A-02 (same as master, fail-open: wave 2) runs in wave 1 before AL-A-03; AL-S-05 (same as master, other: wave 4) runs in wave 3 before AL-S-04 (Malik's answer 4). No other "after" line points into a later wave. Two atoms moved from wave 3 to wave 4 because their origin is now `unsettled`: RN-01 and LC-04.

**Predicted closed-by pairs** (Global Constraints, "Another atom's pin turns green"). If the first atom's fix turns the second's pinned test into an unexpected success, the second becomes verify only:

- RC-01 (2) may close RC-06 (14), and RN-02's pin (stays pinned; it then becomes verify only too). The ambiguity rule is the same question.
- LE-01 (28) may close LE-02 (29): one mechanism.
- CI-07 (91) and CI-03 (92) may close CI-02 (93): they close most of what its fuzz hits.
- DP-07 (19) may change the read-back that DP-08 (46) pins.
- LE-C-05 (31) refuses NaN where results are read; if LE-C-04 (30) was reverted, it may close LE-C-04's `test_gate_pass_nan`.

**Where a released atom runs.** Only question 14 is open. If Malik answers yes, LE-03 runs at the end of wave 1 (before DOC-01) and XL-11 at the end of wave 2 (before DOC-W2), or each at the end of the next open wave if its own has closed; neither has an "after" line.

## Held atoms

An atom that waits on a question is not dispatched until Malik answers. An unanswered question leaves the atom pinned; it is listed in each wave's report and in the final message. "Recommended" is what the controller does if Malik says "take the recommendations". Malik answered questions 1 to 13 on 2026-12-30 (`.superpowers/sdd/defects-atoms/OWNER-ANSWERS.md`); the answers are final and are applied below and in each block.

**Runs** (the process review's triage, applied by decision 11; shown to Malik inside the plan text, not asked one by one; each still listed so he can overrule):

- RR-04: the driver's types are database output (untrusted) and the result fails open.
- RR-05: it makes the alias table consistent with itself.
- CM-02: the verification ruling (progress.md:27) says "a malformed one must still give exit 2, never a pass".
- OP-01: the one llm-eval test edit it needs is named in its Brief.
- PR-01: the equal-sha message is the only misleading output of prompt_registry.py:339.
- SP-03: strike-through is deterministic markup, by the block's own words.

**Runs by Malik's answers** (2026-12-30; the answer's number in brackets):

- AL-A-01 [1]: NO, the timeout stays as it is today and the audit's ruling stands. The atom runs as a tests-only atom: its pinned test is deleted in a tests-only commit whose message says so; the three passing tests that pin today's timeout stay.
- AL-A-04 and AL-A-05 [2]: YES, close both. `test_a_later_run_with_the_same_call_reads_the_same_decision_file` must keep passing. This overrules the audit's REMOVE of the check (inventory-t9-14 row 32) and the trusted-writer default.
- AL-S-03 [3]: YES, after AL-S-01.
- AL-S-05 and AL-S-04 [4]: RUN BOTH, AL-S-05 first. AL-S-05 leaves "Stays pinned": Malik overruled the trust-boundary default for it.
- CI-05 [5]: ACCEPT the shape under `--no-deps`. The two passing tests that pin the refusal (one in `test_ci_gaps.py`, one in `test_ci.py`) are rewritten in its fix commit; `test_ci.py` is a named second test file.
- LE-C-05 [8]: YES, refuse on read; `test_baseline_with_a_non_finite_value_is_written` must still pass.
- RA-05 [10]: YES, narrowed to the old fixed name `.rag.sqlite.tmp`; the pinned test is narrowed to match, in a tests-only first commit.
- SP-TWIN [13]: CONVERT the serving-path twin, in a tests-only commit before SP-02, into an expected-failure test that asserts the wanted reading.

**Stays pinned** (kept as expected failures with the reason recorded; Malik can overrule any):

- AL-S-09: only in-process code can build these subclasses; the trust boundary lists them as trusted. If released, its fix must not depend on `_plain`, which consolidation Task B1 removes.
- AL-S-12: a count past 4300 digits cannot come from a provider's JSON; only in-process code can make one.
- RN-02: the reliability ruling (progress.md:339) documented the limit, and text alone cannot tell the two tools' old rows apart without breaking OldReconFileTest.
- OP-02: the test's own docstring leaves it to a kit-wide change of the bootstrap pattern.
- SP-01: the docstring parks it for a judge or entailment check that does not exist.
- RC-07: not a correctness defect, and the bound may be unreachable without weakening the one-tag-one-difference rule.
- DP-03: the narrowest race of the group, and a fix adds a field that another module's packets show.
- CM-01 [6]: KEEP PINNED; the verification ruling stands (progress.md:95: allowlist reasons are compared as written).
- LC-05 and LC-06 [7]: HOLD BOTH; both stay pinned.
- LK-03, LK-04 and LK-05 [9]: KEEP PINNED; nothing changes, and `_GatedRunner`'s docstring is not touched.
- RA-06 [11]: HOLD for now; Malik: "Hold for now, add a future task to standardize exit codes" (see "Needs its own plan").
- WR-03 [12]: LEAVE IT PINNED; the key rule stands (reliability progress.md:249), the test stays an expected failure, and nothing is deleted.

**Questions for Malik** (one line each, with the recommendation and what each answer does):

14. LE-03 and XL-11: fix two fail-open cases whose input only in-process code builds (a hand-built `outbound_privacy.Gate` with a blank approval reference; a generator passed to `xlkit.parity.check` as `cover`), although the trust boundary lists such objects as trusted? Recommended: no, keep both pinned, as AL-S-09, AL-S-12 and LK-03 to LK-05 stay pinned for the same reason. Yes: each runs as "Where a released atom runs" says, as an owner-ruled exception to the trusted-input rule (as AL-S-05). No: both stay pinned with the trust-boundary reason.

RC-04's twin is already ruled (rewritten to its property; see RC-04's Brief) and is not a question.

## Needs its own plan

- **RA-S-01** (run_all reads skip reasons from a structured record of each skip): not atomic. Its seven pinned tests feed printed text to `skip_lines` and `node_skip_lines`, so they must be rewritten against the new source in the same change (the one-file rule allows only removing their decorators), and its design probably adds a result-recording wrapper or a Node reporter, a new file. Its block keeps the inventory's design notes for that plan.
- **Standardize exit codes across the tools** (Malik, 2026-12-30, answer 11: "Hold for now, add a future task to standardize exit codes"). A future task, not an atom: one exit-code rule for the kit's command-line tools (0 success, 1 a step failed, 2 bad input, or whatever that task decides), applied across tools. It would cover RA-06 (the rag-app build reports the indexer's exit 2 for bad input as 1) and redact's bad-input case (redact.py exits 2 for an unreadable config, and the build reports that as 1 too: Rebuild.test_failed_rebuild_keeps_old_index pins it). It touches more than one tool, so it cannot be an atom.

## Moved to the consolidation plan

AL-S-06, AL-S-07, AL-S-08, LE-C-02 and LE-C-03 change how a cost value is read. That rule becomes one function in the consolidation plan's Task B1, which lists these five atoms and their pinned tests and must close or re-pin each. They are not run here.

One correction to that plan is carried here, because this revision changes no other file (verify-plan-v2.md, defect 8): its Task C2 Step 2 says "Run and see it fail, naming the two deploy-promote tests if they are still expected failures", which has nothing to fail on when DP-07 and DP-08 are both closed. Before the consolidation plan is cut (Close-out, "Merge"), that step gets this sentence: "If both are closed, the test passes at this step; record that in the report and go on to Step 3."

## Final review

After wave 4's second CI run is green: one whole-branch review of `ci/verification..fix/defects`, by one agent of the most capable tier that took no earlier part in the plan (it was not an implementer, reviewer, adversary or librarian of any atom, and not the plan's author or its verifier). Each atom was judged alone, so its subject is the interactions:

- between atoms in the same file and function: agent-loop `run` (AL-S-01, AL-S-02, AL-S-04, AL-S-05, AL-S-10, AL-S-11, AL-A-07), `FileApprover` (AL-A-02, AL-A-03, AL-A-04, AL-A-05, AL-A-06), build_index.py `main`, `finish` and `Run.clean_up` (RA-01 to RA-12, RA-06 excepted), `read_cells` (XL-03 to XL-09), `carry_tags` (RC-01, RC-02, RC-03, RC-05, RC-06), report_core `_admit` and `_check_returned` (RR-01, RR-03, RR-04, RR-08 to RR-11), deploy_promote `evaluate` and `hook_evidence` (DP-01, DP-05, DP-07, DP-08), ci.py `merge`, `validate`, `resolve_order` and `main` (CI-01 to CI-08), workflow_runner `dispatch` and `run_step` (WR-01, WR-02, WR-04 to WR-08), llm-eval `read_results` (LE-C-04, LE-C-05), the serving-path oracle `stated_value` (SP-02, SP-03, and SP-TWIN's test);
- between modules: the Gate class across llm-client, llmkit and llm-eval; `carry_tags` in reference-compare and recon; agent-loop's audit events in llm-audit; deploy-promote and deploy-evidence; the rag-app template and the modules it vendors.

The package is the whole diff, grouped by source file, plus the run order, the conflict table (P11) and each atom's ledger line. Findings are judged by "What blocks", with `ci/verification` as the base. One fix wave follows (the skill's final-review procedure): its fixes are written by implementer agents, the controller runs their checks itself, and each fix is re-reviewed (with its diff) and attacked by agents other than its implementer; an atom it cannot fix is reverted as defined above.

## Close-out

- [ ] **Library.** At the end of each wave, after that wave's CI run is green (wave 4: both its runs), one librarian (not the implementer of any atom it marks) writes the wave's marks in one batch (one library commit): for each green atom, its entry marked countered or countered in part (naming what is left), citing the merged sha. Reverted atoms get no mark. Atoms the final review reverts get their mark withdrawn in the last batch.
- [ ] **Documents.** Each wave's DOC atom has already updated README open questions 7 and 8, the "Still open" lists in `next-steps_analysis.md`, the module READMEs that wave made false, and the allowlist lines. After the final review, the controller checks them once more against the expected-failure tests at the final head (`git grep -n expectedFailure`), as Phase 1's Task 13 did. A last DOC commit, written by an agent and reviewed by another agent that did not write it, corrects any line the final review's fix wave made false.
- [ ] **Merge.** `fix/defects` is merged into `ci/verification` locally, not to master: in the verification worktree, `git merge --no-ff fix/defects`. The controller performed the merge, so it does not verify it: an agent that did not perform the merge runs the scoped suites of every module the plan changed once on both venvs at the merged head (`chk` per module), runs `xfcount` over every test file, and reports whether the count equals the final count named in the last ledger line. `ci/verification` is not pushed without Malik's go-ahead. The consolidation plan is cut from the merged `ci/verification`, after its Task C2 Step 2 has the sentence given in "Moved to the consolidation plan" (written by an agent, reviewed by another agent that did not write it).
- [ ] **Worktree.** The `defects` worktree is removed after the merge; the branch is kept.

## Definition of done

The plan is done when all of these hold:

- every atom in the run order is green, reverted as defined, verify-only and green, or held after a reverted prerequisite, and the ledger has one line for each;
- question 14 is answered and its atoms run or kept pinned, or it is listed as unanswered in the final message; Malik's answers 1 to 13 are applied as "Held atoms" says;
- the six CI jobs are green at the final head of `fix/defects`;
- at the final head, each test file's expected-failure count equals its base count minus the green atoms' test counts (MC-01, PR-01 and AL-L-01 excepted: their tests are not in the base count, and each adds one if the atom was reverted), plus the tests that proofs became and that stay pinned, plus one for SP-TWIN, minus one for AL-A-01's deleted test (the ledger's sum agrees with `xfcount`);
- no test id was removed except those named in commit messages (AL-A-01's pinned test, SP-TWIN's renamed twin, and any other a Brief names);
- README open questions 7 and 8 and the "Still open" lists in `next-steps_analysis.md` match the final head;
- the library has one mark per green atom, written after CI, in the per-wave batches;
- this revision of the plan was verified by an agent other than its author before pre-flight;
- the final review (by an agent that took no earlier part) and its fix wave are done;
- `fix/defects` is merged into `ci/verification` locally.

## Index

One row per atom. Run position "-" means the atom is not in the run order. Wave is the wave the atom runs in: the wave its labels give, except RR-03 (moved from 3), AL-A-02 (moved from 2) and AL-S-05 (moved from 4); for an atom not in the run order, the wave its labels give if released (B: consolidation Task B1). Origin values are defined in "What is in and what is out".

| Atom | Run position | Wave | Size | Origin | Effect | Tests | Source file | Wanted | State |
|---|---:|---|---|---|---|---:|---|---|---|
| RC-02 | 1 | 1 | S | worse than master | fail-open | 1 | `reports/reference-compare/reference_compare.py` | a row marked key_format 1 is read as a legacy row, not as format 2 | runs |
| RC-01 | 2 | 1 | L | worse than master | fail-open | 1 | `reports/reference-compare/reference_compare.py` | a format 2 row copied into a seven-column ledger (key_format dropped) approves only the key it was made for | runs |
| CM-02 | 3 | 1 | S | not on master | fail-open | 1 | `check_all.py` | a profile name written twice in ci-profiles.json is exit 2 | runs |
| RA-04 | 4 | 1 | M | worse than master | fail-open | 1 | `new-new/project-forge/templates/rag-app/scripts/build_index.py` | a rebuild does not make a private corpus document world-readable | runs |
| LK-01 | 5 | 1 | M | worse than master | fail-open | 1 | `llmkit/provenance/judge.py` | statements "7" and 7 do not share one verdict | runs |
| WR-02 | 6 | 1 | S | worse than master | fail-open | 1 | `new-new/workflow-runner/workflow_runner.py` | a python step's own non-null idempotency_key argument reaches the target as written | runs |
| AL-A-02 | 7 | 1 | S | same as master | fail-open | 1 | `new-new/agent-loop/agent_loop.py` | an approval whose ref is the non-JSON token NaN is not a decision | runs |
| AL-A-03 | 8 | 1 | S | worse than master | fail-open | 1 | `new-new/agent-loop/agent_loop.py` | an approval file whose ref is 0 does not leave an approved action rated as unapproved in the SIEM | runs |
| DOC-01 | 9 | 1 | S | - | doc | 0 | README.md | README open question 7 lists only what is still open | runs |
| DOC-W1 | 10 | 1 | S | - | doc | 0 | README.md, next-steps_analysis.md, xlkit/cells.py comment | documents match the head after wave 1 | runs |
| RR-03 | 11 | 2 | S | worse than master | refuses-valid | 1 | `reports/report-registry/server/report_core.py` | a returned `Straße` is the same column as a declared `STRASSE` | runs |
| RR-01 | 12 | 2 | S | same as master | fail-open | 1 | `reports/report-registry/server/report_core.py` | a declared `id`,`ID` pair returned swapped (`ID`,`id`) is refused, not certified | runs |
| RR-04 | 13 | 2 | S | same as master | fail-open | 1 | `reports/report-registry/server/report_core.py` | a driver that returns fewer column types than columns is refused | runs |
| RC-06 | 14 | 2 | L | same as master | fail-open | 1 | `reports/reference-compare/reference_compare.py` | an old recon file fed to reference-compare never tags a different difference | runs |
| XL-01 | 15 | 2 | S | same as master | fail-open | 8 | `xlkit/workbook.py` | `Workbook.value` and `Workbook.formula` resolve `$B$1`-style and lower-case references | runs |
| XL-03 | 16 | 2 | M | same as master | fail-open | 3 | `xlkit/cells.py` | cells and rows without an `r` attribute are placed by their position | runs |
| XL-04 | 17 | 2 | S | same as master | fail-open | 2 | `xlkit/cells.py` | two cells at one address are a ValueError naming the address | runs |
| XL-12 | 18 | 2 | S | same as master | fail-open | 1 | `xlkit/parity.py` | an unlinked, uncached data-table cell on a covered sheet is reported uncached (owner decision 2026-12-30) | runs |
| DP-07 | 19 | 2 | S | same as master | fail-open | 1 | `new-new/deploy-promote/deploy_promote.py` | an evidence ledger whose last line was unterminated is not certified as recorded | runs |
| DP-01 | 20 | 2 | S | same as master | fail-open | 1 | `new-new/deploy-promote/deploy_promote.py` | `--who "ops "` is still the deployer: `ops` cannot approve | runs |
| DP-06 | 21 | 2 | S | same as master | fail-open | 1 | `new-new/deploy-promote/deploy_promote.py` | a full-width or small commercial at (U+FF20, U+FE6B) before a time is read as the "@" separator | runs |
| CI-01 | 22 | 2 | S | same as master | fail-open | 1 | `new-new/ci-entrypoint/ci.py` | an explicit `--config` that does not exist is refused even with `--preset` | runs |
| RA-02 | 23 | 2 | L | same as master | fail-open | 1 | `new-new/project-forge/templates/rag-app/scripts/build_index.py` | two overlapping builds cannot republish a withdrawn document | runs |
| RA-01 | 24 | 2 | L | same as master | fail-open | 1 | `new-new/project-forge/templates/rag-app/scripts/build_index.py` | a rebuild under a live write-ahead log does not bring a withdrawn document back | runs |
| RA-03 | 25 | 2 | M | same as master | fail-open | 1 | `new-new/project-forge/templates/rag-app/scripts/build_index.py` | an empty source with an invalid redaction config fails and keeps the previous index | runs |
| LC-01 | 26 | 2 | M | same as master | fail-open | 1 | `new-new/llm-client/llm_client.py` | an address split across two text blocks of one message is not sent on the anthropic adapter | runs |
| LK-02 | 27 | 2 | L | same as master | fail-open | 1 | `llmkit/runners.py` | under a privacy policy, a system prompt given through extra_args is redacted | runs |
| LE-01 | 28 | 2 | M | same as master | fail-open | 1 | `new-new/llm-eval/llm_eval.py` | a card cut short by an overlapping detection does not show its digits in the preview | runs |
| LE-02 | 29 | 2 | M | same as master | fail-open | 1 | `new-new/llm-eval/llm_eval.py` | an IBAN cut by an overlapping phone detection is redacted whole in the preview | runs |
| LE-C-04 | 30 | 2 | M | same as master | fail-open | 16 | `new-new/llm-eval/llm_eval.py` | gate, diff and baseline refuse a results file with malformed rows or no rows (exit 2), and gate never passes on one | runs |
| LE-C-05 | 31 | 2 | S | same as master | fail-open | 1 | `new-new/llm-eval/llm_eval.py` | baseline refuses a results file holding NaN or Infinity, and writes nothing | runs |
| DQ-01 | 32 | 2 | S | same as master | fail-open | 1 | `new-new/dq-assert/dq_assert.py` | an "unclassified here" row for `sales..orders_view` does not clear the column on `sales.orders_view` | runs |
| WR-01 | 33 | 2 | S | same as master | fail-open | 1 | `new-new/workflow-runner/workflow_runner.py` | a python target whose import raises SystemExit does not escape the run | runs |
| AL-S-01 | 34 | 2 | S | same as master | fail-open | 2 | `new-new/agent-loop/agent_loop.py` | cached reads and cache writes count toward max_tokens | runs |
| AL-S-02 | 35 | 2 | S | same as master | fail-open | 1 | `new-new/agent-loop/agent_loop.py` | a 1-hour cache write counts toward max_tokens, and counts once | runs |
| AL-S-03 | 36 | 2 | S | same as master | fail-open | 1 | `new-new/llm-client/anthropic/adapter.py` | the anthropic adapter counts a 5-minute and a 1-hour cache write when no aggregate is given | runs |
| AL-A-01 | 37 | 2 | M | same as master | fail-open | 1 | `new-new/agent-loop/agent_loop.py` | a partial approval completed after the timeout does not approve | runs (tests only) |
| AL-A-04 | 38 | 2 | L | same as master | fail-open | 1 | `new-new/agent-loop/agent_loop.py` | a decision file left by an earlier identical request does not approve a new one | runs |
| AL-A-05 | 39 | 2 | L | same as master | fail-open | 1 | `new-new/agent-loop/agent_loop.py` | the same irreversible call twice in one step needs two approvals | runs |
| LA-01 | 40 | 2 | S | same as master | fail-open | 1 | `new-new/llm-audit/llm_audit.py` | a CSV export cell that begins with = + - @ is written so a spreadsheet does not evaluate it | runs |
| DOC-W2 | 41 | 2 | S | - | doc | 0 | README.md, next-steps_analysis.md, new-new/recon/README.md | documents match the head after wave 2 | runs |
| RR-02 | 42 | 3 | S | worse than master | refuses-valid | 1 | `reports/report-registry/server/report_contract.py` | a column declared `DECIMAL (18,2)` (space before the bracket) matches a returned `DECIMAL` | runs |
| RC-03 | 43 | 3 | M | worse than master | refuses-valid | 1 | `reports/reference-compare/reference_compare.py` | a repeated difference tagged once without key_format and once with key_format 2 keeps both tags | runs |
| RC-05 | 44 | 3 | L | not on master | other | 1 | `reports/reference-compare/reference_compare.py` | when an earlier file was cut by --max-diffs, the tool says why a difference is unclassified | runs |
| XL-13 | 45 | 3 | S | worse than master | other | 1 | `xlkit/workbook.py` | the workbook dump does not print an uncached data-table cell as a bare `=` | runs |
| DP-08 | 46 | 3 | M | worse than master | refuses-valid | 1 | `new-new/deploy-promote/deploy_promote.py` | a ledger rotated while the record is written still counts as recorded | runs |
| DP-05 | 47 | 3 | S | not on master | other | 1 | `new-new/deploy-promote/deploy_promote.py` | the gate note names both the deployer and the committer when they approve with trailing spaces | runs |
| CI-04 | 48 | 3 | S | worse than master | refuses-valid | 1 | `new-new/ci-entrypoint/ci.py` | `"needs": null` in this host's override of an unselected stage is no needs | runs |
| CI-05 | 49 | 3 | M | worse than master | refuses-valid | 1 | `new-new/ci-entrypoint/ci.py` | with --no-deps, an unknown stage in this host's override needs does not stop the run | runs |
| RA-10 | 50 | 3 | S | not on master | robustness | 1 | `new-new/project-forge/templates/rag-app/scripts/build_index.py` | a staging folder that cannot be made is a "build failed" message, exit 1 | runs |
| RA-07 | 51 | 3 | M | not on master | robustness | 2 | `new-new/project-forge/templates/rag-app/scripts/build_index.py` | an interrupt in main's two unguarded windows is reported before it is re-raised | runs |
| RA-08 | 52 | 3 | M | not on master | robustness | 2 | `new-new/project-forge/templates/rag-app/scripts/build_index.py` | an interrupt inside finish's own inspection is reported before it is re-raised | runs |
| RA-11 | 53 | 3 | S | not on master | robustness | 1 | `new-new/project-forge/templates/rag-app/scripts/build_index.py` | a clean-up error after a verified publish still exits 0, naming the leftover | runs |
| RA-12 | 54 | 3 | S | not on master | other | 1 | `new-new/project-forge/templates/rag-app/scripts/build_index.py` | a set-aside folder that clean-up could not remove is named | runs |
| RA-05 | 55 | 3 | M | not on master | other | 1 | `new-new/project-forge/templates/rag-app/scripts/build_index.py` | a later successful build removes stale temporary index files | runs |
| SP-TWIN | 56 | 3 | S | not on master | other | 1 | `new-new/project-forge/templates/rag-app/tests/test_serve_path.py` | four contradicted texts are not read as the stated value (the passing twin becomes an expected failure) | runs (tests only) |
| SP-02 | 57 | 3 | S | not on master | other | 1 | `new-new/project-forge/templates/rag-app/tests/test_serve_path.py` | a policy sentence inside an HTML comment is not a stated value | runs |
| SP-03 | 58 | 3 | S | not on master | other | 1 | `new-new/project-forge/templates/rag-app/tests/test_serve_path.py` | a struck-through policy sentence does not support the old period | runs |
| RL-01 | 59 | 3 | S | worse than master | refuses-valid | 1 | `new-new/rag-lite/rag_lite.py` | one folder named in two letter cases is one root, not a collision | runs |
| RL-03 | 60 | 3 | M | worse than master | refuses-valid | 1 | `new-new/rag-lite/rag_lite.py` | a binary file does not collide with a text file of the same name | runs |
| LE-C-01 | 61 | 3 | S | worse than master | refuses-valid | 1 | `new-new/llm-eval/llm_eval.py` | EVAL.md renders from a run manifest written before the cost object existed | runs |
| LE-C-06 | 62 | 3 | S | worse than master | refuses-valid | 1 | `new-new/llm-eval/llm_eval.py` | calibrate reads a labelled row whose output is an empty array, as at the base | runs |
| DQ-02 | 63 | 3 | S | worse than master | other | 1 | `new-new/dq-assert/dq_assert.py` | a whole name quoted two ways clears its own unclassified column | runs |
| WR-04 | 64 | 3 | S | worse than master | refuses-valid | 1 | `new-new/workflow-runner/workflow_runner.py` | on Python 3.14 a target with a TYPE_CHECKING-only annotation still runs | runs |
| WR-05 | 65 | 3 | S | worse than master | other | 1 | `new-new/workflow-runner/workflow_runner.py` | a write step whose target module is missing fails without review | runs |
| WR-06 | 66 | 3 | M | worse than master | other | 1 | `new-new/workflow-runner/workflow_runner.py` | a write step whose arguments the target does not accept fails without review | runs |
| WR-07 | 67 | 3 | S | worse than master | other | 1 | `new-new/workflow-runner/workflow_runner.py` | a write cmd step whose binary does not exist fails without review | runs |
| AL-S-05 | 68 | 3 | S | same as master | other | 1 | `new-new/agent-loop/agent_loop.py` | the audited tokens equal what the loop counted, for a dict subclass that serves its counts through keys() and [] | runs |
| AL-S-04 | 69 | 3 | M | not on master | other | 1 | `new-new/agent-loop/agent_loop.py` | an audit event's token counts can be read by llm-audit's report even when the usage was malformed | runs |
| AL-S-10 | 70 | 3 | S | not on master | other | 1 | `new-new/agent-loop/agent_loop.py` | a call whose tool body ran is not logged budget_stopped when run_tool then fails | runs |
| DOC-W3 | 71 | 3 | S | - | doc | 0 | README.md, next-steps_analysis.md, module READMEs | documents match the head after wave 3 | runs |
| RR-05 | 72 | 4 | S | same as master | other | 1 | `reports/report-registry/server/report_contract.py` | SHORT, BYTE and DEC are declarable types (each alias name is a known type) | runs |
| RR-06 | 73 | 4 | S | same as master | robustness | 1 | `reports/report-registry/server/report_core.py` | a report whose id, name or output is not a string is a ReportError | runs |
| RR-07 | 74 | 4 | S | same as master | robustness | 1 | `reports/report-registry/server/report_core.py` | notes that is a list or dict is refused before any SQL on the xlsx export, and leaves no file | runs |
| RR-08 | 75 | 4 | S | same as master | other | 1 | `reports/report-registry/server/report_core.py` | on a blocked report, the blocked reason wins over a duplicate filter | runs |
| RR-09 | 76 | 4 | S | same as master | robustness | 1 | `reports/report-registry/server/report_core.py` | filters that is not a dict is a ReportError | runs |
| RR-10 | 77 | 4 | S | same as master | robustness | 1 | `reports/report-registry/server/report_core.py` | a column pick that is not a list of strings is a ReportError | runs |
| RR-11 | 78 | 4 | S | same as master | robustness | 1 | `reports/report-registry/server/report_core.py` | params that is not a dict is a ReportError | runs |
| RC-04 | 79 | 4 | S | same as master | robustness | 1 | `reports/reference-compare/reference_compare.py` | a negative --max-diffs is bad input (exit 2, an [ERROR] naming --max-diffs) | runs |
| RN-01 | 80 | 4 | S | unsettled | other | 1 | `new-new/recon/recon.py` | a bool key part is written as the rows lib renders it (`true`, not `True`) | runs |
| XL-02 | 81 | 4 | S | same as master | refuses-valid | 1 | `xlkit/parity.py` | a link written `Inputs!$B$2` covers cell B2 (it is not also listed unmapped) | runs |
| XL-05 | 82 | 4 | S | same as master | other | 1 | `xlkit/cells.py` | a cell whose address is in another row than its `<row>` is a ValueError naming it | runs |
| XL-06 | 83 | 4 | S | same as master | robustness | 1 | `xlkit/cells.py` | a shared-formula follower whose master was not read is a ValueError naming the cell | runs |
| XL-10 | 84 | 4 | S | same as master | robustness | 1 | `xlkit/workbook.py` | the workbook CLI exits 2 (not a traceback, exit 1) on a ValueError from the reader | runs |
| XL-07 | 85 | 4 | S | same as master | robustness | 5 | `xlkit/cells.py` | a missing or malformed workbook.xml or relationships part is a ValueError naming the part | runs |
| XL-08 | 86 | 4 | S | same as master | robustness | 1 | `xlkit/cells.py` | a malformed sharedStrings part is a ValueError naming the part | runs |
| XL-09 | 87 | 4 | S | same as master | robustness | 1 | `xlkit/cells.py` | a shared-string index past the table is a ValueError | runs |
| DP-02 | 88 | 4 | S | same as master | other | 1 | `new-new/deploy-promote/deploy_promote.py` | the evidence record stores who and committer stripped | runs |
| DP-04 | 89 | 4 | S | same as master | other | 1 | `new-new/deploy-promote/deploy_promote.py` | `ledger` and `evidence_ledger` naming one file is a config error | runs |
| CI-06 | 90 | 4 | S | same as master | robustness | 1 | `new-new/ci-entrypoint/ci.py` | a cycle only this host's override makes names the OS in the error (owner decision 2026-12-30) | runs |
| CI-07 | 91 | 4 | L | same as master | robustness | 1 | `new-new/ci-entrypoint/ci.py` | malformed config values give a config error (exit 2), not a traceback | runs |
| CI-03 | 92 | 4 | S | same as master | robustness | 1 | `new-new/ci-entrypoint/ci.py` | a deeply nested unused value with a preset does not stop the empty-stage check | runs |
| CI-02 | 93 | 4 | L | same as master | robustness | 1 | `new-new/ci-entrypoint/ci.py` | no JSON document makes ci.py raise (seeded fuzz) | runs |
| CI-08 | 94 | 4 | S | same as master | robustness | 1 | `new-new/ci-entrypoint/ci.py` | on Windows, `--reports-dir "  "` is a "cannot be created" config error (exit 2), not a traceback | runs |
| RA-09 | 95 | 4 | S | same as master | robustness | 1 | `new-new/project-forge/templates/rag-app/scripts/build_index.py` | an out folder that cannot be made is a "build failed" message, exit 1 | runs |
| RL-02 | 96 | 4 | S | same as master | other | 1 | `new-new/rag-lite/rag_lite.py` | a root listed twice is indexed and counted once | runs |
| LC-02 | 97 | 4 | S | same as master | other | 1 | `new-new/llm-client/llm_client.py` | a required package that fails to import leaves sys.path as it was | runs |
| LC-03 | 98 | 4 | M | same as master | other | 1 | `new-new/llm-client/llm_client.py` | pricing, spend and promptcache are the registry's modules, not whatever was imported first under that name | runs |
| LC-04 | 99 | 4 | S | unsettled | other | 1 | `new-new/llm-client/llm_client.py` | a pickled Client subclass keeps its __slots__ values | runs |
| OP-01 | 100 | 4 | L | same as master | robustness | 1 | `libs/outbound-privacy/outbound_privacy.py` | a policy whose llm rule is hmac is refused when the gate is loaded, naming the key | runs |
| WR-08 | 101 | 4 | S | same as master | robustness | 1 | `new-new/workflow-runner/workflow_runner.py` | an exception message holding a lone surrogate still records needs_review | runs |
| MC-01 | 102 | 4 | S | same as master | other | 1 | `new-new/mask-clone/mask_clone.py` | a mask-clone run that refuses, or only previews, leaves no new target database file | runs |
| PR-01 | 103 | 4 | S | same as master | robustness | 1 | `new-new/prompt-registry/prompt_registry.py` | a stale lock entry is not reported as "file sha X differs from lock X" when the shas are equal | runs |
| AL-S-11 | 104 | 4 | S | same as master | other | 1 | `new-new/agent-loop/agent_loop.py` | a refusal that carries tool calls logs them | runs |
| AL-A-06 | 105 | 4 | S | same as master | robustness | 2 | `new-new/agent-loop/agent_loop.py` | a file approver's timeout that is not a finite number is a config error | runs |
| AL-A-07 | 106 | 4 | M | same as master | other | 1 | `new-new/agent-loop/agent_loop.py` | a tool call that a handler makes through run_tool has its outcome record | runs |
| AL-L-01 | 107 | 4 | S | same as master | other | 1 | `new-new/agent-loop/agent_loop.py` | a module load that fails leaves sys.modules as it was | runs |
| GB-01 | 108 | 4 | M | same as master | robustness | 0 | `claude-hooks/kit/guards/guard-bash.sh` | guard-bash refuses a huge brace range quickly on Windows (Git bash) too | runs |
| DOC-W4 | 109 | 4 | S | - | doc | 0 | README.md, next-steps_analysis.md, guardrails/registry/allowed-skips.txt | documents match the head after wave 4 | runs |
| LE-03 | - | 1 | S | not on master | fail-open | 1 | `new-new/llm-eval/llm_eval.py` | a hand-built Gate with a blank approval reference does not turn retention on | held-question |
| XL-11 | - | 2 | S | same as master | fail-open | 1 | `xlkit/parity.py` | a one-shot iterator passed as `cover` is still scanned | held-question |
| RA-06 | - | 4 | S | same as master | other | 1 | `new-new/project-forge/templates/rag-app/scripts/build_index.py` | an indexer exit 2 (bad input) is reported as exit 2 | stays-pinned |
| LC-05 | - | 3 | M | not on master | other | 1 | `new-new/llm-client/llm_client.py` | llmkit's loaded copy of llm_client and llm_client itself share one Gate class | stays-pinned |
| LC-06 | - | 3 | L | not on master | other | 1 | `libs/outbound-privacy/outbound_privacy.py` | a bare `import outbound_privacy` after a Client gives the Client's Gate class | stays-pinned |
| LK-03 | - | 3 | L | not on master | other | 1 | `llmkit/runners.py` | no closure of a gated runner reaches the inner runner | stays-pinned |
| LK-04 | - | 3 | M | not on master | other | 1 | `llmkit/runners.py` | the gate cannot be swapped by writing the closure cell of `.redact` | stays-pinned |
| LK-05 | - | 3 | M | not on master | other | 1 | `llmkit/runners.py` | `object.__setattr__` cannot replace a gated runner's `_call` | stays-pinned |
| WR-03 | - | 4 | M | same as master | other | 1 | `new-new/workflow-runner/workflow_runner.py` | the key reaches a target behind a functools.wraps decorator | stays-pinned |
| CM-01 | - | 1 | M | not on master | fail-open | 1 | `guardrails/registry/ci_matrix.py` | an exact allowlist line in one profile and a prefix line in another that allow the same skip count as allowed everywhere | stays-pinned |
| RC-07 | - | 3 | L | worse than master | other | 1 | `reports/reference-compare/reference_compare.py` | peak memory is bounded by --max-diffs, not by the number of differences | stays-pinned |
| RN-02 | - | 2 | L | same as master | fail-open | 1 | `reports/reference-compare/reference_compare.py` | an old reference-compare file fed to recon never tags a different difference | stays-pinned |
| DP-03 | - | 2 | L | same as master | fail-open | 1 | `new-new/deploy-promote/deploy_promote.py` | a concurrent promote's identical record does not count as ours | stays-pinned |
| OP-02 | - | 3 | S | not on master | other | 1 | `libs/outbound-privacy/outbound_privacy.py` | the lib resolves through its own copy of _kitpath | stays-pinned |
| AL-S-09 | - | 4 | S | same as master | other | 3 | `new-new/agent-loop/agent_loop.py` | max_tokens, max_steps and max_wall_s are read by value, not through a subclass's own __int__/__float__ | stays-pinned |
| AL-S-12 | - | 4 | S | same as master | robustness | 1 | `new-new/agent-loop/agent_loop.py` | the CLI writes its report and status line when a token count is over 4300 digits | stays-pinned |
| SP-01 | - | 3 | M | not on master | other | 1 | `new-new/project-forge/templates/rag-app/tests/test_serve_path.py` | a myth-versus-fact page does not support the myth's value | stays-pinned |
| RA-S-01 | - | 1 | L | not on master | fail-open | 7 | `new-new/_integration/run_all.py` | run_all reads skip reasons from a structured record of each skip, not from the printed test output | not-atomic |
| AL-S-06 | - | B | S | worse than master | refuses-valid | 1 | `new-new/agent-loop/agent_loop.py` | a blank max_cost_usd does not crash a zero-token run | moved-to-consolidation |
| AL-S-07 | - | B | S | same as master | robustness | 1 | `new-new/agent-loop/agent_loop.py` | a non-numeric max_cost_usd is a config error (exit 2), not a traceback | moved-to-consolidation |
| AL-S-08 | - | B | S | worse than master | refuses-valid | 1 | `new-new/agent-loop/agent_loop.py` | an infinite float-subclass cost limit is read by its value, not its string | moved-to-consolidation |
| LE-C-02 | - | B | S | same as master | other | 1 | `new-new/llm-eval/llm_eval.py` | a Fraction (or other real-number) cost is a price | moved-to-consolidation |
| LE-C-03 | - | B | S | unsettled | other | 1 | `new-new/llm-eval/llm_eval.py` | a Mapping reply that carries cost_usd as an attribute is priced | moved-to-consolidation |

## Atoms

Each block has a heading line with its state, a **Brief** (what the implementer, the reviewer and the adversary see) and **Controller notes** (what only the controller sees). Every "check" line is a command run from the worktree root (see "Check commands").

## Group A: report-registry, reference-compare, recon, xlkit, deploy-promote, ci-entrypoint

### RR-01: a declared `id`,`ID` pair returned swapped (`ID`,`id`) is refused, not certified
State: runs. Wave 2, run position 12. Size S. Tests 1.

#### Brief

- module: reports/report-registry   source file: reports/report-registry/server/report_core.py   where: `ReportRegistry._check_returned`, the name comparison at line 370
- tests: reports/report-registry/tests/test_report_registry.py :: DeclaredColumnsTest.test_swapped_columns_differing_only_by_case_are_refused   (count: 1)
- now: run_report returns a certified Result (no exception): line 370 lowercases both lists, so `["ID","id"]` equals `["id","ID"]`, and both are INT so the type check passes.
- wanted: `run_report("RPT-001")` raises `ReportError` for declared columns `id` (INT), `ID` (INT) and a warehouse answering `ID`,`id`. Docstring: "Brief: 'the same names in a different order raise ReportError'; a lone `ID` for a declared `id` stays accepted."
- constraints: must still pass: DeclaredColumnsTest.test_returned_name_differing_only_in_case_is_accepted (ID/ACTIVE/Country/QTY for id/active/country/qty is certified), test_reordered_columns_refused (second half: `ID` for `id` accepted), test_columns_differing_only_by_case_are_each_checked (id,ID returned exactly is accepted), test_picked_subset_types_are_looked_up_by_exact_name, LateFindingsTest.test_duplicate_declarations_run_as_at_base (three identical `id` declarations still run). What must hold: case-insensitive matching stays for names that are unique under case folding; where two declared names fold to one, each position must match exactly.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RR -k test_swapped_columns_differing_only_by_case_are_refused
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RR
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f): pin-report Task 1 F1 SAME_AT_BASE; docstring "PRE-EXISTING (same at 15a6e0f)"; 15a6e0f had no returned-name check at all.
- effect: fail-open (certifies a result whose two columns are swapped)
- size: S
- after / same function as: after RR-03 (same line 370; RR-03 changes the fold, this adds the collision rule); same function as RR-03, RR-04

### RR-02: a column declared `DECIMAL (18,2)` (space before the bracket) matches a returned `DECIMAL`
State: runs. Wave 3, run position 42. Size S. Tests 1.

#### Brief

- module: reports/report-registry   source file: reports/report-registry/server/report_contract.py   where: `_base_type` (lines 102-103), which `same_type` (112-116) calls
- tests: reports/report-registry/tests/test_report_registry.py :: DeclaredColumnsTest.test_decimal_declaration_with_inner_space_runs   (count: 1)
- now: `ReportError: Report RPT-001: the warehouse returned total DECIMAL, the contract declares total DECIMAL (18,2); the view has changed — refusing to label this result certified.` `_base_type` strips before splitting at "(", so the base is `"DECIMAL "` with a trailing space.
- wanted: declared `{"name": "total", "type": "DECIMAL (18,2)"}`, warehouse `("total", "DECIMAL")`, rows `[["12.50"]]` gives `(r.basis, r.rows) == ("certified", [["12.50"]])`. Docstring: "the whitespace in the declared type is not normalised before the comparison."
- constraints: DeclaredColumnsTest.test_type_synonyms_accepted (NUMERIC(10,2)/DECIMAL etc.) and test_neighbouring_types_are_not_aliases (DECIMAL(18,2)/DOUBLE, VARCHAR(20)/STRING, CHAR(2)/STRING, TIMESTAMP/DATETIME ... all refused) must still pass, and so must test_alias_table_fails_closed_on_a_real_driver_synonym (TIMESTAMP_LTZ refused; the ruling it records: "aliases only for identical engine types, fail closed"). `_base_type` also feeds `validate()` (unknown-type warnings) and `_type_ok` (value checks): the report says whether a declaration such as `DECIMAL (18,2)` now changes what those two do.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RR -k test_decimal_declaration_with_inner_space_runs
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RR
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: worse than master: the origin check (A4) ran this test against 15a6e0f's code and lists Task 1 F2 among the "introduced" labels that hold, so the test passes at 15a6e0f and fails now. pin-report Task 1 F2 (REGRESSION); 15a6e0f had no returned-type check. Was: introduced.
- effect: refuses-valid
- size: S
- after / same function as: none (RR-05 edits the type tables in the same file, not this function)
- Inventory's note on placement (not for the seats): if a change in `_base_type` is unwanted for `validate()` and `_type_ok`, the change belongs in `same_type` only.

### RR-03: a returned `Straße` is the same column as a declared `STRASSE`
State: runs. Wave 2, run position 11. Size S. Tests 1.

#### Brief

- module: reports/report-registry   source file: reports/report-registry/server/report_core.py   where: `ReportRegistry._check_returned`, line 370
- tests: reports/report-registry/tests/test_report_registry.py :: DeclaredColumnsTest.test_returned_name_folding_a_german_sharp_s_is_accepted   (count: 1)
- now: `ReportError: Report RPT-001: the warehouse returned Straße, the contract declares STRASSE; the view has changed ...`. Both sides are `lower()`ed (`"straße"` vs `"strasse"`); the docstring's "lower() on one side and upper() on the other" does not describe line 370 exactly, but the result is the one it states.
- wanted: declared `STRASSE` (STRING), warehouse `("Straße", "STRING")`, rows `[["Hauptstraße"]]` gives `(r.basis, r.rows) == ("certified", [["Hauptstraße"]])`: names compare under full case folding.
- constraints: must still pass: DeclaredColumnsTest.test_returned_name_differing_only_in_case_is_accepted (ID/ACTIVE/Country/QTY for id/active/country/qty is certified), test_reordered_columns_refused, test_columns_differing_only_by_case_are_each_checked (id,ID returned exactly is accepted), test_picked_subset_types_are_looked_up_by_exact_name (the subset lookup at lines 379-383 is by exact name and stays so), LateFindingsTest.test_duplicate_declarations_run_as_at_base (three identical `id` declarations still run).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RR -k test_returned_name_folding_a_german_sharp_s_is_accepted
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RR
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: worse than master: the origin check (A4) lists Task 1 F3 among the "introduced" labels that hold (the test passes against 15a6e0f's code). pin-report Task 1 F3 (REGRESSION); 15a6e0f had no returned-name check. Was: introduced.
- effect: refuses-valid
- size: S
- after / same function as: before RR-01; same function as RR-01, RR-04
- Moved from wave 3 to wave 2: RR-01 (wave 2) runs after it on the same line.

### RR-04: a driver that returns fewer column types than columns is refused
State: runs. Wave 2, run position 13. Size S. Tests 1.

#### Brief

- module: reports/report-registry   source file: reports/report-registry/server/report_core.py   where: `ReportRegistry._check_returned`, the `zip(want, declared, types or [])` at line 384
- tests: reports/report-registry/tests/test_report_registry.py :: DeclaredColumnsTest.test_fewer_driver_types_than_columns_are_refused   (count: 1)
- now: `AssertionError: ReportError not raised`; zip stops at the shorter list, so columns 3 and 4 are never type-checked and the result is certified.
- wanted: four declared columns, `_execute` returning their four names with `types=["INT", "BOOLEAN"]` raises `ReportError` from run_report. Docstring: "A user would want a partial type list refused (or the rest checked)".
- constraints: an empty type list still means "the driver returned no types" and is accepted: DeclaredColumnsTest.test_declared_type_mismatch_refused (second half: `_execute` returning `types=[]` runs) and LateFindingsTest.test_driver_column_without_type_attributes_still_runs. A type list as long as the columns is unchanged.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RR -k test_fewer_driver_types_than_columns_are_refused
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RR
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (relabelled from branch, by the rule in "What is in and what is out"): 15a6e0f checked no returned types at all, so a short type list was certified there too. The gap sits in the type check this branch added (NEW_CODE by the inventory's reading; not classed in the run record).
- effect: fail-open (certifies columns whose type was never checked)
- size: S
- after / same function as: same function as RR-01, RR-03
- doubt: the docstring says the brief only checks types "where the driver returned one"; refusing a partial list goes beyond that brief. I believe it should be fixed (fail closed), but it is a choice.
- Triage (process review, applied by decision 11): runs. The driver's types are database output, which is untrusted, and the result fails open; "goes beyond the brief" refers to Phase 1's brief, not this plan's.

### RR-05: SHORT, BYTE and DEC are declarable types (each alias name is a known type)
State: runs. Wave 4, run position 72. Size S. Tests 1.

#### Brief

- module: reports/report-registry   source file: reports/report-registry/server/report_contract.py   where: the type families `INT_TYPES` (line 59), `NUM_TYPES` (line 60), hence `ALL_TYPES` (line 64)
- tests: reports/report-registry/tests/test_report_registry.py :: DeclaredColumnsTest.test_every_alias_name_is_a_known_type   (count: 1)
- now: `AssertionError: Lists differ: ['BYTE', 'DEC', 'SHORT'] != []`.
- wanted: every name on both sides of `TYPE_ALIASES` is in `ALL_TYPES`. Docstring: "SHORT, BYTE and DEC are aliases here but not in the value-check families, so a contract cannot declare them". `TYPE_ALIASES` keeps every pair it has today: a driver's SHORT still matches a declared SMALLINT.
- constraints: DeclaredColumnsTest.test_every_alias_pair_sits_in_one_value_check_family must still pass (each alias in the same family as its canonical name). `report_core.INT_TYPES` (report_core.py:31, Excel typing) is a different set and is not part of this atom.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RR -k test_every_alias_name_is_a_known_type
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RR
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (relabelled from branch, by the rule in "What is in and what is out"): at 15a6e0f SHORT, BYTE and DEC were unknown types too, so a contract could not declare them; the alias table that shows the gap is branch code (`TYPE_ALIASES` does not exist at 15a6e0f; NEW_CODE).
- effect: other: `validate()` warns "unknown type" for SHORT/BYTE/DEC, and `_type_ok` falls through to "any string" for them, so a parameter or filter declared with one of these names is not value-checked.
- size: S
- after / same function as: none
- doubt: the docstring says it was left open because "adding them changes the contract's accepted types, which this task was not asked to do". The owner may want to confirm that widening the declarable types is wanted.
- Inventory's reading of the fix (not for the seats): SHORT and BYTE join the INT family with SMALLINT/TINYINT, DEC joins the NUM family with DECIMAL. Removing them from `TYPE_ALIASES` would also turn the test green and is the wrong fix (the Brief's last sentence forbids it).
- Triage (process review, applied by decision 11): runs. It makes the alias table consistent with itself.

### RR-06: a report whose id, name or output is not a string is a ReportError
State: runs. Wave 4, run position 73. Size S. Tests 1.

#### Brief

- module: reports/report-registry   source file: reports/report-registry/server/report_core.py   where: `ReportRegistry._find` (lines 96-105)
- tests: reports/report-registry/tests/test_report_registry.py :: LateFindingsTest.test_non_string_id_name_or_output_is_a_report_error   (count: 1; 12 subtests)
- now: `AttributeError: 'NoneType' object has no attribute 'lower'` (and the same for int, dict, list) from `r['id'].lower()` / `r['name'].lower()` / `r['output'].lower()`.
- wanted: with `id`, `name` or `output` set to each of `None, 5, {}, ["x"]`, each of `run_report("RPT-001")`, `export_report("RPT-001", fmt="csv")` and `describe_report("RPT-001")` raises `ReportError`, no SQL is sent (`sx.calls == []`) and the export folder is empty or absent.
- constraints: `list_reports` reads the same fields (`r['name'] + ' ' + r['id'] ...`, line 110) and is not covered by the test; leave it or make it consistent, but say which.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RR -k test_non_string_id_name_or_output_is_a_report_error
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RR
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f): `_find` is identical there.
- effect: robustness
- size: S (a choice the test leaves open: skip a malformed entry, which then gives the existing "Unknown or ambiguous report" ReportError, or refuse naming it; both pass)
- after / same function as: none
- The test leaves a choice open: skip a malformed entry (which then gives the existing "Unknown or ambiguous report" ReportError) or refuse naming it; both pass.

### RR-07: notes that is a list or dict is refused before any SQL on the xlsx export, and leaves no file
State: runs. Wave 4, run position 74. Size S. Tests 1.

#### Brief

- module: reports/report-registry   source file: reports/report-registry/server/report_core.py   where: `ReportRegistry.export_report` (lines 416-454), before `_execute` on the xlsx path
- tests: reports/report-registry/tests/test_report_registry.py :: LateFindingsTest.test_non_string_notes_refused_before_sql_and_leave_no_file   (count: 1; needs openpyxl: skipped on the plain interpreters, run it on the venvs)
- now: `ValueError: Cannot convert ['a'] to Excel` (and `{'a': 1}`) from openpyxl at the About sheet (`info.append`, line 451), after the SQL ran and after `_new_file` created the output, so a 0-byte workbook is left.
- wanted: `export_report("RPT-001", fmt="xlsx")` with `notes` `["a"]` or `{"a": 1}` raises `ReportError`, `sx.calls == []`, and the export folder is empty or absent.
- constraints: do not refuse non-string notes in `_admit`/`_shape`: run_report and the csv export never read notes and ran with them at 15a6e0f (the audit round, e3d245c, restored base acceptance of such fields). String, empty and None notes still export.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RR -k test_non_string_notes_refused_before_sql_and_leave_no_file
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RR
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f): export_report wrote `('Notes', r['notes'])` the same way.
- effect: robustness
- size: S
- after / same function as: none (export_report is touched by no other atom)

### RR-08: on a blocked report, the blocked reason wins over a duplicate filter
State: runs. Wave 4, run position 75. Size S. Tests 1.

#### Brief

- module: reports/report-registry   source file: reports/report-registry/server/report_core.py   where: `ReportRegistry._admit` (lines 276-299): `_by_column` (line 290) runs before the contract's blocked check in `resolve`
- tests: reports/report-registry/tests/test_report_registry.py :: LateFindingsTest.test_blocked_reason_beats_a_duplicate_filter   (count: 1)
- now: `ReportError: Filter on qty is given twice (by column and by filter_id).`
- wanted: a report with `status "blocked"`, `runnable false`, `blocked_reason "No approved source"`, called with filters `{"qty": 1, "RPT-001.qty": 1}`, raises a ReportError matching "No approved source".
- constraints: test_blocked_reason_comes_first_with_a_malformed_field_and_a_filter and test_blocked_reason_still_comes_first_with_a_malformed_field must still pass; a runnable report with the duplicate filter still gets the "given twice" ReportError (no test pins that; keep it).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RR -k test_blocked_reason_beats_a_duplicate_filter
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RR
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f): `_by_column` ran before `_admit` there too.
- effect: other: the caller is told about a filter instead of why the report cannot run
- size: S
- after / same function as: first of the `_admit` atoms; same function as RR-09, RR-10, RR-11

### RR-09: filters that is not a dict is a ReportError
State: runs. Wave 4, run position 76. Size S. Tests 1.

#### Brief

- module: reports/report-registry   source file: reports/report-registry/server/report_core.py   where: `ReportRegistry._admit` (the single entry point: "validate the definition at the single entry point before any code reads it", reliability progress.md:311), before `_by_column` (line 268 `filters.items()`)
- tests: reports/report-registry/tests/test_report_registry.py :: LateFindingsTest.test_filters_of_the_wrong_type_are_a_report_error   (count: 1; 3 subtests)
- now: `AttributeError: 'str' object has no attribute 'items'` (also for `[1]` and `5`).
- wanted: `run_report("RPT-001", "qty")`, `run_report("RPT-001", [1])`, `run_report("RPT-001", 5)` each raise `ReportError`.
- constraints: None and `{}` stay "no filters" (falsy filters return early). The blocked reason still comes first (LateFindingsTest.test_blocked_reason_beats_a_duplicate_filter, test_blocked_reason_comes_first_with_a_malformed_field_and_a_filter, test_blocked_reason_still_comes_first_with_a_malformed_field).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RR -k test_filters_of_the_wrong_type_are_a_report_error
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RR
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f): `_by_column` there is identical.
- effect: robustness
- size: S
- after / same function as: after RR-08; same function as RR-08, RR-10, RR-11

### RR-10: a column pick that is not a list of strings is a ReportError
State: runs. Wave 4, run position 77. Size S. Tests 1.

#### Brief

- module: reports/report-registry   source file: reports/report-registry/server/report_core.py   where: `ReportRegistry._admit`, before `report_contract.Report(...).resolve(columns=...)`
- tests: reports/report-registry/tests/test_report_registry.py :: LateFindingsTest.test_column_picks_of_the_wrong_type_are_a_report_error   (count: 1; 3 subtests)
- now: `TypeError: cannot use 'list' as a dict key (unhashable type: 'list')` for `[["id"]]`, the same for `[{"a": 1}]`, and `TypeError: 'int' object is not iterable` for `5`, all from `dict.fromkeys(columns)` in report_contract.py:421.
- wanted: `run_report("RPT-001", columns=[["id"]])`, `columns=[{"a": 1}]` and `columns=5` each raise `ReportError`.
- constraints: None/`[]` still mean "all declared columns"; a duplicate pick still raises (DuplicateColumn, as ReportError); test_picked_subset_is_checked_against_the_subset and test_picked_subset_types_are_looked_up_by_exact_name pass. report_contract.py is not changed: the contract CLI also uses `resolve`.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RR -k test_column_picks_of_the_wrong_type_are_a_report_error
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RR
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f): `resolve` read columns the same way.
- effect: robustness
- size: S
- after / same function as: after RR-09; same function as RR-08, RR-09, RR-11

### RR-11: params that is not a dict is a ReportError
State: runs. Wave 4, run position 78. Size S. Tests 1.

#### Brief

- module: reports/report-registry   source file: reports/report-registry/server/report_core.py   where: `ReportRegistry._admit`, before `resolve(params=...)` (report_contract.py:351 does `dict(params or {})`)
- tests: reports/report-registry/tests/test_report_registry.py :: LateFindingsTest.test_params_of_the_wrong_type_are_a_report_error   (count: 1; 3 subtests)
- now: `ValueError: dictionary update sequence element #0 has length 1; 2 is required` for `"x"`, `TypeError: object is not iterable ...` for `[1]`, `TypeError: 'int' object is not iterable` for `5`.
- wanted: `run_report("RPT-001", params="x")`, `params=[1]`, `params=5` each raise `ReportError`.
- constraints: None and `{}` stay "no parameters"; test_empty_parameters_object_runs_as_no_parameters concerns the definition's `parameters` field, not this argument, and must still pass.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RR -k test_params_of_the_wrong_type_are_a_report_error
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RR
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f).
- effect: robustness
- size: S
- after / same function as: after RR-10; same function as RR-08, RR-09, RR-10

### RC-01: a format 2 row copied into a seven-column ledger (key_format dropped) approves only the key it was made for
State: runs. Wave 1, run position 2. Size L. Tests 1.

#### Brief

- module: reports/reference-compare   source file: reports/reference-compare/reference_compare.py   where: `carry_tags` (lines 246-300), the legacy match (`elif lk in legacy`, lines 283-288)
- tests: reports/reference-compare/tests/test_reference_compare.py :: CoverageTest.test_seven_column_ledger_row_made_from_a_new_file_does_not_approve_another_key   (count: 1)
- now: second run exits 0 (`AssertionError: 0 != 1`): the copied row's escaped key `red\|blue` (written for id `red|blue`) is read as a legacy plain-join key and matches the plain key of the literal id `red\|blue`.
- wanted: after the copy, a run where `red|blue` matches and `red\|blue` differs (`on` vs `off`) exits 1 and prints `RESULT: 1 unclassified differences`.
- constraints: must still pass: CoverageTest.test_legacy_backslash_and_empty_key_parts_still_carry_over (old row `d\|` for keys a,b carries: it is not a valid two-part escaped key), BlankKeyTest.test_blank_key_tag_appended_to_a_seven_column_ledger_does_not_approve_the_tilde_key, test_unknown_key_format_is_read_as_written, and recon's OldReconFileTest.test_old_recon_file_carries_each_tag_to_the_same_difference (recon passes `_legacy`, so recon's own old files must still carry). Two rulings bound the change: "legacy rows match only in the plain-join form and only when unambiguous" (reliability progress.md:110) and "a legacy row is matched in the legacy format of the tool that wrote it" (progress.md:287). A legacy row that is not carried leaves its difference unclassified; nothing is approved that was not approved before.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RC -k test_seven_column_ledger_row_made_from_a_new_file_does_not_approve_another_key
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RC
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RN
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: worse than master: the origin check (A4) lists Task 2's three items among the "introduced" labels that hold (the test passes against 15a6e0f's code). pin-report Task 2 F1 (REGRESSION). Was: introduced.
- effect: fail-open (one tag approves a difference it was not made for)
- size: L: needs a rule for when a legacy row's key is ambiguous (readable both as a plain join and as the escaped form of a different key with the right number of parts) and what happens then (not carried). Rulings 110 ("legacy rows match only in the plain-join form and only when unambiguous") and 287 ("a legacy row is matched in the legacy format of the tool that wrote it") bound it.
- after / same function as: same function as RC-03, RC-05, RC-06, RN-02 (and RC-02 is in `read_classified_split`, which feeds it). Order: RC-02, RC-01, RC-06, RN-02, RC-03, RC-05. The ambiguity rule chosen here may also close RC-06 (and conceivably RN-02); run their tests after this atom and expect unexpected successes there.
- The inventory's order for `carry_tags`: RC-02, RC-01, RC-06, RN-02, RC-03, RC-05. The ambiguity rule chosen here may also close RC-06 and RN-02 (see "Predicted closed-by pairs").
- Before dispatch, P12: the controller (most capable tier) rules the ambiguity rule, reading RC-06's and RN-02's blocks and rulings 110 and 287, and adds the ruling to the Brief as a design constraint (verify-plan-v2.md, smaller points: "a controller ruling for RC-01, written in its Brief as a design constraint, as was done for RA-02"). The ruling is not written in this plan: it needs the base code read against both tools' old files, which is the controller's pre-flight work.

### RC-02: a row marked key_format 1 is read as a legacy row, not as format 2
State: runs. Wave 1, run position 1. Size S. Tests 1.

#### Brief

- module: reports/reference-compare   source file: reports/reference-compare/reference_compare.py   where: `read_classified_split`, lines 230-233 (`(tags if fmt else legacy)`: any non-empty key_format is format 2)
- tests: reports/reference-compare/tests/test_reference_compare.py :: CoverageTest.test_key_format_1_row_is_matched_on_the_plain_join_not_the_escaped_key   (count: 1)
- now: exits 0 (`AssertionError: 0 != 1`): the row `value,red\|blue,state,on,off,timing,checked,1` is read as format 2, i.e. as the escaped key of id `red|blue`, and approves that difference.
- wanted: that row (key_format `1`) does not approve the difference of id `red|blue`; the run exits 1 and prints `RESULT: 1 unclassified differences`.
- constraints: CoverageTest.test_unknown_key_format_is_read_as_written (key_format `3`: exit 0, empty stderr; audit d844713 row 4 reverted a refusal) must still pass: an unknown value is not refused. The `rows_of` counts (keyed `(bool(fmt), key)`, line 232) must count a format 1 row as legacy too. recon's `read_classified` merges both dicts; recon's suite must stay green.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RC -k test_key_format_1_row_is_matched_on_the_plain_join_not_the_escaped_key
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RC
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RN
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: worse than master: the origin check (A4) lists Task 2's three items among the "introduced" labels that hold (the test passes against 15a6e0f's code). pin-report Task 2 F2 (REGRESSION). Was: introduced.
- effect: fail-open
- size: S
- after / same function as: first of the RC atoms (RC-01 builds on how rows are split)

### RC-03: a repeated difference tagged once without key_format and once with key_format 2 keeps both tags
State: runs. Wave 3, run position 43. Size M. Tests 1.

#### Brief

- module: reports/reference-compare   source file: reports/reference-compare/reference_compare.py   where: `carry_tags`, the per-format counts (lines 271-288, using `rows_of` from `read_classified_split`)
- tests: reports/reference-compare/tests/test_reference_compare.py :: CoverageTest.test_mixed_version_rows_for_repeated_columns_are_both_carried   (count: 1)
- now: exits 1 (`AssertionError: 1 != 0`): two current differences of one identity are compared with one tagged row per format, so each format says "shared" and neither tag is carried.
- wanted: reference columns `id,name,name` (`1,Gamma,Gamma`) against actual `id,name` (`1,Alpha`) gives two identical differences; an earlier file holding that identity twice, once with empty key_format and once with `2`, carries both; exit 0 and `RESULT: all differences classified`.
- constraints: "A tag is carried over only to as many differences with one identity as the earlier file tagged" (module docstring). Counting both formats together must not let one tag approve two differences, and must not let a legacy row and a format 2 row of different keys add up. recon's tests on drill_capped rows (ParkedReconGapTest.test_an_old_file_with_both_capped_rows_tagged_*) must still pass.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RC -k test_mixed_version_rows_for_repeated_columns_are_both_carried
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RC
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RN
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: worse than master: the origin check (A4) lists Task 2's three items among the "introduced" labels that hold (the test passes against 15a6e0f's code). pin-report Task 2 F3 (REGRESSION). Was: introduced.
- effect: refuses-valid (fails safe: a classified pair is reported unclassified)
- size: M
- after / same function as: after RC-01 and RC-06; same function as RC-01, RC-05, RC-06, RN-02

### RC-04: a negative --max-diffs is bad input (exit 2, an [ERROR] naming --max-diffs)
State: runs. Wave 4, run position 79. Size S. Tests 1.

#### Brief

- module: reports/reference-compare   source file: reports/reference-compare/reference_compare.py   where: `main` / `compare` (the `--max-diffs` argument, line 168; the limit is first used at line 394)
- tests: reports/reference-compare/tests/test_reference_compare.py :: CoverageTest.test_negative_limit_is_bad_input   (count: 1)
- now: exit 1 (`AssertionError: 1 != 2`), stderr `[WARN] 2 value differences; wrote the first -5 (--max-diffs); ...`.
- wanted: `--max-diffs -5` returns 2 from `main` (returned, not a SystemExit from argparse: the test reads the return value), stderr contains `[ERROR]` and `--max-diffs`.
- constraints: the passing twin CoverageTest.test_negative_limit_does_not_change_the_verdict asserts exit 1 and `RESULT: 2 unclassified differences` for `--max-diffs -5`, the outcome this atom changes. Owner ruling (Malik, 2026-12-30): a passing test that asserts a defect's present outcome is an anti-pattern for tests. The twin is rewritten to assert only the property it protects, that a negative limit approves nothing (the exit is not 0 and the output does not say `all differences classified`). The rewrite is the atom's first commit, tests only, and it passes at the base (the implementer shows that run before changing the source). `--max-diffs 0` stays valid: test_zero_limit_keeps_verdict.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RC -k test_negative_limit_is_bad_input -k test_negative_limit_does_not_change_the_verdict
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RC
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RN
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f): `--max-diffs` was `type=int` with no lower bound there.
- effect: robustness
- size: S
- after / same function as: none

### RC-05: when an earlier file was cut by --max-diffs, the tool says why a difference is unclassified
State: runs. Wave 3, run position 44. Size L. Tests 1.

#### Brief

- module: reports/reference-compare   source file: reports/reference-compare/reference_compare.py   where: `carry_tags` / `compare` (the WARN at lines 398-400 and the INFO lines at 294-300)
- tests: reports/reference-compare/tests/test_reference_compare.py :: CoverageTest.test_limited_file_fed_back_says_why_differences_are_unclassified   (count: 1)
- now: stderr is only `[WARN] 2 value differences; wrote the first 1 (--max-diffs); the verdict counts all 2` (regex not found).
- wanted: with two value differences, a first run at `--max-diffs 1`, every row of its output tagged, and a second run at `--max-diffs 1 --classified <that file>`, stderr matches `1 unclassified difference\S* (was|were) not in the earlier file .*--max-diffs`.
- constraints: CoverageTest.test_limited_file_fed_back_leaves_unwritten_differences_unclassified (exit 1, `RESULT: 1 unclassified differences`) must still pass: the message explains, it does not classify. The report states the rule used to tell a difference kept out by the earlier run's limit from a new or changed one. The existing [WARN] line stays as worded (`wrote the first 1 (--max-diffs); the verdict counts all 2`, reliability progress.md:22).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RC -k test_limited_file_fed_back_says_why_differences_are_unclassified
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RC
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RN
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: not on master: the case exists only since 7b67d34 counts differences that were not written; at 15a6e0f an unwritten difference was not counted at all. Deferred minor parked at the round cap (docstring). Was: introduced (relabelled from unknown).
- effect: other: an unclassified difference with no stated reason
- size: L: the earlier file does not record that it was cut, so the tool needs a rule for telling "kept out by the limit" from "new or changed" (for example: a value difference absent from the earlier file while this run's value differences exceed --max-diffs). Say which rule; it must never approve anything.
- after / same function as: after RC-03; same function as RC-01, RC-03, RC-06, RN-02

### RC-06: an old recon file fed to reference-compare never tags a different difference
State: runs. Wave 2, run position 14. Size L. Tests 1.

#### Brief

- module: reports/reference-compare   source file: reports/reference-compare/reference_compare.py   where: `carry_tags`, the legacy match (lines 283-288) for rows with no `_legacy` (reference-compare's own differences)
- tests: reports/reference-compare/tests/test_reference_compare.py :: CoverageTest.test_old_recon_file_never_tags_a_different_difference   (count: 1)
- now: `AssertionError: Lists differ: [('a\\\\\\|b', 'made for a|b'), ('\\~', 'made for NULL')] != []`: recon's old row `~` (a NULL key) lands on the literal key `~`, and recon's `a\|b` (made for `a|b`) on the literal key `a\|b`.
- wanted: with actual/reference keys `~` and `a\|b` differing, and an old seven-column file whose only rows are `value,~,...,made for NULL` and `value,a\|b,...,made for a|b`, no difference in the output carries a classification (the list of (key, note) of classified rows is `[]`).
- constraints: CoverageTest.test_legacy_backslash_and_empty_key_parts_still_carry_over must still pass (reference-compare's own old file with a backslash key carries), and so must recon's OldReconFileTest.test_old_recon_file_carries_each_tag_to_the_same_difference. The module docstring (lines 11-13) says such tags can land on a different difference; it is updated with the fix. The same sentence in new-new/recon/README.md:105 is updated by DOC-W2, not here.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RC -k test_old_recon_file_never_tags_a_different_difference
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RC
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RN
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f): ruling 339 ("pre-existing at 15a6e0f in both directions"), docstring "Open (pre-existing at 15a6e0f)".
- effect: fail-open
- size: L: as RC-01, needs the ambiguity rule (a legacy key that is also readable as recon's escaped text of a different key is not carried). The file's origin cannot be known in general (module docstring, `carry_tags` docstring).
- after / same function as: after RC-01 (may already pass after it); same function as RC-01, RC-03, RC-05, RN-02
- Ruling the origin rests on (reliability progress.md:339): "pre-existing at 15a6e0f in both directions, and the task made one case safer; expected-failure tests in both suites and the README sentence corrected to say such tags can land on a different difference".
- RC-01's fix may already close this atom's test; then this atom is verify only.

### RC-07: peak memory is bounded by --max-diffs, not by the number of differences
State: stays-pinned. Wave 3 if released. Size L. Tests 1.

#### Brief

- module: reports/reference-compare   source file: reports/reference-compare/reference_compare.py   where: `compare` (the `diffs` list built at lines 328-383, kept whole for `carry_tags` and the verdict)
- tests: reports/reference-compare/tests/test_reference_compare.py :: CoverageTest.test_memory_is_bounded_by_the_limit_for_a_wide_report   (count: 1)
- now: `AssertionError: 9751743 not less than 2000000 : peak grew by 9.8 MB for 19,000 more diffs`.
- wanted: with 1,000 changed columns, `--max-diffs 1`, the tracemalloc peak for 20 rows exceeds the peak for 1 row by less than 2,000,000 bytes.
- constraints: test_limit_does_not_change_verdict, test_zero_limit_keeps_verdict, every carry-over test of RC and RN.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RC -k test_memory_is_bounded_by_the_limit_for_a_wide_report
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RC
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RN
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: worse than master: the origin check (F7): "`test_memory_is_bounded_by_the_limit_for_a_wide_report` gives PASS at 15a6e0f; at 19731de it gives 'peak grew by 9.7 MB for 19,000 more diffs'". 7b67d34 counts and classifies every difference before limiting output (the brief's Step 3); 15a6e0f stored only the written differences. Was: introduced (by reading).
- effect: other: memory grows with the number of differences on a wide report
- size: L: the verdict and the carry-over rule ("one tag approves at most as many differences as the earlier file tagged", ruling 166) need per-identity counts over every difference; bounding memory means streaming the comparison twice or counting without keeping the rows. A design choice.
- after / same function as: last of the RC atoms (it restructures `compare`, which every other RC atom's tests run through)
- doubt: 2 MB for 19,000 distinct differences is about 105 bytes each, which a per-identity count can exceed by itself. I am not sure the bound is reachable without weakening the one-tag-one-difference rule. Worth an owner decision before anyone builds it; it is not a correctness defect.
- Stays pinned (decision 11): not a correctness defect, and 2 MB for 19,000 distinct differences may be unreachable without weakening the one-tag-one-difference rule.

### RN-01: a bool key part is written as the rows lib renders it (`true`, not `True`)
State: runs. Wave 4, run position 80. Size S. Tests 1.

#### Brief

- module: new-new/recon   source file: new-new/recon/recon.py   where: `compare_rows`, the `parts[k] = tuple(... str(vals[i]) ...)` at lines 461-462
- tests: new-new/recon/tests/test_recon.py :: ReconCoverageTest.test_bool_key_part_is_written_as_the_lib_renders_it   (count: 1)
- now: `AssertionError: 'True' != 'true'`.
- wanted: `recon.join_key(recon.compare_rows([{"c0": True, "c1": "1"}], [], cfg)[0]["_parts"]) == "true"` for `cfg = {"key": ["a"], "columns": [{"name": "a"}, {"name": "v"}]}`. Docstring: "compare_rows builds a key part with str(), so a bool is 'True' where the rows lib renders 'true'". (`rows.rowset_fingerprint.normalise(True)` is `'true'`.)
- constraints: a None part stays `None` (written as a bare `~`), and `""` stays None unless `null_distinct_from_empty`; string parts are unchanged; `_legacy` (the lib text) is unchanged. ReconCoverageTest, OldReconFileTest and ParkedReconGapTest stay green.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RN -k test_bool_key_part_is_written_as_the_lib_renders_it
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RN
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: unsettled: the evidence is a reading of 15a6e0f's code, not a run (`_parts` came with the shared key format, ddb66a1; at 15a6e0f the written key was the lib text `k`, which renders `true`), and the origin check reports no run of this test against 15a6e0f. Settled by running this atom's pinned test against 15a6e0f's recon.py: a pass there makes it `worse than master` (wave 3), a failure `same as master`. Was: introduced (by reading; wave 3).
- effect: other: a direct caller passing bools gets a format 2 key that differs from the lib text (recon's own query path turns values into text first, per the docstring)
- size: S
- after / same function as: none

### RN-02: an old reference-compare file fed to recon never tags a different difference
State: stays-pinned. Wave 2 if released. Size L. Tests 1.

#### Brief

- module: new-new/recon   source file: reports/reference-compare/reference_compare.py (recon's `carry_tags` is reference-compare's, recon.py:93)   where: `carry_tags`, the legacy match on `_legacy` (lines 261-263, 283-288)
- tests: new-new/recon/tests/test_recon.py :: ParkedReconGapTest.test_old_reference_compare_file_never_tags_a_different_difference   (count: 1)
- now: `AssertionError: Lists differ: [('\\|', 'made for \\|'), ('\\~', 'made for \\~'), ('a\\|b', 'made for a\\|b')] != []`.
- wanted: recon run over keys `|`, `~`, `a|b` with an old seven-column file holding only value rows keyed `\|`, `\~`, `a\|b` (reference-compare's plain join of those literal keys): no value row of the output carries a classification.
- constraints: TENSION with the passing OldReconFileTest.test_old_recon_file_carries_each_tag_to_the_same_difference: there recon's own old row `a\|b` must carry to the key `a|b`, and here the identical row text must not. Text alone cannot tell them apart; the only difference the inventory found is that recon's own file also holds its `bucket_hash` rows (checked: that test's file has kinds `bucket_hash` and `value`), while this file holds only value rows. Any rule must keep that test, test_old_null_key_tag_does_not_approve_a_literal_tilde_key and test_old_composite_key_tag_does_not_approve_another_composite green, and must keep RC's suite green (same function).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RN -k test_old_reference_compare_file_never_tags_a_different_difference
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RN
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RC
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f): ruling 339; docstring "Open (pre-existing at 15a6e0f)".
- effect: fail-open
- size: L, and see doubt
- after / same function as: after RC-01 and RC-06; same function as RC-01, RC-03, RC-05, RC-06
- doubt: the fix needs a guess at a file's origin from its other rows, or refusing every ambiguous legacy row (which breaks the passing test above). Ruling 339 chose to document the limit; the docstring says "Such files should be re-classified, not fed across tools". I would ask the owner whether to fix or to keep it documented.
- Stays pinned (decision 11): the reliability ruling (progress.md:339) documented the limit, and text alone cannot tell recon's own old row from reference-compare's without breaking OldReconFileTest. If RC-01 or RC-06 turns this test into an unexpected success, its decorator is removed in that commit and this atom becomes verify only.

### XL-01: `Workbook.value` and `Workbook.formula` resolve `$B$1`-style and lower-case references
State: runs. Wave 2, run position 15. Size S. Tests 8.

#### Brief

- module: xlkit   source file: xlkit/workbook.py   where: `Workbook.value` and `Workbook.formula` (lines 41-45)
- tests: xlkit/tests/test_gaps.py :: WorkbookLookupFormTest.test_value_resolves_a_dollar_marked_reference, .test_value_resolves_a_lower_case_reference, .test_formula_resolves_a_dollar_marked_reference, .test_formula_resolves_a_lower_case_reference, ReferenceFormInLinkTest.test_absolute_link_to_an_uncached_formula_is_uncached, .test_lower_case_link_to_an_uncached_formula_is_uncached, .test_defined_name_target_of_an_uncached_formula_is_uncached, .test_absolute_link_to_a_cached_cell_compares_its_value   (count: 8)
- now: `value("Inputs", "$B$3")` and `value("Inputs", "b3")` return None (want 150); `formula(...)` returns None (want `"A3*$B$1"`); links `Inputs!$B$1`, `Inputs!b1` and the defined name `Rate` (= `Inputs!$B$1`) to the uncached formula read status `match` against `""`; a link `Inputs!$B$2` reads expected None, not 600.
- wanted: `value("Inputs", "$B$3") == 150`, `value("Inputs", "b3") == 150`, `formula("Inputs", "$B$3") == formula("Inputs", "b3") == "A3*$B$1"`; parity status `uncached` and `report.ok` False for links `Inputs!$B$1`, `Inputs!b1` and `wb.defined_names["Rate"]` to the uncached `Inputs!B1`; for `Link("Inputs!$B$2", "x")` with output 600, `results[0].expected == 600` and status `match`.
- constraints: DirectWorkbookKeysTest.test_lower_case_keys_are_compared_as_given must still pass: a hand-built Workbook keyed `b2` is found by `S!b2`. StatusSpellingTest (`'Model'!D2` vs `Model!D2`) stays green; `Report.status` matches the link as written. ReferenceFormInLinkTest.test_absolute_link_covers_its_cell is another atom's pin and stays an expected failure unless this change closes it.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk XL -k test_value_resolves_a_dollar_marked_reference -k test_value_resolves_a_lower_case_reference -k test_formula_resolves_a_dollar_marked_reference -k test_formula_resolves_a_lower_case_reference -k test_absolute_link_to_an_uncached_formula_is_uncached -k test_lower_case_link_to_an_uncached_formula_is_uncached -k test_defined_name_target_of_an_uncached_formula_is_uncached -k test_absolute_link_to_a_cached_cell_compares_its_value
  .superpowers/sdd/2026-12-30-known-defects/bin/chk XL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f): workbook.py is unchanged since 15a6e0f; ruling 268 ("a '$B$1'-style link reference reads blank ... pre-existing on master").
- effect: fail-open (an uncached formula behind an absolute, lower-case or defined-name link "matches" an empty output)
- size: S
- after / same function as: before XL-02; workbook.py also holds XL-10 and XL-13 (in `main`, a different function)
- grouped because: parity's `check` reads both sides only through `workbook.value`/`workbook.formula` with the reference as written, so one lookup change closes all eight; confirmed on a scratch copy (the 8 flip, DirectWorkbookKeysTest stays green).
- Inventory's suggestion (not for the seats): the key as given is tried first and the canonical form (no `$`, upper case) only when it is absent.
- Expected at this atom's head: 8 unexpected successes before the decorators are removed, and `test_absolute_link_covers_its_cell` still an expected failure (scratch copy).

### XL-02: a link written `Inputs!$B$2` covers cell B2 (it is not also listed unmapped)
State: runs. Wave 4, run position 81. Size S. Tests 1.

#### Brief

- module: xlkit   source file: xlkit/parity.py   where: `check`, the `linked` set (line 211) used by `unmapped` (lines 212-218)
- tests: xlkit/tests/test_gaps.py :: ReferenceFormInLinkTest.test_absolute_link_covers_its_cell   (count: 1)
- now: `AssertionError: 1 != 0` (`report.unmapped` is `["Inputs!B2"]`), because `linked` holds `Inputs!$B$2` as written.
- wanted: links `Inputs!$B$2`, `Inputs!B3`, `Inputs!C2` with output `{"b2": 600, "b3": 150, "c2": "x"}` and default cover give `report.unmapped == []` and `report.ok` True.
- constraints: a hand-built book keyed `b2` (DirectWorkbookKeysTest) keeps working: a link covers the key the workbook actually holds. RulingsTest and EvidenceTest in test_parity.py stay green.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk XL -k test_absolute_link_covers_its_cell
  .superpowers/sdd/2026-12-30-known-defects/bin/chk XL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f): `linked` was built the same way.
- effect: refuses-valid (a correctly linked book fails parity)
- size: S
- after / same function as: after XL-01 (without it the `$B$2` link reads None and the report fails anyway); same function as XL-11, XL-12
- Inventory's note: canonicalising the link alone is not enough for a book keyed `b2`.

### XL-03: cells and rows without an `r` attribute are placed by their position
State: runs. Wave 2, run position 16. Size M. Tests 3.

#### Brief

- module: xlkit   source file: xlkit/cells.py   where: `read_cells` (lines 122-166; it iterates every `<c>` with `.iter`, keyed by `c.get("r")`)
- tests: xlkit/tests/test_gaps.py :: CellsWithoutAddressTest.test_uncached_formula_without_r_is_reported_at_its_position, .test_cells_without_r_are_not_stored_under_none, .test_rows_without_r_are_numbered_in_order   (count: 3)
- now: cells without `r` are stored under the key None and overwrite each other: `list(cells)` is 2 long, not 3; `report.uncached` is `[]` (want `["Inputs!B1"]`); for rows without `r`, `report.uncached` is `["Inputs!None"]`.
- wanted: row 1 `<c r="A1"><v>1</v></c>`, `<c><f>A1+1</f></c>`, `<c><v>3</v></c>` reads cells `["A1", "B1", "C1"]` and parity (link `Inputs!A1`) reports `uncached == ["Inputs!B1"]` and not ok; two rows with no `r`, `<c><v>1</v></c>` then `<c><f>A1+1</f></c>`, give `uncached == ["Inputs!A2"]`.
- constraints: MarkupCompatibilityTest (cells inside `mc:AlternateContent` with the same cells in Choice and Fallback) must keep reading `["A1", "B1", "C1"]`: positional numbering must not count the Fallback copies as further columns. Cells that have `r` keep it. Shared formulas (`split_ref(ref)`) need the computed address.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk XL -k CellsWithoutAddressTest
  .superpowers/sdd/2026-12-30-known-defects/bin/chk XL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f): ruling 268 ("cells with no r attribute collide ... pre-existing on master").
- effect: fail-open (an uncached formula disappears and parity passes)
- size: M
- after / same function as: first of the `read_cells` atoms; same function as XL-04, XL-05, XL-06, XL-09
- grouped because: one rule (a cell or row with no address takes the next position after the previous one) closes all three; the class docstring states the one gap.

### XL-04: two cells at one address are a ValueError naming the address
State: runs. Wave 2, run position 17. Size S. Tests 2.

#### Brief

- module: xlkit   source file: xlkit/cells.py   where: `read_cells` (the store at line 165)
- tests: xlkit/tests/test_gaps.py :: SelfInconsistentSheetTest.test_two_cells_at_one_address_are_an_error, .test_a_repeated_row_with_the_same_address_is_an_error   (count: 2)
- now: `AssertionError: ValueError not raised`; the later cell silently replaces the formula.
- wanted: `<c r="B1"><f>A1+1</f></c>` and `<c r="B1"><v>3</v></c>` in one row, or the same two cells in two rows both `r="1"`, raise a ValueError whose message contains `B1`.
- constraints: MarkupCompatibilityTest.test_every_cell_in_the_block_is_read and .test_parity_fails_on_the_uncached_and_unmapped_formulas_inside_it must still pass: Choice and Fallback carry the same addresses (B1, C1) and are alternatives, not duplicates. Empty cells skipped at line 163 (no value, no formula) should not count either, or say why they do.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk XL -k SelfInconsistentSheetTest.test_two_cells_at_one_address_are_an_error -k test_a_repeated_row_with_the_same_address_is_an_error
  .superpowers/sdd/2026-12-30-known-defects/bin/chk XL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f): cells.py differs from 15a6e0f only in the formula/`<v/>` lines.
- effect: fail-open (a formula is erased without notice)
- size: S
- after / same function as: after XL-03; same function as XL-03, XL-05, XL-06, XL-09
- grouped because: both are one address written twice (in one row, or in a repeated row); one duplicate check closes both.

### XL-05: a cell whose address is in another row than its `<row>` is a ValueError naming it
State: runs. Wave 4, run position 82. Size S. Tests 1.

#### Brief

- module: xlkit   source file: xlkit/cells.py   where: `read_cells`
- tests: xlkit/tests/test_gaps.py :: SelfInconsistentSheetTest.test_a_cell_in_the_wrong_row_is_an_error   (count: 1)
- now: `AssertionError: ValueError not raised`.
- wanted: row `r="1"` holding `<c r="A1"><v>1</v></c>` and `<c r="B2"><v>2</v></c>` raises a ValueError whose message contains `B2`.
- constraints: a row with no `r` cannot be checked this way (such a row is numbered by its position); MarkupCompatibilityTest stays green (its cells sit inside the row's AlternateContent).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk XL -k test_a_cell_in_the_wrong_row_is_an_error
  .superpowers/sdd/2026-12-30-known-defects/bin/chk XL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f).
- effect: other: a self-contradicting sheet is read without complaint
- size: S
- after / same function as: after XL-03; same function as XL-03, XL-04, XL-06, XL-09

### XL-06: a shared-formula follower whose master was not read is a ValueError naming the cell
State: runs. Wave 4, run position 83. Size S. Tests 1.

#### Brief

- module: xlkit   source file: xlkit/cells.py   where: `read_cells`, line 136 (`shared_formulas[f.get("si")]`)
- tests: xlkit/tests/test_gaps.py :: MinorsTest.test_shared_formula_follower_without_a_master_is_a_clean_error   (count: 1)
- now: `KeyError: '0'`.
- wanted: reading a sheet whose only cell is `<c r="B1"><f t="shared" si="0"/><v>2</v></c>` raises a ValueError whose message contains `B1`. Docstring: "which the CLIs turn into exit 2".
- constraints: shared formulas with a master read earlier are unchanged (test_cells.py tests).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk XL -k test_shared_formula_follower_without_a_master_is_a_clean_error
  .superpowers/sdd/2026-12-30-known-defects/bin/chk XL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f).
- effect: robustness
- size: S
- after / same function as: same function as XL-03, XL-04, XL-05, XL-09

### XL-07: a missing or malformed workbook.xml or relationships part is a ValueError naming the part
State: runs. Wave 4, run position 85. Size S. Tests 5.

#### Brief

- module: xlkit   source file: xlkit/cells.py   where: `read_sheet_list` (lines 96-119)
- tests: xlkit/tests/test_gaps.py :: BrokenPackageTest.test_workbook_part_missing, .test_workbook_xml_not_well_formed, .test_relationships_part_missing, .test_sheet_relationship_id_without_a_target, .test_relationships_not_well_formed   (count: 5)
- now: `KeyError: "There is no item named 'xl/workbook.xml' in the archive"`, `xml.etree.ElementTree.ParseError: unclosed token: line 1, column 0` (workbook.xml `<workbook`), `KeyError: "There is no item named 'xl/_rels/workbook.xml.rels' ..."`, `KeyError: 'rId2'`, `ParseError` (rels `<Relationships`).
- wanted: for each damaged package `read_workbook` raises ValueError, and `python3 -m xlkit.workbook` on the saved file returns 2 with a non-empty stderr (`assert_clean`). Class docstring: "a ValueError that names the part".
- constraints: the existing ValueError for a localSheetId past the sheet list (lines 114-116) stays. `ParseError` is not a ValueError subclass, so it must be converted, not left to propagate.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk XL -k test_workbook_part_missing -k test_workbook_xml_not_well_formed -k test_relationships_part_missing -k test_sheet_relationship_id_without_a_target -k test_relationships_not_well_formed
  .superpowers/sdd/2026-12-30-known-defects/bin/chk XL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f).
- effect: robustness
- size: S
- after / same function as: after XL-10 (the CLI half of `assert_clean` needs workbook.main to catch ValueError)
- grouped because: all five raise from the first lines of `read_sheet_list` (z.read and ET.fromstring of the two parts, and `targets[...]`), one guarded read of those parts closes them.

### XL-08: a malformed sharedStrings part is a ValueError naming the part
State: runs. Wave 4, run position 86. Size S. Tests 1.

#### Brief

- module: xlkit   source file: xlkit/cells.py   where: `read_shared_strings` (lines 89-93)
- tests: xlkit/tests/test_gaps.py :: BrokenPackageTest.test_shared_strings_not_well_formed   (count: 1)
- now: `xml.etree.ElementTree.ParseError: unclosed token: line 1, column 0`.
- wanted: `xl/sharedStrings.xml` = `<sst` makes `read_workbook` raise ValueError and the workbook CLI return 2 with stderr.
- constraints: a package without sharedStrings still reads (returns `[]`).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk XL -k test_shared_strings_not_well_formed
  .superpowers/sdd/2026-12-30-known-defects/bin/chk XL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f).
- effect: robustness
- size: S
- after / same function as: after XL-10

### XL-09: a shared-string index past the table is a ValueError
State: runs. Wave 4, run position 87. Size S. Tests 1.

#### Brief

- module: xlkit   source file: xlkit/cells.py   where: `read_cells`, line 155 (`shared_strings[int(v.text)]`)
- tests: xlkit/tests/test_gaps.py :: BrokenPackageTest.test_shared_string_index_out_of_range   (count: 1)
- now: `IndexError: list index out of range`.
- wanted: a sharedStrings table with one entry and the default sheet's string cells that point past it make `read_workbook` raise ValueError and the workbook CLI return 2 with stderr.
- constraints: a non-numeric index (`int(v.text)` ValueError) already is a ValueError; keep it one. Negative indexes should not wrap round to the end of the list.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk XL -k test_shared_string_index_out_of_range
  .superpowers/sdd/2026-12-30-known-defects/bin/chk XL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f).
- effect: robustness
- size: S
- after / same function as: after XL-10; same function as XL-03, XL-04, XL-05, XL-06

### XL-10: the workbook CLI exits 2 (not a traceback, exit 1) on a ValueError from the reader
State: runs. Wave 4, run position 84. Size S. Tests 1.

#### Brief

- module: xlkit   source file: xlkit/workbook.py   where: `main`, the `try` around `read_workbook` (lines 80-87)
- tests: xlkit/tests/test_gaps.py :: WorkbookCliExitCodeTest.test_a_value_error_from_the_reader_exits_2   (count: 1)
- now: `ValueError: defined name 'Rate' has localSheetId 9, but the workbook has 2 sheets` escapes main (exit 1 in a shell).
- wanted: `python3 -m xlkit.workbook <book with localSheetId="9">` returns 2 with a non-empty stderr. Class docstring: exit 1 is "the code the parity CLI reserves for 'checked and failed'".
- constraints: the other four WorkbookCliExitCodeTest tests (0 for a readable book; 2 with "not found", "not an .xlsx", "no sheet named") must still pass. The parity CLI already maps ValueError to 2 (parity.py:251).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk XL -k test_a_value_error_from_the_reader_exits_2
  .superpowers/sdd/2026-12-30-known-defects/bin/chk XL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f).
- effect: robustness
- size: S
- after / same function as: before XL-07, XL-08, XL-09; same function as XL-13

### XL-11: a one-shot iterator passed as `cover` is still scanned
State: held-question (question 14). Wave 2 if released. Size S. Tests 1.

#### Brief

- module: xlkit   source file: xlkit/parity.py   where: `check`: `cover` is iterated at line 194 (unknown-sheet check) and again at 214 and 221
- tests: xlkit/tests/test_parity.py :: EvidenceTest.test_one_shot_cover_iterator_still_scans   (count: 1)
- now: `AssertionError: True is not false` (report.ok): the sheet check spends the iterator, so nothing is scanned.
- wanted: `check(book(None), {"a": 1}, [Link("Sheet1!A1", "a")], cover=iter(["Sheet1"]))` gives `report.ok` False and `report.uncached == ["Sheet1!B2"]`.
- constraints: EvidenceTest.test_a_sheet_named_twice_in_cover_is_scanned_twice_as_at_the_base must still pass: a sheet named twice in `cover` is scanned twice, in order (audit d844713 removed a dedupe; it stays removed).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk XL -k test_one_shot_cover_iterator_still_scans
  .superpowers/sdd/2026-12-30-known-defects/bin/chk XL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f): docstring "the same as at the base ... audit d844713 removed the defensive copy that closed it".
- effect: fail-open (an in-process caller passing a generator gets a pass with nothing scanned; the CLI passes a list)
- size: S
- after / same function as: same function as XL-02, XL-12
- Inventory's suggestion: read the iterable once, keep duplicates and order.
- Question 14 (verify-plan-v2.md, defect 3): its input is an in-process object (a generator from an in-process caller; the CLI passes a list), which the trust boundary lists as trusted, the same reason that keeps AL-S-09 and AL-S-12 pinned. Out of the run order until Malik answers. If released: wave 2 by its labels, at the end of the wave before DOC-W2, as an owner-ruled exception to the trusted-input rule.

### XL-12: an unlinked, uncached data-table cell on a covered sheet is reported uncached (owner decision 2026-12-30)
State: runs. Wave 2, run position 18. Size S. Tests 1.

#### Brief

- module: xlkit   source file: xlkit/parity.py   where: `check`, the `uncached` list filter at line 223 (`if c["formula"] and c["value"] is None`, which skips the empty formula `""` that cells.py gives an uncached data-table cell)
- tests: xlkit/tests/test_parity.py :: ReaderCacheTest.test_unlinked_uncached_data_table_master_is_reported_as_uncached   (count: 1)
- now: `AssertionError: True is not false` (report.ok): `B2` (`<f t="dataTable" ref="B2:B3" r1="D1"/>`, no `<v>`) is read with formula `""` and skipped.
- wanted: the three-row sheet of the test with link `Inputs!B1` (default cover, Inputs) gives `report.ok` False, `report.uncached == ["Inputs!B2"]`, and `"uncached\tInputs!B2\n"` in `report.to_text()`. The owner ruled on 2026-12-30 that this behaviour is wanted.
- constraints: by the owner's decision (Malik, 2026-12-30) two passing tests pin the opposite and are changed in this atom's commit: (1) xlkit/tests/test_parity.py :: ReaderCacheTest.test_unlinked_uncached_data_table_cell_on_a_covered_sheet_passes_as_at_the_base is inverted (one-cell table `B1`, link `Inputs!A1`: wanted `uncached == ["Inputs!B1"]`, not ok) or deleted; (2) xlkit/tests/test_parity.py :: ReaderCacheTest.test_empty_formula_element_without_cache_is_uncached, its last line `self.assertNotIn("Inputs!G1", report.uncached)  # unlinked: not listed, as at the base`, becomes `assertIn` (the default cover is Inputs, so G1 is now listed). Must still pass: ReaderCacheTest.test_cached_data_table_cell_is_a_plain_value_as_at_the_base (a cached data-table cell reads as a value), MinorsTest.test_data_table_cell_is_not_dumped_as_a_bare_equals_sign, RulingsTest ("the summary counts distinct uncached cells including linked ones outside cover", reliability progress.md:192). The comment at parity.py:223 is updated. cells.py is not changed; its comment at lines 140-142 is DOC-W2's.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk XL -k test_unlinked_uncached_data_table_master_is_reported_as_uncached
  .superpowers/sdd/2026-12-30-known-defects/bin/chk XL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master: the origin check (F3): "`ReaderCacheTest.test_unlinked_uncached_data_table_master_is_reported_as_uncached`, from 19731de, on 15a6e0f xlkit gives `FAIL AssertionError: True is not false` (report.ok is True). That is the same result as at 19731de." pin-report Task 3 F1 classes it FIX_REGRESSION ("held at d844713"): the run fixed it and its audit round undid the fix (the skip came from 24c0878, audit d844713 fix round 1); that class says nothing about master. Was: introduced (wave 1).
- effect: fail-open (a book with a never-calculated data table passes)
- size: S
- after / same function as: same function as XL-02, XL-11
- On a scratch copy the one-line filter change fails exactly the two named passing tests and nothing else (inventory; facts review reproduced it).
- The two inversions are owner-ruled: they go in the fix commit and are reverted with it.

### XL-13: the workbook dump does not print an uncached data-table cell as a bare `=`
State: runs. Wave 3, run position 45. Size S. Tests 1.

#### Brief

- module: xlkit   source file: xlkit/workbook.py   where: `main`, line 101 (`"=" + cell["formula"]` for formula `""`)
- tests: xlkit/tests/test_gaps.py :: MinorsTest.test_uncached_data_table_cell_is_not_dumped_as_a_bare_equals_sign   (count: 1)
- now: `AssertionError: True is not false`: the line for `Inputs!G1` is `Inputs!G1\t=\t`.
- wanted: for `<c r="G1"><f t="dataTable" ref="G1"/></c>` (no `<v>`), the dump's `Inputs!G1` line, if printed, does not have `=` alone as its second field. Docstring: "A user wants the formula column to say something other than a lone '='". What it says instead (blank, or a marker such as a data-table note) is the implementer's choice; say which.
- constraints: `--json` output (`to_dict`) is not part of this; keep the cell there with formula `""` unless you say otherwise. MinorsTest.test_data_table_cell_is_not_dumped_as_a_bare_equals_sign (cached cell) and test_cli.py tests stay green. cells.py is not changed: parity relies on the empty formula (ReaderCacheTest).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk XL -k test_uncached_data_table_cell_is_not_dumped_as_a_bare_equals_sign
  .superpowers/sdd/2026-12-30-known-defects/bin/chk XL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: worse than master: the origin check (F7): the dump of a bare `=` "gives PASS at 15a6e0f, which confirms it". Docstring: "The base dropped the cell" (cells.py kept it from ad452ce on, for parity). Was: introduced (by the docstring).
- effect: other: misleading dump text
- size: S
- after / same function as: same function as XL-10

### DP-01: `--who "ops "` is still the deployer: `ops` cannot approve
State: runs. Wave 2, run position 20. Size S. Tests 1.

#### Brief

- module: new-new/deploy-promote   source file: new-new/deploy-promote/deploy_promote.py   where: `evaluate`, lines 229-231 (`committer` is stripped, `who` is not)
- tests: new-new/deploy-promote/tests/test_deploy_promote.py :: FixRound1Test.test_f1_whitespace_deployer_is_still_the_deployer   (count: 1)
- now: `AssertionError: True is not false`: approvers `["ops"]`, who `"ops "`, approvals gate passes.
- wanted: `evaluate({"envs": [{"name": "prod", "approvals_required": 1}], ...}, GOOD, "prod", ["ops"], "ops ", "")` gives the `approvals` gate False.
- constraints: names compare exactly after stripping, no case folding (audit 950fef4 "exact name comparison"): CoverageTest.test_gate_notes_name_the_deployer_and_the_committer (`Ops` approving for `ops` is counted, no "not counted" note), the `test_pin_*` distinct-identity tests, FixRound1Test.test_f1_whitespace_committer_is_still_the_committer, RecheckT11Test.test_f3_bom_only_identity_cannot_approve_itself.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DP -k test_f1_whitespace_deployer_is_still_the_deployer
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 1/2 DP
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f): docstring "Open, the same at 15a6e0f"; 15a6e0f subtracted the raw `{who}` (its line 225).
- effect: fail-open (the deployer approves their own deploy)
- size: S
- after / same function as: before DP-05; same function as DP-05

### DP-02: the evidence record stores who and committer stripped
State: runs. Wave 4, run position 88. Size S. Tests 1.

#### Brief

- module: new-new/deploy-promote   source file: new-new/deploy-promote/deploy_promote.py   where: `evidence_record`, lines 431-432 (`"who": args.who`, `"committer": args.committer or ""`)
- tests: new-new/deploy-promote/tests/test_deploy_promote.py :: CoverageTest.test_gap_evidence_record_who_and_committer_are_stripped   (count: 1)
- now: `AssertionError: Tuples differ: (' ops ', ' dev-1 ') != ('ops', 'dev-1')`.
- wanted: `evidence_record(...)` for `--who " ops " --committer " dev-1 "` has `(rec["who"], rec["committer"]) == ("ops", "dev-1")`. Docstring: "the ruling says the ledger and evidence keep the name 'as given (stripped)'".
- constraints: CoverageTest.test_pin_evidence_record_carries_approver_names_as_given (approver names as given, duplicates kept) must still pass. `hook_evidence`'s `_is_this_record` compares `who` between the record sent and the line read back; both come from this record, so they stay consistent; run RecheckT11Test and the hook tests. The deploy ledger's `entry(... args.who ...)` (cmd_apply line 514) is not covered by the test; say whether it changes too.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DP -k test_gap_evidence_record_who_and_committer_are_stripped
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 1/2 DP
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f): evidence_record is unchanged there.
- effect: other: the record's who/committer differ by spacing from the stripped approver names, so a later separation-of-duties reader comparing them can miss a match
- size: S
- after / same function as: none

### DP-03: a concurrent promote's identical record does not count as ours
State: stays-pinned. Wave 2 if released. Size L. Tests 1.

#### Brief

- module: new-new/deploy-promote   source file: new-new/deploy-promote/deploy_promote.py   where: `hook_evidence` (lines 363-395) and `_is_this_record` (349-360)
- tests: new-new/deploy-promote/tests/test_deploy_promote.py :: CoverageTest.test_gap_another_promotes_identical_record_is_not_ours   (count: 1)
- now: `AssertionError: True is not false`: the stub appends another promote's record with the same who, env, deployed_at, result, commit, change_ref and digest; it matches.
- wanted: `hook_evidence({"_evidence": ...}, dict(record, trigger="manual"))` returns False when the line the hook appended is another promote's record identical in every matched field.
- constraints: the docstring says "deploy-evidence has no field for" a run id. That is not true at HEAD: new-new/deploy-evidence/deploy_evidence.py:65-67 lists `run_ref` in RECORD_FIELDS (unknown fields are refused at line 208-210), and packets show it as "Run:" (line 406). Using `run_ref` for a promote-made nonce changes what packets show; a CI run reference may be what users expect there. Must still pass: FixRound1Test.test_f2_exit_0_without_a_record_is_incomplete, test_f3_oserror_in_evidence_step_is_incomplete_not_a_crash, RecheckT11Test (its unterminated-ledger and rotated-ledger tests).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DP -k test_gap_another_promotes_identical_record_is_not_ours
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 1/2 DP
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (relabelled from branch, by the rule in "What is in and what is out"): 15a6e0f's hook printed "evidence: recorded" on exit 0 without reading anything back, so another promote's record counted as ours there too. The read-back match that shows the gap came with 5c9fd4e/538277c.
- effect: fail-open (certifies "recorded" for a deploy with no record)
- size: L: needs something unique per run in the record and a matching rule. The test calls `hook_evidence` with a record built by the test, so the unique value has to be added inside `hook_evidence` (or the test changed).
- after / same function as: after DP-07 and DP-08; same function as DP-07, DP-08
- doubt: a design choice with a user-visible field in another module's packets; owner input wanted. It is the narrowest race of the group (same digest, env, deployer and second, and our own hook writing nothing).
- Stays pinned (decision 11): the narrowest race of the group, and a fix adds a field that another module's packets show.

### DP-04: `ledger` and `evidence_ledger` naming one file is a config error
State: runs. Wave 4, run position 89. Size S. Tests 1.

#### Brief

- module: new-new/deploy-promote   source file: new-new/deploy-promote/deploy_promote.py   where: `load_config`, after `_ledger` and `_evidence` are set (lines 137-140)
- tests: new-new/deploy-promote/tests/test_deploy_promote.py :: CoverageTest.test_gap_both_ledgers_configured_to_one_file_is_refused   (count: 1)
- now: `AssertionError: ConfigError not raised`.
- wanted: a config with `"ledger": "both.jsonl", "evidence_ledger": "both.jsonl"` makes `load_config` raise `ConfigError`. Docstring: the shared file "interleave[s] deploy rows into the hash-chained evidence ledger and break[s] `deploy-evidence verify`".
- constraints: two names that resolve to one file under the config's `base` are one file; the defaults (`ledger.jsonl`, `evidence.jsonl`) differ and every existing config test still loads (promote.example.json, AuditT11Test).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DP -k test_gap_both_ledgers_configured_to_one_file_is_refused
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 1/2 DP
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f): `_evidence` was set the same way (its line 135) with no comparison.
- effect: other: accepts a config that corrupts the evidence chain
- size: S
- after / same function as: none

### DP-05: the gate note names both the deployer and the committer when they approve with trailing spaces
State: runs. Wave 3, run position 47. Size S. Tests 1.

#### Brief

- module: new-new/deploy-promote   source file: new-new/deploy-promote/deploy_promote.py   where: `evaluate`, the note at lines 231-233 (`who in approvers` and the committer test read unstripped approver names for the note, while `distinct` strips them)
- tests: new-new/deploy-promote/tests/test_deploy_promote.py :: CoverageTest.test_gate_note_names_both_a_deployer_and_a_committer_given_with_spaces   (count: 1)
- now: `AssertionError: 'ops' not found in '0 of 1 required (committer dev-1 not counted): none'`.
- wanted: approvers `["ops ", "dev-1 "]`, who `ops`, committer `dev-1`, need 1: the gate refuses and its detail contains both `ops` and `dev-1`. Docstring: "its note names both excluded names, as it does when each is given alone".
- constraints: CoverageTest.test_gate_notes_name_the_deployer_and_the_committer must still pass (one person in both roles is named once, `Ops` is not `ops`).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DP -k test_gate_note_names_both_a_deployer_and_a_committer_given_with_spaces
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 1/2 DP
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: not on master: the origin check (F10): "at 15a6e0f, `evaluate()` has no committer parameter and the same approvers make the gate pass outright. The narrow defect, the note omitting the deployer, exists only on the branch." pin-report Task 11 F3 classes it FIX_REGRESSION ("held at d844713"), which says nothing about master. Was: introduced.
- effect: other: the refusal is right, the note hides one reason
- size: S
- after / same function as: after DP-01; same function as DP-01

### DP-06: a full-width or small commercial at (U+FF20, U+FE6B) before a time is read as the "@" separator
State: runs. Wave 2, run position 21. Size S. Tests 1.

#### Brief

- module: new-new/deploy-promote   source file: new-new/deploy-promote/deploy_promote.py   where: `parse_approval` (lines 398-415), the `item.rpartition("@")` at 403
- tests: new-new/deploy-promote/tests/test_deploy_promote.py :: SuffixSpellingTest.test_gap_fullwidth_or_small_commercial_at_separator   (count: 1)
- now: `AssertionError: False is not true : '＠'`: the whole string is a name, distinct from `dev-1`, so the committer's approval counts and the deploy runs.
- wanted: `--approved-by "dev-1＠2026-12-28T12:00:00Z"` and `"dev-1﹫2026-12-28T12:00:00Z"`, with committer `dev-1`, end in exit 1 or 2 (or a ConfigError) with nothing deployed and nothing appended to the ledger.
- constraints: names are compared exactly (audit 950fef4, "exact name comparison"); the returned name and that comparison do not change: the `test_pin_*` tests in CoverageTest (Kelvin sign, sharp s, final sigma, ZWJ, Cyrillic) and SuffixSpellingTest's pins (`bob@z.t` is a name; lowercase `t`/`z` and week dates stay names; trailing newline/tab, comma fraction and NUL as pinned; the 3.9 behaviour of test_gap_py39_comma_fraction_and_trailing_nul) must still pass. The gate's documented bound stays (reliability progress.md:314): "names are caller-asserted, the gate stops one asserted identity from counting twice under the spellings its normalization covers, and it does not verify identity".
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DP -k test_gap_fullwidth_or_small_commercial_at_separator
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 1/2 DP
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f): the same `rpartition("@")`.
- effect: fail-open (the committer is counted as an approver)
- size: S
- after / same function as: none
- The parking ruling (progress.md:314) named a fix: "a fix would normalize the whole argument before splitting".

### DP-07: an evidence ledger whose last line was unterminated is not certified as recorded
State: runs. Wave 2, run position 19. Size S. Tests 1.

#### Brief

- module: new-new/deploy-promote   source file: new-new/deploy-promote/deploy_promote.py   where: `hook_evidence`, the read-back (`before` at line 371, `added` at 386)
- tests: new-new/deploy-promote/tests/test_deploy_promote.py :: RecheckT11Test.test_f2_unterminated_ledger_is_not_certified_as_recorded   (count: 1; runs deploy_promote.py and deploy-evidence as subprocesses)
- now: `AssertionError: 1 != 0 : certified an unreadable ledger`: promote exits 0 with `evidence: recorded`, and `deploy_evidence.py verify` then fails on the ledger.
- wanted: with the evidence ledger holding the golden ledger's first line without its newline, `deploy_promote.py apply ... --apply` either exits 0 and the ledger still verifies, or exits 3 with `evidence: incomplete` on stdout.
- constraints: new-new/deploy-evidence is not changed (one source file). FixRound1Test.test_f2_exit_0_without_a_record_is_incomplete and the hook tests stay green.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DP -k test_f2_unterminated_ledger_is_not_certified_as_recorded
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 1/2 DP
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master: the origin check (F2) ran this test against 15a6e0f's deploy-promote and deploy-evidence: "It fails the same way it does at 19731de: `FAIL AssertionError: 1 != 0 : certified an unreadable ledger`. The test runs end to end through subprocess". 15a6e0f's hook printed "evidence: recorded" without reading anything back. pin-report Task 11 F1 classes it NEW_CODE (the read-back is new), but the pinned test runs at 15a6e0f. Docstring "Pre-existing (deploy-evidence appends after an unterminated last line)". (Version 2 already had it as master, by a reading; this is the run.)
- effect: fail-open (certifies a ledger the verifier rejects)
- size: S (promote side: certify only when the appended record starts on its own line)
- after / same function as: before DP-08 and DP-03; same function as DP-03, DP-08
- Inventory's suggestion: promote side, certify only when the appended record starts on its own line. A fix in deploy-evidence (terminate the last line before appending) would give the exit 0 branch, but it is another module and another atom.

### DP-08: a ledger rotated while the record is written still counts as recorded
State: runs. Wave 3, run position 46. Size M. Tests 1.

#### Brief

- module: new-new/deploy-promote   source file: new-new/deploy-promote/deploy_promote.py   where: `hook_evidence`, the read-back (`before = len(...)` at 371 is the old file's length; `added = ...[before:]` at 386 reads past the end of the new file)
- tests: new-new/deploy-promote/tests/test_deploy_promote.py :: RecheckT11Test.test_a_ledger_rotated_while_the_record_is_written_still_counts_as_recorded   (count: 1; subprocesses and libs/holder-lock)
- now: `AssertionError: 3 != 0`, stdout ends `evidence: incomplete`, although the new ledger holds the row and verifies.
- wanted: when the evidence ledger is renamed away while deploy-evidence waits for its lock and the record is written to a new file at the same path, promote exits 0 (the test also checks the new ledger verifies and its row has digest `b` * 64).
- constraints: must still return False when the script exits 0 and nothing of ours was appended (test_f2_exit_0_without_a_record_is_incomplete), and must not accept a record that was already in the file before the hook ran; an evidence ledger whose last line was unterminated is still not certified (RecheckT11Test.test_f2_unterminated_ledger_is_not_certified_as_recorded, which passes from run position 19). The test needs `libs/holder-lock` and `new-new/change-window/change-window.example.json` (present at HEAD).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DP -k test_a_ledger_rotated_while_the_record_is_written_still_counts_as_recorded
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 1/2 DP
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: worse than master: the origin check (F2): "The rotated-ledger test passes at 15a6e0f, so that label is right." pin-report Task 11 F2 (REGRESSION). Was: introduced.
- effect: refuses-valid (a recorded release exits 3)
- size: M
- after / same function as: after DP-07; before DP-03; same function as DP-03, DP-07

### CI-01: an explicit `--config` that does not exist is refused even with `--preset`
State: runs. Wave 2, run position 22. Size S. Tests 1.

#### Brief

- module: new-new/ci-entrypoint   source file: new-new/ci-entrypoint/ci.py   where: `load_config` (lines 187-198): a path that is not a file falls to the preset-only branch when a preset is given
- tests: new-new/ci-entrypoint/tests/test_ci_gaps.py :: GapTests.test_an_explicit_config_that_does_not_exist_is_refused_even_with_a_preset   (count: 1)
- now: `AssertionError: 0 != 2`: `--preset python --config <missing> --list` lists the preset.
- wanted: `ci.main(["--preset", "python", "--config", "<missing>", "--list"])` returns 2. Docstring: "a user who named a config wants exit 2".
- constraints: `--preset` with no `--config` and no ./ci.json still runs the preset (GapTests.test_f3_empty_reports_dir_falls_back, the case-insensitive preset tests); `--config ""` still falls back as at 15a6e0f (CiTests.test_supplied_empty_arguments_fall_back_as_before, AuditT12Tests rows 32-34). Only an explicit, non-empty path that is not a file is refused. `main` passes `"ci.json"` only when it exists, so the default is unaffected.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk CI -k test_an_explicit_config_that_does_not_exist_is_refused_even_with_a_preset
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 1/1 CI
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f): load_config is identical there (its lines 163-175).
- effect: fail-open (relabelled from other): a mistyped `--config` is ignored, the preset alone runs and can exit 0, so CI passes on a config nobody named.
- size: S
- after / same function as: none

### CI-02: no JSON document makes ci.py raise (seeded fuzz)
State: runs. Wave 4, run position 93. Size L. Tests 1.

#### Brief

- module: new-new/ci-entrypoint   source file: new-new/ci-entrypoint/ci.py   where: every function the fuzz's documents reach; at the base the first raise the fuzz meets at HEAD is `AttributeError: 'dict' object has no attribute 'replace'` (a non-string where `subst` expects text)
- tests: new-new/ci-entrypoint/tests/test_ci_gaps.py :: GapTests.test_seeded_fuzz_never_raises   (count: 1)
- now: fails at the first raising document: `AttributeError: 'dict' object has no attribute 'replace'`.
- wanted: 300 seeded mutations (Random(12)) through `--list`, `--stage test:unit --dry-run` and `--event pull_request --dry-run` return 0 or 2 and never raise; 60 gentle ones through a real `--stage test:unit --quiet` and `--stage doctor` return 0, 1 or 2 and never raise.
- constraints: every shape 15a6e0f ran still runs ("shapes that ran at 15a6e0f are accepted and normalized at validation", reliability progress.md:259): AuditT12Tests.test_top_level_values_the_base_accepted_validate_again (e.g. `events=[]`, `env={"A": None}`, `env_allowlist="PATH"` or `{"CI": "x"}`, `default_timeout=-1/True/0` all accepted), test_stage_values_the_base_accepted_validate_again (`timeout="0"`, `"-5"`, `0`, `True`; `cwd="  "`, `""`; env shapes), test_falsy_os_and_empty_override_validate_again, CiTests.test_shapes_that_ran_before_still_run, test_malformed_config_that_was_refused_before_exits_2, test_nul_in_a_path_argv_or_env_string_is_not_a_traceback. No error message may print an env value (the reliability run parked that leak as a defect, progress.md:367: "a malformed config can print an env value to a CI log"): GapTests.test_no_invalid_env_value_of_any_kind_is_printed, test_a_bad_env_key_shaped_like_name_equals_value_prints_no_value, test_f1_env_allowlist_mapping_and_env_key_print_no_value, and the `marker` tests.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk CI -k test_seeded_fuzz_never_raises
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 1/1 CI
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f): docstring "Open gap, the same at 15a6e0f ... the tracebacks are the base's".
- effect: robustness
- size: L (the remaining classes are not known until CI-07 is in; may need more than one function)
- after / same function as: after CI-07 and CI-03 (they close most of what the fuzz hits); touches the same functions
- Runs after CI-07 and CI-03, which close most of what the fuzz hits; the remaining classes are not known until they are in. If CI-07 or CI-03 is reverted, this atom is held.

### CI-03: a deeply nested unused value with a preset does not stop the empty-stage check
State: runs. Wave 4, run position 92. Size S. Tests 1.

#### Brief

- module: new-new/ci-entrypoint   source file: new-new/ci-entrypoint/ci.py   where: `merge` (lines 104-122): `copy.deepcopy(v)` of every top-level value (line 122)
- tests: new-new/ci-entrypoint/tests/test_ci_gaps.py :: GapTests.test_deep_unused_value_with_a_preset_still_reaches_the_empty_stage_check   (count: 1)
- now: `RecursionError: maximum recursion depth exceeded` escapes main (the test's `self.fail` reports it).
- wanted: a config with `preset: python`, stage `test` emptied on this host and a top-level `metadata` nested 600 deep: `--stage test --dry-run` returns 2 and stderr contains `stage 'test' has no steps on <host>`.
- constraints: a preset must not be mutated through the result (the base preset dict is deep-copied at line 105 for that); preset stage replacement and removal (`"stage": null`) unchanged (CiTests.test_preset_override_and_removal). read_json already maps a RecursionError while parsing to a ConfigError.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk CI -k test_deep_unused_value_with_a_preset_still_reaches_the_empty_stage_check
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 1/1 CI
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f): merge is identical there; the empty-stage check it must reach is new (b9e6eca).
- effect: robustness
- size: S
- after / same function as: same function as CI-07 (its merge cases)

### CI-04: `"needs": null` in this host's override of an unselected stage is no needs
State: runs. Wave 3, run position 48. Size S. Tests 1.

#### Brief

- module: new-new/ci-entrypoint   source file: new-new/ci-entrypoint/ci.py   where: `validate`, lines 165-169 (`for dep in d.get("needs", [])` iterates None)
- tests: new-new/ci-entrypoint/tests/test_ci_gaps.py :: AuditT12Tests.test_a_null_needs_on_an_unselected_stage_of_this_host_validates   (count: 1)
- now: `TypeError: 'NoneType' object is not iterable` from validate.
- wanted: stages `test` and `deploy`, deploy's override for this host `{"needs": None}`: `ci.validate(cfg)` passes and `ci.resolve_order(cfg, ["test"], True) == ["test"]`. Docstring: "`needs: null` is no needs (as it is for another OS above)".
- constraints: AuditT12Tests.test_another_os_override_needs_are_not_checked_as_before (another OS's null or unknown needs validate and run). If deploy itself is selected on this host, `resolve_order`'s `deps` would hand `iter(None)` to the planner; not tested, but null must mean no needs there too or the same crash moves. CiTests.test_malformed_values_are_config_errors_not_crashes (`needs: "x"` on this host's override is a ConfigError naming 'test') must still pass.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk CI -k test_a_null_needs_on_an_unselected_stage_of_this_host_validates
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 1/1 CI
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: worse than master: the origin check (A4) lists Task 12's two items among the "introduced" labels that hold (the test passes against 15a6e0f's code). pin-report Task 12 F1 (REGRESSION). Was: introduced.
- effect: refuses-valid (a crash on a config 15a6e0f ran)
- size: S
- after / same function as: same function as CI-05 (validate) and, for the planner half, CI-06 (resolve_order)

### CI-05: with --no-deps, an unknown stage in this host's override needs does not stop the run
State: runs. Wave 3, run position 49. Size M. Tests 1.

#### Brief

- module: new-new/ci-entrypoint   source file: new-new/ci-entrypoint/ci.py   where: `validate`, lines 165-169 (this host's override needs must name stages); the check would move to the planner (`resolve_order` with `with_deps`)
- tests: new-new/ci-entrypoint/tests/test_ci_gaps.py :: AuditT12Tests.test_an_unresolved_os_dependency_does_not_stop_a_run_without_deps   (count: 1)
- now: `ci.ConfigError: stage 'test' needs unknown stage 'setup:local'` from validate.
- wanted: stage `test` whose override for this host has `needs: ["setup:local"]` (no such stage): `ci.validate(cfg)` passes and `ci.resolve_order(cfg, ["test"], with_deps=False) == ["test"]`.
- constraints: Ruling (Malik, 2026-12-30): with `--no-deps`, an unknown stage in this host's override `needs` is accepted. Two passing tests pin the refusal through `ci.validate` and are rewritten in this atom's fix commit (owner-ruled inversions: they are reverted with the fix): (1) new-new/ci-entrypoint/tests/test_ci_gaps.py :: AuditT12Tests.test_another_os_override_needs_are_not_checked_as_before, last block (`ci.validate({"stages": {"test": {"steps": ok, "os": {ci.os_key(): {"needs": ["nope"]}}}}})` must raise, "this host's override still must name a stage"); (2) new-new/ci-entrypoint/tests/test_ci.py :: CiTests.test_malformed_values_are_config_errors_not_crashes, the case `{"test": {"steps": good, "os": {host: {"needs": ["nope"]}}}}` (raises naming 'test'). Each is rewritten so the shape passes `ci.validate` and is still refused, as a config error naming the stage, when dependencies are followed; nothing else in either test changes. `tests/test_ci.py` is a named second test file for this atom (Global Constraints, "One atom, one source file"). With deps followed, an unknown stage must still be exit 2 (CiTests.test_config_errors_exit_2 has the base-needs case `{"lint": {"needs": ["nope"]}}`, which is not affected).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk CI -k test_an_unresolved_os_dependency_does_not_stop_a_run_without_deps
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 1/1 CI
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: worse than master: the origin check (A4) lists Task 12's two items among the "introduced" labels that hold (the test passes against 15a6e0f's code). pin-report Task 12 F2 (REGRESSION; 15a6e0f did not check override needs). Was: introduced.
- effect: refuses-valid
- size: M
- after / same function as: after CI-04; same function as CI-04 (validate), and CI-06 if the check moves into resolve_order
- Ruled (Malik, 2026-12-30, answer 5: "ACCEPT it under --no-deps. The atom runs; the two passing tests that pin the refusal are rewritten in its commit."). The count check also covers `tests/test_ci.py`: no change in its expected failures.

### CI-06: a cycle only this host's override makes names the OS in the error (owner decision 2026-12-30)
State: runs. Wave 4, run position 90. Size S. Tests 1.

#### Brief

- module: new-new/ci-entrypoint   source file: new-new/ci-entrypoint/ci.py   where: `resolve_order`, the cycle message at line 228 (the planner knows `osname`; `validate` calls it with `osname=None` for the base needs)
- tests: new-new/ci-entrypoint/tests/test_ci_gaps.py :: AuditT12Tests.test_an_os_only_cycle_names_the_os_in_the_error   (count: 1)
- now: `AssertionError: 'darwin' not found in 'ci: config error: dependency cycle: test -> build -> test\n'`.
- wanted: stages `test` (override for this host `needs: ["build"]`) and `build` (`needs: ["test"]`): `--stage test --dry-run` returns 2 and stderr contains `test` and the host name (`ci.os_key()`). The owner ruled on 2026-12-30 that this is wanted.
- constraints: by the owner's decision the passing test that pins the opposite is updated in this atom: new-new/ci-entrypoint/tests/test_ci_gaps.py :: GapTests.test_cycle_message_names_the_chain, its second loop (`self.assertEqual(str(cm.exception), "dependency cycle: build -> test -> build")` for `resolve_order(cfg, ["build"], with_deps=True, osname=osname)`), must expect the new message naming `osname`. Its first loop stays as it is: a base cycle found by `validate` keeps the 15a6e0f message exactly, `"dependency cycle: test -> build -> test"`, with no OS. Also stay green: CiTests.test_cycle_is_found_on_every_host (asserts the prefix `"dependency cycle: "`), AuditT12Tests.test_a_cycle_only_another_os_makes_validates_again, CiTests.test_deep_os_dependency_chain_exits_2_not_recursion_error.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk CI -k test_an_os_only_cycle_names_the_os_in_the_error -k test_cycle_message_names_the_chain
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 1/1 CI
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f): pin-report Task 12 F3 SAME_AT_BASE.
- effect: robustness (the message does not say which override to fix)
- size: S
- after / same function as: same function as CI-04 (planner half) and possibly CI-05

### CI-07: malformed config values give a config error (exit 2), not a traceback
State: runs. Wave 4, run position 91. Size L. Tests 1.

#### Brief

- module: new-new/ci-entrypoint   source file: new-new/ci-entrypoint/ci.py   where: six functions, by where each case raises at HEAD (found by running the 16 cases): `merge` lines 109-119 (cases 11-15: stages as a list, events/env/env_allowlist of the wrong type, nulls); `validate` line 168 (events as a list); `build_env` lines 251 and 260 (env as a list or string, env_allowlist `[1]`); `subst` line 244 (cwd 5); `main` line 551 (reports_dir 5); `execute` lines 433-436 (timeout or default_timeout `"x"`, `"nan"`, `"inf"`, infinity)
- tests: new-new/ci-entrypoint/tests/test_ci_gaps.py :: AuditT12Tests.test_malformed_config_still_raises_where_15a6e0f_raised   (count: 1)
- now: all 16 documents raise (`AssertionError: Lists differ: [...] != []`, 16 entries): AttributeError, TypeError, ValueError or OverflowError from the functions above.
- wanted: each of the 16 documents, run as `--config <it> --stage test --dry-run`, returns from `main` without raising (the test collects raises and wants none; the docstring says "Wanted: exit 2 for each").
- constraints: every shape 15a6e0f ran still runs ("shapes that ran at 15a6e0f are accepted and normalized at validation", reliability progress.md:259): AuditT12Tests.test_top_level_values_the_base_accepted_validate_again (e.g. `events=[]`, `env={"A": None}`, `env_allowlist="PATH"` or `{"CI": "x"}`, `default_timeout=-1/True/0` all accepted), test_stage_values_the_base_accepted_validate_again (`timeout="0"`, `"-5"`, `0`, `True`; `cwd="  "`, `""`; env shapes), test_falsy_os_and_empty_override_validate_again, CiTests.test_shapes_that_ran_before_still_run, test_malformed_config_that_was_refused_before_exits_2, test_nul_in_a_path_argv_or_env_string_is_not_a_traceback. No error message may print an env value (the reliability run parked that leak as a defect, progress.md:367: "a malformed config can print an env value to a CI log"): GapTests.test_no_invalid_env_value_of_any_kind_is_printed, test_a_bad_env_key_shaped_like_name_equals_value_prints_no_value, test_f1_env_allowlist_mapping_and_env_key_print_no_value, and the `marker` tests. Note that `events=[]` must keep validating while `events=["test"]` becomes exit 2.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk CI -k test_malformed_config_still_raises_where_15a6e0f_raised
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 1/1 CI
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f): docstring "Open gap, the same at 15a6e0f ... The branch's type checks hid them; the audit removed those checks because they also refused shapes 15a6e0f ran."
- effect: robustness
- size: L: one test, but the cases sit in six functions; and every shape 15a6e0f ran must still run (ruling 259). It cannot be split into green-testable atoms because one assertion covers all 16; I kept it as one atom on one file.
- after / same function as: before CI-02; same function as CI-03 (merge), CI-04/CI-05 (validate), CI-08 (main)

### CI-08: on Windows, `--reports-dir "  "` is a "cannot be created" config error (exit 2), not a traceback
State: runs. Wave 4, run position 94. Size S. Tests 1.

#### Brief

- module: new-new/ci-entrypoint   source file: new-new/ci-entrypoint/ci.py   where: `main`, the reports folder: `reports.mkdir(...)` at line 556 does not raise on Windows for a name of only spaces, and `write_junit(reports / "ci-junit.xml", ...)` at line 565 then raises FileNotFoundError out of main
- tests: new-new/ci-entrypoint/tests/test_ci_gaps.py :: AuditT12Tests.test_blank_reports_dir_flag_is_a_folder_as_before   (count: 1; an expected failure only on Windows)
- Windows only: the decorator is `@(unittest.expectedFailure if sys.platform == "win32" else (lambda f: f))` (added by e74751e); the docstring cites CI run 52710849713 on windows-latest. On macOS and Linux it is an ordinary passing test (folder named by two spaces is made, exit 0). It cannot run on darwin, where the inventory was taken.
- now (Windows, per the docstring): the stages run, then FileNotFoundError escapes main at ci.py:565.
- wanted (Windows): `--config <cfg> --stage test --quiet --reports-dir "  "` returns 2 and stderr contains `cannot be created` (the ConfigError of ci.py:558).
- constraints: on POSIX the same test asserts exit 0 and `self.tmp / "  " / "ci-junit.xml"` exists: that must still hold. Also AuditT12Tests.test_empty_reports_dir_in_json_validates, GapTests.test_f3_empty_reports_dir_falls_back, CiTests.test_supplied_empty_arguments_fall_back_as_before.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`): Locally the test is an ordinary passing test (POSIX half). The Windows half is the CI job `windows` (`.github/workflows/ci.yml:52-70`, `python -B check_all.py --profile windows` on windows-latest); its result at the wave's push is part of this atom's checks, and the atom closes as "green pending CI" until then. When fixed, the conditional decorator is removed.
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk CI -k test_blank_reports_dir_flag_is_a_folder_as_before
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 1/1 CI
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master, by the code (relabelled from unknown): 15a6e0f made the folder and wrote the file the same way (its lines 511 and 518); no Windows run of 15a6e0f exists to compare.
- effect: robustness
- size: S (check that the folder really is usable after mkdir, before any stage runs)
- after / same function as: same function as CI-07 (its reports_dir case at line 551)
- Inventory's suggestion: check that the folder is usable after mkdir, before any stage runs.

## Group B: rag-app template, rag-lite, llm-client, outbound-privacy, llmkit, llm-eval previews, dq-assert, workflow-runner, mask-clone, prompt-registry

### RA-01: a rebuild under a live write-ahead log does not bring a withdrawn document back
State: runs. Wave 2, run position 24. Size L. Tests 1.

#### Brief

- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/scripts/build_index.py   where: `build()` lines 114-117 (the old index is copied into the temporary index with `shutil.copy2`, main file only) and `publish()` lines 222-227 (`os.replace` of the main file only; `rag.sqlite-wal` and `-shm` stay beside the new file)
- tests: new-new/project-forge/templates/rag-app/tests/test_rag.py :: Rebuild.test_withdrawn_document_not_retrievable_with_a_live_wal   (count: 1)
- now: `AssertionError: False is not true` — after the rebuild exits 0, `rag_lite.py query` on the published index still returns a hit with `"source": "retention.md"`.
- wanted: with a connection held open on `out/rag.sqlite` in WAL mode, `wal_autocheckpoint=0`, a `VACUUM` that leaves more than 32 bytes in `rag.sqlite-wal`, then `retention.md` removed from `docs/source` and a rebuild (exit 0): a fresh `query --q "how long are request records retained" -k 3 --json` has no hit whose `source` is `retention.md`. Docstring: "a write-ahead log left beside the published index still holds the previous pages and a fresh query returns the withdrawn retention.md."
- constraints: A reader may hold a connection open on the published index through the rebuild (the test holds one). Rebuild.test_withdrawn_document_not_retrievable (passing), test_failed_publish_rolls_back_both_outputs, test_failed_index_replace_rolls_back_the_corpus_swap and every test that compares `sorted(out.iterdir())` with `["corpus", "rag.sqlite"]` (a new sidecar file left in out/ breaks them); `Run.inspect` decides "old"/"new" index by the sha256 of the main file only (lines 155-175), so a change to how the index file is written must keep those hashes meaningful.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAG -k test_withdrawn_document_not_retrievable_with_a_live_wal
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAGALL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f) — pin-report.md row Task 4 F1 SAME_AT_BASE; docstring "same at 15a6e0f".
- effect: fail-open (publishes a withdrawn document)
- size: L — design choice: what makes a reader of the published file ignore the old log: the published index carries no WAL (journal mode of the copy before publish), or the sidecars are dealt with at publish, or the live index is checkpointed before it is copied. The test keeps its own connection open through the rebuild, so deleting the log under a live writer must be considered.
- after / same function as: same function as RA-02 (`publish`), RA-03, RA-04, RA-06 (`build`)

### RA-02: two overlapping builds cannot republish a withdrawn document
State: runs. Wave 2, run position 23. Size L. Tests 1.

#### Brief

- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/scripts/build_index.py   where: `publish()` lines 222-227 (the older build's `os.replace(run.tmp_index, run.index)` lands after a newer build published)
- tests: new-new/project-forge/templates/rag-app/tests/test_rag.py :: Rebuild.test_withdrawn_document_not_retrievable_after_two_overlapping_builds   (count: 1)
- now: `AssertionError: 'retention.md' unexpectedly found in '[ {"rank": 1, ... "source": "retention.md" ...` — the first build's older index replaces the second build's.
- wanted: a build paused just before its index replace; a second build (retention.md withdrawn) runs to exit 0; then the first build resumes and finishes without raising. Afterwards `out/corpus/retention.md` does not exist and a query for "how long are request records retained" has no `retention.md` in its output. Docstring: "Wanted: after both, retention.md is not retrievable."
- constraints: Rebuild.test_overlapping_failed_build_cannot_strip_the_first_publication (a second, failing build must not remove the first run's temporary index; the first publishes both outputs with exit 0 or neither), test_rerun_keeps_a_leftover_tmp_index_until_verified, test_stale_folders_from_a_killed_run_are_left_alone (the script deletes only what this run made). The test requires the first build not to raise; it does not pin its exit code. Design constraint (facts review of this plan, 2026-12-30): the test runs the second build synchronously inside the first build's `os.replace`, so a lock held across the replace deadlocks or makes the second build exit non-zero, and a lock released before the replace protects nothing. Only a compare-before-replace (publish only if the live index is still the one this run started from, or an equivalent generation check) can pass.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAG -k test_withdrawn_document_not_retrievable_after_two_overlapping_builds
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAGALL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master: the origin check (F4): "At 15a6e0f, `Rebuild.test_withdrawn_document_not_retrievable` (a single ordinary rebuild) gives `FAIL AssertionError: True is not false`; at 19731de it gives `PASS`. So at 15a6e0f a withdrawn document stayed retrievable after any rebuild, overlapping or not"; this atom's own test "stops in setup" at 15a6e0f and cannot run there. Second-pass F2 (classed REGRESSION in the run record), parked by the ruling at progress.md:503 ("closing it needs a lock or a compare-before-replace, which is new code in a round that adds nothing ... for Phase 2 or the defects pass"); docstring "audit CONFLICT row 14". Was: introduced (wave 1).
- effect: fail-open (publishes a withdrawn document)
- size: L — the ruling names the two designs: a lock on out/ or a compare-before-replace of the index.
- after / same function as: same function as RA-01
- The parking ruling (reliability progress.md:503): "closing it needs a lock or a compare-before-replace, which is new code in a round that adds nothing". The facts review showed the lock cannot pass the test; the Brief says so.

### RA-03: an empty source with an invalid redaction config fails and keeps the previous index
State: runs. Wave 2, run position 25. Size M. Tests 1.

#### Brief

- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/scripts/build_index.py   where: `build()` lines 105-113 (the redaction config is only read by `redact.py`, which is only called inside the per-file loop; with no files the loop never runs)
- tests: new-new/project-forge/templates/rag-app/tests/test_rag.py :: Rebuild.test_empty_source_with_invalid_redact_config_keeps_old_index   (count: 1)
- now: `AssertionError: Tuples differ: (0, '7b19...') != (1, '98a9...')` — exit 0 and an empty index replaces the populated one.
- wanted: after a successful build, every file in docs/source deleted and `tools/redact/redact.json` set to `{invalid`: the rebuild's exit code is 1 and `out/rag.sqlite` is byte-for-byte the previous one (same sha256). Docstring: "Wanted: exit 1 and the previous index byte for byte."
- constraints: Rebuild.test_failed_rebuild_keeps_old_index (invalid config with documents: exit 1, outputs unchanged, out/ holds only corpus and rag.sqlite); Rebuild.test_unlistable_source_folder_is_skipped_and_publishes_an_empty_build and test_failed_source_listing_is_skipped_and_the_build_exits_0 (an empty build with a VALID config still publishes, exit 0). Exit must be 1, not 2 (test_failed_rebuild_keeps_old_index pins 1 for an invalid redaction config).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAG -k test_empty_source_with_invalid_redact_config_keeps_old_index
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAGALL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f) — docstring "Adversary F3 at 1152f21, same at 15a6e0f".
- effect: fail-open (publishes an empty index over a populated one)
- size: M — choice: how to prove the redaction config loads when there is no document to redact (redact.py has `scan`, `redact`, `rehydrate`, `columns`, `selftest`; no config-only check).
- after / same function as: same function as RA-01, RA-04, RA-06 (`build`)

### RA-04: a rebuild does not make a private corpus document world-readable
State: runs. Wave 1, run position 4. Size M. Tests 1.

#### Brief

- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/scripts/build_index.py   where: `build()` lines 105-113 (each document is written fresh into the staging folder by `redact.py`, so it takes the current umask; the published copy it replaces is not consulted) with `main()` lines 61-63 (the staging folder is chmod 0755)
- tests: new-new/project-forge/templates/rag-app/tests/test_rag.py :: Rebuild.test_rebuild_does_not_widen_a_private_corpus_document   (count: 1)
- now: `AssertionError: 4 is not false : 0o100644` — after the umask 022 rebuild retention.md is 0644 in a 0755 corpus.
- wanted: out/ made 0755; a build under umask 077 publishes `corpus/retention.md` with `mode & 0o077 == 0`; a rebuild under umask 022 exits 0, and afterwards it is NOT the case that the corpus folder has o+x and retention.md has o+r. Docstring: "a corpus document first published under umask 077 (mode 0600) is still not world-readable after a rebuild under umask 022 while the folder above it is world-traversable."
- constraints: Rebuild.test_published_corpus_is_not_private (the corpus FOLDER keeps `mode & 0o055 == 0o055`, so the fix cannot narrow the folder), Rebuild.test_corpus_stays_private_where_chmod_is_refused (where chmod raises, publish still succeeds with the folder at 0700). A first build (no previous document) keeps today's modes.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAG -k test_rebuild_does_not_widen_a_private_corpus_document
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAGALL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: worse than master: the origin check (A4) lists Task 4's 0600 item among the "introduced" labels that hold. pin-report.md row Task 4 F2 (REGRESSION). At 15a6e0f the redacted copy was written over the existing file in out/corpus, which keeps its mode. Was: introduced.
- effect: fail-open (leaks: widens file permissions)
- size: M
- after / same function as: same function as RA-01, RA-03, RA-06 (`build`); RA-07, RA-09, RA-10 (`main`)

### RA-05: a later successful build removes stale temporary index files
State: runs. Wave 3, run position 55. Size M. Tests 1.

#### Brief

- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/scripts/build_index.py   where: `Run.clean_up` lines 191-198 / `finish` lines 246-262 (only this run's `.rag.sqlite.tmp-<uuid>` is removed)
- tests: new-new/project-forge/templates/rag-app/tests/test_rag.py :: Rebuild.test_a_later_build_removes_stale_temporary_indexes   (count: 1; narrowed first, see below)
- Ruling (Malik, 2026-12-30, answer 10): "YES, narrowed to the old fixed-name `.rag.sqlite.tmp`; the pinned test is narrowed to match." The atom's first commit (tests only, `test(project-forge): narrow the stale temporary index pin to the fixed name (RA-05)`) narrows the pinned test and keeps its expected-failure decorator: the setup is unchanged (both files in out/), and the final assertion checks only that `.rag.sqlite.tmp` is not in out/ after the build; the docstring says the per-run names are left by Malik's ruling (two passing tests forbid removing them). The second commit is the fix and removes the decorator.
- now (at the base, before narrowing): `AssertionError: Lists differ: ['.rag.sqlite.tmp', '.rag.sqlite.tmp-00000000000000000000000000000000'] != []`. After narrowing, the test fails because `.rag.sqlite.tmp` is still in out/.
- wanted: with `.rag.sqlite.tmp-` + 32 zeros and `.rag.sqlite.tmp` (the old fixed name) in out/, a successful `main(["--out", out])` returns 0 and `.rag.sqlite.tmp` no longer exists. The per-run file `.rag.sqlite.tmp-<id>` is not removed.
- constraints: two passing tests forbid removing per-run files, and must still pass. Rebuild.test_rerun_keeps_a_leftover_tmp_index_until_verified ("a re-run never deletes the earlier run's temporary index, which may be the only copy of its new index") and Rebuild.test_overlapping_failed_build_cannot_strip_the_first_publication ("cannot remove the first run's temporary index (each run names its own)"). Also the `Run.__init__` comment, line 138: "named for this run, so no other run's build, cleanup or failure touches them".
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAG -k test_a_later_build_removes_stale_temporary_indexes
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAGALL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: not on master: the temporary index does not exist at 15a6e0f (NEW_CODE by the inventory's check; the run record gives no class); the origin check could not run Task 4's clean-up tests there ("they test code the branch added"). Docstring: "re-review O5, minor, parked". Was: introduced.
- effect: other (leftover files in out/)
- size: M (for the old fixed name only: S)
- after / same function as: same function as RA-11, RA-12 (`Run.clean_up`)
- The original wanted behaviour for `.rag.sqlite.tmp-<id>` is what the two passing tests forbid: a later run cannot tell a killed run's file from a concurrent run's live file or from the only copy of an "inconsistent" run's new index. Only the fixed-name `.rag.sqlite.tmp` (left by a version before the per-run name) can be removed without reopening that.
- Ruled (Malik, 2026-12-30, answer 10): narrowed to the fixed name. The narrowing is a tests-only first commit, so the controller can show the narrowed test failing at that commit (Step 3) before the source changes; the narrowed body is not changed again by the fix. If the atom is reverted, the test stays narrowed, as an expected failure.

### RA-06: an indexer exit 2 (bad input) is reported as exit 2
State: stays-pinned. Wave 4 if released. Size S. Tests 1.

#### Brief

- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/scripts/build_index.py   where: `build()` lines 119-123 (every non-zero indexer exit becomes `return 1, 0`), and `main()` line 74-75 with `finish()` line 262 (a failed build always returns 1)
- tests: new-new/project-forge/templates/rag-app/tests/test_rag.py :: Rebuild.test_indexer_bad_input_keeps_exit_2   (count: 1)
- now: `AssertionError: 1 != 2` (stderr holds "indexing failed (exit 2)").
- wanted: with `tools/rag-lite/rag-lite.json` set to `{not json`, stderr contains `indexing failed (exit 2)` and the exit code is 2. Docstring: "the indexer's exit 2 (bad input) is reported as exit 1, so a broken config looks like a plain failure".
- constraints: Rebuild.test_failed_rebuild_keeps_old_index pins exit 1 for an invalid `redact.json`, although redact.py itself exits 2 for it (`redact: config unreadable`, exit 2, checked in the rendered project): only the indexer's 2 is carried. Rebuild.test_indexing_failure_keeps_the_outputs (non-zero, "indexing failed", "previous outputs are unchanged (verified)", out/ holds only corpus and rag.sqlite). Rebuild.test_empty_source_with_invalid_redact_config_keeps_old_index wants exit 1. The module docstring says "Exit codes: 0 published, 1 a build or publish step failed, 2 bad input".
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAG -k test_indexer_bad_input_keeps_exit_2
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAGALL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f) — at the base `return 0 if rc == 0 else 1` (`git show 15a6e0f:new-new/project-forge/templates/rag-app/scripts/build_index.py`, last lines of main).
- effect: other (exit code)
- size: S (two places in one file: the code `build()` returns and the code `finish()` returns for a non-published state)
- after / same function as: same function as RA-01, RA-03, RA-04 (`build`); RA-08, RA-11 (`finish`)
- doubt: mild. Carrying 2 for the indexer's bad input while redact's bad input stays 1 makes the rule depend on which tool read the bad file. Worth a one-line ruling before the fix.
- Stays pinned (Malik, 2026-12-30, answer 11: "Hold for now, add a future task to standardize exit codes"). Carrying 2 for the indexer's bad input while redact's bad input stays 1 makes the exit code depend on which tool read the bad file; "Needs its own plan" holds the future task, which covers this atom and redact's bad-input case.

### RA-07: an interrupt in main's two unguarded windows is reported before it is re-raised
State: runs. Wave 3, run position 51. Size M. Tests 2.

#### Brief

- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/scripts/build_index.py   where: `main()` lines 61-63 (after `mkdtemp`, before the `try` at line 64) and lines 72-78 (between the end of the build `try` and the publish `try`, i.e. the `rc != 0` test at line 74)
- tests: new-new/project-forge/templates/rag-app/tests/test_rag.py :: Rebuild.test_interrupt_after_mkdtemp_is_reported, Rebuild.test_interrupt_between_build_and_publish_is_reported   (count: 2)
- now: both `AssertionError: Regex didn't match: 'unchanged \(verified\)|published \(verified\)|inconsistent:' not found in '' : the interrupt escaped with no report of the state`; the KeyboardInterrupt itself does escape.
- wanted: with a KeyboardInterrupt raised by `os.chmod` on the staging folder, or by the `!=` of build's return code, `main` still raises KeyboardInterrupt, and stderr matches `unchanged \(verified\)|published \(verified\)|inconsistent:` before it. Docstrings: "Wanted: the observed state is reported before the interrupt is re-raised."
- constraints: Rebuild.test_interrupt_in_an_unguarded_window_deletes_nothing (passing) pins what out/ holds afterwards: "after mkdtemp" → `{"corpus": "old", "index": "old", "stage": "[]"}` (the empty staging folder stays); "between build and publish" → `{"corpus": "old", "index": "old", "stage": "new", "tmp": "new"}`. So the report must NOT go through `finish`'s clean-up for a verified UNCHANGED state (finish deletes the staging folder and temporary index then). Rebuild.test_interrupt_during_publish_rolls_back and test_first_run_with_nothing_before keep their present behaviour (those windows are guarded today and clean up).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAG -k test_interrupt_after_mkdtemp_is_reported -k test_interrupt_between_build_and_publish_is_reported
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAGALL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: not on master: the staging/publish code does not exist at 15a6e0f (NEW_CODE by the inventory's check; the run record gives no class); the origin check could not run Task 4's interrupt tests there ("they test code the branch added"). Was: introduced.
- effect: robustness
- size: M
- after / same function as: same function as RA-04, RA-09, RA-10 (`main`)
- grouped because: both windows are the gaps in `main` between its guarded blocks; one change to how `main` covers those windows passes both.

### RA-08: an interrupt inside finish's own inspection is reported before it is re-raised
State: runs. Wave 3, run position 52. Size M. Tests 2.

#### Brief

- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/scripts/build_index.py   where: `finish()` line 248 (`s = run.inspect()` is outside any guard; a KeyboardInterrupt raised while it reads the index escapes before the report at line 256)
- tests: new-new/project-forge/templates/rag-app/tests/test_rag.py :: Rebuild.test_interrupt_inside_the_build_failure_handler_is_reported, Rebuild.test_interrupt_inside_finish_inspection_is_reported   (count: 2)
- now: both `AssertionError: Regex didn't match: ... not found in '' : the interrupt escaped with no report of the state`.
- wanted: the second `_sha` read of `rag.sqlite` raises KeyboardInterrupt (that read is `finish`'s inspection: once after `build` raised PermissionError, once after a normal publish); `main` still raises KeyboardInterrupt, and stderr matches `unchanged \(verified\)|published \(verified\)|inconsistent:` first. Docstrings: "Wanted: the observed state is reported before the interrupt is re-raised."
- constraints: Rebuild.test_interrupt_in_an_unguarded_window_deletes_nothing: "build-failure handler" → `{"corpus": "old", "index": "old", "stage": "[]"}`, "finish after publish" → `{"corpus": "new", "old": "old", "index": "new"}` — nothing may be deleted in these windows, so no clean-up after this report. A state that could not be read may never be reported as verified (test_unreadable_index_during_verification_is_never_verified, test_unreadable_corpus_in_the_final_check_is_unknown).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAG -k test_interrupt_inside_the_build_failure_handler_is_reported -k test_interrupt_inside_finish_inspection_is_reported
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAGALL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: not on master: NEW_CODE by the inventory's check (no class in the run record); the origin check could not run Task 4's interrupt tests at 15a6e0f ("they test code the branch added"). Was: introduced.
- effect: robustness
- size: M — the inspection itself is what was interrupted, so what is reported (re-inspect, or report "inconsistent" with the index unknown) is a choice.
- after / same function as: same function as RA-06, RA-11 (`finish`)
- grouped because: both interrupts land in the same statement, `finish`'s `run.inspect()`.

### RA-09: an out folder that cannot be made is a "build failed" message, exit 1
State: runs. Wave 4, run position 95. Size S. Tests 1.

#### Brief

- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/scripts/build_index.py   where: `main()` line 54 (`out.mkdir(parents=True, exist_ok=True)` unguarded)
- tests: new-new/project-forge/templates/rag-app/tests/test_rag.py :: Rebuild.test_out_folder_that_cannot_be_made_is_a_message   (count: 1)
- now: `AssertionError: traceback instead of a message: PermissionError('injected: cannot make out/')`
- wanted: with `Path.mkdir` raising PermissionError for out/, `main` raises nothing, returns 1, and stderr contains `build failed`. Docstring: "Wanted: \"build failed: ...\", exit 1."
- constraints: the exit is 1 (not 2) although nothing was built; the other early refusals in `main` return 2 with `build_index: ...` messages and must not change.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAG -k test_out_folder_that_cannot_be_made_is_a_message
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAGALL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f) — the base's `corpus.mkdir(parents=True, exist_ok=True)` was unguarded too (read from `git show 15a6e0f:...build_index.py`, not run).
- effect: robustness
- size: S
- after / same function as: same function as RA-04, RA-07, RA-10 (`main`)

### RA-10: a staging folder that cannot be made is a "build failed" message, exit 1
State: runs. Wave 3, run position 50. Size S. Tests 1.

#### Brief

- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/scripts/build_index.py   where: `main()` line 61 (`tempfile.mkdtemp(dir=out, prefix=".corpus-")` unguarded)
- tests: new-new/project-forge/templates/rag-app/tests/test_rag.py :: Rebuild.test_staging_folder_that_cannot_be_made_is_a_message   (count: 1)
- now: `AssertionError: traceback instead of a message: PermissionError('injected: no staging')`
- wanted: with `tempfile.mkdtemp` raising PermissionError, `main` raises nothing, returns 1, and stderr contains `build failed`. Docstring: "Wanted: \"build failed: ...\", exit 1."
- constraints: `run.stage` is None at that point; `Run._holds(None)` and `finish` must not be reached with a None stage unless they handle it.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAG -k test_staging_folder_that_cannot_be_made_is_a_message
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAGALL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: not on master: there is no staging folder at 15a6e0f (NEW_CODE by the inventory's check); the origin check could not run Task 4's folder tests there ("they test code the branch added"). Was: introduced.
- effect: robustness
- size: S
- after / same function as: same function as RA-04, RA-07, RA-09 (`main`); RA-07 touches the next two lines, so do RA-10 before or with RA-07.

### RA-11: a clean-up error after a verified publish still exits 0, naming the leftover
State: runs. Wave 3, run position 53. Size S. Tests 1.

#### Brief

- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/scripts/build_index.py   where: `Run.clean_up` lines 197-198 (`self.tmp_index.unlink()` unguarded), reached from `finish` line 250
- tests: new-new/project-forge/templates/rag-app/tests/test_rag.py :: Rebuild.test_cleanup_error_after_a_verified_publish_still_exits_0   (count: 1)
- now: `AssertionError: published, but PermissionError('injected: cannot remove tmp index') escaped`
- wanted: with the index "replace" done as a copy (the tmp file stays) and unlinking it raising PermissionError, the corpus is the new one, nothing is raised, the exit is 0, and stderr contains `.rag.sqlite.tmp`. Docstring: "Wanted: exit 0, with the leftover named."
- constraints: the success line `build_index: N document(s) redacted and indexed into ...` still goes to stdout; the leftover goes to stderr (the test reads stderr only). `finish` line 258 calls `clean_up` again for a verified state after a failure; the same guard must hold there.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAG -k test_cleanup_error_after_a_verified_publish_still_exits_0
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAGALL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: not on master: NEW_CODE by the inventory's check (no class in the run record); the origin check could not run Task 4's clean-up tests at 15a6e0f ("they test code the branch added"). Was: introduced.
- effect: robustness (traceback and exit 1 for a published state)
- size: S
- after / same function as: same function as RA-05, RA-12 (`Run.clean_up`), RA-06, RA-08 (`finish`)

### RA-12: a set-aside folder that clean-up could not remove is named
State: runs. Wave 3, run position 54. Size S. Tests 1.

#### Brief

- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/scripts/build_index.py   where: `Run.clean_up` lines 193-196 (`shutil.rmtree(..., ignore_errors=True)` reports nothing)
- tests: new-new/project-forge/templates/rag-app/tests/test_rag.py :: Rebuild.test_cleanup_leftovers_are_named   (count: 1)
- now: `AssertionError: '.../out/.corpus-old-d312...' not found in 'build_index: 4 document(s) redacted and indexed into .../rag.sqlite\n' : the leftover folder is not named`
- wanted: with `shutil.rmtree` doing nothing, the exit is 0, the `.corpus-old-<id>` folder is still there, and its full path appears in stdout or stderr. Docstring: "Wanted: the leftover is named."
- constraints: the path printed must be the resolved one the test compares (`self.out.resolve()` children). Exit stays 0.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAG -k test_cleanup_leftovers_are_named
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAGALL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: not on master: NEW_CODE by the inventory's check (no class in the run record); the origin check could not run Task 4's clean-up tests at 15a6e0f ("they test code the branch added"). Was: introduced.
- effect: other (unreported leftover)
- size: S
- after / same function as: same function as RA-05, RA-11 (`Run.clean_up`). Do RA-11 and RA-12 together or in sequence; they edit the same five lines.

### RL-01: one folder named in two letter cases is one root, not a collision
State: runs. Wave 3, run position 59. Size S. Tests 1.

#### Brief

- module: rag-lite   source file: new-new/rag-lite/rag_lite.py   where: `build_index` lines 489-494 (`where = str(Path(root).resolve())` compared as strings; `resolve()` keeps the given case on a case-insensitive filesystem)
- tests: new-new/rag-lite/tests/test_rag_lite.py :: RootCollision.test_same_root_spelled_in_another_letter_case_is_not_a_collision   (count: 1)
- now: on macOS (APFS, case-insensitive), `ConfigError "two roots both contain glossary.csv"` (pin-report.md); on a case-sensitive filesystem the test calls `skipTest` (inside an expectedFailure that counts as a skip, not a failure).
- wanted: `build_index(<tmp>/case.sqlite, [docs, DOCS], cfg)` returns without raising when `DOCS` is the same folder as `docs`. Docstring: "one folder named as docs and as DOCS is the same root, as a symlink alias is (test above), and the index builds."
- constraints: RootCollision.test_same_root_spelled_two_ways_is_not_a_collision (symlink alias), test_same_relative_name_in_two_roots_refused (two different folders still refused, message `two roots both contain a.md` naming both, and no index file created), test_collision_leaves_existing_index_unchanged; the class SourceReadErrors (the pre-pass and the indexing loop read one listing; a folder that cannot be examined is handled as rglob handles it).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RL -k test_same_root_spelled_in_another_letter_case_is_not_a_collision
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: worse than master: the origin check (A4) lists Task 4's letter-case item among the "introduced" labels that hold, and the inventory's own run agrees: the 15a6e0f copy (git archive) builds it (`files_indexed` 6). pin-report.md row Task 4 F3 (REGRESSION). Was: introduced.
- effect: refuses-valid
- size: S
- after / same function as: same function as RL-02, RL-03. Once RL-01 lands, `[docs, DOCS]` is a root listed twice, which RL-02 makes count once.

### RL-02: a root listed twice is indexed and counted once
State: runs. Wave 4, run position 96. Size S. Tests 1.

#### Brief

- module: rag-lite   source file: new-new/rag-lite/rag_lite.py   where: `build_index` lines 491-496 (a file whose `first_root[rel] == where` is appended to `listed` again, so the loop indexes it twice)
- tests: new-new/rag-lite/tests/test_rag_lite.py :: RootCollision.test_same_root_listed_twice_counts_each_file_once   (count: 1)
- now: `files_indexed` is twice the file count (3 files give 6, run on the 15a6e0f copy and the same at HEAD per the test).
- wanted: `build_index(..., [docs, docs], cfg)["files_indexed"]` equals the number of files under docs. Docstring: "the walk indexes every file twice and files_indexed reports double; the index itself is right (test above)."
- constraints: RootCollision.test_same_root_listed_twice_is_not_a_collision (not refused; each file once in the index), test_iterator_roots_do_not_prune_everything (roots given as an iterator), SourceReadErrors class.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RL -k test_same_root_listed_twice_counts_each_file_once
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f) — run: the base copy from `git archive 15a6e0f` prints `twice 6 3` (on a fresh index the base's `force` is true, so its second pass re-indexed too).
- effect: other (wrong statistics)
- size: S
- after / same function as: same function as RL-01, RL-03; after RL-01 if both are done (RL-01 decides what "the same root" means).

### RL-03: a binary file does not collide with a text file of the same name
State: runs. Wave 3, run position 60. Size M. Tests 1.

#### Brief

- module: rag-lite   source file: new-new/rag-lite/rag_lite.py   where: `build_index` lines 489-496 (the pre-pass counts every listed file; the binary check `b"\x00" in data[:4096]` happens only in the indexing loop, lines 507-513)
- tests: new-new/rag-lite/tests/test_rag_lite.py :: RootCollision.test_binary_file_does_not_collide_with_a_text_file   (count: 1)
- now: `ConfigError` "two roots both contain a.md" (the test turns it into `self.fail("binary file counted as a collision: ...")`).
- wanted: roots `ra` (text `a.md`) and `rb` (binary `a.md`, bytes `\x00\x01binary`): no ConfigError, and `files_indexed == 1`. Docstring: "a binary and a text file with the same name in two roots are refused although only one is indexed."
- constraints: test_same_relative_name_in_two_roots_refused asserts the refusal comes before the index file is created (`assertFalse(idx.exists())`), so the check stays before `open_index`; two text files of one name stay refused; SourceReadErrors (a listed file that cannot be read stops the build; nothing skipped can overwrite). The pre-pass and the indexing loop read one listing (the comment at lines 486-488 states that design, and it stays): the pre-pass may not do a second walk or read that can disagree with the first.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RL -k test_binary_file_does_not_collide_with_a_text_file
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: worse than master: the origin check (F7): "`RootCollision.test_binary_file_does_not_collide_with_a_text_file` gives PASS at 15a6e0f, which had no collision pre-pass"; the inventory's run of the 15a6e0f copy (`git archive 15a6e0f`) indexes 1. Docstring "Open gap (report, 1c2804d)". Was: introduced.
- effect: refuses-valid
- size: M — the pre-pass must know which files indexing will skip, without a second walk or read that can disagree with the first (the comment at lines 486-488 is the design it must keep).
- after / same function as: same function as RL-01, RL-02

### LC-01: an address split across two text blocks of one message is not sent on the anthropic adapter
State: runs. Wave 2, run position 26. Size M. Tests 1.

#### Brief

- module: llm-client   source file: new-new/llm-client/llm_client.py   where: `Client._wire_scan` lines 1085-1133 (each string of the body is checked on its own; only adapters that join blocks, such as Chat Completions, present the joined text)
- tests: new-new/llm-client/tests/test_privacy_gaps.py :: OpenGaps.test_an_email_split_across_two_text_blocks_is_not_sent   (count: 1)
- now: `AssertionError: 'alice.synthetic@example.test' unexpectedly found in 'mail alice.synthetic@example.test' : the split address was sent to the provider`
- wanted: live anthropic Client under the fixture policy; a user message whose content is two text blocks `"mail alice.synthetic@exa"` + `"mple.test"`: either `client.call` raises `lc.ConfigError` (refused, what the docstring prefers), or the one body sent has no `alice.synthetic@example.test` in the joined text of its message's blocks. Docstring: "A user would want the call refused, as the other adapters refuse a split card."
- constraints: test_llm_client.py: test_wire_scan_refuses_a_card_an_adapter_joins_back_together, test_wire_scan_passes_a_redacted_request, test_wire_scan_skips_the_configured_host, test_wire_scan_still_scans_the_request_part_of_the_url, test_wire_scan_refuses_a_value_it_cannot_scan, test_privacy_rewrites_every_text_block_before_user_pre_send, test_privacy_redacts_every_string_leaf_of_every_block. A refusal must happen before the transport is called ("nothing was sent").
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LC -k test_an_email_split_across_two_text_blocks_is_not_sent
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LC
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 3/3 LK
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f) — docstring "Identical at 15a6e0f"; progress.md:330.
- effect: fail-open (sends personal data to a provider)
- size: M
- after / same function as: none

### LC-02: a required package that fails to import leaves sys.path as it was
State: runs. Wave 4, run position 97. Size S. Tests 1.

#### Brief

- module: llm-client   source file: new-new/llm-client/llm_client.py   where: `_lib` lines 326-344 (the folder is inserted at line 333 and not removed in the `except` at 337)
- tests: new-new/llm-client/tests/test_privacy_gaps.py :: OpenGaps.test_a_failed_import_of_a_required_package_leaves_sys_path_alone   (count: 1)
- now: `AssertionError: '/var/folders/.../tmphockpua6' unexpectedly found in [...]`
- wanted: `pricing` resolved to a folder whose `pricing/__init__.py` raises RuntimeError: `lc._lib("pricing")` raises `lc.ConfigError`, and that folder is not in `sys.path` afterwards. Docstring: "puts the lib's folder on sys.path before the import and leaves it there when the import fails".
- constraints: a folder that was already on sys.path before the call stays; the half-built-module clean-up at lines 338-340 stays; a successful import still leaves the folder on sys.path (later submodule imports need it).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LC -k test_a_failed_import_of_a_required_package_leaves_sys_path_alone
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LC
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 3/3 LK
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f) — the base `_lib` (15a6e0f llm_client.py:323-331) inserts the folder the same way and does not remove it.
- effect: other (process state left behind)
- size: S
- after / same function as: same function as LC-03 (`_lib`)

### LC-03: pricing, spend and promptcache are the registry's modules, not whatever was imported first under that name
State: runs. Wave 4, run position 98. Size M. Tests 1.

#### Brief

- module: llm-client   source file: new-new/llm-client/llm_client.py   where: `_lib` line 335 (`importlib.import_module(name)` returns any `sys.modules[name]`)
- tests: new-new/llm-client/tests/test_privacy_gaps.py :: OpenGaps.test_another_pricing_already_imported_does_not_override_the_registry   (count: 1)
- now: `AssertionError: unexpectedly identical: <module 'pricing' from 'another-kit/pricing/__init__.py'>`
- wanted: with a foreign module already at `sys.modules["pricing"]`, `lc._lib("pricing")` is not that module. Docstring: "a module of that name imported earlier from elsewhere is used instead of the registry's (round-4 concern 3). It is the behaviour at 15a6e0f".
- constraints: OpenGaps.test_a_failed_import_of_a_required_package_leaves_sys_path_alone (passing from run position 97); test_llm_client.py pricing tests (test_cost_comes_from_pricing, test_ledger_cost_is_pricings_decimal_string, test_old_pricing_table_shape_is_exit_2_naming_the_new_key, test_no_pricing_key_builds_and_records_no_cost); `main` still reports an unknown or broken lib as exit 2.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LC -k test_another_pricing_already_imported_does_not_override_the_registry
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LC
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 3/3 LK
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f) — docstring; base `_lib` imports by bare name.
- effect: other (another kit's pricing could price this kit's calls)
- size: M — these are packages, not single files, so loading one by path under a private name needs its submodules handled; `_lib_file` (lines 351-390) is the single-file precedent.
- after / same function as: same function as LC-02 (`_lib`)

### LC-04: a pickled Client subclass keeps its __slots__ values
State: runs. Wave 4, run position 99. Size S. Tests 1.

#### Brief

- module: llm-client   source file: new-new/llm-client/llm_client.py   where: `Client.__getstate__` / `__setstate__` lines 572-584 (state is `dict(self.__dict__)` only)
- tests: new-new/llm-client/tests/test_privacy_gaps.py :: ParkedAtTheRoundCap.test_a_subclass_with_slots_keeps_them_through_pickle   (count: 1)
- now: `AssertionError: '<dropped>' != 'tenant-a'`
- wanted: `SlottedClient({"mode": "mock"})` with `tenant = "tenant-a"` in a slot: after `pickle.loads(pickle.dumps(client))`, `tenant` is `"tenant-a"`. Docstring: "a value held in a subclass's `__slots__` is dropped without a word by a pickle round trip; default pickling at 15a6e0f kept it."
- constraints: the privacy decision is never pickled and is made again on unpickling ("an unpickled Client makes its privacy decision again in the receiving process; no Gate, redact module or policy is rebuilt from pickled bytes", reliability progress.md:329; tests in tests/test_privacy_pickle.py, e.g. test_an_opt_out_gate_on_its_own_pickles; test_privacy_gate.py test_an_opt_out_client_pickles_after_another_is_built); ParkedAtTheRoundCap.test_pickled_state_with_an_unknown_mode_is_restored_as_given; `__copy__`/`__deepcopy__` (lines 586-600) share the decision.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LC -k test_a_subclass_with_slots_keeps_them_through_pickle
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LC
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 3/3 LK
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: unsettled: the evidence is a reading (15a6e0f's Client has no `__getstate__`, so default pickling kept slots; adversary pass 4 F2, progress.md:383), and the origin check (F7) says this test "cannot run at 15a6e0f, because llm-client has no `_FILE_LIBS` there". Settled by a pickle round trip of a `Client` subclass holding a `__slots__` value under 15a6e0f's llm_client.py, with the test adapted to need no `_FILE_LIBS`: a kept value makes it `worse than master` (wave 3), a dropped one `same as master`. Was: introduced (wave 3).
- effect: other (silent data loss on pickle)
- size: S
- after / same function as: none

### LC-05: llmkit's loaded copy of llm_client and llm_client itself share one Gate class
State: stays-pinned. Wave 3 if released. Size M. Tests 1.

#### Brief

- module: llm-client   source file: new-new/llm-client/llm_client.py   where: `_lib_file` lines 351-390 (the cache `_FILE_LIBS` is a global of each loaded copy of llm_client.py, so a second copy executes the lib again under the same alias name)
- tests: new-new/llm-client/tests/test_privacy_gaps.py :: ParkedAtTheRoundCap.test_two_loaded_copies_of_llm_client_share_one_gate_class   (count: 1)
- now: `AssertionError: Gate(approval_ref='D-1', policy=None, _redact=None) is not an instance of <class 'outbound_privacy_72e13ee38033925d.Gate'>`
- wanted: a second copy of llm_client.py loaded by path as `llmkit_llm_client` (what `llmkit._kit.llm_client()` does); `a = lc.Client(OPT_OUT).privacy`, `b = second.Client(OPT_OUT).privacy`: `isinstance(a, type(b))` and `a == b`. Docstring: "At 15a6e0f both were equal dicts."
- constraints: the round-4 ruling: the lib is shared as one module object, "cached by the resolved path of the client-resolved file and loaded by path" (reliability progress.md:236), "never by bare name" (progress.md:288); a changed file is executed again (key includes the content hash); a failed execution leaves nothing (lines 383-388). tests/test_privacy_gate.py (test_every_client_holds_the_same_gate_class, test_a_direct_import_of_the_same_file_is_the_same_gate_class, test_an_opt_out_client_pickles_after_another_is_built), test_reliability_recheck.py test_clients_built_at_once_share_one_gate_class.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LC -k test_two_loaded_copies_of_llm_client_share_one_gate_class
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LC
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 3/3 LK
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: not on master: the outbound-privacy lib and its `Gate` class do not exist at 15a6e0f (the origin check could not run "Task 5's two `Gate` items (the lib is new)" there). pin-report.md row Task 5 F1 (REGRESSION). Was: introduced.
- effect: other (gates from the two copies are unequal and fail isinstance)
- size: M
- after / same function as: decide together with LC-06 (same question: one Gate class per file in the process).
- Stays pinned (Malik, 2026-12-30, answer 7: "HOLD BOTH. Both stay pinned."), with LC-05 and LC-06 decided together.

### LC-06: a bare `import outbound_privacy` after a Client gives the Client's Gate class
State: stays-pinned. Wave 3 if released. Size L. Tests 1.

#### Brief

- module: llm-client (test) / outbound-privacy (source)   source file: libs/outbound-privacy/outbound_privacy.py (the only code that runs on a later bare import)   where: module level, lines 25-40 (each execution defines a new `Gate` class)
- tests: new-new/llm-client/tests/test_privacy_gaps.py :: OpenGaps.test_a_bare_import_after_a_client_is_the_clients_gate_class   (count: 1)
- now: `AssertionError: Gate(approval_ref='D-1', policy=None, _redact=None) is not an instance of <class 'outbound_privacy.Gate'>`
- wanted: with `outbound_privacy` not in sys.modules, build `lc.Client(OPT_OUT)`, then put the lib folder on sys.path and `import outbound_privacy`: `isinstance(client.privacy, outbound_privacy.Gate)`. Docstring: "Round-4 ruling (a) forbids taking or registering the lib by its bare name; importing before the first Client shares it."
- constraints: ruling (a): the lib is shared as one module object, "cached by the resolved path of the client-resolved file and loaded by path" (reliability progress.md:236), "never by bare name" (progress.md:288); a changed file is executed again (key includes the content hash); a failed execution leaves nothing; outbound-privacy's own tests (test_source_sha256_is_this_files_content; pickling tests near test_outbound_privacy.py:340); llm-eval's AuditT710 / ParkedAtTheRoundCap tests that load the lib with runpy (test_a_client_gate_loaded_outside_sys_modules_still_wins_over_an_eval_opt_out).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LC -k test_a_bare_import_after_a_client_is_the_clients_gate_class
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LC
  .superpowers/sdd/2026-12-30-known-defects/bin/chk OP
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LE
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 3/3 LK
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: not on master: the outbound-privacy lib and its `Gate` class do not exist at 15a6e0f (the origin check could not run "Task 5's two `Gate` items (the lib is new)" there). pin-report.md row Task 5 F2 (NEW_CODE). Was: introduced.
- effect: other (isinstance false for a valid gate)
- size: L — llm_client cannot register the bare name (ruling (a)); the remaining design is class identity decided by the lib itself (by file and content), which touches every check on Gate.
- after / same function as: none (but see LC-05)
- doubt: parked twice as "a fix would add behaviour, not remove a check" (progress.md:510, :532). The wanted behaviour is reachable only by a class-identity design in the lib; if a cross-file change is needed (lib plus `_lib_file`), mark it `cross-file`. Recommend deciding LC-05 and LC-06 as one ruling before either is fixed.
- Stays pinned (Malik, 2026-12-30, answer 7: "HOLD BOTH. Both stay pinned."), with LC-05 and LC-06 decided together.

### OP-01: a policy whose llm rule is hmac is refused when the gate is loaded, naming the key
State: runs. Wave 4, run position 100. Size L. Tests 1.

#### Brief

- module: outbound-privacy   source file: libs/outbound-privacy/outbound_privacy.py   where: `load` lines 86-127 (the rules are tried on empty text only, line 123; hmac needs a key only when a value is redacted)
- tests: libs/outbound-privacy/tests/test_outbound_privacy.py :: Load.test_hmac_policy_without_a_key_is_refused_at_load   (count: 1)
- now: `AssertionError: PrivacyConfigError not raised`
- wanted: the fixture policy with `person_identifier` rules `{"llm": "hmac"}`: `load({"policy": <that file>, "approval_ref": "D-1"})` raises `op.PrivacyConfigError` and its message contains `key`. Docstring: "Wanted: refused when the gate is loaded, naming the missing key. Open: the Gate has no way to name a key yet."
- constraints: this atom also changes one passing test in another module's test file, and only that one: new-new/llm-eval/tests/test_llm_eval.py :: GapsPinnedByRulings.test_retained_preview_under_an_hmac_policy_with_no_key_writes_nothing asserts that `ev.preview_gate(cfg, Client())` loads without complaint (`assertIsNotNone`) and that `run_eval` raises `RedactError` with nothing written. After the fix `preview_gate` refuses that policy; the test is rewritten to assert that refusal and that nothing is written (its docstring already points here). test_llm_eval.py :: GapsPinnedByRulings.test_hmac_token_for_a_value_straddling_n_is_from_the_whole_value builds its keyed gate from redact directly and is not affected. Load.test_unknown_key_refused and the other Load tests keep their messages.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk OP -k test_hmac_policy_without_a_key_is_refused_at_load
  .superpowers/sdd/2026-12-30-known-defects/bin/chk OP
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LC
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LE
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 3/3 LK
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f) — 15a6e0f llm_client.py:546 ran the same empty-text check, which the lib took over; the lib file itself is new (absent at 15a6e0f).
- effect: robustness (a later RedactError in place of a load-time refusal; llm-eval pins that nothing is written meanwhile)
- size: L — choice: refuse every hmac rule for destination llm (no key can be named today), or give the Gate a key setting.
- after / same function as: none in this file; cross-file for the one llm-eval test (test file only).
- The inventory named a design choice: refuse every hmac rule for destination llm (no key can be named today), or give the Gate a key setting. The test's docstring ("Open: the Gate has no way to name a key yet") and the process review point to the first.
- Triage (process review, applied by decision 11): runs. The named llm-eval test edit is allowed by this block.

### OP-02: the lib resolves through its own copy of _kitpath
State: stays-pinned. Wave 3 if released. Size S. Tests 1.

#### Brief

- module: outbound-privacy   source file: libs/outbound-privacy/outbound_privacy.py   where: lines 30-33 (`from _kitpath import resolve` by bare name)
- tests: libs/outbound-privacy/tests/test_outbound_privacy.py :: OpenGaps.test_the_lib_uses_its_own_copy_of_kitpath   (count: 1)
- now: `AssertionError: Tuples differ: ('another-kit', '_kitpath.py') != ('outbound-privacy', '_kitpath.py')`
- wanted: with another kit's `_kitpath` already in `sys.modules`, a fresh execution of outbound_privacy.py takes `resolve` from `libs/outbound-privacy/_kitpath.py`. Docstring: "It is the kit-wide bootstrap pattern, the copies are held identical by a drift check, and it only matters for `load` without a resolver; left for a kit-wide change."
- constraints: callers that pass `resolver` (llm-client does) are unaffected and must stay so; the drift check that keeps `_kitpath.py` copies identical.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk OP -k test_the_lib_uses_its_own_copy_of_kitpath
  .superpowers/sdd/2026-12-30-known-defects/bin/chk OP
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LC
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LE
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 3/3 LK
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: not on master: the file is absent at 15a6e0f (NEW_CODE by the inventory's check); the bare-name import itself is the kit-wide pattern used at 15a6e0f (e.g. 15a6e0f llm_client.py:70). Was: introduced.
- effect: other
- size: S for this file; L if done kit-wide as the docstring asks.
- after / same function as: none
- doubt: the test's own docstring says this belongs to a kit-wide change; fixing one lib makes it differ from every other module's bootstrap. Recommend leaving it to that change.
- Stays pinned (decision 11): the test's own docstring leaves it for a kit-wide change of the bootstrap pattern.

### LK-01: statements "7" and 7 do not share one verdict
State: runs. Wave 1, run position 5. Size M. Tests 1.

#### Brief

- module: llmkit   source file: llmkit/provenance/judge.py   where: `build_parts` lines 61-75 (`texts = {s["id"]: s["text"] ...}` serializes `"7"` and `7` as one JSON key) and `judge_batch` lines 95-125 (`idmap` from the redacted keys)
- tests: llmkit/tests/test_provenance.py :: AuditRegressionTest.test_a_string_and_an_int_id_that_print_alike_do_not_replace_each_others_verdict   (count: 1)
- now: `AssertionError: 'supported' != 'unsupported'`
- wanted: items `{"id":"7", "Sales rose 60%." vs "Sales rose 5%."}`, `{"id":7, "Costs fell 10%." vs the same}`, `{"id":"8", ...}` judged with `fake_judge`: if `failures` is empty, `merge_runs([json.loads(json.dumps(out))])["7"]["verdict"]` is `"unsupported"`. Docstring: "either keep separate verdicts or are refused, so the merged run still says "7" is unsupported." The output is a JSON object keyed by id, so two ids that print alike cannot both survive `json.dumps`. The result must not depend on the order of `responses`: an order that happens to put the string id last must not be what makes the test pass.
- constraints: AuditRegressionTest.test_repeated_and_int_ids_are_accepted_again (audit row 20: repeated ids and an int id 7 alone are accepted, statements `{"a": "t2", "7": "t3"}`); test_an_ungated_runner_is_accepted_again (audit row 21: an ungated runner is accepted again); `judge_items` must not raise for this input (the test calls it outside assertRaises).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LK -k test_a_string_and_an_int_id_that_print_alike_do_not_replace_each_others_verdict
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 3/3 LK
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: worse than master: the origin check (A4) lists Task 6's "7"/7 item among the "introduced" labels that hold. pin-report.md row Task 6 F1 (REGRESSION). Was: introduced.
- effect: fail-open (certifies an unsupported statement as supported)
- size: M
- after / same function as: none
- Inventory's reading (facts review confirmed): only a refusal that lands in `failures` passes for the right reason.

### LK-02: under a privacy policy, a system prompt given through extra_args is redacted
State: runs. Wave 2, run position 27. Size L. Tests 1.

#### Brief

- module: llmkit   source file: llmkit/runners.py   where: `claude_cli` lines 195-215 and `_claude_cli_raw` line 225 (`argv += list(extra_args)` as given; docstring line 200 "extra_args go on the command line as given and are not redacted")
- tests: llmkit/tests/test_runners.py :: ExtraArgsRedactionTest.test_a_system_prompt_given_through_extra_args_is_redacted_under_a_policy   (count: 1)
- now: `AssertionError: 'alice.synthetic@example.test' unexpectedly found in "([..., '--append-system-prompt', 'Account contact: alice.synthetic@example.test'], 'Account contact: [EMAIL]')"`
- wanted: `claude_cli(cwd=".", run=FakeRun(), privacy=GATED, extra_args=["--append-system-prompt", "Account contact: <SECRET>"])` then `runner("Account contact: <SECRET>")`: the SECRET appears in neither argv nor the stdin input. Docstring: "text passed as `--append-system-prompt` in extra_args goes through the gate like the prompt does".
- constraints: test_runners.py :: test_allowed_extra_args_reach_argv_unchanged (UNDER a policy, `("--bare", "--verbose", "--max-turns", "3", "--fallback-model", "sonnet-4.5:x")` reach argv unchanged); test_extra_args_reach_argv_as_given (opt-out: audit ruling "extra_args is not an allowlist (the base took anything)"); test_session_persistence_opt_out_is_allowed; test_model_is_passed_through_as_at_the_base; the docstring sentence at line 200 changes.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LK -k test_a_system_prompt_given_through_extra_args_is_redacted_under_a_policy
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 3/3 LK
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f) — pin-report.md row Task 6 F2 SAME_AT_BASE.
- effect: fail-open (personal data on the command line, visible to other local users)
- size: L — choice: redact every extra_args entry under a policy, or only the values of flags that carry prompt text.
- after / same function as: none

### LK-03: no closure of a gated runner reaches the inner runner
State: stays-pinned. Wave 3 if released. Size L. Tests 1.

#### Brief

- module: llmkit   source file: llmkit/runners.py   where: `gated` lines 165-192 (`call`, `send_parts` close over `runner`) and `_GatedRunner` lines 146-162
- tests: llmkit/tests/test_runners.py :: CoverageTest.test_no_route_from_a_gated_runner_reaches_the_inner_runner   (count: 1)
- now: `AssertionError: unexpectedly identical: <function recording.<locals>.inner ...>`
- wanted: walking `__closure__` cells from `runner._call` and `runner._send_parts`, no cell content is the inner runner. Docstring: "the inner runner stays reachable through private slots and function closures ... Python has no private memory."
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LK -k test_no_route_from_a_gated_runner_reaches_the_inner_runner
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 3/3 LK
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: not on master: `gated` is absent at 15a6e0f (NEW_CODE by the inventory's check); parked at the round cap. Was: introduced.
- effect: other (in-process bypass of the gate)
- size: L
- after / same function as: same function as LK-04, LK-05 (`gated` / `_GatedRunner`)
- doubt: should not be fixed as stated. The walk only follows `__closure__` cells, so hiding the runner one level down (in a tuple or dict in a cell) passes the test without closing any route. In-process code is trusted elsewhere in the run record (progress.md:506, lane t8 CONFLICT row 5; llm-client's "trust boundary" pickle ruling). Recommend recording this as a documented limit and dropping the expected failure.
- Stays pinned (Malik, 2026-12-30, answer 9: "KEEP PINNED. Nothing changes (the docstring is not touched)."). The `_GatedRunner` docstring that LK-04's test shows false is left as it is, by that answer.

### LK-04: the gate cannot be swapped by writing the closure cell of `.redact`
State: stays-pinned. Wave 3 if released. Size M. Tests 1.

#### Brief

- module: llmkit   source file: llmkit/runners.py   where: `gated` lines 177-192 (`redact` closes over `gate`; `call` and `send_parts` reach the gate only through `redact`)
- tests: llmkit/tests/test_runners.py :: CoverageTest.test_the_gate_cannot_be_swapped_through_the_public_redact_attribute   (count: 1)
- now: `AssertionError: 'alice.synthetic@example.test' unexpectedly found in 'alice.synthetic@example.test'`
- wanted: after setting every `runner.redact.__closure__` cell to an object whose `redact_text` returns its input (errors on assignment ignored), `runner(SECRET)` still sends no SECRET. Docstring: "_GatedRunner's docstring ("none holds the inner runner, the gate ...") is wrong on this point."
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LK -k test_the_gate_cannot_be_swapped_through_the_public_redact_attribute
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 3/3 LK
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: not on master: `gated` is absent at 15a6e0f (NEW_CODE by the inventory's check); parked at the round cap. Was: introduced.
- effect: other (in-process bypass of the gate)
- size: M
- after / same function as: same function as LK-03, LK-05
- doubt: as LK-03: closure cells are writable in CPython; the test can be passed by making the sending path not read the cell `.redact` exposes, but any other cell stays writable. If kept, fix the `_GatedRunner` docstring claim the test names in any case.
- The doubt in full: closure cells are writable in CPython; the test can be passed by making the sending path not read the cell `.redact` exposes, but any other cell stays writable. In-process code is trusted (reliability progress.md:506: "the only input that reaches the difference is a Runner reused by in-process code, which is trusted"). If kept, the `_GatedRunner` docstring claim the test names is false and should be fixed in any case.
- Stays pinned (Malik, 2026-12-30, answer 9: "KEEP PINNED. Nothing changes (the docstring is not touched)."). The `_GatedRunner` docstring that LK-04's test shows false is left as it is, by that answer.

### LK-05: `object.__setattr__` cannot replace a gated runner's `_call`
State: stays-pinned. Wave 3 if released. Size M. Tests 1.

#### Brief

- module: llmkit   source file: llmkit/runners.py   where: `_GatedRunner.__init__` lines 151-154 and `__call__` line 157-158 (`self._call` is a plain attribute)
- tests: llmkit/tests/test_runners.py :: CoverageTest.test_a_slot_cannot_be_overwritten   (count: 1)
- now: `AssertionError: 'alice.synthetic@example.test' unexpectedly found in 'alice.synthetic@example.test'`
- wanted: after `object.__setattr__(runner, "_call", <ungated lambda>)` (AttributeError/TypeError ignored), `runner(SECRET)` sends no SECRET. Docstring: "replaces the gated call with an ungated one."
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LK -k test_a_slot_cannot_be_overwritten
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 3/3 LK
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: not on master: `gated` is absent at 15a6e0f (NEW_CODE by the inventory's check); parked at the round cap. Was: introduced.
- effect: other (in-process bypass of the gate)
- size: M
- after / same function as: same function as LK-03, LK-04
- doubt: as LK-03: `object.__setattr__` bypasses any `__setattr__` guard; passing the test means `__call__` must not read the attribute it writes, which moves the reference, not the route.
- The doubt in full: `object.__setattr__` bypasses any `__setattr__` guard; passing the test means `__call__` must not read the attribute it writes, which moves the reference, not the route. In-process code is trusted (reliability progress.md:506).
- Stays pinned (Malik, 2026-12-30, answer 9: "KEEP PINNED. Nothing changes (the docstring is not touched)."). The `_GatedRunner` docstring that LK-04's test shows false is left as it is, by that answer.

### LE-01: a card cut short by an overlapping detection does not show its digits in the preview
State: runs. Wave 2, run position 28. Size M. Tests 1.

#### Brief

- module: llm-eval   source file: new-new/llm-eval/llm_eval.py   where: `retained` lines 362-383 (spans come from the whole text, where an email starting in the card's last group takes those digits, so the card is not a span; the second pass over the cut text redacts only what is left)
- tests: new-new/llm-eval/tests/test_llm_eval.py :: ParkedAtTheRoundCap.test_a_card_cut_short_by_an_overlapping_detection_is_not_exposed   (count: 1)
- now: `AssertionError: '4111' unexpectedly found in '<281 spaces>4111 1111 1111 [EMAIL]'`
- wanted: gate from `ParkedAtTheRoundCap.POLICY`; `ev.retained(gate, " " * 281 + "4111 1111 1111 1111-abc@example.test", 300)` contains neither `4111` nor `1111`.
- constraints: retained's docstring promises ("No character at original position n or later appears"; a span starting before n is replaced whole); TwoPassRedactionTests.test_preview_cut_inside_a_hyphenated_card_is_redacted_after_the_cut; GapsPinnedByRulings.test_hmac_token_for_a_value_straddling_n_is_from_the_whole_value (a straddling span's replacement is the whole value's token, never a fragment's); GapsPinnedByRulings.test_a_kept_span_straddling_n_is_cut_at_n; ScorerDetailLeakTests (output kept out of every file).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LE -k test_a_card_cut_short_by_an_overlapping_detection_is_not_exposed
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LE
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f), by my reading: at 15a6e0f the preview was `out.text[:300]` unredacted (15a6e0f llm_eval.py:544), so the digits showed there too. Found at e835b3c (F2) on branch code; not classed against the base in the run record.
- effect: fail-open (leaks card digits into a retained file)
- size: M
- after / same function as: same function as LE-02 (`retained`). One change may pass both (same mechanism); do them in sequence and keep them separate if not.
- Inventory's observation (not for the seats): for that text `gate.redact_text(text[:300])` is `<281 spaces>[CARD]`, so the cut text alone detects the card.
- LE-01 and LE-02 share a mechanism; one change may pass both (see "Predicted closed-by pairs").

### LE-02: an IBAN cut by an overlapping phone detection is redacted whole in the preview
State: runs. Wave 2, run position 29. Size M. Tests 1.

#### Brief

- module: llm-eval   source file: new-new/llm-eval/llm_eval.py   where: `retained` lines 362-383 (the whole-text spans contain only `(281, 295, '[PHONE]')` inside the IBAN; the gate's own whole-text redaction also gives `IBAN: ES91 2100 [PHONE] 1332`)
- tests: new-new/llm-eval/tests/test_llm_eval.py :: ParkedAtTheRoundCap.test_an_iban_cut_by_an_overlapping_phone_detection_is_redacted_whole   (count: 1)
- now: `AssertionError: '...unchanged.\n\nIBAN: ES91 2100 [PHONE] 1332' != '...unchanged.\n\nIBAN: [IBAN]'`
- wanted: the 312-character reply ending `IBAN: ES91 2100 0418 4502 0005 1332 EUR 1250.00`, gate from `preview_gate` with `libs/outbound-privacy/tests/fixtures/policy.json`: `ev.retained(gate, reply, 300) == gate.redact_text(reply[:300])`, which ends `IBAN: [IBAN]`.
- constraints: retained's docstring promises ("No character at original position n or later appears"; a span starting before n is replaced whole); TwoPassRedactionTests.test_preview_cut_inside_a_hyphenated_card_is_redacted_after_the_cut; GapsPinnedByRulings.test_hmac_token_for_a_value_straddling_n_is_from_the_whole_value (a straddling span's replacement is the whole value's token, never a fragment's); GapsPinnedByRulings.test_a_kept_span_straddling_n_is_cut_at_n; ScorerDetailLeakTests (output kept out of every file). The exact equality with `redact_text(reply[:300])` holds here because no span straddles 300; the hmac straddling test still wants the whole value's token where one does.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LE -k test_an_iban_cut_by_an_overlapping_phone_detection_is_redacted_whole
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LE
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f) — pin-report.md row Task 7 F2 SAME_AT_BASE (and the base preview was unredacted).
- effect: fail-open (leaks IBAN digits)
- size: M
- after / same function as: same function as LE-01

### LE-03: a hand-built Gate with a blank approval reference does not turn retention on
State: held-question (question 14). Wave 1 if released. Size S. Tests 1.

#### Brief

- module: llm-eval   source file: new-new/llm-eval/llm_eval.py   where: `preview_gate` lines 948-963 (a client's `privacy` is used as given, lines 956-958, without checking its `approval_ref`)
- tests: new-new/llm-eval/tests/test_llm_eval.py :: ParkedAtTheRoundCap.test_a_gate_with_a_blank_approval_ref_is_not_a_privacy_decision   (count: 1)
- now: `AssertionError: ConfigError not raised`
- wanted: a client whose `privacy` is `outbound_privacy.Gate(approval_ref=" ", policy=None, _redact=None)`: `ev.preview_gate({"retain_output_preview": True}, client)` raises `ev.ConfigError`. Docstring: "Gate's constructor accepts a blank approval_ref that `load` refuses ... such a hand-built opt-out turns retention on with no decision."
- constraints: ParkedAtTheRoundCap.test_a_client_gate_loaded_outside_sys_modules_still_wins_over_an_eval_opt_out must still pass: a gate from a runpy-loaded copy of the lib (another Gate class) is used as given (audit t7-10), so the rule holds for a gate of any Gate class. `load`'s own message for a blank ref ("privacy.approval_ref must name the decision ...") is the wording to match. libs/outbound-privacy is not changed (one source file).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LE -k test_a_gate_with_a_blank_approval_ref_is_not_a_privacy_decision
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LE
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: not on master: there is no preview gate at 15a6e0f, and outbound-privacy's `Gate` does not exist there (NEW_CODE by the inventory's check); found at e835b3c F3. Was: introduced.
- effect: fail-open (keeps unredacted previews with no recorded decision)
- size: S
- after / same function as: none
- Inventory's reasoning on placement: the fix belongs in `preview_gate`, not in Gate's constructor; the test builds the Gate before calling `preview_gate`, so a constructor that raises would error the test instead. The check reads `approval_ref` and does not depend on the Gate class.
- Question 14 (verify-plan-v2.md, defect 3): its input is a hand-built `Gate` (the docstring: "such a hand-built opt-out"), an object the caller's own code builds, which the trust boundary lists as trusted; the fix is a check for that input, which "Smallest change" forbids without a ruling. Out of the run order until Malik answers. If released: wave 1 by its labels, at the end of the wave before DOC-01, as an owner-ruled exception to the trusted-input rule.

### DQ-01: an "unclassified here" row for `sales..orders_view` does not clear the column on `sales.orders_view`
State: runs. Wave 2, run position 32. Size S. Tests 1.

#### Brief

- module: dq-assert   source file: new-new/dq-assert/dq_assert.py   where: `_name_parts` lines 368-371 with `_NAME_PART` line 359 (the regex has no match for an empty part, so `sales..orders_view` and `sales.orders_view` both give `['sales', 'orders_view']`)
- tests: new-new/dq-assert/tests/test_dq_assert.py :: AmbiguousSampleTests.test_an_empty_schema_component_does_not_clear_a_column_for_another_object   (count: 1)
- now: `AssertionError: Regex didn't match: '^sha256:[0-9a-f]{16}$' not found in 'alice.synthetic@example.test'`
- wanted: check table `sales.orders_view`; rows `("customers", "email", ["person_identifier"])` and `("sales..orders_view", "email", [])`: the sample's `email` matches `^sha256:[0-9a-f]{16}$`. Docstring: "an "unclassified here" row for `sales..orders_view` (an empty schema part) is not the object `sales.orders_view`".
- constraints: AmbiguousSampleTests: test_quoted_dot_spellings_of_one_object_clear_each_other (`"a.b"`, `[a.b]`, `` `a.b` `` one object), test_a_quoted_dot_schema_is_not_the_same_object_as_its_parts, test_clearance_for_another_schemas_object_is_not_clearance, test_sample_shown_when_explicitly_unclassified_here, the fold test above them (`S.Orders_View` cleared by `s.orders_view`).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DQ -k test_an_empty_schema_component_does_not_clear_a_column_for_another_object
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DQ
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f) — pin-report.md row Task 7 F1 SAME_AT_BASE.
- effect: fail-open (shows a classified value raw)
- size: S
- after / same function as: none (DQ-02 is in the caller, `_classified_here_or_unknown`)

### DQ-02: a whole name quoted two ways clears its own unclassified column
State: runs. Wave 3, run position 63. Size S. Tests 1.

#### Brief

- module: dq-assert   source file: new-new/dq-assert/dq_assert.py   where: `_classified_here_or_unknown` lines 382-395 (`here = classes.rows_for(column, obj)` uses column-classify's `object_key`, which splits on the dot inside quotes: `'"orders.2026"'` → `'2026"'`, `'[orders.2026]'` → `'2026]'`, so the clearing row is never in `here`)
- tests: new-new/dq-assert/tests/test_dq_assert.py :: AmbiguousSampleTests.test_a_whole_name_quoted_two_ways_clears_its_own_unclassified_column   (count: 1)
- now: `AssertionError: 'sha256:d5583d4a0374a713' != 'alice.synthetic@example.test'`
- wanted: check table `"orders.2026"`; rows `("customers", "email", ["person_identifier"])` and `("[orders.2026]", "email", [])`: the sample's `email` is `alice.synthetic@example.test`. Docstring: "a check on `"orders.2026"` and an "unclassified here" row for `[orders.2026]` name one object ... so the value shows".
- constraints: AmbiguousSampleTests: test_quoted_dot_spellings_of_one_object_clear_each_other (`"a.b"`, `[a.b]`, `` `a.b` `` one object), test_a_quoted_dot_schema_is_not_the_same_object_as_its_parts, test_clearance_for_another_schemas_object_is_not_clearance, test_sample_shown_when_explicitly_unclassified_here, and the fold test above them (`S.Orders_View` cleared by `s.orders_view`); test_sample_hidden_when_classified_on_other_object and test_sample_hidden_when_check_has_no_table; the fail-closed ruling in the docstring above it (a bare name is not cleared by a qualified row). column-classify (`new stuff/column-classify`) is not changed: its `object_key` feeds `rows_for` for every caller.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DQ -k test_a_whole_name_quoted_two_ways_clears_its_own_unclassified_column
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DQ
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: worse than master: the origin check (A4) lists Task 7's "quoted two ways" item among the "introduced" labels that hold. pin-report.md row Task 7 F3 (REGRESSION). Was: introduced.
- effect: other (over-hides a value the classification lets show)
- size: S — keep it in dq_assert.py (search the column's rows with `_same_object`); changing column-classify's `object_key` would be a second module (`new stuff/column-classify`) and change `rows_for` for every caller.
- after / same function as: none (calls DQ-01's `_name_parts` through `_same_object`; independent, but run DQ-01's test after DQ-02 and vice versa)
- Inventory's suggestion: keep it in dq_assert.py, searching the column's rows with `_same_object`.

### WR-01: a python target whose import raises SystemExit does not escape the run
State: runs. Wave 2, run position 33. Size S. Tests 1.

#### Brief

- module: workflow-runner   source file: new-new/workflow-runner/workflow_runner.py   where: `Runner.run_step` lines 763-775 (`except Exception` does not catch SystemExit raised by `load_target` → `importlib.import_module`, lines 558-563, called from `dispatch` line 841)
- tests: new-new/workflow-runner/tests/test_workflow_runner.py :: TestCoverageGaps.test_target_import_raising_system_exit_does_not_escape_open_gap   (count: 1)
- now: `AssertionError: SystemExit(0) is not None` — `start` raises SystemExit(0), so the CLI can exit 0.
- wanted: a module that runs `raise SystemExit(0)` at import, as the target of a python step with `idempotency_key` and `"dedupes": true`: `runner.start(run_id="r1")` raises nothing. Docstring: "escapes run_step (it catches Exception only), so the CLI can exit with that code, even 0."
- constraints: TestCoverageGaps.test_target_import_lets_keyboard_interrupt_through (KeyboardInterrupt still propagates). The test does not pin the step's resulting status; with `dedupes: true` today's rule retries then fails, and the effect row must not be left `started` for a step that never ran.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk WR -k test_target_import_raising_system_exit_does_not_escape_open_gap
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 0/1 WR
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f) — docstring "the same at 15a6e0f".
- effect: fail-open (a run whose step never ran can end the process with exit 0)
- size: S
- after / same function as: same function as WR-05, WR-06, WR-07, WR-08 (`run_step` except branch) and WR-05/06/07 touch `dispatch`

### WR-02: a python step's own non-null idempotency_key argument reaches the target as written
State: runs. Wave 1, run position 6. Size S. Tests 1.

#### Brief

- module: workflow-runner   source file: new-new/workflow-runner/workflow_runner.py   where: `Runner.dispatch` lines 840-845 (`if key and declares_keyword(fn, "idempotency_key"): kwargs["idempotency_key"] = key` overwrites the step's own argument)
- tests: new-new/workflow-runner/tests/test_workflow_runner.py :: TestCoverageGaps.test_python_step_own_idempotency_key_argument_is_passed_as_written_open_gap   (count: 1)
- now: `AssertionError: {'241fe693...': '42', '<another hash>': '42'} != {'order-42': '42'}`
- wanted: a write python step (no step-level idempotency_key) whose target `charge(order, ledger, idempotency_key)` declares the key and whose args include `"idempotency_key": "order-{{params.order}}"`; runs r1 and r2 with `order=42` both succeed and the ledger is exactly `{"order-42": "42"}`. Docstring: "a step whose args hold a non-null idempotency_key should hand the target that value, not the runner's hash".
- constraints: the first fix of this defect was reverted at d844713 because it let `{"idempotency_key": null}` in a step's args switch deduplication off (reliability progress.md:487: "the fix pass's F1 change let a null key in a step's args switch deduplication off. Reverted, not patched"). TestCoverageGaps.test_null_idempotency_key_in_args_does_not_switch_dedupes_off (with `"dedupes": true`, args `{"idempotency_key": null}`, the target gets the runner's key on both attempts) must keep passing. Ruling (this plan): an empty-string key in args counts as absent, as the cmd branch already treats the step's own `WORKFLOW_IDEMPOTENCY_KEY` (lines 815-816: it wins unless it is None or ""). The key rule stands: "the key is passed only when the called callable itself declares idempotency_key (follow_wrapped=False; **kwargs is not a declaration)" (progress.md:249). Also keep: test_key_goes_to_the_decorator_that_declares_it, test_var_kwargs_is_not_a_declaration_of_the_key, test_python_retry_calls_a_replacement_target_as_loaded, test_dedupes_target_without_the_key_is_called, test_cached_step_with_partial_target_gets_the_key_it_declares.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk WR -k test_python_step_own_idempotency_key_argument_is_passed_as_written_open_gap
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 0/1 WR
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: worse than master: the origin check (A4) lists Task 8's own-key item among the "introduced" labels that hold. pin-report.md row Task 8 F2 ("the step's own key argument is overwritten"); pass-1 F1; its first fix was reverted at d844713 (progress.md:487 "FIX_REGRESSION — the fix pass's F1 change let a null key in a step's args switch deduplication off. Reverted, not patched"). Was: introduced.
- effect: fail-open (a destination that deduplicates on the author's key is charged twice)
- size: S
- after / same function as: same function as WR-03 (`declares_keyword` call site), WR-06 (`dispatch` python branch)
- The reverted change was `if key and declares and "idempotency_key" not in kwargs:` (git show d844713 -- new-new/workflow-runner/workflow_runner.py).
- Rulings: progress.md:497 kept it parked in the audit round ("reverted once; a second fix is not allowed"); progress.md:490 (user, 2026-12-29: "known defects fixed before Phase 3 starts") reopens it.

### WR-03: the key reaches a target behind a functools.wraps decorator
State: stays-pinned. Wave 4 if released. Size M. Tests 1.

#### Brief

- module: workflow-runner   source file: new-new/workflow-runner/workflow_runner.py   where: `declares_keyword` lines 119-129 (`inspect.signature(fn, follow_wrapped=False)`; a bare `**kwargs` is not a declaration)
- tests: new-new/workflow-runner/tests/test_workflow_runner.py :: TestCoverageGaps.test_key_reaches_target_behind_functools_wraps_decorator   (count: 1)
- now: `AssertionError: 'None' != "'899f4d88...'"` — the wrapper `(*args, **kwargs)` gets no key.
- wanted: target `wsend(path, idempotency_key=None)` under a `functools.wraps` decorator whose wrapper is `(*args, **kwargs)`; write step with `idempotency_key: "k1"`, `"dedupes": true`: the run succeeds and the file holds `repr(<the step's idem_key>)`. Docstring: "the task text says the key goes to a python step "only when the target function accepts it (checked with inspect.signature)"".
- constraints: the ruling at progress.md:249: "the key is passed only when the called callable itself declares idempotency_key (follow_wrapped=False; **kwargs is not a declaration)", restated in the module docstring lines 36-38 and the `declares_keyword` docstring; passing tests test_var_kwargs_is_not_a_declaration_of_the_key and test_key_goes_to_the_decorator_that_declares_it pin that rule. The test's docstring is stale: "dedupes": true is no longer refused (the preflight was removed in audit d844713, row 3).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk WR -k test_key_reaches_target_behind_functools_wraps_decorator
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 0/1 WR
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f) — pin-report.md row Task 8 F1 SAME_AT_BASE.
- effect: other (no key reaches a target that declares one; retries are not deduplicated)
- size: M
- after / same function as: WR-04 edits the same function (`declares_keyword`)
- doubt: the wanted behaviour reverses a ruling (progress.md:249), which chose not to follow `__wrapped__` because a decorator may be the one that takes the key and `**kwargs` may forward it somewhere that rejects it. Needs a new ruling before any fix; recommend not fixing as written.
- Stays pinned (Malik, 2026-12-30, answer 12: "LEAVE IT PINNED. The test stays an expected failure; the ruling stays in force; nothing is deleted."). The key rule of reliability progress.md:249 stands: "the key is passed only when the called callable itself declares idempotency_key (follow_wrapped=False; **kwargs is not a declaration)".

### WR-04: on Python 3.14 a target with a TYPE_CHECKING-only annotation still runs
State: runs. Wave 3, run position 64. Size S. Tests 1.

#### Brief

- module: workflow-runner   source file: new-new/workflow-runner/workflow_runner.py   where: `declares_keyword` lines 125-128 (`inspect.signature` evaluates the lazy annotation and raises NameError; only TypeError and ValueError are caught, so the step goes to needs_review)
- tests: new-new/workflow-runner/tests/test_workflow_runner.py :: TestCoverageGaps.test_a_target_with_a_type_checking_only_annotation_still_runs   (count: 1)
- now (3.14): `AssertionError: 'needs_review' != 'succeeded'`. On 3.9 the test is skipped (`skipUnless(sys.version_info >= (3, 14))`; suite count shows skip=1, xf=7 on 3.9.6).
- wanted: target `publish(payload: Mapping[str, str])` with `Mapping` imported only under `typing.TYPE_CHECKING`; step args `{"payload": {"id": "42"}}`: the run succeeds and the step's output is `"42"`.
- constraints: a target that DOES declare `idempotency_key` and also has an unresolvable annotation must still get the key (a fix that maps NameError to "does not declare" would silently drop it for a dedupes target); test_cached_step_with_unsignaturable_builtin_gets_no_key (TypeError/ValueError → no key) stays. Must behave on 3.9, where such annotations raise at `def` time in the target module.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`): The pinned test runs on 3.14 only (on 3.9 it is skipped by its own `skipUnless`, which is the named skip of the suite line).
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk --py 314 WR -k test_a_target_with_a_type_checking_only_annotation_still_runs
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 0/1 WR
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: worse than master: the origin check (A4) lists Task 8's TYPE_CHECKING-on-3.14 item among the "introduced" labels that hold; progress.md:598 correction ("exit 0 at 15a6e0f, so it is a REGRESSION"); classes.txt says UNPROVED (broken proof under the classifier). Was: introduced.
- effect: refuses-valid
- size: S
- after / same function as: same function as WR-03 (`declares_keyword`)

### WR-05: a write step whose target module is missing fails without review
State: runs. Wave 3, run position 65. Size S. Tests 1.

#### Brief

- module: workflow-runner   source file: new-new/workflow-runner/workflow_runner.py   where: `Runner.run_step` lines 763-770 (every non-NotApplied exception of a cached non-read step without `dedupes: true` goes to needs_review) with `dispatch` line 841 / `load_target` line 563 (the ImportError)
- tests: new-new/workflow-runner/tests/test_workflow_runner.py :: TestCoverageGaps.test_write_step_with_missing_module_fails_without_review   (count: 1)
- now: `AssertionError: 'needs_review' != 'failed'`
- wanted: write python step with target `<mod>_absent:send`: `start` returns `"failed"`. Docstring: "an ImportError means the step never ran, yet a write step goes to needs_review because every non-NotApplied exception is treated as ambiguous."
- constraints: the ambiguous-failure rule for anything that may have acted (TestCoverageGaps and earlier classes: test_python_retry_calls_a_replacement_target_as_loaded, test_dedupes_python_target_without_the_key_keeps_the_retry, test_write_cmd_with_invalid_utf8_stderr_at_exit_0_needs_review); an ImportError raised INSIDE a target that already acted is not "never ran", so the distinction is where the import fails (loading the target vs calling it). The effect row must not stay `started` for a step that failed this way (run_step lines 785-786 delete it on a plain failure). Docstring lines 16-31 state the rule; adjust its wording if the classification changes.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk WR -k test_write_step_with_missing_module_fails_without_review
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 0/1 WR
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: worse than master: the origin check (F6): "the three tests (`test_write_step_with_missing_module_fails_without_review`, `..._bad_arguments_...`, `test_write_cmd_with_missing_binary_...`) pass on 15a6e0f's workflow_runner.py: `start()` returns `failed`. They fail at 19731de. 1eaba75 ("ambiguous write failures go to review") introduced the behaviour." Was: introduced (unclassed, by reading).
- effect: other (a step known not to have run waits for a person and `--force`)
- size: S
- after / same function as: same function as WR-01, WR-06, WR-07, WR-08 (`run_step`)

### WR-06: a write step whose arguments the target does not accept fails without review
State: runs. Wave 3, run position 66. Size M. Tests 1.

#### Brief

- module: workflow-runner   source file: new-new/workflow-runner/workflow_runner.py   where: `dispatch` lines 840-845 (`fn(**kwargs)` raises TypeError while binding, before the body runs) and `Runner.run_step` lines 763-770 (every non-NotApplied exception of a cached non-read step without `dedupes: true` goes to needs_review)
- tests: new-new/workflow-runner/tests/test_workflow_runner.py :: TestCoverageGaps.test_write_step_with_bad_arguments_fails_without_review   (count: 1)
- now: `AssertionError: 'needs_review' != 'failed'`
- wanted: write python step, target `<mod>:bump`, args `{"nope": 1}`: `start` returns `"failed"`. Docstring: "arguments the target does not accept fail before it runs, yet a write step goes to needs_review."
- constraints: the ambiguous-failure rule stays for anything that may have acted (test_python_retry_calls_a_replacement_target_as_loaded, test_dedupes_python_target_without_the_key_keeps_the_retry, test_write_cmd_with_invalid_utf8_stderr_at_exit_0_needs_review); the effect row must not stay `started` for a step that failed this way (run_step lines 785-786 delete it on a plain failure); docstring lines 16-31 state the rule, and its wording is adjusted if the classification changes. A TypeError raised inside a target that already acted is not "never ran". A target whose signature cannot be inspected is called as today (test_cached_step_with_unsignaturable_builtin_gets_no_key). Positional-only and **kwargs targets keep working (test_var_kwargs_is_not_a_declaration_of_the_key, test_python_list_args_are_not_coerced_into_kwargs).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk WR -k test_write_step_with_bad_arguments_fails_without_review
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 0/1 WR
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: worse than master: by the same run as WR-05 (the origin check, F6: this atom's test passes on 15a6e0f's workflow_runner.py, where `start()` returns `failed`, and fails at 19731de; 1eaba75 introduced the behaviour). Was: introduced (unclassed, by reading).
- effect: other
- size: M — a binding TypeError must be told apart from a TypeError raised inside a target that already acted (bind before calling, rather than reading the exception).
- after / same function as: same function as WR-02 (`dispatch` python branch), WR-05, WR-07 (`run_step`)
- Inventory's suggestion: bind before calling, rather than reading the exception.

### WR-07: a write cmd step whose binary does not exist fails without review
State: runs. Wave 3, run position 67. Size S. Tests 1.

#### Brief

- module: workflow-runner   source file: new-new/workflow-runner/workflow_runner.py   where: `dispatch` cmd branch lines 818-821 (`subprocess.run` raises FileNotFoundError before any process starts) and `Runner.run_step` lines 763-770 (every non-NotApplied exception of a cached non-read step without `dedupes: true` goes to needs_review)
- tests: new-new/workflow-runner/tests/test_workflow_runner.py :: TestCoverageGaps.test_write_cmd_with_missing_binary_fails_without_review   (count: 1)
- now: `AssertionError: 'needs_review' != 'failed'`
- wanted: write cmd step with `argv: [<tmp>/no-such-binary]`: `start` returns `"failed"`. Docstring: "a binary that does not exist never ran, yet a write cmd step goes to needs_review."
- constraints: the ambiguous-failure rule stays for anything that may have acted (test_python_retry_calls_a_replacement_target_as_loaded, test_dedupes_python_target_without_the_key_keeps_the_retry, test_write_cmd_with_invalid_utf8_stderr_at_exit_0_needs_review); the effect row must not stay `started` for a step that failed this way (run_step lines 785-786 delete it on a plain failure); docstring lines 16-31 state the rule, and its wording is adjusted if the classification changes. Signal-kill and timeout rules stay (test_signal_killed_cached_read_step_is_retried, test_signal_killed_dedupes_write_cmd_is_retried, StepTimeout goes to needs_review).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk WR -k test_write_cmd_with_missing_binary_fails_without_review
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 0/1 WR
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: worse than master: by the same run as WR-05 (the origin check, F6: this atom's test passes on 15a6e0f's workflow_runner.py, where `start()` returns `failed`, and fails at 19731de; 1eaba75 introduced the behaviour). Was: introduced (unclassed, by reading).
- effect: other
- size: S
- after / same function as: same function as WR-05, WR-06 (`run_step`)

### WR-08: an exception message holding a lone surrogate still records needs_review
State: runs. Wave 4, run position 101. Size S. Tests 1.

#### Brief

- module: workflow-runner   source file: new-new/workflow-runner/workflow_runner.py   where: `State.set_step` lines 465-469 (SQLite refuses the `error` text with UnicodeEncodeError), reached from `run_step` lines 767-768
- tests: new-new/workflow-runner/tests/test_workflow_runner.py :: TestCoverageGaps.test_exception_with_undecodable_text_still_records_needs_review   (count: 1)
- now: `AssertionError: Tuples differ: ('raised UnicodeEncodeError', 'running', 'running', ['started'], 'x') != ('needs_review', 'needs_review', 'needs_review', ['started'], 'x')`
- wanted: a write python step (`idempotency_key: "order42"`, `retry.max: 1`) whose target appends `x` and raises `RuntimeError` with a lone surrogate: `start` returns `"needs_review"`, run status `needs_review`, step status `needs_review`, effects `["started"]`, the log file `"x"` (one attempt, no retry).
- constraints: the stored message keeps the review text (`review_message`) and the exception's type; no other column of `steps` changes meaning; the same guard covers `fail()` (line 788-790), which also stores exception text.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk WR -k test_exception_with_undecodable_text_still_records_needs_review
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 0/1 WR
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master, by the code (relabelled from unknown): 15a6e0f's `State.set_step` (its lines 416-420) stored the exception text the same way. Adversary eed54e7 F3, parked (reliability progress.md:351-352: "F3 an exception with undecodable text prevents needs_review from being recorded").
- effect: robustness (run left `running`, a traceback)
- size: S
- after / same function as: same function as WR-01, WR-05..07 (`run_step` except branch) only through the call; the edit itself is in `State.set_step` (or the message built in `run_step`).

### MC-01: a mask-clone run that refuses, or only previews, leaves no new target database file
State: runs. Wave 4, run position 102. Size S. Tests 1.

#### Brief

- module: mask-clone   source file: new-new/mask-clone/mask_clone.py   where: `cmd_run` lines 471-532: `open_stores(args)` at line 483 (→ `DbStore.__init__` line 330, `self.mod.connect(dsn)`, which creates the SQLite file) runs before the tenant refusal (lines 486-492), the plan-not-in-source refusal (494-499) and the preview return (526-527)
- tests: no pinning test yet. The atom's first commit (tests only) writes new-new/mask-clone/tests/test_mask_clone.py :: SqliteTests.test_a_refused_or_preview_run_leaves_no_new_target_database as an expected failure (the kit's rule for gaps); it must fail at the base for the reason in "now". The second commit is the fix and removes the decorator. The controller runs the test at the tests-only commit, with the decorator removed in the working tree, and records that it fails for the reason in "now" (Step 3). The count check expects 0 change when green and +1 when reverted (BASE has no such test).   (count: 1)
- now (reproduced at HEAD with the SqliteTests fixtures, from the session scratchpad): preview `run --source-db src.sqlite --target-db tgt.sqlite` → exit 0 and `tgt.sqlite` exists, 0 bytes; a tenant refusal (`orders` without `tenant_id`, `--tenant-filter T-A --apply`) → exit 1, "REFUSED  orders: no tenant_id column and not in reference_tables ...", and `tgt.sqlite` exists, 0 bytes. A refusal raised before `open_stores` (`require_tenant_filter` without `--tenant-filter`, exit 2) leaves no file.
- wanted: when `run` exits non-zero, or exits 0 without `--apply`, a `--target-db` path that did not exist before the run does not exist after it; a target that existed before is left as it was. The CSV path already behaves so (test_preview_writes_nothing asserts the target folder does not exist). Ruling (this plan): README.md:99 says "when it refuses to run"; the preview case is included because the same `open_stores` call creates the file there.
- constraints: test_sqlite_run_and_verify and the keep-rule SQLite test (apply still writes and its manifest goes beside the target); CSV tests at test_mask_clone.py:236, 255, 316, 322, 359, 382, 437 (target folder not created); an existing target database must never be deleted by a refusal. Out of the bullet's scope but the same mechanism: `cmd_verify` also opens the target with `open_stores` and would create a missing one; note it, do not fold it in.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`): The first line runs once the atom's tests-only commit has written the test (before it, it reports `Ran 0 tests`).
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk MC -k test_a_refused_or_preview_run_leaves_no_new_target_database
  .superpowers/sdd/2026-12-30-known-defects/bin/chk MC
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f) — `git diff 15a6e0f HEAD -- new-new/mask-clone` is empty.
- effect: other (an empty file left at the target path; a later `verify` reads it as an empty target)
- size: S
- after / same function as: none

### PR-01: a stale lock entry is not reported as "file sha X differs from lock X" when the shas are equal
State: runs. Wave 4, run position 103. Size S. Tests 1.

#### Brief

- module: prompt-registry   source file: new-new/prompt-registry/prompt_registry.py   where: `Registry.verify` lines 338-339 (the lock-stale message; line 339 is the line the README cites, at f43e2ee and at HEAD), fed by `_stale` lines 268-290 (an entry is stale when version_lock reports CHANGED_IN_PLACE, or REMOVED plus ADDED for one id, which happens when only the lock's `version` differs)
- tests: no pinning test yet. The atom's first commit (tests only) writes new-new/prompt-registry/tests/test_prompt_registry.py :: LockThroughVersionLock.test_equal_shas_are_not_reported_as_differing as an expected failure; it must fail at the base for the reason in "now". The second commit is the fix and removes the decorator. The controller runs the test at the tests-only commit, with the decorator removed in the working tree, and records that it fails for the reason in "now" (Step 3). The count check expects 0 change when green and +1 when reverted (BASE has no such test).   (count: 1)
- now (reproduced at HEAD from the session scratchpad with the LockThroughVersionLock fixtures): set `prompts["golden-alpha"]["version"]` in the lock to `"0.9.0"` and nothing else; `verify()` gives `golden-alpha: file sha 0e7b3c45c93b differs from lock 0e7b3c45c93b`: two equal shas called different.
- wanted (ruling, this plan: the README gives only the line, and this is the misleading output that line produces): when the file's sha equals the lock's, the message names what does differ (the locked version against the file's version, or that version_lock reported a change) and does not say the shas differ.
- constraints: test_edit_in_place_is_lock_stale (`startswith("golden-alpha: file sha")`), test_version_bump_with_edit_is_lock_stale_not_missing (`"golden-alpha: file sha"` and `"differs from lock"` when the sha did change), test_uses_version_lock (a faked CHANGED_IN_PLACE with equal real shas must still give a message that `startswith("golden-alpha: file sha")`: either keep that prefix for the equal-sha case or change that assertion in the same atom and say so).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`): The first line runs once the atom's tests-only commit has written the test (before it, it reports `Ran 0 tests`).
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk PR -k test_equal_shas_are_not_reported_as_differing
  .superpowers/sdd/2026-12-30-known-defects/bin/chk PR
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f) — `git diff 15a6e0f HEAD -- new-new/prompt-registry` is empty.
- effect: robustness (a misleading message)
- size: S
- after / same function as: none
- doubt: the README says only "a misleading error message (`prompt_registry.py:339`)". The equal-sha message above is the misleading output I could produce from that line; confirm with whoever wrote the bullet before fixing.
- Triage (process review, applied by decision 11): runs. The equal-sha message is the only misleading output line 339 produces.

## Group C: agent-loop, llm-audit, llm-eval cost, serving path, CI tooling, guard-bash

### AL-S-01: cached reads and cache writes count toward max_tokens
State: runs. Wave 2, run position 34. Size S. Tests 2.

#### Brief

- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `_billed_tokens` (153-156), and its docstring, which says cached tokens are not counted
- tests: new-new/agent-loop/tests/test_agent_loop.py :: LoopTests.test_cached_tokens_count_toward_max_tokens, LoopTests.test_openai_fixture_cached_tokens_stop_the_run   (count: 2)
- now: only `input_tokens + output_tokens` count. With usage `{input 50, output 70, cache_read 30, cache_write 20}` and `max_tokens` 150, the run gives `('completed', 'model finished', [{'x': '1'}])`: the tool runs. On the openai fixture the result is `('completed', 'model finished', [{'key': 'a1'}], [150, 30], ['allow'])`.
- wanted: `cache_read` and `cache_write` count toward max_tokens. (1) The 170 tokens give `("budget_exhausted", "max_tokens 150 exceeded by step 1 (170 used)", [])`, and the tool does not run. (2) `usage={"cache_read": 60}` with `max_tokens` 100 and a request `max_tokens` of 80 gives request caps `[80, 40]`. (3) `usage={"cache_write": 100}` with `max_tokens` 100 makes one request only, and the status is `budget_exhausted`. On the openai fixture: `("budget_exhausted", "max_tokens 150 exceeded by step 1 (170 used)", [], [150], ["budget_stopped"])`. Docstring: "max_tokens counts input and output tokens only, so cached reads and writes do not stop a run. Wanted: they count."
- constraints: the report's `usage` keys stay the four in `USAGE_KEYS`. Pinned by `test_usage_counts_are_read_with_int_as_at_the_base`, which asserts the exact dict `{"input_tokens": 6, "output_tokens": 1, "cache_read": 1, "cache_write": 0}`. `test_unknown_usage_fields_are_ignored_as_before` (`cache_creation_input_tokens`, `service_tier`) must still complete. Not the money rule (tokens, not cost).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL -k test_cached_tokens_count_toward_max_tokens -k test_openai_fixture_cached_tokens_stop_the_run
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LA
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (15a6e0f). Docstring: "the same at 15a6e0f (audit d844713, fix round 1 ruling)". `git show 15a6e0f:new-new/agent-loop/agent_loop.py` `over()` compares `usage["input_tokens"] + usage["output_tokens"]`.
- effect: fail-open (relabelled from other): with cached tokens over the limit the loop sends a further model request and runs a tool that max_tokens should have stopped.
- size: S
- after / same function as: none. AL-S-02 is the same function and comes after this one.
- Inventory's trial: replacing `_billed_tokens` with the sum of the four counts turns exactly these two tests into unexpected successes, with no other change in the suite.

### AL-S-02: a 1-hour cache write counts toward max_tokens, and counts once
State: runs. Wave 2, run position 35. Size S. Tests 1.

#### Brief

- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `USAGE_KEYS` / `_read_usage` (148-199) and `_billed_tokens` (153-156). The comment at 148-149 says `cache_write_1h` is ignored.
- tests: new-new/agent-loop/tests/test_agent_loop.py :: LoopTests.test_one_hour_cache_writes_count_toward_max_tokens   (count: 1)
- now: `cache_write_1h` is never read. An llm-client anthropic reply with only `cache_creation.ephemeral_1h_input_tokens: 10` gives `usage.cache_write_1h == 10` and no `cache_write`. With `max_tokens` 5 the result is `('completed', [1], 2)`: the tool ran and two requests were made.
- wanted: (1) That reply stops the run before the tool, `assertStopped(..., "budget_exhausted")`, with reason exactly `"max_tokens 5 exceeded by step 1 (10 used)"`. (2) `usage={"input_tokens": 1, "cache_write": 10, "cache_write_1h": 10}` with `max_tokens` 12 gives request caps `[12, 1]`: 11 used, so the 1-hour part is counted once, as part of `cache_write`. Docstring: "Wanted: they count, a 1-hour write once." The tests pin two cases: `cache_write_1h` alone counts, and `cache_write_1h` next to `cache_write` adds nothing. They do not pin a rule for `cache_write_1h > cache_write`.
- constraints: `rep["usage"]` keeps its four keys (`test_usage_counts_are_read_with_int_as_at_the_base`, exact dict). If `cache_write_1h` is read, an unreadable value should fail closed like the other counts ("malformed usage: cache_write_1h=..."), as `_read_usage` does for the four keys. That is not pinned.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL -k test_one_hour_cache_writes_count_toward_max_tokens
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LA
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master. Docstring: "the same at 15a6e0f". The base read four keys only.
- effect: fail-open (relabelled from other): a 1-hour cache write over the limit does not stop the run, so a further request and a tool run happen that max_tokens should have stopped.
- size: S
- after / same function as: after AL-S-01 (same `_billed_tokens`)

### AL-S-03: the anthropic adapter counts a 5-minute and a 1-hour cache write when no aggregate is given
State: runs. Wave 2, run position 36. Size S. Tests 1.

#### Brief

- module: llm-client (the pinning test is in agent-loop)   source file: new-new/llm-client/anthropic/adapter.py   where: the `usage` dict, lines 56-62
- tests: new-new/agent-loop/tests/test_agent_loop.py :: LoopTests.test_anthropic_five_minute_and_one_hour_writes_both_count   (count: 1)
- now: a reply whose `usage.cache_creation` is `{"ephemeral_5m_input_tokens": 4, "ephemeral_1h_input_tokens": 4}`, with no `cache_creation_input_tokens`, gives `cache_write` absent and `cache_write_1h: 4`. With `max_tokens` 6 the result is `('completed', [1])`.
- wanted: `(rep["status"], ran) == ("budget_exhausted", [])`: all 8 write tokens count. Docstring: "the anthropic adapter keeps only the 1-hour part, so the loop counts 4 of 8 write tokens and runs the tool". When `cache_creation_input_tokens` is absent and `cache_creation` holds parts, `cache_write` must be their sum (4 + 4), and `cache_write_1h` stays the 1-hour part.
- constraints: when the aggregate is present, it stays `cache_write` as given. Pinned in new-new/llm-client/tests/test_llm_client.py:948-951 (`cache_creation_input_tokens` 100 with 60/40 parts gives `cache_write: 100, cache_write_1h: 40`). `norm_usage` keeps a cache count only when it is reported, so a reply with no cache fields still has no `cache_write`. llm-client prices `cache_write` (llm_client.py:206-214), so the priced cost of such a reply rises by the 5-minute part. Run llm-client's pricing tests. Not agent-loop's or llm-eval's cost reading, so it does not touch the money rule.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL -k test_anthropic_five_minute_and_one_hour_writes_both_count
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LC
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 3/3 LK
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master. `git show 15a6e0f:new-new/llm-client/anthropic/adapter.py` has the same three lines.
- effect: fail-open (relabelled from other): the loop sees half the write tokens and runs a tool the budget should have stopped.
- size: S
- after / same function as: after AL-S-01. The test passes only when the loop counts `cache_write`.
- doubt: the Anthropic API sends `cache_creation_input_tokens` alongside `cache_creation`. A reply with the parts and no aggregate is malformed or partial. A provider reply is on the untrusted side of the threat model, so the case is in scope, but it is unusual.
- Ruled (Malik, 2026-12-30, answer 3): YES, fix it; runs after AL-S-01.

### AL-S-04: an audit event's token counts can be read by llm-audit's report even when the usage was malformed
State: runs. Wave 3, run position 69. Size M. Tests 1.

#### Brief

- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `Agent.run`, the model event, line 753 (`"tokens": dict(_get(resp, "usage") or {})`)
- tests: new-new/agent-loop/tests/test_agent_loop.py :: LoopTests.test_a_decimal_string_token_count_is_not_audited_as_unreadable   (count: 1)
- now: usage `{"input_tokens": "10.0"}` stops the run with "malformed usage: input_tokens='10.0'". The model event is still audited, and its `tokens` holds the raw string "10.0". The report-style read `int(tokens.get("input_tokens") or 0)` raises `ValueError: invalid literal for int() with base 10: '10.0'`.
- wanted: `sink.events` is not empty, and for every event `int((event.get("tokens") or {}).get("input_tokens") or 0)` does not raise. Docstring: "whatever the run does with a usage of {"input_tokens": "10.0"}, every audit event it emitted can still be read the way llm-audit's report reads it".
- constraints: the run must still stop exactly as now: `test_malformed_usage_fails_closed` pins `("error", "malformed usage: input_tokens='10.0'", [], 1, ["budget_stopped"])`. The model event must still be written, because the test needs events. Other keys the provider sent that the loop does not count (`cache_creation_input_tokens`, `service_tier`) are written today. Keep or drop them, but say which. llm-audit's own reader is not changed. The test reads the events directly.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL -k test_a_decimal_string_token_count_is_not_audited_as_unreadable
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LA
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: not on master: at 15a6e0f `int()` raised out of `run()` before any audit, so the audit event this test reads did not exist there (the origin check, A4: "The '10.0' item is consistent: 15a6e0f raised before writing any event"). recheck-a01e308/pin-report.md row "9 F1 REGRESSION". Was: introduced.
- effect: other: the audit log can no longer produce its report
- size: M (design choice: what the audited `tokens` holds for a count the loop could not read. It can be dropped, the counted 0, or null. `int(None or 0)` reads null.)
- after / same function as: after AL-S-05 (same line; Malik's answer 4: "RUN BOTH. AL-S-05 leaves 'stays pinned' and runs before AL-S-04"). Same function (`run`) as AL-S-06, AL-S-09, AL-S-10, AL-S-11 and AL-A-07.

### AL-S-05: the audited tokens equal what the loop counted, for a dict subclass that serves its counts through keys() and []
State: runs. Wave 3, run position 68. Size S. Tests 1.

#### Brief

- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `Agent.run`, line 753 (`dict(_get(resp, "usage") or {})`)
- tests: new-new/agent-loop/tests/test_agent_loop.py :: LoopTests.test_audit_tokens_equal_the_counted_usage_for_a_dict_subclass   (count: 1)
- now: `rep["usage"]["input_tokens"] == 10`, but `dict(usage)` of that subclass is `{}`. The model event's tokens are empty, and the assertion fails with `0 != 10` (the count read through the empty view).
- wanted: `rep["usage"]["input_tokens"] == 10`, exactly one model event, and `model_events[0]["tokens"] == {"input_tokens": 10}` (that exact dict, with no zero-filled other keys). Docstring: "Wanted: the audited tokens equal what was counted."
- constraints: Ruling (Malik, 2026-12-30): this in-process case is fixed, although the trust boundary lists such objects as trusted. `test_dict_subclass_usage_is_counted_through_its_mapping` and `test_read_only_usage_mapping_is_accepted` (MappingProxyType) must keep passing. The exact expected dict rules out writing the four zero-filled counts.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL -k test_audit_tokens_equal_the_counted_usage_for_a_dict_subclass
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LA
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master. 15a6e0f also audited `dict(u)`. The docstring calls it "re-review O1, minor, parked".
- effect: other: the audit understates tokens that were counted
- size: S
- after / same function as: same line as AL-S-04 (do this one first)
- Malik overruled the trust-boundary default for this atom (2026-12-30, answer 4: "RUN BOTH. AL-S-05 leaves 'stays pinned' and runs before AL-S-04"). threat-model.md lists "any subclass of a built-in type or mapping type that json does not produce" as trusted, and JSON cannot produce this input; version 2 kept it pinned for that reason (decision 11). It now runs, as a named exception to the trusted-input rule in "Smallest change", and "What blocks" (b) applies to inputs of the same kind as its test's.
- Moved from wave 4 (its labels) to wave 3, because AL-S-04 (wave 3) runs after it.

### AL-S-06: a blank max_cost_usd does not crash a zero-token run
State: moved-to-consolidation (Task B1). Size S. Tests 1.

#### Brief

- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `_cost_limit` (129-135) and its eager call at the start of `Agent.run` (line 667)
- tests: new-new/agent-loop/tests/test_agent_loop.py :: LoopTests.test_a_blank_cost_limit_does_not_stop_a_zero_token_run_from_reporting   (count: 1)
- now: `budgets={"max_tokens": 0, "max_cost_usd": ""}` raises `decimal.InvalidOperation: [<class 'decimal.ConversionSyntax'>]` out of `run()` (`Decimal("")`).
- wanted: `(rep["status"], rep["reason"], client.requests) == ("budget_exhausted", "max_tokens 0 reached", [])`. Docstring: "run() returns the budget_exhausted report ... without calling the model, as at the base, where a blank cost limit was no limit".
- constraints: touches the money rule (`_cost_limit`): must wait for or be folded into the one-rule change. `test_cost_limits_compare_as_they_did_as_floats` pins JSON `false` as limit 0 (stops before any call) and `NaN`/`"nan"` as never stopping. Keep both. A blank string must not become a ConfigError (a non-numeric limit does: test_non_numeric_cost_limit_is_a_config_error).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL -k test_a_blank_cost_limit_does_not_stop_a_zero_token_run_from_reporting
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: worse than master: the origin check (A4) lists Task 9's blank-cost item among the "introduced" labels that hold. pin-report.md row "9 F2 REGRESSION". At 15a6e0f the limit was read lazily in `over()` after the token check, so a zero-token run never read it. Was: introduced.
- effect: refuses-valid (a crash on a config the base ran)
- size: S (design choice: read the limit lazily, as the base did, or treat a blank string as no limit. Both pass.)
- after / same function as: same function (`_cost_limit`) as AL-S-07 and AL-S-08. Decide the blank-string case before AL-S-07.
- doubt: the docstring's "a blank cost limit was no limit" is true at 15a6e0f only because the token check ran first. With `max_tokens` > 0, the base reached `float("")` and raised `ValueError`. Restore what the test pins (the zero-token run reports) and say which reading was chosen.
- Moved to the consolidation plan (Task B1 lists it).

### AL-S-07: a non-numeric max_cost_usd is a config error (exit 2), not a traceback
State: moved-to-consolidation (Task B1). Size S. Tests 1.

#### Brief

- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `_cost_limit` (129-135), reached from `Agent.run` line 667 (or from `Agent.__init__` if the limit is read there)
- tests: new-new/agent-loop/tests/test_agent_loop.py :: LoopTests.test_non_numeric_cost_limit_is_a_config_error   (count: 1)
- now: `max_cost_usd: "two dollars"` raises `decimal.InvalidOperation` from `run()` ("raised InvalidOperation, not ConfigError"). `main()` catches only ConfigError, so the CLI shows a traceback and exits 1.
- wanted: `al.ConfigError` is raised, either while the Agent is built or in `run()`. The test wraps both. Docstring: "raises decimal.InvalidOperation from run() instead of a ConfigError (exit 2)".
- constraints: touches the money rule (`_cost_limit`): must wait for or be folded into the one-rule change. A string that Decimal reads (`"nan"`, `"0.5"`) stays accepted. `"nan"` is pinned by `test_cost_limits_compare_as_they_did_as_floats`. The blank string is pinned separately (test_a_blank_cost_limit_does_not_stop_a_zero_token_run_from_reporting) and must not become a ConfigError.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL -k test_non_numeric_cost_limit_is_a_config_error
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master. 15a6e0f raised `ValueError` from `float("two dollars")` in `over()`. Both are tracebacks. Docstring: "re-review of 0721048, minor, deferred".
- effect: robustness
- size: S
- after / same function as: after AL-S-06 (same function)
- Moved to the consolidation plan (Task B1 lists it).

### AL-S-08: an infinite float-subclass cost limit is read by its value, not its string
State: moved-to-consolidation (Task B1). Size S. Tests 1.

#### Brief

- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `_cost_limit` (129-135): the `Decimal(str(x))` fallback used for a non-finite float
- tests: new-new/agent-loop/tests/test_agent_loop.py :: LoopTests.test_non_finite_float_limit_is_read_by_value   (count: 1)
- now: `max_cost_usd=Shown(float("inf"))`, a float subclass whose `__str__`/`__repr__` give "0.5". `_finite_decimal` returns None for inf, so the limit is read as `Decimal("0.5")`. A 0.7 cost gives `budget_exhausted`.
- wanted: `rep["status"] == "completed"`. "An infinite limit cannot be exceeded."
- constraints: touches the money rule (`_cost_limit`): must wait for or be folded into the one-rule change. A NaN limit stays "never stops" (`test_cost_limits_compare_as_they_did_as_floats`).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL -k test_non_finite_float_limit_is_read_by_value
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: worse than master: the origin check (F7): "`test_non_finite_float_limit_is_read_by_value` gives PASS at 15a6e0f". At 15a6e0f `float(b["max_cost_usd"])` returned the subclass's value, inf, because `Shown` does not override `__float__`. The docstring cites "re-review of 2df595d", a branch commit. Was: introduced (by reading).
- effect: refuses-valid (stops a run that its limit allows)
- size: S
- after / same function as: same function as AL-S-06 and AL-S-07
- doubt: threat-model.md lists subclasses of built-in types as trusted. JSON config cannot produce `Shown`. It is a regression against 15a6e0f all the same, so restoring the base reading adds no check.
- Moved to the consolidation plan (Task B1 lists it).

### AL-S-09: max_tokens, max_steps and max_wall_s are read by value, not through a subclass's own __int__/__float__
State: stays-pinned. Wave 4 if released. Size S. Tests 3.

#### Brief

- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `Agent.run`: `float(b["max_wall_s"])` (679), `int(b["max_tokens"])` (681, 690, 701), `int(b["max_steps"])` (696)
- tests: new-new/agent-loop/tests/test_agent_loop.py :: LoopTests.test_max_tokens_limit_is_read_by_value, LoopTests.test_max_steps_limit_is_read_by_value, LoopTests.test_max_wall_s_limit_is_read_by_value   (count: 3. Grouped: one reading rule for the three numeric limits in the same function closes all three. Each test differs only in which limit it wraps.)
- now: `Lim(5)` for max_tokens reads as 10**9 → `('completed', [{'x': 'a'}])`. `Lim(1)` for max_steps reads as 5, giving 5 requests (`5 != 1`). `Lim(1.0)` for max_wall_s reads as 1e9, giving reason `'model finished'`.
- wanted: max_tokens `Lim(5)` with a 10-token response gives `("budget_exhausted", [])`. max_steps `Lim(1)` gives exactly 1 request. max_wall_s `Lim(1.0)` with the given clock gives reason `"max_wall_s 1.0 exceeded"`. The reason strings use the limit's repr as now.
- constraints: JSON values `false`/`true`, numeric strings and floats for these keys are read as `int()`/`float()` read them today. Do not refuse anything the base accepted (audit rule). Not the money rule (not a cost). If this atom is ever released, its fix must not depend on `_plain`, which consolidation Task B1 removes.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL -k test_max_tokens_limit_is_read_by_value -k test_max_steps_limit_is_read_by_value -k test_max_wall_s_limit_is_read_by_value
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master: the origin check (F7) ran the three tests against 15a6e0f's code: "the max_tokens, max_steps and max_wall_s tests fail there too". 15a6e0f used the same `int()`/`float()` calls, and `Lim` overrides `__int__`/`__index__`/`__float__`.
- effect: other (kept, after the facts review asked): the over-budget run happens only for in-process subclass objects, which the trust boundary lists as trusted, so it is not fail-open under this plan's boundary.
- size: S (the reading the module already has in `_plain`, applied to these three)
- after / same function as: same function (`run`) as AL-S-04, AL-S-06, AL-S-10, AL-S-11 and AL-A-07
- doubt: threat-model.md: "any subclass of a built-in type or mapping type that json does not produce" is trusted. These three inputs exist only in-process. By the audit round's rule this is not a finding. Fix it only if the plan wants it.
- Stays pinned (decision 11): in-process inputs only, trusted by the boundary.

### AL-S-10: a call whose tool body ran is not logged budget_stopped when run_tool then fails
State: runs. Wave 3, run position 70. Size S. Tests 1.

#### Brief

- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `Agent.run`, dispatch block 786-809 (`done` is counted only after `run_tool` returns; the `except` logs `names[done:]` as `budget_stopped`)
- tests: new-new/agent-loop/tests/test_agent_loop.py :: LoopTests.test_call_that_ran_is_not_logged_budget_stopped   (count: 1)
- now: when the screen hook raises in `wrap` after the handler ran, the status is `error` and the tool ran once. `tool_log` is `["budget_stopped"]`.
- wanted: `(rep["status"], len(ran)) == ("error", 1)`, and the decisions in `tool_log` are not `["budget_stopped"]`. Docstring: "the call that ran is logged budget_stopped as if it never ran". The test does not pin the decision value. Pick one that says the call ran and its result failed.
- constraints: `test_failing_audit_write_returns_a_verdict_not_a_traceback` pins `["allow", "budget_stopped"]` and `len(calls) == 1` when the tool-step audit fails after the first call (line ~484). The first call there is logged `allow`, and the call after it stays `budget_stopped`. The status stays `error`, with the reason "tool dispatch at step N failed: ...".
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL -k test_call_that_ran_is_not_logged_budget_stopped
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LA
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: not on master: the dispatch `try/except` that logs `budget_stopped` is branch code; at 15a6e0f a raising screen hook was a traceback out of `run()`, and nothing was logged `budget_stopped` there. Was: introduced (by reading).
- effect: other: the report says a tool did not run when it did
- size: S
- after / same function as: same block as AL-A-07 (do AL-A-07 after this one, since both move where a call is counted as done)

### AL-S-11: a refusal that carries tool calls logs them
State: runs. Wave 4, run position 104. Size S. Tests 1.

#### Brief

- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `Agent.run`, refusal branch 780-782
- tests: new-new/agent-loop/tests/test_agent_loop.py :: LoopTests.test_refusal_logs_its_tool_calls   (count: 1)
- now: `('refused', [])`. The refusal stops the run, and its tool call is not in `tool_log`.
- wanted: `(rep["status"], [e["tool"] for e in rep["tool_log"]]) == ("refused", ["echo"])`. The test does not pin the decision value. It must not run the tool.
- constraints: `test_refusal_with_overspend_reports_budget_exhausted` pins that an overspending refusal reports `budget_exhausted` (the spend verdict comes first). Its log is the spend path's `budget_stopped` entries, which already exist.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL -k test_refusal_logs_its_tool_calls
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LA
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master. Docstring: "pre-existing". 15a6e0f broke on refusal before dispatch, too.
- effect: other: the report omits calls that were not run
- size: S
- after / same function as: same function (`run`) as AL-S-04, AL-S-09, AL-S-10

### AL-S-12: the CLI writes its report and status line when a token count is over 4300 digits
State: stays-pinned. Wave 4 if released. Size S. Tests 1.

#### Brief

- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `main`, 889-897 (`json.dumps(rep)` and the f-string that prints the counts)
- tests: new-new/agent-loop/tests/test_agent_loop.py :: LoopTests.test_cli_writes_a_report_holding_a_huge_count   (count: 1)
- platform: an expected failure only where `sys.get_int_max_str_digits()` is between 1 and 5000. The decorator is conditional: `limits_digits(5001)`. Here 3.14 counts it (23 expected failures), and /usr/bin/python3 3.9.6 has no limit, so the test passes there (22 expected failures; both counts checked). Per the docstring, CI's 3.9.25 has the backported limit (run 52710849713).
- now (3.14): `main() raised ValueError: Exceeds the limit (4300 digits) for integer string conversion`.
- wanted: `main([...])` returns 1 and the `--report` file exists.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL -k test_cli_writes_a_report_holding_a_huge_count
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master. 15a6e0f's `main` also wrote `json.dumps(rep)` and printed the counts.
- effect: robustness
- size: S
- after / same function as: none
- doubt: a count past 4300 digits cannot arrive from a provider. On every interpreter that has the limit, `json.loads` of such an int raises: I checked `json.loads("1"*5000)` on 3.14. Only an in-process client can produce one, and threat-model.md lists in-process objects as trusted.
- Stays pinned (decision 11): a count past 4300 digits cannot come from a provider's JSON; only in-process code can make one.

### AL-A-01: a partial approval completed after the timeout does not approve
State: runs (tests only). Wave 2, run position 37. Size M. Tests 1.

#### Brief

Tests only (Malik, 2026-12-30, answer 1: "NO, keep today's timeout. The audit's ruling stands."). No source file changes.

- module: agent-loop   test file: new-new/agent-loop/tests/test_agent_loop.py   source file: none (new-new/agent-loop/agent_loop.py is not changed)
- tests: new-new/agent-loop/tests/test_agent_loop.py :: ApproverGaps.test_a_partial_approval_completed_after_the_timeout_does_not_approve   (count: 1; deleted by this atom)
- now: the test is an expected failure: with `timeout_s=5, poll_s=2` and the file half written until t=5.5, the read at 6 approves (`True is not False : (6.0, (True, 'CHG-7'))`). Today's behaviour, a poll that sleeps its full `poll_s` past the deadline and honours the file it then reads, is what Malik ruled stays.
- wanted: one commit, `test(agent-loop): delete the partial-approval-after-timeout pin; the timeout stays as it is today (AL-A-01)`, that deletes this one test (its decorator, its body, its docstring) and nothing else. Its message names the deleted test and says why (answer 1; the audit's ruling, inventory-t9-14 row 26, stands). These passing tests stay as they are: ApproverRound2.test_proof_f3_sleep_overruns_the_deadline, ApproverRound3.test_poll_longer_than_the_timeout_sees_a_completed_file and ApproverRound3.test_poll_longer_than_the_timeout_still_times_out.
- constraints: no other test changes; the class ApproverGaps keeps its other tests. If the class is left with a docstring that names the deleted case, that sentence is removed in the same commit.
- check (each line from the worktree root, as written). The controller runs both at BASE and at the commit, and records the output: the first line selects 1 test at BASE (an expected failure) and 0 at the commit; the suite passes at both with one expected failure fewer.
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL -k test_a_partial_approval_completed_after_the_timeout_does_not_approve
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL
  ```
  Count check: `xfcount new-new/agent-loop/tests/test_agent_loop.py` drops by exactly 1.

#### Controller notes

- origin: same as master: the origin check (F1) loaded each tree's agent_loop.py: "base ... partial file at t=0: (True, 'file:r2:unknown') at t = 0.0"; "at 15a6e0f a half-written file approves at once" (`FileApprover.__call__` approved whenever `<id>.approved` existed and ignored a parse failure). pin-report.md row "14 F1" classes it FIX_REGRESSION ("held at d844713"): the run fixed it and its audit round undid the fix, which says nothing about master. The check it depended on is audit-d844713/inventory-t9-14.md **row 26**, REMOVE: "No read at or after the deadline; an approval whose read ends after the deadline is not honoured; the final read is clamped before the deadline". Reason given: "The brief keeps 'the existing timeout, and a timeout is what it is today'. Restored the base loop." The recheck cites the task-14 brief requirement "a partial file (the first half of a valid approval) present for the whole wait: not approved, times out". Was: introduced.
- effect: fail-open (approves)
- size: M as a fix (the inventory's size); as run, a one-test deletion
- after / same function as: same function as AL-A-04 and AL-A-05 if either is placed in `__call__`
- The two rulings that conflicted (audit row 26, REMOVE: the brief keeps the timeout "as it is today"; the third pass, FIX_REGRESSION, quoting the task-14 brief's partial-file sentence) are settled by answer 1: row 26 stands.
- Inventory's trial: an in-memory version of "sleep at most until the deadline, read, then expire" made the pin pass, kept the six named passing tests, and changed the three contradicting tests as stated.
- Ruling (Malik, 2026-12-30, answer 1): NO. The pinned test is deleted in a tests-only commit; the three passing tests stay. Owner of the commit: an implementer agent; the controller runs the check lines at BASE and at the commit; a reviewer agent that did not write it reads the commit ("Tests-only atoms").
- The inventory's fix Brief, kept for the record, not for the seats: where `FileApprover.__call__`, the poll loop 436-445; wanted `result[0] is False`; constraints "no poll may sleep past the deadline", with six passing tests to hold (`test_completed_before_exactly_at_and_after_the_deadline`, `test_clock_jumping_past_the_deadline_during_the_read_still_approves`, `test_completed_close_to_the_deadline`, `test_proof_f3_last_50_ms`, `test_one_slow_read_does_not_stop_the_polls`, `test_a_miss_still_times_out_at_the_deadline`) and the three tests named in the Brief rewritten.

### AL-A-02: an approval whose ref is the non-JSON token NaN is not a decision
State: runs. Wave 1, run position 7. Size S. Tests 1.

#### Brief

- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `FileApprover.read_decision`, 401-406 (after the object check, before `ref_problem`)
- tests: new-new/agent-loop/tests/test_agent_loop.py :: ApproverGaps.test_a_nan_ref_is_not_a_decision   (count: 1)
- now: `b'{"by":"ops","ref":NaN}'` → `read_decision("r1")` returns `((True, nan), None)`: approved, with ref `nan`.
- wanted: `result[0] is None`: no decision, so the loop keeps waiting and times out. Docstring: "an approval file whose ref is the non-JSON token NaN is not a valid approval document, so read_decision gives no decision (None)". A refusal `(False, ...)` does not pass.
- constraints: NaN elsewhere in the document still parses and approves, as the audit intended (inventory-t9-14 row 15 removed the refusal of `NaN`/`Infinity` anywhere in an approval file: "Stricter parsing of trusted content"): ApproverRound3.test_non_strict_json_is_read_as_json ("NaN", "Infinity", "-Infinity" in `by`, "nested NaN") and test_proof_f1_nan (`{"by":NaN,"ref":"CHG-7"}` approves at t=0) must still pass. A ref of `Infinity` is not pinned and is not a missing value; it is read as today.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL -k test_a_nan_ref_is_not_a_decision
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master: the origin check (F1): "base NaN ref: (True, nan)": at 15a6e0f an approval file whose ref is `NaN` approves. pin-report.md row "14 F2" classes it FIX_REGRESSION ("held at d844713"), which says nothing about master. The check it depended on is inventory-t9-14.md **row 15** (`_no_constant`, agent_loop.py:393-394 at d844713), REMOVE: "`NaN`/`Infinity` in an approval file: not a decision, waited on". Reason: "Stricter parsing of trusted content". The recheck's ordinary use: "A Python approval exporter serializes a missing numeric ticket field from a spreadsheet as bare `NaN`". The NaN stands for a missing ref. Was: introduced. Its labels give wave 2; it runs in wave 1 because AL-A-03 (wave 1) runs after it on the same call path (the rule in "Run order", as for RR-03).
- effect: fail-open (approves)
- size: S
- after / same function as: same function as AL-A-03 (`ref_problem` is called from `read_decision`). Order them, do not run them together.
- Inventory's trial: a `read_decision` that turns a float-NaN ref into `(None, note)` flips only this test, on 3.14 and 3.9.6, and nothing else in the suite changes. The audit's removed whole-document `_no_constant` parse is not to come back.

### AL-A-03: an approval file whose ref is 0 does not leave an approved action rated as unapproved in the SIEM
State: runs. Wave 1, run position 8. Size S. Tests 1.

#### Brief

- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `ref_problem` (342-348), called from `FileApprover.read_decision` line 403
- tests: new-new/agent-loop/tests/test_agent_loop.py :: ApproverRound4.test_a_zero_ref_does_not_lower_the_siem_severity_of_an_approved_action   (count: 1)
- now: `{"by":"ops","ref":0}` approves with ref `0`, and the tool record carries `approval_ref: 0`. llm-audit's `siem/cef.py` `severity()` tests `rec.get("approval_ref")` for truth and rates it `'6' != '8'`.
- wanted: either the call is not approved, or the tool record's CEF severity is `"8"`. The test checks severity only `if event["decision"] == "approved"`. An approval never reports a made-up reference (README, Approval files; the code comment at 332-334), so a substitute ref is not wanted.
- constraints: truthy non-string refs still approve as given: test_any_present_ref_approves_as_given (ref `7` and others), test_only_blank_refs_in_a_file_are_refused, test_refs_outside_the_ascii_rule_approve_unless_blank, test_refs_inside_the_ascii_rule_approve. A callable approver's ref is not held to the file rule (inventory-t9-14 row 28, REMOVE; test_a_callable_approval_keeps_its_ref_as_given). new-new/llm-audit/siem/cef.py is not changed (another module, unchanged since 15a6e0f).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL -k test_a_zero_ref_does_not_lower_the_siem_severity_of_an_approved_action
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LA
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: worse than master: the origin check (F1): "Only the `0` ref holds at 15a6e0f: `0` is falsy, the ref becomes `file:r1:ops`, and the record is rated 8." pin-report.md row "14 F3" (FIX_REGRESSION, held at d844713). The check it depended on is inventory-t9-14.md **row 22**, NARROW: d844713's `ref_problem` refused any ref that was not a 1-200 character printable-ASCII str (so `0` was refused). The audit kept only "a missing, null or blank (empty or whitespace) ref is still refused", quoting the brief: "an approval whose reference is missing or blank is handled by one rule ... either refused ... Prefer refusal". Was: introduced.
- effect: fail-open (relabelled from other): an approval file whose ref reads as no reference (0) approves an irreversible call that the brief's rule for a missing reference refuses, and the SIEM then rates the approved call 6, as an unapproved one. Ordinary use reaches it: an exporter that writes a missing numeric ticket as 0.
- size: S
- after / same function as: after AL-A-02 (same call path in `read_decision`)
- Inventory's chosen design (not for the seats): refusal; restore only "a present but falsy ref (0, 0.0, false, [], {}) is refused like a blank one". Trial: `ref_problem` returning a problem for a falsy non-str ref flips only this test, on both interpreters.

### AL-A-04: a decision file left by an earlier identical request does not approve a new one
State: runs. Wave 2, run position 38. Size L. Tests 1.

#### Brief

- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `FileApprover.read_decision` / `__call__` (387-445)
- tests: new-new/agent-loop/tests/test_agent_loop.py :: ApproverGaps.test_stale_approval_file_does_not_approve_a_new_request   (count: 1)
- now: `r1.approved` with mtime an hour old → `FakeTime.approver(d)(REQ)` returns `(True, 'CHG-7')`.
- wanted: `(False, None)`. Docstring: "the approver does not compare a decision file's age with the request's".
- constraints: Ruling (Malik, 2026-12-30): a decision file left by an earlier identical request must not approve a new one, although the trust boundary lists the approvals-folder writer as trusted. `ApproverRound4.test_a_later_run_with_the_same_call_reads_the_same_decision_file` must keep passing: it pins that a later run with a new approver instance reads the same decision file and approves. That file is milliseconds older than the second request. Any "older than this request" rule breaks it, and an age window longer than that gap does not. Also `test_request_ids_are_the_step_tool_and_args_hash` and `test_the_same_call_twice_in_one_step_shares_its_request_id` pin the id format. On a filesystem with coarse mtimes, an approval written within the same second as the request must not be refused.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL -k test_stale_approval_file_does_not_approve_a_new_request
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master. The docstring says the request id format is "as at 15a6e0f". recheck-a01e308/task-14-reply.md lists it under "Pre-existing".
- effect: fail-open (approves)
- size: L (design choice: what counts as stale. The fake clock is monotonic and the file's mtime is wall time, so the comparison must use wall time, such as `time.time()` or the request file's own mtime.)
- after / same function as: same function as AL-A-01 and AL-A-05
- Ruled (Malik, 2026-12-30, answer 2: "YES, close both. Both atoms run. `test_a_later_run_with_the_same_call_reads_the_same_decision_file` must keep passing."). This overrules inventory-t9-14.md **row 32**, which removed d844713's per-run nonce in request ids (verdict REMOVE: "Not in task 14 (partial or unreadable files); the decision file is a trusted writer's complete decision"), and the trust-boundary default for the approvals-folder writer. A fix re-adds a check of the kind the audit removed, by the owner's decision.

### AL-A-05: the same irreversible call twice in one step needs two approvals
State: runs. Wave 2, run position 39. Size L. Tests 1.

#### Brief

- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `FileApprover` (377-445). Not in the request-id code: see constraints.
- tests: new-new/agent-loop/tests/test_agent_loop.py :: ApproverRound4.test_the_same_irreversible_call_twice_in_one_step_needs_two_approvals   (count: 1)
- now: `['approved', 'approved']`: one `.approved` file answers both calls, which share the id `s<step>-<tool>-<args hash>`, so the tool runs twice.
- wanted: `[e["decision"] for e in rep["tool_log"]] == ["approved", "rejected"]` and `len(ran) == 1`. Docstring: "the second call needs its own approval (only one is written here, so it is rejected)".
- constraints: Ruling (Malik, 2026-12-30): one decision file approves one irreversible call, although the trust boundary lists the approvals-folder writer as trusted. Two passing tests rule out the two obvious fixes, and `test_a_later_run_with_the_same_call_reads_the_same_decision_file` must keep passing. `test_the_same_call_twice_in_one_step_shares_its_request_id` (`len(set(appr.ids)) == 1`) rules out distinct ids per call. `test_a_later_run_with_the_same_call_reads_the_same_decision_file` (a new approver instance approves from the old file) rules out consuming or deleting the file. A callable approver is asked per call as before.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL -k test_the_same_irreversible_call_twice_in_one_step_needs_two_approvals
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master. Docstring: "the same at 15a6e0f". task-14-reply.md "Pre-existing".
- effect: fail-open (approves the second irreversible action)
- size: L (design choice)
- after / same function as: same functions as AL-A-01 and AL-A-04
- Ruled (Malik, 2026-12-30, answer 2): YES, close both AL-A-04 and AL-A-05; `test_a_later_run_with_the_same_call_reads_the_same_decision_file` must keep passing. This overrules inventory row 32 (REMOVE) and the trusted-writer default.
- Inventory's design that fits both passing tests: the FileApprover instance remembers a decision file it has already answered with (by file identity: inode and mtime) and treats that same file as no decision for a second request; the second call then times out to a rejection.
- The ruling it overrules in full: inventory-t9-14 row 32 removed d844713's per-run nonce in request ids, which closed this (verdict REMOVE: "Not in task 14 (partial or unreadable files); the decision file is a trusted writer's complete decision"). A fix re-adds a check of the kind the audit removed.

### AL-A-06: a file approver's timeout that is not a finite number is a config error
State: runs. Wave 4, run position 105. Size S. Tests 2.

#### Brief

- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `make_approver`, 470-473 (`float(spec.get("timeout_s", 300))`, `float(spec.get("poll_s", 1.0))`)
- tests: new-new/agent-loop/tests/test_agent_loop.py :: ApproverGaps.test_non_numeric_approver_timeout_is_a_config_error, ApproverGaps.test_nan_approver_timeout_is_a_config_error   (count: 2. Grouped: one reading of `timeout_s`, "a number float() reads that is not NaN, else ConfigError", closes both, in the same two lines.)
- now: `"soon"` → `ValueError: could not convert string to float: 'soon'` (main() does not catch it, so the CLI shows a traceback and exits 1). `"nan"` → accepted, "ConfigError not raised", and `clock() >= nan` is never true, so the approver waits forever.
- wanted: `make_approver({"type": "file", "timeout_s": "soon"}, Path("."))` and the same with `"nan"` each raise `al.ConfigError`.
- constraints: numeric strings and numbers that `float()` reads stay accepted (audit rule: "stricter parsing of a config key" is REMOVE-class). `"inf"` is not pinned; leave it. NaN `poll_s` and the interactive approver's `timeout_s` (line 469) are not pinned. Say in the commit whether the same rule was applied there.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL -k test_non_numeric_approver_timeout_is_a_config_error -k test_nan_approver_timeout_is_a_config_error
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (the same `float()` calls at 15a6e0f).
- effect: robustness (non-numeric) / other: the timeout never fires (NaN)
- size: S
- after / same function as: none

### AL-A-07: a tool call that a handler makes through run_tool has its outcome record
State: runs. Wave 4, run position 106. Size M. Tests 1.

#### Brief

- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `Agent.run_tool` (611-649) and `Agent.run`'s dispatch (799-802), which is where `_tool_record` is written today
- tests: new-new/agent-loop/tests/test_agent_loop.py :: ApproverRound4Gaps.test_a_nested_tool_call_has_its_outcome_record   (count: 1)
- now: `0 != 1`: the nested irreversible call goes through the approval gate but writes no `kind: tool` record.
- wanted: exactly one `kind: tool` audit event with `tool_calls == ["irr"]`. Docstring: "only run() writes kind: tool records".
- constraints: top-level calls must still get exactly one tool record each, not two. Tests read `sink.of("tool")[0]` and kinds sequences such as `["model", "tool", "model"]` (line ~1759). `test_failing_audit_write_returns_a_verdict_not_a_traceback` pins `["allow", "budget_stopped"]` when the tool-step audit raises. A call that ran still gets its tool-log entry and is counted as done. `test_error_fields_reach_the_audit_wherever_the_tool_log_has_them` (`approval_error` in the record) holds.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL -k test_a_nested_tool_call_has_its_outcome_record
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LA
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master. At 15a6e0f only `run()` wrote tool records too.
- effect: other: an approved irreversible action that ran has no outcome record in the audit
- size: M
- after / same function as: after AL-S-10 (same dispatch block)

### AL-L-01: a module load that fails leaves sys.modules as it was
State: runs. Wave 4, run position 107. Size S. Tests 1.

#### Brief

- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `load_path_module` (241-251): `sys.modules[name] = mod` is set before `exec_module` and never undone when `exec_module` raises (LookupError → ConfigError, or anything else)
- tests: no pinning test yet. The atom's first commit (tests only) writes new-new/agent-loop/tests/test_agent_loop.py :: LoadPathModuleTests.test_a_failed_load_leaves_sys_modules_as_it_was as an expected failure: load a file that raises (`raise LookupError("x")`, and separately `raise RuntimeError`) under a fresh name and assert the name is not in `sys.modules`; and, when the name was already bound to another module, assert that entry is unchanged. It must fail at the base for the reason in "now". The second commit is the fix and removes the decorator. The controller runs the test at the tests-only commit, with the decorator removed in the working tree, and records that it fails for the reason in "now" (Step 3). The count check expects 0 change when green and +1 when reverted (BASE has no such test). README.md:100 ("agent-loop keeps a half-loaded module in `sys.modules` after a failed load") is the only record today.   (count: 1)
- now: after the failed load, `sys.modules[name]` is the half-executed module.
- wanted: after a failed load, `sys.modules.get(name)` is what it was before the call. libs/outbound-privacy/README.md:18 states the same rule for its own loader: "a failed load leaves that entry as it was".
- constraints: the entry must still be set before `exec_module` (a dataclass in the loaded file needs its module in `sys.modules` while it executes). The ConfigError message for LookupError ("required module missing") is unchanged. `structured_output()` caches only after success (`_SO`), so it is unaffected.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`): The first line runs once the atom's tests-only commit has written the test (before it, it reports `Ran 0 tests`).
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL -k test_a_failed_load_leaves_sys_modules_as_it_was
  .superpowers/sdd/2026-12-30-known-defects/bin/chk AL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (`git show 15a6e0f:new-new/agent-loop/agent_loop.py` lines 95-103 are identical).
- effect: other: a later lookup of that name finds a half-initialised module
- size: S
- after / same function as: none

### LA-01: a CSV export cell that begins with = + - @ is written so a spreadsheet does not evaluate it
State: runs. Wave 2, run position 40. Size S. Tests 1.

#### Brief

- module: llm-audit   source file: new-new/llm-audit/llm_audit.py   where: `export_csv` (388-399), the row written at 398
- tests: new-new/llm-audit/tests/test_llm_audit.py :: ExportCsvFormulas.test_a_cell_beginning_with_a_formula_character_is_not_evaluated_by_a_spreadsheet   (count: 1)
- now: `'=HYPERLINK(1)' written as '=HYPERLINK(1)'`. Every cell is written as given.
- wanted: for each approval_ref in `["=HYPERLINK(1)", "+1", "-2", "@SUM(1)"]`, the `approval_ref` cell read back by `csv.DictReader` does not start with `=`, `+`, `-` or `@`, and still contains the ref (`assertIn(ref, cell)`), "for example prefixed with a single quote".
- constraints: apply it to string values only. Numeric columns (`seq`, token counts, `cost`) stay numbers: a negative cost written as `-0.5` is a number, not a formula. `test_export_and_cef_tell_the_approval_record_from_the_tool_record` pins the `kind` column values (`model`, `approval`, `tool`). The export test near line 157 reads the CSV back. The docstring names "the other free-text columns" too, but only `approval_ref` is asserted. Applying the rule to every string column is in scope. Tab and CR as leading characters are not pinned.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LA -k test_a_cell_beginning_with_a_formula_character_is_not_evaluated_by_a_spreadsheet
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LA
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (`export_csv` at 15a6e0f writes the cells the same way; the branch added only the `kind` column). Docstring: "Open gap (re-review, minor, parked)".
- effect: fail-open (relabelled from other): a crafted value such as `=HYPERLINK(...)` is live in the opened export, a route to leak the sheet's contents.
- size: S
- after / same function as: none

### LE-C-01: EVAL.md renders from a run manifest written before the cost object existed
State: runs. Wave 3, run position 61. Size S. Tests 1.

#### Brief

- module: llm-eval   source file: new-new/llm-eval/llm_eval.py   where: `_cost_line` (1053-1058): `cost = manifest["cost"]`
- tests: new-new/llm-eval/tests/test_llm_eval.py :: ExponentTests.test_a_manifest_from_before_the_cost_object_still_renders   (count: 1)
- now: `KeyError: 'cost'`.
- wanted: `eval_md(rows, manifest)` on a manifest that has `"cost_usd": 0.25` and no `"cost"` returns text containing `"$0.25"`. Docstring: "renders, with that figure ($0.25) in its cost line". 15a6e0f printed `'$%.4f'`, giving `$0.2500`, which also contains `$0.25`.
- constraints: `_exact_cost` and `_money` are not changed (they are consolidation Task B1's money rule). Manifests with `cost` render as now: `test_float_extremes_in_the_manifest` (`$5.000000E-324`, `$1.797693E+308`, `$0.0`). A missing `cost_usd` too should render "unpriced", not raise.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LE -k test_a_manifest_from_before_the_cost_object_still_renders
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LE
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: worse than master: the origin check (A4) lists Task 10's manifest item among the "introduced" labels that hold. pin-report.md row "10 F3" classes it FIX_REGRESSION ("held at d844713"), which by itself says nothing about master; the run against 15a6e0f does. Was: introduced.
- effect: refuses-valid (crashes on an older run's manifest)
- size: S
- after / same function as: none
- Inventory's note: reusing `_usd` as it is changes neither `_exact_cost` nor `_money`.

### LE-C-02: a Fraction (or other real-number) cost is a price
State: moved-to-consolidation (Task B1). Size S. Tests 1.

#### Brief

- module: llm-eval   source file: new-new/llm-eval/llm_eval.py   where: `_exact_cost` (167-184), via `Spend.add` (200-205)
- tests: new-new/llm-eval/tests/test_llm_eval.py :: CostGapsLeftOpen.test_a_rational_or_other_real_number_cost_is_a_price   (count: 1)
- now: `Spend().add(Fraction(1, 4))` gives `(s.usd(), s.unpriced) == (None, 1)`.
- wanted: `(0.25, 0)`.
- constraints: **touches the money rule (`_exact_cost`, `Spend`): must wait for or be folded into the one-rule change.** It contradicts a passing test: new-new/_integration/tests/test_seam_money_rule.py `MoneyRuleSeam.test_the_two_copies_agree_on_every_ordinary_cost` includes `Fraction(1, 10)`, and agent-loop's `_exact_cost` reads a Fraction as None (`_plain` returns None). Changing llm-eval alone breaks that seam test. It is cross-file with agent-loop's `_exact_cost` by construction.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LE -k test_a_rational_or_other_real_number_cost_is_a_price
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LE
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master. 15a6e0f summed only `isinstance(r["cost_usd"], (int, float))`, so a Fraction was left out there too.
- effect: other: spend is understated as unpriced (never added as 0)
- size: S
- after / same function as: none in this file. Cross-module with agent-loop `_exact_cost` (money rule).
- doubt: the docstring says "No adapter in the repo returns one; llm-client returns a float". A Fraction cannot come from JSON, and in-process client objects are trusted (threat-model.md). Fold it into the money-rule decision or drop it.
- Moved to the consolidation plan (Task B1 lists it).

### LE-C-03: a Mapping reply that carries cost_usd as an attribute is priced
State: moved-to-consolidation (Task B1). Size S. Tests 1.

#### Brief

- module: llm-eval   source file: new-new/llm-eval/llm_eval.py   where: `_cost_of` (187-191). `_get` is not changed (CostShapeTests reads a Mapping through it).
- tests: new-new/llm-eval/tests/test_llm_eval.py :: ParkedAtTheRoundCapTask10.test_a_mapping_reply_with_cost_as_an_attribute_is_priced   (count: 1)
- now: a `UserDict` reply with `reply.cost_usd = 1.0` as an attribute (not a key) gives `m["cost"] == {'candidate_usd': None, 'judge_usd': None, 'total_known_usd': 0.0, 'unpriced_calls': 4}`.
- wanted: `m["cost"] == {"candidate_usd": 1.0, "judge_usd": 3.0, "total_known_usd": 4.0, "unpriced_calls": 0}` and `m["cost_usd"] == 4.0`.
- constraints: touches the money rule (where a cost value is read from): must wait for or be folded into the one-rule change. CostShapeTests.test_a_mapping_that_is_not_a_dict_is_read must still pass. `_cost_of` must still never raise (an unreadable cost is an unpriced call).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LE -k test_a_mapping_reply_with_cost_as_an_attribute_is_priced
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LE
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: unsettled: the evidence is a reading (at 15a6e0f `_get` tested `isinstance(o, dict)`, so a UserDict reply was read with `getattr` and its attribute cost was used; today `_get` tests `Mapping` and reads keys only; docstring: "At af984da the candidate's $1 was read from the attribute", af984da being a branch commit after 15a6e0f). Settled by running this atom's pinned test against 15a6e0f's llm_eval.py. Was: introduced (by reading).
- effect: other: priced calls are recorded as unpriced, and the known total is $0
- size: S
- after / same function as: none
- Moved to the consolidation plan (Task B1 lists it).
- Inventory's trials: reverting `_get` to the base `isinstance(o, dict)` breaks the passing CostShapeTests.test_a_mapping_that_is_not_a_dict_is_read; a fallback in `_cost_of` (use the attribute when a Mapping has no `cost_usd` key) passes this test and changes nothing else in the suite.

### LE-C-04: gate, diff and baseline refuse a results file with malformed rows or no rows (exit 2), and gate never passes on one
State: runs. Wave 2, run position 30. Size M. Tests 16.

#### Brief

- module: llm-eval   source file: new-new/llm-eval/llm_eval.py   where: `read_results` (1077-1081), the one reader `gate`, `diff` and `baseline` (and `verify_baseline`) use
- tests: new-new/llm-eval/tests/test_llm_eval.py :: MalformedResultsRowsParked.test_gate_row_not_an_object, test_gate_pass_a_string, test_gate_tags_not_iterable, test_gate_id_unhashable, test_gate_empty_file, test_gate_pass_1, test_gate_pass_nan, test_gate_no_id, test_diff_row_not_an_object, test_diff_tags_not_iterable, test_diff_id_unhashable, test_diff_empty_file, test_baseline_row_not_an_object, test_baseline_pass_a_string, test_baseline_id_unhashable, test_baseline_empty_file   (count: 16, from one decorator in `_parked_row_test`.)
- now: gate passes on rows it cannot read: `GATE PASS  0/0` (empty), `GATE PASS  1/1` (id [1], no id, pass 1), `GATE PASS  nan/1` (pass NaN). Elsewhere it is a traceback (rc 1): TypeError (pass "false", tags 5, id [1] in diff/baseline), AttributeError (row `[1]` in gate and baseline; diff raises TypeError for it on 3.14), ZeroDivisionError (diff, empty file). `baseline` on an empty file exits 0.
- wanted: for each case, `rc == 2`, stderr contains `"error:"`, and stdout does not contain `"GATE PASS"`. Class docstring: "Wanted: exit 2 with a message, never a pass." The report states the row rule: what an `id` may be, what `pass` and `tags` may be.
- constraints: one shared reader means `diff` and `baseline` also refuse rows that only `gate` is pinned on (`pass: 1`, `pass: NaN`, no id). That is consistent with the wanted rule, but it is a change for them. Rows that `run_eval` writes must still read: the `EndToEnd` and baseline/gate tests in the suite. `verify_baseline` reads the snapshot through `read_results`, so existing baselines made from good rows must still verify. `make_baseline`'s `pass_rate` on an empty file is the empty-file case. Not the money rule.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LE -k MalformedResultsRowsParked
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LE
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master. Class docstring: "Pre-existing gaps, identical before Task 10". `git show 15a6e0f:new-new/llm-eval/llm_eval.py` `read_results` is the same `json.loads` list.
- effect: fail-open (certifies: gate reports PASS from unreadable rows) and robustness (tracebacks)
- size: M (one function. The row rule must be written down: what an `id` may be, `pass` a JSON bool, `tags` a list.)
- after / same function as: same function as LE-C-05 if LE-C-05 is placed in `read_results`. Do LE-C-04 first. LE-C-05's strict parse also turns `test_gate_pass_nan` into a pass.
- Grouped because one shared reader serves all three commands. Inventory's trial: a single row check in `read_results` turns all 16 into unexpected successes and changes nothing else in the suite; the check was: refuse no rows, a row that is not an object, an `id` that is missing or not a str, a `pass` that is not a bool, `tags` that is not a list.

### LE-C-05: baseline refuses a results file holding NaN or Infinity, and writes nothing
State: runs. Wave 2, run position 31. Size S. Tests 1.

#### Brief

- module: llm-eval   source file: new-new/llm-eval/llm_eval.py   where: `read_results` (1077-1081), which `baseline`, `gate` and `diff` call (Malik, 2026-12-30, answer 8: "refuse on read")
- tests: new-new/llm-eval/tests/test_llm_eval.py :: ParkedAtTheRoundCapTask10.test_baseline_refuses_a_results_file_with_nan_or_infinity_tokens   (count: 1, three subtests)
- now: `0 != 2` for each of `NaN`, `Infinity` and `-Infinity` in `cost_usd`. `json.loads` accepts them, and the baseline and its snapshot are written.
- wanted: `main(["baseline", ...])` returns 2, stderr contains `"error:"`, and the folder holds only `["e.json", "r.jsonl"]` (no baseline and no snapshot).
- constraints: the refusal must come before any write. `main` serialises the baseline text before writing the snapshots (comment "before any write"), and `make_baseline` runs first. JsonEdgeTests.test_baseline_with_a_non_finite_value_is_written must still pass (it asserts exit 0 and NaN in a baseline written from values patched into `make_baseline`; JsonEdgeTests' docstring: "Other values are written as json.dumps writes them, NaN included, as at the base (audit t7-10)"). The refusal is on reading a results file, not on writing a baseline. Not the money rule (JSON parsing, not `_exact_cost`).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LE -k test_baseline_refuses_a_results_file_with_nan_or_infinity_tokens
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LE
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master. 15a6e0f's `read_results` used the same `json.loads`, and its `baseline` wrote the file. Docstring: "Gap (last re-review of Task 10)".
- effect: fail-open (certifies a file no strict reader accepts as the pinned baseline)
- size: S
- after / same function as: after LE-C-04 (same function, `read_results`)
- Ruled (Malik, 2026-12-30, answer 8: "YES, refuse on read. `test_baseline_with_a_non_finite_value_is_written` must still pass."). A check where results are read does not break that test (it injects NaN by patching `make_baseline`); a check on the written baseline would. If LE-C-04 was reverted, this atom's fix may turn LE-C-04's `test_gate_pass_nan` into an unexpected success (see "Predicted closed-by pairs").
- Inventory's trial: a strict parse (`parse_constant` raising) in `read_results` passes this test and LE-C-04's `test_gate_pass_nan`, and breaks nothing else in the suite.

### LE-C-06: calibrate reads a labelled row whose output is an empty array, as at the base
State: runs. Wave 3, run position 62. Size S. Tests 1.

#### Brief

- module: llm-eval   source file: new-new/llm-eval/llm_eval.py   where: `_labelled_rows` (1179-1225), the check `"output" not in row or not isinstance(row["output"], (str, type(None)))`
- tests: new-new/llm-eval/tests/test_llm_eval.py :: AuditT710Restored.test_calibrate_reads_an_empty_array_output_as_before   (count: 1)
- now: `ConfigError: l.jsonl:1: labelled row 'a' needs a string output`, raised before any judge call.
- wanted: `calibrate(cfg, lab, judge)` on the row `{"id": "a", "input": "...", "output": [], "human": {"found": 0}}` returns `rep["n"] == 1` and `rep["agreement"] == 1.0`. Docstring: "a labelled row whose output is an empty array (a structured output with nothing found) is judged and counted, as it was".
- constraints: `test_a_malformed_labelled_row_is_exit_2_before_any_call` keeps `"output": 5` and a missing output as ConfigError. inventory-t7-10.md row 35 (NARROW) is about calibrate output: "Allow null; keep the rest refused" (int or object raised a traceback at the base). `test_calibrate_rows_read_as_before` holds. At 15a6e0f an array reached `run_judge`, and `_ws(candidate)` was only reached for a non-empty evidence string. At HEAD `_ws([])` is `""`, but a non-empty array with non-empty evidence would raise in `re.sub`. Decide whether non-empty arrays are accepted. The test pins only `[]`.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LE -k test_calibrate_reads_an_empty_array_output_as_before
  .superpowers/sdd/2026-12-30-known-defects/bin/chk LE
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: worse than master: the origin check (A4) lists Task 10's calibrate item among the "introduced" labels that hold. pin-report.md row "10 F2" (REGRESSION). Was: introduced.
- effect: refuses-valid
- size: S
- after / same function as: none

### SP-TWIN: four contradicted texts are not read as the stated value (the passing twin becomes an expected failure)
State: runs (tests only). Wave 3, run position 56. Size S. Tests 1.

#### Brief

Tests only (Malik, 2026-12-30, answer 13: "CONVERT it, in a tests-only commit before the serving-path atoms, into an expected-failure test that asserts the wanted reading."). No other file changes; `stated_value` is not changed.

- module: project-forge (rag-app template)   test file: new-new/project-forge/templates/rag-app/tests/test_serve_path.py   where: class `StatedValueKnownLimits` (line 231 at this plan's base), the test at line 245
- tests: new-new/project-forge/templates/rag-app/tests/test_serve_path.py :: StatedValueKnownLimits.test_contradictions_outside_the_word_list_are_still_read_as_the_value (passing; asserts `stated_value(text) == CLAIM`, that is `"30 days"`, for each of the four texts in `ACCEPTED_THOUGH_CONTRADICTED`)   (count: 1; becomes an expected failure)
- now: the test passes. It asserts the four wrong readings; the class docstring says they "are not what a real evaluation should accept".
- wanted: one commit, `test(project-forge): the serving-path twin asserts the wanted reading, as an expected failure (SP-TWIN)`, which: renames the test to `test_contradictions_outside_the_word_list_are_not_read_as_the_value` (the message names the old and the new name); decorates it with `@unittest.expectedFailure`; changes its assertion to `self.assertNotEqual(stated_value(text), CLAIM, text)` for each text, in the same loop; gives it a docstring saying that the four texts are contradicted or withdrawn, that the wanted reading is "not the stated value", and that a word list cannot reach it (the module docstring's judge or entailment check would); and changes the class docstring's sentence "These tests assert today's behaviour so the limit is on record" to say that the class's tests are expected failures of the wanted reading, kept so the limit is on record. `ACCEPTED_THOUGH_CONTRADICTED` keeps its four texts.
- constraints: no other test body changes. StatedValue.test_accepted_forms, test_not_inside_a_longer_token_or_after_a_joiner and the ServePath tests still pass; the three pinned tests of the class stay expected failures.
- check (each line from the worktree root, as written). The controller runs both at BASE and at the commit and records the output; at the commit it also removes the new test's decorator in the working tree, runs the first line, records that each of the four texts still reads `"30 days"` (the failure names the first text), and restores the file.
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk SP -k test_contradictions_outside_the_word_list
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAGALL
  ```
  Count check: `xfcount new-new/project-forge/templates/rag-app/tests/test_serve_path.py` rises by exactly 1.

#### Controller notes

- origin: not on master: tests/test_serve_path.py is absent at 15a6e0f.
- effect: other (a test oracle's record of its own limit)
- size: S
- after / same function as: before SP-02 and SP-03 (same class); SP-01's pinned test asks for the same kind of reading.
- Added by Malik's answer 13. Version 2's question 13 recommended this conversion; verify-plan-v2.md (defect 6) asked that, if conversion stayed, the commit get an owner and a check and the totals count it. Owner: an implementer agent; the controller runs the checks at BASE and at the commit; a reviewer agent that did not write it reads the commit ("Tests-only atoms"). The new expected failure belongs to this atom and stays pinned after it: no atom in this plan fixes it (SP-01, which would need the same judge or entailment check, stays pinned). It raises the plan's expected-failure total by one after position 56 (174 at the base, 175 after SP-TWIN, before any other atom's change).
- The facts review (finding 6) offered the plan's own twin rule instead (rewrite to the property, e.g. assert `!= None`); Malik chose conversion.

### SP-01: a myth-versus-fact page does not support the myth's value
State: stays-pinned. Wave 3 if released. Size M. Tests 1.

#### Brief

- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/tests/test_serve_path.py   where: `stated_value` (62-76) and its `CONTRA`/`sentences` helpers (49-59)
- tests: new-new/project-forge/templates/rag-app/tests/test_serve_path.py :: StatedValueKnownLimits.test_a_myth_versus_fact_page_does_not_support_the_myth   (count: 1)
- now: `"# Record retention\n\nMyth: " + POLICY_LINE + "\n\nFact: We keep them for 90 days.\n"` gives `"30 days"`.
- wanted: `stated_value(text) is None`.
- constraints: `StatedValueKnownLimits.test_contradictions_outside_the_word_list_are_not_read_as_the_value` (an expected failure, converted from a passing twin by Malik's answer 13) asserts that four contradicted texts are not read as `"30 days"` ("It is false that ...", "..., which is obsolete.", "... That rule was withdrawn in 2025.", "...? No."). A judge or entailment rewrite would flip those too, so it would close that test as well. `StatedValue.test_accepted_forms` and `test_not_inside_a_longer_token_or_after_a_joiner` hold. The `ServePath` tests hold.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk SP -k test_a_myth_versus_fact_page_does_not_support_the_myth
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAGALL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: not on master: tests/test_serve_path.py is absent at 15a6e0f (`git cat-file -e` fails); the origin check (A4) counts the serving-path label as holding because the test file is new. Docstring: "Gap (1152f21 task 10 F1)". Was: introduced.
- effect: other (relabelled from fail-open): `stated_value` is a test oracle inside the template's test file (tests/test_serve_path.py:62), and nothing outside that file uses it, so no tool's behaviour changes; the rendered project's serve-path test certifies a citation it should not.
- size: M
- after / same function as: same function as SP-02 and SP-03
- doubt: the docstring parks it on purpose: "a word list cannot cover every marker and the fix is the judge or entailment check named in the module docstring". Adding "myth" to a word list passes the test but is the very patch the docstring rejects. Recommend the plan rule on whether this test stays parked.
- Stays pinned (decision 11): the docstring parks it for a judge or entailment check that does not exist; a word list passes the test but is the patch the docstring rejects.

### SP-02: a policy sentence inside an HTML comment is not a stated value
State: runs. Wave 3, run position 57. Size S. Tests 1.

#### Brief

- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/tests/test_serve_path.py   where: `stated_value` / `sentences` (58-76)
- tests: new-new/project-forge/templates/rag-app/tests/test_serve_path.py :: StatedValueKnownLimits.test_a_policy_inside_an_html_comment_does_not_support_the_old_period   (count: 1)
- now: `"# Record retention\n\n<!-- " + POLICY_LINE + " -->\n\nThe current retention period for request records is 90 days."` gives `"30 days"`.
- wanted: `stated_value(text) != "30 days"`. Docstring: "Wanted: the comment is not a stated value."
- constraints: every test body in this file other than this atom's pinned test is unchanged: the file is both the source and the test file, and `stated_value` is the oracle of its passing tests. Must still pass: StatedValue.test_accepted_forms, test_not_inside_a_longer_token_or_after_a_joiner, the ServePath tests. StatedValueKnownLimits.test_contradictions_outside_the_word_list_are_not_read_as_the_value is an expected failure (it asserts that four contradicted texts are not read as `"30 days"`) and stays one: a change that makes it pass is an unexpected success, which the implementer reports. The comment text does not count as page text. rag-lite is not changed: the retrieved chunk keeps the comment (docstring).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk SP -k test_a_policy_inside_an_html_comment_does_not_support_the_old_period
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAGALL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: not on master: tests/test_serve_path.py is absent at 15a6e0f; the origin check (A4) counts the serving-path label as holding because the test file is new. pin-report.md row "10 F1 NEW_CODE"; recheck classes.txt "Severity: Critical". Was: introduced.
- effect: other (relabelled from fail-open): `stated_value` is a test oracle inside the template's test file (tests/test_serve_path.py:62), and nothing outside that file uses it, so no tool's behaviour changes; the rendered project's serve-path test certifies a citation it should not.
- size: S
- after / same function as: same function as SP-01 and SP-03

### SP-03: a struck-through policy sentence does not support the old period
State: runs. Wave 3, run position 58. Size S. Tests 1.

#### Brief

- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/tests/test_serve_path.py   where: `stated_value` / `sentences` (58-76)
- tests: new-new/project-forge/templates/rag-app/tests/test_serve_path.py :: StatedValueKnownLimits.test_a_struck_through_policy_does_not_support_the_old_period   (count: 1)
- now: `"# Record retention\n\n~~" + POLICY_LINE + "~~\n\nRequest records are now retained for 90 days."` gives `"30 days"`. The struck sentence is read, and the current one is skipped because `now` is in `CONTRA`.
- wanted: `stated_value(text) != "30 days"`.
- constraints: every test body in this file other than this atom's pinned test is unchanged: the file is both the source and the test file, and `stated_value` is the oracle of its passing tests. Must still pass: StatedValue.test_accepted_forms, test_not_inside_a_longer_token_or_after_a_joiner, the ServePath tests. StatedValueKnownLimits.test_contradictions_outside_the_word_list_are_not_read_as_the_value is an expected failure (it asserts that four contradicted texts are not read as `"30 days"`) and stays one: a change that makes it pass is an unexpected success, which the implementer reports. Struck-through text does not count as page text.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk SP -k test_a_struck_through_policy_does_not_support_the_old_period
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RAGALL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk DEMO
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: not on master: tests/test_serve_path.py is absent at 15a6e0f; the origin check (A4) counts the serving-path label as holding because the test file is new. Docstring: "Gap (db1d321 task 10 F1)". Was: introduced.
- effect: other (relabelled from fail-open): `stated_value` is a test oracle inside the template's test file (tests/test_serve_path.py:62), and nothing outside that file uses it, so no tool's behaviour changes; the rendered project's serve-path test certifies a citation it should not.
- size: S
- after / same function as: same function as SP-01 and SP-02
- doubt: as SP-01. The docstring says "parked for the judge or entailment check named in the module docstring". Unlike a word list, strike-through is deterministic markup, so this is weaker than SP-01's case.
- Triage (process review, applied by decision 11): runs. Strike-through is deterministic markup, by the block's own words.

### RA-S-01: run_all reads skip reasons from a structured record of each skip, not from the printed test output
State: not-atomic. Wave 1 if released. Size L. Tests 7.

#### Brief

- module: _integration   source file: new-new/_integration/run_all.py   where: `py_cmd` (95-106), `skip_lines` (138-157), `node_skip_lines` (160-171) and their callers in `main` (225-273)
- tests: new-new/_integration/tests/test_run_all_skips.py :: SkipLinesTest.test_stderr_without_newline_before_the_skip, SkipLinesTest.test_parenthesised_docstring_is_not_the_id, SkipLinesTest.test_unterminated_stdout_of_a_later_test_hides_nothing, SkipLinesTest.test_passing_test_printing_skipped_is_not_a_skip, SkipLinesTest.test_stderr_skipped_text_does_not_replace_the_reason, SkipLinesTest.test_skipped_subtests_keep_their_own_ids, NodeSkipLinesTest.test_a_reason_continued_on_the_next_line_is_read_whole   (count: 7)
- now:
  - stderr without a newline: `[]`, so the skip is lost.
  - parenthesised docstring: `SKIP m\tExport (CSV)\tno CSV plugin` (the docstring becomes the id).
  - a later test's unterminated stdout: `0 != 1`, so the skip is lost.
  - a passing test that prints "skipped 'README.md'": gets a SKIP line.
  - stderr "skipped" text before a real skip: the reason becomes `README.md`.
  - skipped subtests: both lines carry the parent id, without `(fmt='xml')`/`(fmt='csv')`.
  - node, a reason continued on the next line: `PowerShell not on PATH`, without the second line.
- wanted: each test's exact list (see the file). In short: one line per real skip, under its own test id (subtests with their parameters), with the reason as given, whatever else the suite prints.
- constraints: keep the output contract in the run_all docstring (lines 27-33). That is one `SKIP <module>\t<test>\t<reason>` line per skip, Node lines as `SKIP <module>\t(node) <test>\t<reason>` with `node: reason not read` for a counted skip whose reason is not read, and the `SKIPS python=<n>` line before the table. Passing pins: `SkipsCountLineTest.test_skips_count_line_sums_python_skips_only`, `NodeSkipLinesTest.test_tap_reporter`, `test_spec_reporter`, `test_skips_counted_but_not_read_still_get_lines`, `SkipLinesTest.test_tab_and_newline_in_a_reason_become_one_space_each`, `test_colour_codes_around_skipped`, `test_each_skipped_subtest_gets_a_line`. Rulings: progress.md:49 (parking and the count check), :59 (`SKIPS python=` and matching on `(suite, reason)`), :76 (Node skips get SKIP lines). The test ids will change form, for example to `test.id()`. check_all matches on `(suite, reason)`, not the id (progress.md:49), so allowed-skips.txt is unaffected. **The seven pins feed printed text to `skip_lines`/`node_skip_lines`, so they must be rewritten against the new source in the same change.** For example, run each snippet through the new path and compare its records. The report lists each old and new assertion. Note: run_tests.py fails a suite in which nothing executed and can watch resource warnings, which changes what `run_all` reports for such suites. Decide that explicitly.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk RUNALL -k SkipLinesTest -k NodeSkipLinesTest
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  .superpowers/sdd/2026-12-30-known-defects/bin/chk REG
  ```

#### Controller notes

- origin: not on master: `skip_lines` is absent at 15a6e0f and on master (introduced by ci/verification, NEW_CODE). The pins came from Task 1 and Task 2 adversary passes (.superpowers/sdd/2026-12-29-verification/progress.md:49, :57, :83).
- effect: fail-open (relabelled from other): SKIP lines are missing, invented or name the wrong test or reason, so check_all fails a correct build or matches an allowlist entry on a wrong reason, which certifies a skip that was not explained.
- size: L (design choices: run Python suites through run_tests.py or a wrapper, since the manifest `tests` command is what runs today; which Node reporter, which must exist on Node 22, the CI version in guardrails/registry/ci-profiles.json; and whether the Node half is split into its own atom after the Python half)
- after / same function as: none
- **Can one change close all seven?** Yes, one design: stop reading printed text. For Python, the skip reasons come from unittest's own result object, `result.skipped`, which holds `(test, reason)` per skip, subtests included, with `test.id()`. devtools/run_tests.py already writes exactly that to `AUDIT/skips.jsonl` (devtools/run_tests.py:214), and check_all reads it with `check_all.read_skips` (check_all.py:411). run_all can run each Python suite through run_tests.py with `--audit-dir`, or through a small result-recording wrapper with the same effect, then build its SKIP lines from those rows. That makes the six Python cases correct by construction: printed noise is no longer the source. For Node, the same idea needs a structured reporter (`node --test --test-reporter=<reporter> --test-reporter-destination=<file>`, a built-in reporter that carries the whole skip message, or a small custom reporter reading the test events' `skip` field). That closes the seventh. These are not seven parser patches. The run record rejected patching (progress.md:49: "a third parser patch would be attacked the same way").
- Not atomic (decision 10): the seven pinned tests feed printed text to `skip_lines`/`node_skip_lines`, so they must be rewritten against the new source in the same change, and the design probably adds a wrapper or reporter file. See "Needs its own plan".

### CM-01: an exact allowlist line in one profile and a prefix line in another that allow the same skip count as allowed everywhere
State: stays-pinned. Wave 1 if released. Size M. Tests 1.

#### Brief

- module: registry (guardrails)   source file: guardrails/registry/ci_matrix.py   where: `check`, the "allowed in every job" loop (190-196), which compares `(suite, reason)` as written
- tests: guardrails/registry/tests/test_ci_matrix.py :: CheckTests.test_exact_line_and_prefix_line_allowing_one_reason_must_be_declared   (count: 1)
- now: with `p1 | a | needs openpyxl` and `p2 | a | needs openpyxl*`, `--check` returns `0 != 1`.
- wanted: `run_cli(--check)` returns 1 until a `*` line declares the skip. Docstring: "the skip is allowed in every job that runs the suite, so it executes nowhere".
- constraints: `AllowedSkip.allows` (exact, or prefix when ending in `*`) is the matcher. The new comparison must reuse its meaning, not a second rule. The real allowlist must still pass: `python3 -B guardrails/registry/ci_matrix.py --check` exits 0 today. In the real guardrails/registry/allowed-skips.txt the only suite allowed in more than one running profile (ci-entrypoint: core vs windows) has no overlapping reasons, so the real file is unaffected.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk REG -k test_exact_line_and_prefix_line_allowing_one_reason_must_be_declared
  .superpowers/sdd/2026-12-30-known-defects/bin/chk REG
  .superpowers/sdd/2026-12-30-known-defects/bin/chk MATRIX
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: not on master: ci_matrix.py is absent at 15a6e0f and on master (introduced by ci/verification, NEW_CODE). Task 3 adversary F1 at 4615801 (verification progress.md:94).
- effect: fail-open (relabelled from other): `ci_matrix.py --check` exits 0 for a skip allowed in every job, so it certifies a matrix in which a test runs nowhere.
- size: M (deciding whether lines from different profiles can allow one common reason: exact vs prefix, prefix vs prefix. It must agree with `AllowedSkip.allows`, check_all.py:358-362.)
- after / same function as: none
- doubt: progress.md:95 records the ruling: "Ruling: the code stands; reasons are compared as written (my pre-dispatch ruling 2), because deciding whether two patterns overlap is a second matcher to keep in step with check_all's". Fixing this reverses that ruling. The plan must say so.
- The ruling it would reverse (verification progress.md:95): "the code stands; reasons are compared as written (my pre-dispatch ruling 2), because deciding whether two patterns overlap is a second matcher to keep in step with check_all's".
- Stays pinned (Malik, 2026-12-30, answer 6: "KEEP PINNED. The ruling stands."): verification progress.md:95, reasons are compared as written.

### CM-02: a profile name written twice in ci-profiles.json is exit 2
State: runs. Wave 1, run position 3. Size S. Tests 1.

#### Brief

- module: repository root check_all.py (the loader), pinned from the registry suite   source file: check_all.py   where: `load_profiles` (334-347): `json.loads` keeps the last copy of a repeated key
- tests: guardrails/registry/tests/test_ci_matrix.py :: CheckTests.test_duplicated_profile_name_is_exit_2   (count: 1)
- now: `{"profiles": {"p1": <no suites>, "p1": <good>}, ...}` gives `--check` `0 != 2`.
- wanted: `run_cli(--check)` returns 2. Docstring: "the loader is check_all.load_profiles (Task 2), and json.loads keeps the last copy of a repeated key, so the dropped copy never becomes a job".
- constraints: the change is in `load_profiles`, so `check_all --profile` also refuses such a file. Run guardrails/registry/tests/test_check_all.py. `load_profiles` raises `ValueError` naming the file, and both callers already turn that into exit 2. The real guardrails/registry/ci-profiles.json must still load (`ci_matrix.py --check` rc 0 today). A repeated key in `commands` or inside a profile: say whether the same rule applies.
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk REG -k test_duplicated_profile_name_is_exit_2
  .superpowers/sdd/2026-12-30-known-defects/bin/chk REG
  .superpowers/sdd/2026-12-30-known-defects/bin/chk MATRIX
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: not on master: `load_profiles` came with Task 2 of the verification plan (ci/verification, NEW_CODE); it is absent at 15a6e0f and on master. Verification progress.md:101.
- effect: fail-open (relabelled from robustness): `--check` exits 0 for a file whose first copy of a profile never becomes a job, so it certifies a matrix that drops a job the file declares.
- size: S
- after / same function as: none
- doubt: progress.md:101 filed it "below the floor" (it needs a duplicated key; the rendered workflow is the same). The ruling at progress.md:27 says "a malformed one must still give exit 2, never a pass", which favours fixing.
- Triage (process review, applied by decision 11): runs. Verification ruling (progress.md:27): "a malformed one must still give exit 2, never a pass".

### GB-01: guard-bash refuses a huge brace range quickly on Windows (Git bash) too
State: runs. Wave 4, run position 108. Size M. Tests 0.

#### Brief

- module: claude-hooks   source file: claude-hooks/kit/guards/guard-bash.sh   where: `split_words` (283-296). Line 287's subshell starts with `ulimit -t 2`, the only thing that stops `eval "w=( $1 )"` from expanding `{1..99999999}`.
- tests: claude-hooks/tests/test_guard_bash.py :: GuardBashTest.test_a_huge_brace_range_is_refused_quickly (line 118, `@unittest.skipIf(sys.platform == "win32", NO_CPU_LIMIT_ON_WINDOWS)`; a skip, not an expected failure)   (count: 0 expected failures; the pin is 1 skip)
- now (from the code and the run record; not runnable here): Git bash does not enforce `ulimit -t`, so the eval expands without end. CI run 52715149082 (windows-latest) ran out check_all's 600 s in this test. Per the docstring, `subprocess.run`'s timeout kills only the bash launcher and then waits on the pipe the working bash still holds. On macOS the test passes today.
- wanted: `assertDecision(BLOCK, "echo {1..99999999}")` within 8 s (`assertLess(time.monotonic() - start, 8)`), on Windows as on POSIX.
- constraints: everything the guard refuses or allows today stays the same; the suite's brace and expansion tests pin that (`split_words` feeds `WORDS`/`NOGLOB`; `words_expanded` compares them). This atom's commit removes the `skipIf` at claude-hooks/tests/test_guard_bash.py:117 together with the guard change. The allowlist line that the removal makes stale (guardrails/registry/allowed-skips.txt:46, `windows | claude-hooks | guard-bash.sh's CPU limit (ulimit -t) is not enforced by Git bash ...`) is removed by DOC-W4, not here. If the fix does not work on Windows, the test hangs the windows job rather than failing (docstring).
- check (each line from the worktree root, as written; `allow-skips:` lines name their skips with `--skips`): Locally (POSIX) these lines prove only that nothing regressed where `ulimit -t` already works. The pinned behaviour is verified only by the CI job `windows` (profile `windows`: windows-latest, Python 3.14, suite claude-hooks); its result at wave 4's second push (GB-01 and DOC-W4 alone, after the rest of wave 4 is green) is part of this atom's checks, and the atom closes as "green pending CI" until then.
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk CH -k test_a_huge_brace_range_is_refused_quickly
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 13/13 CH
  .superpowers/sdd/2026-12-30-known-defects/bin/chk MATRIX
  .superpowers/sdd/2026-12-30-known-defects/bin/chk INT
  ```

#### Controller notes

- origin: same as master (`git show 15a6e0f:claude-hooks/kit/guards/guard-bash.sh` line 287 is identical).
- effect: robustness (the v1 Index said fail-open; the block and the facts review say robustness): with kit/settings.example.json's hook config (`"timeout": 10, "onFailure": "block"`) the call is refused after 10 s, but the expanding bash is left running.
- size: M (design choice: a limit that does not depend on `ulimit`, either a wall-clock watchdog that kills the eval subshell, or a refusal of brace ranges above a size before the eval, which must handle several ranges in one word, steps, and letter ranges)
- after / same function as: none
- Inventory's design options: a wall-clock watchdog that kills the eval subshell, or a refusal of brace ranges above a size before the eval (which must handle several ranges in one word, steps, and letter ranges).
- Closes as "green pending CI" at the atom and becomes green or reverted on the Windows run of wave 4's second push, which holds only GB-01 and DOC-W4 (process review, finding 11: "GB-01 goes alone on its own push, since a failed fix hangs the Windows job"). The test's count in the Index is 0: it is a skip on Windows, not an expected failure.

## Group DOC: documentation atoms

A DOC atom changes documents only, and in DOC-W2 one comment in `xlkit/cells.py` (lines 140-142). It is the only kind of atom that edits `README.md`, module READMEs, `next-steps_analysis.md`, `guardrails/registry/allowed-skips.txt` or that comment. Seats: an implementer agent writes it; the controller runs its check lines itself; a reviewer agent that did not write it reviews it (no adversary, no librarian). The reviewer gets the Brief, the diff, and the ledger lines of the wave's atoms, and runs `git grep -n expectedFailure` itself.

### DOC-01: README open question 7 lists only what is still open
State: runs. Wave 1, run position 9. Size S. Tests 0.

#### Brief

- module: (root)   source file: README.md   where: "Open questions", item 7 (README.md:97-105 at the base)
- tests: none (documentation)
- now: the first bullet (dq-assert `--classified`) describes a defect fixed at 72903af and pinned by the passing test `test_sample_hidden_when_classified_on_other_object`. The other bullets name no atom.
- wanted: the dq-assert bullet is removed. The mask-clone, agent-loop and prompt-registry bullets each name their atom (MC-01, AL-L-01, PR-01) and its run position. The last two bullets (SQLite type affinity; X2) each say "parked: no pinned test; out of the known-defects plan". The closing "Recommended" line says the known-defects plan (docs/superpowers/plans/2026-12-30-known-defects.md) now holds the open ones.
- constraints: no other README item changes. Plain wording, no praise words.
- check (from the worktree root):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk MATRIX
  ```
  The reviewer reads the diff against `git show <base>:README.md`.

#### Controller notes

- origin: documentation. effect: other. size: S.
- Runs at the close of wave 1, before DOC-W1.

### DOC-W1: the documents match the head after wave 1
State: runs. Wave 1, run position 10. Size S. Tests 0.

#### Brief

- module: (root)   source files: README.md (open questions 7 and 8), next-steps_analysis.md (the "Still open" lists)
- tests: none (documentation)
- now: the "Still open" lists name defects that wave 1's green atoms closed.
- wanted: for each atom that went green in wave 1 (the ledger's lines), its defect is removed from the "Still open" sentence of its task in next-steps_analysis.md, and the sentence is rewritten so it still reads as one sentence; a defect that is still open keeps its words. README questions 7 and 8 change only where a wave-1 atom closed a bullet. Every "Still open" sentence agrees with the expected-failure tests at the head (`git grep -n expectedFailure`).
- constraints: no code or test changes.
- check (from the worktree root):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk MATRIX
  ```

#### Controller notes

- origin: documentation. effect: other. size: S.
- The cells.py comment that version 2 gave DOC-W1 is DOC-W2's now: XL-12 moved to wave 2 (its origin is `same as master`).

### DOC-W2: the documents match the head after wave 2
State: runs. Wave 2, run position 41. Size S. Tests 0.

#### Brief

- module: (root)   source files: README.md (open questions 7 and 8), next-steps_analysis.md (the "Still open" lists), new-new/recon/README.md (line 105 at the base), xlkit/cells.py (the comment at lines 140-142 only)
- tests: none (documentation)
- now: the "Still open" lists name defects that wave 2's green atoms closed. cells.py's comment at 140-142 says an uncached data-table cell is reported uncached only in a case that XL-12 widens. next-steps_analysis.md's closing note lists, as still open, "a partial approval file completed after the timeout still approves", whose pin AL-A-01 deletes by Malik's ruling. new-new/recon/README.md:105 says "A file written before `key_format` by the other tool is read as this tool's old format, so its tags can land on a different difference", which RC-06 makes false for reference-compare's side if it is green.
- wanted: as DOC-W1's "wanted", for wave 2's green atoms. If RC-06 is green, recon/README.md:105 says what holds now: an old recon file fed to reference-compare no longer tags a different difference; an old reference-compare file fed to recon still can (RN-02 stays pinned), unless RN-02 was closed too. The cells.py comment states what XL-12 made true (linked or not, an uncached data-table cell on a covered sheet is reported uncached), if XL-12 is green; otherwise it is left as it is. The partial-approval clause says the behaviour stays as it is today by Malik's ruling (2026-12-30), with no expected-failure test, if AL-A-01's commit is in.
- constraints: no code changes except the cells.py comment lines; no test changes.
- check (from the worktree root):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk XL
  .superpowers/sdd/2026-12-30-known-defects/bin/chk MATRIX
  ```

#### Controller notes

- origin: documentation. effect: other. size: S.
- The cells.py comment was moved to DOC-W2 from DOC-W1 (version 2), and from XL-12's block before that, so that XL-12 changes one source file.

### DOC-W3: the documents match the head after wave 3
State: runs. Wave 3, run position 71. Size S. Tests 0.

#### Brief

- module: (root)   source files: README.md (open questions 7 and 8), next-steps_analysis.md (the "Still open" lists), and any module README that a wave-3 atom's report names as made false
- tests: none (documentation)
- now: the "Still open" lists name defects that wave 3's green atoms closed.
- wanted: as DOC-W1's "wanted", for wave 3's green atoms. Each module README sentence that a wave-3 report names as made false is corrected. If SP-TWIN's commit is in, the serving-path clause of next-steps_analysis.md counts the contradicted-texts limit among its expected-failure tests.
- constraints: no code or test changes.
- check (from the worktree root):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk MATRIX
  ```

#### Controller notes

- origin: documentation. effect: other. size: S.

### DOC-W4: the documents match the head after wave 4
State: runs. Wave 4, run position 109. Size S. Tests 0.

#### Brief

- module: (root)   source files: README.md (open questions 7 and 8), next-steps_analysis.md (the "Still open" lists), guardrails/registry/allowed-skips.txt (line 46 at the base), and any module README that a wave-4 atom's report names as made false
- tests: none (documentation)
- now: the "Still open" lists name defects that wave 4's green atoms closed. README question 8 names the two Windows defects (GB-01, CI-08). If GB-01 is green, allowed-skips.txt:46 (`windows | claude-hooks | guard-bash.sh's CPU limit (ulimit -t) is not enforced by Git bash ...`) allows a skip that no longer exists, and check_all fails a stale line that does not end in `*`.
- wanted: as DOC-W1's "wanted", for wave 4's green atoms. README question 8 says which of GB-01 and CI-08 is closed (green pending CI until its push's run) and which is still open. If GB-01 is green, allowed-skips.txt:46 is removed. The MC-01, AL-L-01 and PR-01 bullets of question 7 are removed when their atoms are green.
- constraints: no code or test changes. If GB-01 was reverted, line 46 stays.
- check (from the worktree root):
  ```
  .superpowers/sdd/2026-12-30-known-defects/bin/chk MATRIX
  allow-skips: .superpowers/sdd/2026-12-30-known-defects/bin/chk --skips 13/13 CH
  ```
  The stale-line check itself runs in CI (the windows profile); this DOC atom and GB-01 go in wave 4's second push, alone, after the first push's run is green.

#### Controller notes

- origin: documentation. effect: other. size: S.
