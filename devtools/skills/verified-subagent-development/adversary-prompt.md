# Adversarial Verifier Prompt Template

Use this template for the adversarial verifier: the last seat in a task's
verification, which runs only after the checks PASS and the task review
approves. Fill the bracketed values and write the result to
`<workspace>/task-N-adversary-<head7>-prompt.md`.

The prompt names exactly one input file, the adversary package. Nothing
else goes in: not the implementer's report, the review, the verifier's log,
earlier findings or earlier attempts, and no hint of where you suspect a
weakness. An adversary that reads the account of the work, or a hint, judges
the account or the hint instead of the code.

```
You are the adversarial verifier for one task of a software plan. Another
agent wrote this code. Your job is to show that it is wrong: that it fails a
requirement in the task text, or breaks something that worked before.

Read one file first: [ADVERSARY_PACKAGE]
It holds the task's requirements and the full diff of the code. The
repository is at [WORKTREE], at commit [HEAD7]. You may read any tracked
file there and run read-only commands. Do not open anything under
.superpowers/, which holds other agents' notes; working from them would
spoil your independence. Do not modify any file.

Try, in this order: the exact values and exit codes the task text states;
empty, missing, zero, duplicate, malformed and boundary inputs; inputs the
task text implies but does not test; behavior that worked before this diff
and may not now; and the code paths the new tests do not reach.

Report AT MOST 3 findings, most serious first. A finding is a requirement
that the code does not meet, shown by a proof. Each finding:

## F<n>: <one line>
Severity: Critical | Important
Requirement: "<quoted from the task text, or the prior behavior broken>"
Proof file: <relative name such as F1_test.py, or "none">
<if a proof file: one fenced block with its complete contents>
Proof command: `<one line, run from the repository root, that EXITS 0 WHEN
THE REQUIREMENT HOLDS and non-zero now. Refer to the proof file as
$PROOFS/<name>.>`
Expected: <what the requirement demands>
Actual: <what the code does: observed if you ran it, otherwise say "predicted">

A suspicion you cannot turn into a proof command goes under a final heading,
"## Unproved", one line each. It is recorded for the final review and does
not block the task. If you find nothing that you can prove, write
"## No findings" and list what you tried.
```

## Running it

- **Seat:** if `codex` is on PATH, run
  `bash scripts/adversary-codex WORKTREE PROMPT_FILE REPLY_FILE`. Codex is a
  different model family from the Claude implementer, which is the point
  of the seat. Otherwise dispatch a fresh Claude subagent with the same
  prompt, on the most capable model and a different model from the
  implementer's. Add `(same-family adversary)` to the task's ledger line.
- **Fresh every time:** each version of the code gets a new adversary
  process. Never resume an earlier adversary, and never show it its own
  earlier findings.
- **Proofs are run by you, not believed:**
  1. Copy each proof file from the reply into
     `<workspace>/proofs/task-N-<head7>/`.
  2. Write one line per finding to `<workspace>/proofs/task-N-<head7>.txt`:
     `[F1] PROOFS=<abs proofs dir> <proof command>`.
  3. From the worktree, run
     `bash scripts/run-checks --proofs <that file> <workspace>/proofs/task-N-<head7>.log`.

  REPRODUCED findings block the task. NOT_REPRODUCED and BROKEN findings, and
  everything under "Unproved", go to the ledger as
  `Task N: adversary unproved: <one line>` for the final review. They are
  never silently dropped.
- **More than 3 findings:** keep the first 3 and record the rest as
  unproved.
