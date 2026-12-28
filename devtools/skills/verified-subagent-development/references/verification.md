# Verification: checks, review, adversary

Part of verified-subagent-development. Read this before verifying each task,
and again before verifying each fix round. Your memory of it does not survive
compaction.

A task is **green** only when ONE commit has passed all three of these in
order. A commit is one version of the work.

1. **Checks: commands carry the verdict.** The implementer's report is a
   claim, not evidence.
   - Write the task's verification commands, copied from the brief's "Run:"
     lines, plus the plan's whole-repo gate if it names one, to
     `<workspace>/task-N-checks.txt`, one per line.
   - From the worktree, at the task's HEAD with a clean tree, run
     `bash scripts/run-checks <workspace>/task-N-checks.txt <workspace>/task-N-checks-<head7>.log`.
   - `PASS`: go to the review.
   - `FAIL`: enter the fix loop with the failing lines and the log path.
   - `UNEVALUATED`: the work is not green. The usual causes are skipped tests,
     a missing dependency, zero tests run, or a dirty tree. Make the checks
     really run, for example by installing the missing dependency outside the
     repo, then run them again. If they cannot run anywhere, the task stays
     not green. Ledger the cause as a Ruling. Never call it a pass.
   - Mark `allow-skips:` only on a line whose skips the plan explicitly
     permits, and say so in the ledger.
2. **Review: the model reads the code against the task.** Use the task review
   in SKILL.md ([task-reviewer-prompt.md](../task-reviewer-prompt.md)). It
   needs spec ✅ and quality approved. On a fix round, the scoped re-review
   ([re-review-prompt.md](../re-review-prompt.md)) is this seat.
3. **Adversary: a fresh, blind process tries to break it.**
   - Run `bash scripts/adversary-package PLAN_FILE N BASE HEAD`, where BASE is
     the task's base and not the fix base: the adversary always sees the whole
     task.
   - Then follow [adversary-prompt.md](../adversary-prompt.md).
   - The adversary passes when it ran and none of its proofs REPRODUCED. A
     seat that did not run is not a pass.

Run them in order, and do not start a seat until the one before it has
passed. The adversary is the most expensive seat, and attacking code that
fails its own checks wastes it.

## After any fix: the new commit starts at seat 1

A verdict belongs to the commit it judged. When a fix round makes a new HEAD:

- run the checks again, in full, at the new HEAD;
- run the scoped re-review over the fix range;
- run a **new** adversary over the **whole task** range, with a new package
  from `adversary-package` at the new HEAD.

The new adversary never sees the old findings. If a fix did not close a
finding, a fresh attacker will find it again. If it did, the old proof is
re-run as a regression check: add its command to `task-N-checks.txt` so it
runs in seat 1 from then on.

## Failures go to the library as they happen

When a check FAILs, a review finds a Critical or Important issue, or a proof
REPRODUCES, check whether the `pattern:pattern` skill (or another
failure-recording skill) is available. If it is, dispatch one background
librarian for that failure right then. Give it: what went wrong, the file and
commit, how it was caught (which seat), and the fix, or "fix pending". Never
batch failures to the end of the run.

## Ledger lines

- `Task N: checks <PASS|FAIL|UNEVALUATED> at <head7> (<why>)`
- `Task N: adversary at <head7>: <R> reproduced, <U> unproved (<codex|same-family adversary>)`
- `Task N: adversary unproved: <one line>`, one line each
- `Task N: green at <head7> (checks PASS, review clean, adversary 0 reproduced)`
- At the fix-loop cap, the completion line says `NOT green` and names the
  seat that never passed. The final message lists every task that is not
  green.
