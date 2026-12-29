# Verification: checks, review, adversary

Part of verified-subagent-development. Read this before verifying each task,
and again before verifying each fix round. Your memory of it does not survive
compaction.

A task is **green** only when ONE commit has passed all three of these in
order. A commit is one version of the work.

## The scope of every seat: the work done

Every seat judges the work this task did, which is the diff from the task's
BASE to its HEAD. None of them judges the product the work lands in.

- The checks run the task's own commands and the plan's gate.
- The review reads the task's diff against the task's text.
- The adversary attacks the change. A defect that is the same at BASE, and
  that the task text did not ask to change, is not a finding against this
  task, however real it is.
- The final review reads the branch's diff against the branch's base.

A defect in the product that the work did not cause is recorded, gets a
test, and blocks nothing: `Task N: pre-existing: <one line>`. It is for a
later plan. Fixing it inside this task widens the diff, and the next
adversary pass then attacks the wider diff.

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
     task. The package starts with the trust boundary the pre-flight scan
     wrote; the script refuses to build one without it.
   - Then follow [adversary-prompt.md](../adversary-prompt.md).
   - Sort every proof with `bash scripts/classify-proofs`, then apply "What
     blocks" below.
   - The adversary passes when it ran and no finding blocks. A seat that did
     not run is not a pass.

## What blocks

`classify-proofs` runs each proof at HEAD, at the task's BASE and, on a fix
round, at the previous head, and prints one class per proof. Only the first
four rows can block, and only inside the trust boundary and above the
severity floor:

| Class | Meaning | What you do |
|---|---|---|
| `FIX_REGRESSION` | held at the previous head, fails now | Blocks. The last fix round broke it: revert, do not patch (fix-loop.md). |
| `REGRESSION` | held at BASE, fails now | Blocks. The task broke it. |
| `NEW_CODE` | cannot run at BASE, fails now | Blocks. It tests code the task added. |
| `SAME_AT_BASE`, and the finding's Requirement is in the brief word for word | fails at BASE and now | Blocks. The task was asked for this and did not deliver it. Check with `grep -F` on the brief. |
| `SAME_AT_BASE`, any other | fails at BASE and now | Does not block. `Task N: pre-existing: <one line>`. |
| `UNPROVED` | does not fail now, or the proof is broken | Does not block. `Task N: adversary unproved: <one line>`. |

Then the trust boundary, for each finding that would block: its proof must
build its input only from what `<workspace>/threat-model.md` lists as
untrusted. One that needs a trusted input does not block:
`Task N: out of model: <one line> — needs <the trusted input>`. When the
boundary does not say which side an input is on, add the line to
threat-model.md with a `Ruling:` in the ledger, then apply it. The boundary
only ever grows by rulings; it is never bent for one finding.

Then the severity floor, for each finding still blocking: its "Ordinary use"
line must name a real sender and a real situation for an input like the
proof's. A proof that needs a magnitude, length, depth, encoding or timing
that no user, file or provider would produce does not block, whether it
fails open or closed: `Task N: below the floor: <one line> — needs <the input>`.
The floor is about the input, never about how much the fix would cost. A
plausible input that makes the change approve, send, certify, publish,
delete or leak what it must not is never below the floor.

So a finding blocks when all three hold: the work caused it, an untrusted
input carries it, and ordinary use reaches it.

Everything under the adversary's "Pre-existing", "Outside the trust
boundary", "Below the floor" and "Unproved" headings goes to the ledger
under the matching line.

**Every recorded line that reproduced gets a test** in the module's suite:
an expected-failure test that states the wanted behavior. They go in the
task's next commit if one is coming, else in one tests-only commit at the
end of the task. A commit that changes only test files, made for this, needs
seat 1 alone: the review and adversary verdicts of the commit below it stand.

Run them in order, and do not start a seat until the one before it has
passed. The adversary is the most expensive seat, and attacking code that
fails its own checks wastes it.

## After any fix: the new commit starts at seat 1

A verdict belongs to the commit it judged. When a fix round makes a new HEAD:

- run the checks again, in full, at the new HEAD;
- run the scoped re-review over the fix range;
- run a **new** adversary over the **whole task** range, with a new package
  from `adversary-package` at the new HEAD.

Classify the new pass with the previous head as the fourth argument:
`bash scripts/classify-proofs PROOFS OUT BASE PREV_HEAD`. That is what tells
a regression the fix made from one the task made.

The new adversary never sees the old findings. If a fix did not close a
finding, a fresh attacker will find it again. If it did, the old proof is
re-run as a regression check: add its command to `task-N-checks.txt` so it
runs in seat 1 from then on.

## Failures go to the library as they happen

When a check FAILs, a review finds a Critical or Important issue, or an
adversary finding blocks, check whether the `pattern:pattern` skill (or another
failure-recording skill) is available. If it is, dispatch one background
librarian for that failure right then. Give it: what went wrong, the file and
commit, how it was caught (which seat), and the fix, or "fix pending". Never
batch failures to the end of the run.

## Ledger lines

- `Task N: checks <PASS|FAIL|UNEVALUATED> at <head7> (<why>)`
- `Task N: adversary at <head7>: <B> blocking, <P> pre-existing, <M> out of model, <F> below the floor, <U> unproved (<codex|same-family adversary>)`
- `Task N: pre-existing: <one line>`, `Task N: out of model: <one line> — needs <input>`,
  `Task N: below the floor: <one line> — needs <input>`,
  `Task N: adversary unproved: <one line>`, one line each
- `Task N: green at <head7> (checks PASS, review clean, adversary 0 blocking)`
- At the fix-loop cap, the completion line says `NOT green` and names the
  seat that never passed. The final message lists every task that is not
  green.
