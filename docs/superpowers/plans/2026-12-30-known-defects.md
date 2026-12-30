# Known-Defects Pass Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use verified-subagent-development to implement this plan, one atom at a time. Each atom is a task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Each known defect that is pinned by a test is fixed by a change small enough to judge on its own, or is left pinned on purpose with the reason written down.

**Architecture:** The plan is a list of atoms. An atom is one behaviour change in one source file, pinned by tests that already exist as expected failures. Every atom gets its own implementer, its own reviewer, its own blind adversary and a librarian's review of the fix, and each of the three sees only that atom's block and that atom's diff. An atom ends in one of two states: green (its pinned tests pass, its checks pass, its review is clean, its adversary proves nothing the atom caused, and a librarian has reviewed the fix against the library) or reverted to its base with its tests still pinned. Nothing is patched on top of a fix that broke something.

**Tech Stack:** Python 3.9+ standard library; the modules' own unittest suites; the CI workflow from the verification plan.

**Spec:** the pinned tests themselves (each test's docstring states the wanted behaviour), inventoried in the "Atoms" section below; `next-steps_analysis.md` ("Recommended sequence" row 3: "resolve known defects"); README.md "Open questions" 7 and 8. Run record of how each defect was found: `Productivity-Aids-worktrees/reliability-run-record/2026-12-28-reliability/`.

**Branch:** `fix/defects`, cut from `ci/verification`. Nothing is merged to master by this plan.

## What is in and what is out

- **126 atoms** in **28 source files**, from 163 pinned tests and three README notes. Sizes: 82 small (a few lines), 27 medium (one function), 17 large (needs a design choice, named in the atom).
- **Wave 1, 16 atoms:** introduced by `fix/reliability`, and fail-open (the tool approves, sends, certifies, publishes, deletes or leaks what it must not).
- **Wave 2, 39 atoms:** introduced by `fix/reliability`, anything else (refuses valid input, crashes, a wrong message).
- **Wave 3, 22 atoms:** already wrong on master, fail-open.
- **Wave 4, 44 atoms:** already wrong on master, the rest (robustness, messages, limits).
- **Moved to the consolidation plan, 5 atoms:** they change how a cost value is read, and that rule becomes one function in the consolidation plan's Task B1. They are listed here so nothing is lost; they are not run here.
- **Held, 30 atoms:** the inventory flagged a doubt (the wanted behaviour contradicts a passing test or an earlier ruling, or the test can be satisfied without closing anything). A held atom is not dispatched until Malik rules on it; the table "Held atoms" gives each question. A held atom keeps its wave.
- **Out:** the 11 money-rule seam tests (consolidation plan Task B1); the 20 capabilities in `new-v3/` (consolidation plan Part A); README question 7's dq-assert bullet (already fixed at 72903af; the README line is removed by atom DOC-01 below).

The waves are the order of work and the places to stop. After any wave the branch is in a state that can be kept: every atom is either green or untouched.

## Global Constraints

- **One atom, one source file.** An implementer changes the atom's source file and the atom's test file, and nothing else. In the test file it removes the expected-failure decorator from the atom's tests without changing their assertions, changes the passing tests the atom names under "constraints" exactly as the atom says, and adds the tests an adversary's proofs become. A fix that needs another file stops and reports; the controller splits the atom or holds it.
- **One atom, one set of seats.** The implementer's brief is the atom's block, this section and the trust boundary. The reviewer gets the atom's block and the atom's diff. The adversary's package is the atom's block and the atom's diff. Nobody is given another atom, the run record, or an earlier finding.
- **The seats judge the atom, not the module.** A defect that is the same at the atom's base is recorded and pinned, never fixed inside the atom. An adversary finding blocks only when the atom's diff caused it, an untrusted input carries it, and ordinary use reaches it.
- **Green or reverted.** An atom gets its first attempt and at most two fix rounds. A fix round that breaks something that held at the previous head is reverted, not patched. An atom that is not green after the second fix round is reverted to its base (`git revert` of its commits), its tests stay expected failures, and the ledger says what was tried. This is tighter than the skill's five rounds, on purpose: Phase 1's fix rounds added regressions at a steady rate.
- **Smallest change.** The fix is the smallest change that makes the atom's tests pass. It adds no check for an input the trust boundary lists as trusted, and no check the atom does not name. A check the audit round removed comes back only where the atom says so, and only as far as the atom says.
- **Atoms in one file run one after another**, in the order of the table "Order within a file"; each starts from the previous one's head. Atoms in different files are independent and may run at the same time in separate worktrees (at most four lanes at once; a lane is one source file).
- Python floor 3.9; standard library only; run Python with `-B`. Each atom's checks are the commands in its block (its tests, then its module's suite), on python3.9 and python3.14. No whole-repo run locally.
- CI is the whole-repo gate. `fix/defects` is pushed after each wave and all six jobs must be green before the next wave starts. Pushing needs Malik's go-ahead once. A new or changed skip needs its `allowed-skips.txt` line in the atom's commit.
- A pinned test that is deleted or rewritten (because the owner ruled the wanted behaviour is the other one) is named in the atom's commit message.
- **A passing test that asserts the defect.** Several defects were parked as a pair: an expected-failure test for the wanted behaviour and, beside it, a passing "safe half" test that asserts today's wrong outcome (RC-04: `test_negative_limit_does_not_change_the_verdict` asserts exit 1 for `--max-diffs -5`, the very thing `test_negative_limit_is_bad_input` calls wrong). Malik, 2026-12-30: this is an anti-pattern for tests. In such an atom the passing twin is rewritten to assert only the property it was written to protect (there: nothing is approved, so the exit is not 0 and the result line is not "all differences classified"), never the wrong value itself. The atoms' "constraints" lines name the twins that are known; an implementer who finds another reports it instead of deleting it.
- Every failure of a seat goes to a librarian when it happens. Library updates go through a librarian only.
- Commit message: `fix(<module>): <the atom's title> (<atom id>)`.

## Trust boundary

Written to `<workspace>/threat-model.md` before the first atom, from the reliability plan's boundary (run record, `threat-model.md`): untrusted are the files the tools read, configuration files, command-line arguments and environment variables, a provider's reply after JSON parsing, and the timing and order of ordinary events; trusted are objects the caller's own code builds, code that reaches past the public interface, anyone who can already write the folder or file that grants the thing guarded, and names a person asserts about themselves.

## How one atom runs

- [ ] **Step 1: Brief.** The controller extracts the atom's block to `<workspace>/<ID>-brief.md` and records BASE.
- [ ] **Step 2: Implementer** (its own agent; the cheapest tier for size S, a mid tier for M and L). It runs the atom's tests with the decorator removed and records the failure (the atom's "now" line must match), makes the change, runs the atom's "check" commands on both interpreters, commits, and writes `<ID>-report.md`.
- [ ] **Step 3: Checks**, run by the controller at the atom's head: the atom's "check" commands. A skipped pinned test is not a pass (RL-01 needs a case-insensitive filesystem, WR-04 needs Python 3.14, CI-08 and GB-01 need the Windows CI job: the atom says so, and that job is then part of the atom's checks).
- [ ] **Step 4: Reviewer** (its own agent): the atom's block, the report, the diff `BASE..HEAD`. Spec: do the pinned tests pass for the reason the atom states, and is nothing changed that the atom does not name. Quality: the usual.
- [ ] **Step 5: Adversary** (its own Codex process): the atom's block and diff only. Its proofs are classified against BASE.
- [ ] **Step 6: Librarian review** (Malik, 2026-12-30: each fix needs librarian review). After the adversary and before the atom is closed, one librarian is given the atom's block, the diff and the names of the tests that now pass. It finds the anti-pattern entry the defect is a case of (or writes one), reads the fix against that entry's counter, and replies with: the entry, whether the fix is the entry's counter or something else, and whether it marks the row countered, countered in part (naming what is left) or seen. A librarian that finds the fix does not counter what it claims is a finding against the atom and opens a fix round like any other. Librarians run one at a time; atoms queue for this step.
- [ ] **Step 7: Close.** Green needs all four: checks, review, adversary, and the librarian's reply. One ledger line, `<ID>: green at <sha>; library <entry id> <status>`. Not green: a fix round (at most two), or the revert, and `<ID>: reverted to <base>; <what was tried>`.

## Held atoms: questions for Malik

Each is held until answered. "Fix as pinned" means the pinned test's behaviour is wanted and the atom runs; "leave" means the pinned test is deleted or stays an expected failure, as the answer says.

| Atom | Wave | The doubt, as the inventory states it |
|---|---|---|
| RR-04 | 1 | the docstring says the brief only checks types "where the driver returned one"; refusing a partial list goes beyond that brief. I believe it should be fixed (fail closed), but it is a choice. |
| RR-05 | 2 | the docstring says it was left open because "adding them changes the contract's accepted types, which this task was not asked to do". The owner may want to confirm that widening the declarable types is wanted. |
| RC-07 | 2 | 2 MB for 19,000 distinct differences is about 105 bytes each, which a per-identity count can exceed by itself. I am not sure the bound is reachable without weakening the one-tag-one-difference rule. Worth an owner decision before anyone builds it; it is not a correctness defect. |
| RN-02 | 3 | the fix needs a guess at a file's origin from its other rows, or refusing every ambiguous legacy row (which breaks the passing test above). Ruling 339 chose to document the limit; the docstring says "Such files should be re-classified, not fed across tools". I would ask the owner whether to fix or to keep it documented. |
| DP-03 | 1 | a design choice with a user-visible field in another module's packets; owner input wanted. It is the narrowest race of the group (same digest, env, deployer and second, and our own hook writing nothing). |
| CI-05 | 2 | the wanted behaviour reverses what two passing tests pin; one side must change. I would ask the owner which holds before this atom is given out. |
| RA-05 | 2 | the wanted behaviour for `.rag.sqlite.tmp-<id>` is what the two tests above forbid: a later run cannot tell a killed run's file from a concurrent run's live file or from the only copy of an "inconsistent" run's new index. Only the fixed-name `.rag.sqlite.tmp` (left by a version before the per-run name) can be removed without reopening that. Recommend: rule first; at most remove the fixed name and narrow the test. |
| RA-06 | 4 | mild. Carrying 2 for the indexer's bad input while redact's bad input stays 1 makes the rule depend on which tool read the bad file. Worth a one-line ruling before the fix. |
| LC-06 | 2 | parked twice as "a fix would add behaviour, not remove a check" (progress.md:510, :532). The wanted behaviour is reachable only by a class-identity design in the lib; if a cross-file change is needed (lib plus `_lib_file`), mark it `cross-file`. Recommend deciding LC-05 and LC-06 as one ruling before either is fixed. |
| OP-02 | 2 | the test's own docstring says this belongs to a kit-wide change; fixing one lib makes it differ from every other module's bootstrap. Recommend leaving it to that change. |
| LK-03 | 2 | should not be fixed as stated. The walk only follows `__closure__` cells, so hiding the runner one level down (in a tuple or dict in a cell) passes the test without closing any route. In-process code is trusted elsewhere in the run record (progress.md:506, lane t8 CONFLICT row 5; llm-client's "trust boundary" pickle ruling). Recommend recording this as a documented limit and dropping the expected failure. |
| LK-04 | 2 | as LK-03: closure cells are writable in CPython; the test can be passed by making the sending path not read the cell `.redact` exposes, but any other cell stays writable. If kept, fix the `_GatedRunner` docstring claim the test names in any case. |
| LK-05 | 2 | as LK-03: `object.__setattr__` bypasses any `__setattr__` guard; passing the test means `__call__` must not read the attribute it writes, which moves the reference, not the route. |
| WR-03 | 4 | the wanted behaviour reverses a ruling (progress.md:249), which chose not to follow `__wrapped__` because a decorator may be the one that takes the key and `**kwargs` may forward it somewhere that rejects it. Needs a new ruling before any fix; recommend not fixing as written. |
| PR-01 | 4 | the README says only "a misleading error message (`prompt_registry.py:339`)". The equal-sha message above is the misleading output I could produce from that line; confirm with whoever wrote the bullet before fixing. |
| AL-S-03 | 4 | the Anthropic API sends `cache_creation_input_tokens` alongside `cache_creation`. A reply with the parts and no aggregate is malformed or partial. A provider reply is on the untrusted side of the threat model, so the case is in scope, but it is unusual. |
| AL-S-05 | 4 | threat-model.md lists "any subclass of a built-in type or mapping type that json does not produce" as trusted. JSON cannot produce this input, only in-process code can. Under the audit round's rule this is not a finding. Fix it only if the plan wants the audit to agree with the count for in-process objects too. |
| AL-S-06 | B | the docstring's "a blank cost limit was no limit" is true at 15a6e0f only because the token check ran first. With `max_tokens` > 0, the base reached `float("")` and raised `ValueError`. Restore what the test pins (the zero-token run reports) and say which reading was chosen. |
| AL-S-08 | B | threat-model.md lists subclasses of built-in types as trusted. JSON config cannot produce `Shown`. It is a regression against 15a6e0f all the same, so restoring the base reading adds no check. |
| AL-S-09 | 4 | threat-model.md: "any subclass of a built-in type or mapping type that json does not produce" is trusted. These three inputs exist only in-process. By the audit round's rule this is not a finding. Fix it only if the plan wants it. |
| AL-S-12 | 4 | a count past 4300 digits cannot arrive from a provider. On every interpreter that has the limit, `json.loads` of such an int raises: I checked `json.loads("1"*5000)` on 3.14. Only an in-process client can produce one, and threat-model.md lists in-process objects as trusted. |
| AL-A-01 | 1 | the run record holds two rulings that conflict. Audit row 26 (REMOVE: the brief keeps the timeout "as it is today") and the third pass (FIX_REGRESSION, quoting the task-14 brief's partial-file sentence) disagree. The plan must rule which stands before an implementer starts. If the pin stands, the three tests above are rewritten in the same commit, and the report lists each old and new assertion. |
| AL-A-04 | 3 | inventory-t9-14.md **row 32** removed d844713's per-run nonce in request ids, which closed this. Verdict REMOVE: "Not in task 14 (partial or unreadable files); the decision file is a trusted writer's complete decision". threat-model.md lists the approvals-folder writer as trusted. A fix re-adds a check of the kind the audit removed. The plan should rule first. |
| AL-A-05 | 3 | the same as AL-A-04 (inventory row 32, REMOVE). The plan should rule first. |
| LE-C-02 | B | the docstring says "No adapter in the repo returns one; llm-client returns a float". A Fraction cannot come from JSON, and in-process client objects are trusted (threat-model.md). Fold it into the money-rule decision or drop it. |
| SP-01 | 1 | the docstring parks it on purpose: "a word list cannot cover every marker and the fix is the judge or entailment check named in the module docstring". Adding "myth" to a word list passes the test but is the very patch the docstring rejects. Recommend the plan rule on whether this test stays parked. |
| SP-03 | 1 | as SP-01. The docstring says "parked for the judge or entailment check named in the module docstring". Unlike a word list, strike-through is deterministic markup, so this is weaker than SP-01's case. |
| CM-01 | 2 | progress.md:95 records the ruling: "Ruling: the code stands; reasons are compared as written (my pre-dispatch ruling 2), because deciding whether two patterns overlap is a second matcher to keep in step with check_all's". Fixing this reverses that ruling. The plan must say so. |
| CM-02 | 2 | progress.md:101 filed it "below the floor" (it needs a duplicated key; the rendered workflow is the same). The ruling at progress.md:27 says "a malformed one must still give exit 2, never a pass", which favours fixing. |
| OP-01 | 4 | not a doubt about the behaviour: refusing an hmac policy without a key at load also requires rewriting one passing test in another module (llm-eval's `test_retained_preview_under_an_hmac_policy_with_no_key_writes_nothing`), which is outside the one-file rule. Allow that one test edit in this atom, or split it. |

Decided already (2026-12-30): XL-12, an unlinked, uncached data-table cell is reported uncached; CI-06, an OS-only cycle names the OS. Both run as pinned.

## Order within a file

| Source file | Atoms, in order |
|---|---|
| `reports/report-registry/server/report_core.py` | RR-01, RR-03, RR-04, RR-06, RR-07, RR-08, RR-09, RR-10, RR-11 |
| `reports/report-registry/server/report_contract.py` | RR-02, RR-05 |
| `reports/reference-compare/reference_compare.py` | RC-01, RC-02, RC-03, RC-04, RC-05, RC-06, RC-07, RN-02 |
| `xlkit/workbook.py` | XL-01, XL-10, XL-13 |
| `xlkit/parity.py` | XL-02, XL-11, XL-12 |
| `xlkit/cells.py` | XL-03, XL-04, XL-05, XL-06, XL-07, XL-08, XL-09 |
| `new-new/deploy-promote/deploy_promote.py` | DP-01, DP-02, DP-03, DP-04, DP-05, DP-06, DP-07, DP-08 |
| `new-new/ci-entrypoint/ci.py` | CI-01, CI-02, CI-03, CI-04, CI-05, CI-06, CI-07, CI-08 |
| `new-new/project-forge/templates/rag-app/scripts/build_index.py` | RA-01, RA-02, RA-03, RA-04, RA-05, RA-06, RA-07, RA-08, RA-09, RA-10, RA-11, RA-12 |
| `new-new/rag-lite/rag_lite.py` | RL-01, RL-02, RL-03 |
| `new-new/llm-client/llm_client.py` | LC-01, LC-02, LC-03, LC-04, LC-05 |
| `libs/outbound-privacy/outbound_privacy.py` | LC-06, OP-01, OP-02 |
| `llmkit/runners.py` | LK-02, LK-03, LK-04, LK-05 |
| `new-new/llm-eval/llm_eval.py` | LE-01, LE-02, LE-03, LE-C-01, LE-C-02, LE-C-03, LE-C-04, LE-C-05, LE-C-06 |
| `new-new/dq-assert/dq_assert.py` | DQ-01, DQ-02 |
| `new-new/workflow-runner/workflow_runner.py` | WR-01, WR-02, WR-03, WR-04, WR-05, WR-06, WR-07, WR-08 |
| `new-new/agent-loop/agent_loop.py` | AL-S-01, AL-S-02, AL-S-04, AL-S-05, AL-S-06, AL-S-07, AL-S-08, AL-S-09, AL-S-10, AL-S-11, AL-S-12, AL-A-01, AL-A-02, AL-A-03, AL-A-04, AL-A-05, AL-A-06, AL-A-07, AL-L-01 |
| `new-new/project-forge/templates/rag-app/tests/test_serve_path.py` | SP-01, SP-02, SP-03 |

Within a file the order is wave first, then the order above. An atom's own "after / same function as" line overrides this where it names another atom.

## Index

| Atom | Wave | Size | Origin | Effect | Tests | Source file | Wanted |
|---|---|---|---|---|---:|---|---|
| LK-01 | 1 | M | branch | fail-open | 1 | `llmkit/provenance/judge.py` | statements "7" and 7 do not share one verdict |
| AL-A-01 (held) | 1 | M | branch | fail-open | 1 | `new-new/agent-loop/agent_loop.py` | a partial approval completed after the timeout does not approve |
| AL-A-02 | 1 | S | branch | fail-open | 1 | `new-new/agent-loop/agent_loop.py` | an approval whose ref is the non-JSON token NaN is not a decision |
| DP-03 (held) | 1 | L | branch | fail-open | 1 | `new-new/deploy-promote/deploy_promote.py` | a concurrent promote's identical record does not count as ours |
| DP-07 | 1 | S | branch | fail-open | 1 | `new-new/deploy-promote/deploy_promote.py` | an evidence ledger whose last line was unterminated is not certified as recorded |
| LE-03 | 1 | S | branch | fail-open | 1 | `new-new/llm-eval/llm_eval.py` | a hand-built Gate with a blank approval reference does not turn retention on |
| RA-02 | 1 | L | branch | fail-open | 1 | `new-new/project-forge/templates/rag-app/scripts/build_index.py` | two overlapping builds cannot republish a withdrawn document |
| RA-04 | 1 | M | branch | fail-open | 1 | `new-new/project-forge/templates/rag-app/scripts/build_index.py` | a rebuild does not make a private corpus document world-readable |
| SP-01 (held) | 1 | M | branch | fail-open | 1 | `new-new/project-forge/templates/rag-app/tests/test_serve_path.py` | a myth-versus-fact page does not support the myth's value |
| SP-02 | 1 | S | branch | fail-open | 1 | `new-new/project-forge/templates/rag-app/tests/test_serve_path.py` | a policy sentence inside an HTML comment is not a stated value |
| SP-03 (held) | 1 | S | branch | fail-open | 1 | `new-new/project-forge/templates/rag-app/tests/test_serve_path.py` | a struck-through policy sentence does not support the old period |
| WR-02 | 1 | S | branch | fail-open | 1 | `new-new/workflow-runner/workflow_runner.py` | a python step's own non-null idempotency_key argument reaches the target as written |
| RC-01 | 1 | L | branch | fail-open | 1 | `reports/reference-compare/reference_compare.py` | a format 2 row copied into a seven-column ledger (key_format dropped) approves only the key it was made for |
| RC-02 | 1 | S | branch | fail-open | 1 | `reports/reference-compare/reference_compare.py` | a row marked key_format 1 is read as a legacy row, not as format 2 |
| RR-04 (held) | 1 | S | branch | fail-open | 1 | `reports/report-registry/server/report_core.py` | a driver that returns fewer column types than columns is refused |
| XL-12 | 1 | S | branch | fail-open | 1 | `xlkit/parity.py` | an unlinked, uncached data-table cell on a covered sheet is reported uncached (owner decision 2026-12-30) |
| CM-02 (held) | 2 | S | branch | robustness | 1 | `check_all.py` | a profile name written twice in ci-profiles.json is exit 2 |
| CM-01 (held) | 2 | M | branch | other | 1 | `guardrails/registry/ci_matrix.py` | an exact allowlist line in one profile and a prefix line in another that allow the same skip count as allowed  |
| LC-06 (held) | 2 | L | branch | other | 1 | `libs/outbound-privacy/outbound_privacy.py` | a bare `import outbound_privacy` after a Client gives the Client's Gate class |
| OP-02 (held) | 2 | S | branch | other | 1 | `libs/outbound-privacy/outbound_privacy.py` | the lib resolves through its own copy of _kitpath |
| LK-03 (held) | 2 | L | branch | other | 1 | `llmkit/runners.py` | no closure of a gated runner reaches the inner runner |
| LK-04 (held) | 2 | M | branch | other | 1 | `llmkit/runners.py` | the gate cannot be swapped by writing the closure cell of `.redact` |
| LK-05 (held) | 2 | M | branch | other | 1 | `llmkit/runners.py` | `object.__setattr__` cannot replace a gated runner's `_call` |
| RA-S-01 | 2 | L | branch | other | 7 | `new-new/_integration/run_all.py` | run_all reads skip reasons from a structured record of each skip, not from the printed test output |
| AL-A-03 | 2 | S | branch | other | 1 | `new-new/agent-loop/agent_loop.py` | an approval file whose ref is 0 does not leave an approved action rated as unapproved in the SIEM |
| AL-S-04 | 2 | M | branch | other | 1 | `new-new/agent-loop/agent_loop.py` | an audit event's token counts can be read by llm-audit's report even when the usage was malformed |
| AL-S-10 | 2 | S | branch | other | 1 | `new-new/agent-loop/agent_loop.py` | a call whose tool body ran is not logged budget_stopped when run_tool then fails |
| CI-04 | 2 | S | branch | refuses-valid | 1 | `new-new/ci-entrypoint/ci.py` | `"needs": null` in this host's override of an unselected stage is no needs |
| CI-05 (held) | 2 | M | branch | refuses-valid | 1 | `new-new/ci-entrypoint/ci.py` | with --no-deps, an unknown stage in this host's override needs does not stop the run |
| DP-05 | 2 | S | branch | other | 1 | `new-new/deploy-promote/deploy_promote.py` | the gate note names both the deployer and the committer when they approve with trailing spaces |
| DP-08 | 2 | M | branch | refuses-valid | 1 | `new-new/deploy-promote/deploy_promote.py` | a ledger rotated while the record is written still counts as recorded |
| DQ-02 | 2 | S | branch | other | 1 | `new-new/dq-assert/dq_assert.py` | a whole name quoted two ways clears its own unclassified column |
| LC-04 | 2 | S | branch | other | 1 | `new-new/llm-client/llm_client.py` | a pickled Client subclass keeps its __slots__ values |
| LC-05 | 2 | M | branch | other | 1 | `new-new/llm-client/llm_client.py` | llmkit's loaded copy of llm_client and llm_client itself share one Gate class |
| LE-C-06 | 2 | S | branch | refuses-valid | 1 | `new-new/llm-eval/llm_eval.py` | calibrate reads a labelled row whose output is an empty array, as at the base |
| RA-05 (held) | 2 | M | branch | other | 1 | `new-new/project-forge/templates/rag-app/scripts/build_index.py` | a later successful build removes stale temporary index files |
| RA-07 | 2 | M | branch | robustness | 2 | `new-new/project-forge/templates/rag-app/scripts/build_index.py` | an interrupt in main's two unguarded windows is reported before it is re-raised |
| RA-08 | 2 | M | branch | robustness | 2 | `new-new/project-forge/templates/rag-app/scripts/build_index.py` | an interrupt inside finish's own inspection is reported before it is re-raised |
| RA-10 | 2 | S | branch | robustness | 1 | `new-new/project-forge/templates/rag-app/scripts/build_index.py` | a staging folder that cannot be made is a "build failed" message, exit 1 |
| RA-11 | 2 | S | branch | robustness | 1 | `new-new/project-forge/templates/rag-app/scripts/build_index.py` | a clean-up error after a verified publish still exits 0, naming the leftover |
| RA-12 | 2 | S | branch | other | 1 | `new-new/project-forge/templates/rag-app/scripts/build_index.py` | a set-aside folder that clean-up could not remove is named |
| RL-01 | 2 | S | branch | refuses-valid | 1 | `new-new/rag-lite/rag_lite.py` | one folder named in two letter cases is one root, not a collision |
| RL-03 | 2 | M | branch | refuses-valid | 1 | `new-new/rag-lite/rag_lite.py` | a binary file does not collide with a text file of the same name |
| RN-01 | 2 | S | branch | other | 1 | `new-new/recon/recon.py` | a bool key part is written as the rows lib renders it (`true`, not `True`) |
| WR-04 | 2 | S | branch | refuses-valid | 1 | `new-new/workflow-runner/workflow_runner.py` | on Python 3.14 a target with a TYPE_CHECKING-only annotation still runs |
| WR-05 | 2 | S | branch | other | 1 | `new-new/workflow-runner/workflow_runner.py` | a write step whose target module is missing fails without review |
| WR-06 | 2 | M | branch | other | 1 | `new-new/workflow-runner/workflow_runner.py` | a write step whose arguments the target does not accept fails without review |
| WR-07 | 2 | S | branch | other | 1 | `new-new/workflow-runner/workflow_runner.py` | a write cmd step whose binary does not exist fails without review |
| RC-03 | 2 | M | branch | refuses-valid | 1 | `reports/reference-compare/reference_compare.py` | a repeated difference tagged once without key_format and once with key_format 2 keeps both tags |
| RC-07 (held) | 2 | L | branch | other | 1 | `reports/reference-compare/reference_compare.py` | peak memory is bounded by --max-diffs, not by the number of differences |
| RR-02 | 2 | S | branch | refuses-valid | 1 | `reports/report-registry/server/report_contract.py` | a column declared `DECIMAL (18,2)` (space before the bracket) matches a returned `DECIMAL` |
| RR-05 (held) | 2 | S | branch | other | 1 | `reports/report-registry/server/report_contract.py` | SHORT, BYTE and DEC are declarable types (each alias name is a known type) |
| RR-03 | 2 | S | branch | refuses-valid | 1 | `reports/report-registry/server/report_core.py` | a returned `Straße` is the same column as a declared `STRASSE` |
| XL-13 | 2 | S | branch | other | 1 | `xlkit/workbook.py` | the workbook dump does not print an uncached data-table cell as a bare `=` |
| GB-01 | 3 | M | master | fail-open | 1 | `claude-hooks/kit/guards/guard-bash.sh` | guard-bash refuses a huge brace range quickly on Windows (Git bash) too |
| LK-02 | 3 | L | master | fail-open | 1 | `llmkit/runners.py` | under a privacy policy, a system prompt given through extra_args is redacted |
| AL-A-04 (held) | 3 | L | master | fail-open | 1 | `new-new/agent-loop/agent_loop.py` | a decision file left by an earlier identical request does not approve a new one |
| AL-A-05 (held) | 3 | L | master | fail-open | 1 | `new-new/agent-loop/agent_loop.py` | the same irreversible call twice in one step needs two approvals |
| DP-01 | 3 | S | master | fail-open | 1 | `new-new/deploy-promote/deploy_promote.py` | `--who "ops "` is still the deployer: `ops` cannot approve |
| DP-06 | 3 | S | master | fail-open | 1 | `new-new/deploy-promote/deploy_promote.py` | a full-width or small commercial at (U+FF20, U+FE6B) before a time is read as the "@" separator |
| DQ-01 | 3 | S | master | fail-open | 1 | `new-new/dq-assert/dq_assert.py` | an "unclassified here" row for `sales..orders_view` does not clear the column on `sales.orders_view` |
| LC-01 | 3 | M | master | fail-open | 1 | `new-new/llm-client/llm_client.py` | an address split across two text blocks of one message is not sent on the anthropic adapter |
| LE-01 | 3 | M | master | fail-open | 1 | `new-new/llm-eval/llm_eval.py` | a card cut short by an overlapping detection does not show its digits in the preview |
| LE-02 | 3 | M | master | fail-open | 1 | `new-new/llm-eval/llm_eval.py` | an IBAN cut by an overlapping phone detection is redacted whole in the preview |
| RA-01 | 3 | L | master | fail-open | 1 | `new-new/project-forge/templates/rag-app/scripts/build_index.py` | a rebuild under a live write-ahead log does not bring a withdrawn document back |
| RA-03 | 3 | M | master | fail-open | 1 | `new-new/project-forge/templates/rag-app/scripts/build_index.py` | an empty source with an invalid redaction config fails and keeps the previous index |
| WR-01 | 3 | S | master | fail-open | 1 | `new-new/workflow-runner/workflow_runner.py` | a python target whose import raises SystemExit does not escape the run |
| RC-06 | 3 | L | master | fail-open | 1 | `reports/reference-compare/reference_compare.py` | an old recon file fed to reference-compare never tags a different difference |
| RN-02 (held) | 3 | L | master | fail-open | 1 | `reports/reference-compare/reference_compare.py` | an old reference-compare file fed to recon never tags a different difference |
| RR-01 | 3 | S | master | fail-open | 1 | `reports/report-registry/server/report_core.py` | a declared `id`,`ID` pair returned swapped (`ID`,`id`) is refused, not certified |
| XL-03 | 3 | M | master | fail-open | 3 | `xlkit/cells.py` | cells and rows without an `r` attribute are placed by their position |
| XL-04 | 3 | S | master | fail-open | 2 | `xlkit/cells.py` | two cells at one address are a ValueError naming the address |
| XL-11 | 3 | S | master | fail-open | 1 | `xlkit/parity.py` | a one-shot iterator passed as `cover` is still scanned |
| XL-01 | 3 | S | master | fail-open | 8 | `xlkit/workbook.py` | `Workbook.value` and `Workbook.formula` resolve `$B$1`-style and lower-case references |
| OP-01 | 4 | L | master | robustness | 1 | `libs/outbound-privacy/outbound_privacy.py` | a policy whose llm rule is hmac is refused when the gate is loaded, naming the key |
| AL-A-06 | 4 | S | master | robustness | 2 | `new-new/agent-loop/agent_loop.py` | a file approver's timeout that is not a finite number is a config error |
| AL-A-07 | 4 | M | master | other | 1 | `new-new/agent-loop/agent_loop.py` | a tool call that a handler makes through run_tool has its outcome record |
| AL-L-01 | 4 | S | master | other | 1 | `new-new/agent-loop/agent_loop.py` | a module load that fails leaves sys.modules as it was |
| AL-S-02 | 4 | S | master | other | 1 | `new-new/agent-loop/agent_loop.py` | a 1-hour cache write counts toward max_tokens, and counts once |
| AL-S-05 (held) | 4 | S | master | other | 1 | `new-new/agent-loop/agent_loop.py` | the audited tokens equal what the loop counted, for a dict subclass that serves its counts through keys() and  |
| AL-S-11 | 4 | S | master | other | 1 | `new-new/agent-loop/agent_loop.py` | a refusal that carries tool calls logs them |
| AL-S-12 (held) | 4 | S | master | robustness | 1 | `new-new/agent-loop/agent_loop.py` | the CLI writes its report and status line when a token count is over 4300 digits |
| CI-01 | 4 | S | master | other | 1 | `new-new/ci-entrypoint/ci.py` | an explicit `--config` that does not exist is refused even with `--preset` |
| CI-02 | 4 | L | master | robustness | 1 | `new-new/ci-entrypoint/ci.py` | no JSON document makes ci.py raise (seeded fuzz) |
| CI-03 | 4 | S | master | robustness | 1 | `new-new/ci-entrypoint/ci.py` | a deeply nested unused value with a preset does not stop the empty-stage check |
| CI-06 | 4 | S | master | robustness | 1 | `new-new/ci-entrypoint/ci.py` | a cycle only this host's override makes names the OS in the error (owner decision 2026-12-30) |
| CI-07 | 4 | L | master | robustness | 1 | `new-new/ci-entrypoint/ci.py` | malformed config values give a config error (exit 2), not a traceback |
| CI-08 | 4 | S | master | robustness | 1 | `new-new/ci-entrypoint/ci.py` | on Windows, `--reports-dir "  "` is a "cannot be created" config error (exit 2), not a traceback |
| DP-02 | 4 | S | master | other | 1 | `new-new/deploy-promote/deploy_promote.py` | the evidence record stores who and committer stripped |
| DP-04 | 4 | S | master | other | 1 | `new-new/deploy-promote/deploy_promote.py` | `ledger` and `evidence_ledger` naming one file is a config error |
| LA-01 | 4 | S | master | other | 1 | `new-new/llm-audit/llm_audit.py` | a CSV export cell that begins with = + - @ is written so a spreadsheet does not evaluate it |
| LC-02 | 4 | S | master | other | 1 | `new-new/llm-client/llm_client.py` | a required package that fails to import leaves sys.path as it was |
| LC-03 | 4 | M | master | other | 1 | `new-new/llm-client/llm_client.py` | pricing, spend and promptcache are the registry's modules, not whatever was imported first under that name |
| MC-01 | 4 | S | master | other | 1 | `new-new/mask-clone/mask_clone.py` | a mask-clone run that refuses, or only previews, leaves no new target database file |
| RA-06 (held) | 4 | S | master | other | 1 | `new-new/project-forge/templates/rag-app/scripts/build_index.py` | an indexer exit 2 (bad input) is reported as exit 2 |
| RA-09 | 4 | S | master | robustness | 1 | `new-new/project-forge/templates/rag-app/scripts/build_index.py` | an out folder that cannot be made is a "build failed" message, exit 1 |
| PR-01 (held) | 4 | S | master | robustness | 1 | `new-new/prompt-registry/prompt_registry.py` | a stale lock entry is not reported as "file sha X differs from lock X" when the shas are equal |
| RL-02 | 4 | S | master | other | 1 | `new-new/rag-lite/rag_lite.py` | a root listed twice is indexed and counted once |
| WR-03 (held) | 4 | M | master | other | 1 | `new-new/workflow-runner/workflow_runner.py` | the key reaches a target behind a functools.wraps decorator |
| WR-08 | 4 | S | master | robustness | 1 | `new-new/workflow-runner/workflow_runner.py` | an exception message holding a lone surrogate still records needs_review |
| RC-04 | 4 | S | master | robustness | 1 | `reports/reference-compare/reference_compare.py` | a negative --max-diffs is bad input (exit 2, an [ERROR] naming --max-diffs) |
| RC-05 | 4 | L | unknown | other | 1 | `reports/reference-compare/reference_compare.py` | when an earlier file was cut by --max-diffs, the tool says why a difference is unclassified |
| RR-06 | 4 | S | master | robustness | 1 | `reports/report-registry/server/report_core.py` | a report whose id, name or output is not a string is a ReportError |
| RR-07 | 4 | S | master | robustness | 1 | `reports/report-registry/server/report_core.py` | notes that is a list or dict is refused before any SQL on the xlsx export, and leaves no file |
| RR-08 | 4 | S | master | other | 1 | `reports/report-registry/server/report_core.py` | on a blocked report, the blocked reason wins over a duplicate filter |
| RR-09 | 4 | S | master | robustness | 1 | `reports/report-registry/server/report_core.py` | filters that is not a dict is a ReportError |
| RR-10 | 4 | S | master | robustness | 1 | `reports/report-registry/server/report_core.py` | a column pick that is not a list of strings is a ReportError |
| RR-11 | 4 | S | master | robustness | 1 | `reports/report-registry/server/report_core.py` | params that is not a dict is a ReportError |
| XL-05 | 4 | S | master | other | 1 | `xlkit/cells.py` | a cell whose address is in another row than its `<row>` is a ValueError naming it |
| XL-06 | 4 | S | master | robustness | 1 | `xlkit/cells.py` | a shared-formula follower whose master was not read is a ValueError naming the cell |
| XL-07 | 4 | S | master | robustness | 5 | `xlkit/cells.py` | a missing or malformed workbook.xml or relationships part is a ValueError naming the part |
| XL-08 | 4 | S | master | robustness | 1 | `xlkit/cells.py` | a malformed sharedStrings part is a ValueError naming the part |
| XL-09 | 4 | S | master | robustness | 1 | `xlkit/cells.py` | a shared-string index past the table is a ValueError |
| XL-02 | 4 | S | master | refuses-valid | 1 | `xlkit/parity.py` | a link written `Inputs!$B$2` covers cell B2 (it is not also listed unmapped) |
| XL-10 | 4 | S | master | robustness | 1 | `xlkit/workbook.py` | the workbook CLI exits 2 (not a traceback, exit 1) on a ValueError from the reader |
| AL-S-01 | 4 | S | master | other | 2 | `new-new/agent-loop/agent_loop.py` | cached reads and cache writes count toward max_tokens |
| AL-S-06 (held) | B | S | branch | refuses-valid | 1 | `new-new/agent-loop/agent_loop.py` | a blank max_cost_usd does not crash a zero-token run |
| AL-S-07 | B | S | master | robustness | 1 | `new-new/agent-loop/agent_loop.py` | a non-numeric max_cost_usd is a config error (exit 2), not a traceback |
| AL-S-08 (held) | B | S | branch | refuses-valid | 1 | `new-new/agent-loop/agent_loop.py` | an infinite float-subclass cost limit is read by its value, not its string |
| AL-S-09 (held) | 4 | S | master | other | 3 | `new-new/agent-loop/agent_loop.py` | max_tokens, max_steps and max_wall_s are read by value, not through a subclass's own __int__/__float__ |
| AL-S-03 (held) | 4 | S | master | other | 1 | `new-new/llm-client/anthropic/adapter.py` | the anthropic adapter counts a 5-minute and a 1-hour cache write when no aggregate is given |
| LE-C-01 | 2 | S | branch | refuses-valid | 1 | `new-new/llm-eval/llm_eval.py` | EVAL.md renders from a run manifest written before the cost object existed |
| LE-C-02 (held) | B | S | master | other | 1 | `new-new/llm-eval/llm_eval.py` | a Fraction (or other real-number) cost is a price |
| LE-C-03 | B | S | branch | other | 1 | `new-new/llm-eval/llm_eval.py` | a Mapping reply that carries cost_usd as an attribute is priced |
| LE-C-04 | 3 | M | master | fail-open | 16 | `new-new/llm-eval/llm_eval.py` | gate, diff and baseline refuse a results file with malformed rows or no rows (exit 2), and gate never passes o |
| LE-C-05 | 3 | S | master | fail-open | 1 | `new-new/llm-eval/llm_eval.py` | baseline refuses a results file holding NaN or Infinity, and writes nothing |

### DOC-01: README open question 7 lists only what is still open
- module: (root)   source file: README.md   where: "Open questions", item 7
- tests: none (documentation)
- now: the first bullet (dq-assert `--classified`) describes a defect fixed at 72903af and pinned by the passing test `test_sample_hidden_when_classified_on_other_object`.
- wanted: that bullet is removed; each remaining bullet names its atom id (MC-01, AL-L-01, PR-01); bullets whose atoms are green by the end are removed in the atom's own commit.
- origin: documentation   effect: other   size: S
- check: `python3 -B check_all.py --only links`

## Atoms

The blocks below are the inventory, unchanged. Each block is one atom's whole brief.


## Group A: report-registry, reference-compare, recon, xlkit, deploy-promote, ci-entrypoint

### RR-01: a declared `id`,`ID` pair returned swapped (`ID`,`id`) is refused, not certified
- wave: 3
- module: reports/report-registry   source file: reports/report-registry/server/report_core.py   where: `ReportRegistry._check_returned`, the name comparison at line 370
- tests: reports/report-registry/tests/test_report_registry.py :: DeclaredColumnsTest.test_swapped_columns_differing_only_by_case_are_refused   (count: 1)
- now: run_report returns a certified Result (no exception): line 370 lowercases both lists, so `["ID","id"]` equals `["id","ID"]`, and both are INT so the type check passes.
- wanted: `run_report("RPT-001")` raises `ReportError` for declared columns `id` (INT), `ID` (INT) and a warehouse answering `ID`,`id`. Docstring: "Brief: 'the same names in a different order raise ReportError'; a lone `ID` for a declared `id` stays accepted."
- origin: the same on master (15a6e0f): pin-report Task 1 F1 SAME_AT_BASE; docstring "PRE-EXISTING (same at 15a6e0f)"; 15a6e0f had no returned-name check at all.
- effect: fail-open (certifies a result whose two columns are swapped)
- size: S
- constraints: must still pass: DeclaredColumnsTest.test_returned_name_differing_only_in_case_is_accepted (ID/ACTIVE/Country/QTY for id/active/country/qty is certified), test_reordered_columns_refused (second half: `ID` for `id` accepted), test_columns_differing_only_by_case_are_each_checked (id,ID returned exactly is accepted), test_picked_subset_types_are_looked_up_by_exact_name, LateFindingsTest.test_duplicate_declarations_run_as_at_base (three identical `id` declarations still run). What must hold: case-insensitive matching stays for names that are unique under case folding; where two declared names fold to one, each position must match exactly.
- after / same function as: after RR-03 (same line 370; RR-03 changes the fold, this adds the collision rule); same function as RR-03, RR-04
- check: suite RR, `-k test_swapped_columns_differing_only_by_case_are_refused`, both venvs

### RR-02: a column declared `DECIMAL (18,2)` (space before the bracket) matches a returned `DECIMAL`
- wave: 2
- module: reports/report-registry   source file: reports/report-registry/server/report_contract.py   where: `_base_type` (lines 102-103), which `same_type` (112-116) calls
- tests: reports/report-registry/tests/test_report_registry.py :: DeclaredColumnsTest.test_decimal_declaration_with_inner_space_runs   (count: 1)
- now: `ReportError: Report RPT-001: the warehouse returned total DECIMAL, the contract declares total DECIMAL (18,2); the view has changed — refusing to label this result certified.` `_base_type` strips before splitting at "(", so the base is `"DECIMAL "` with a trailing space.
- wanted: declared `{"name": "total", "type": "DECIMAL (18,2)"}`, warehouse `("total", "DECIMAL")`, rows `[["12.50"]]` gives `(r.basis, r.rows) == ("certified", [["12.50"]])`. Docstring: "the whitespace in the declared type is not normalised before the comparison."
- origin: introduced by fix/reliability (REGRESSION): pin-report Task 1 F2; 15a6e0f had no returned-type check.
- effect: refuses-valid
- size: S
- constraints: DeclaredColumnsTest.test_type_synonyms_accepted (NUMERIC(10,2)/DECIMAL etc.) and test_neighbouring_types_are_not_aliases (DECIMAL(18,2)/DOUBLE, VARCHAR(20)/STRING, CHAR(2)/STRING, TIMESTAMP/DATETIME ... all refused) must still pass; test_alias_table_fails_closed_on_a_real_driver_synonym (TIMESTAMP_LTZ refused; ruling "aliases only for identical engine types, fail closed"). Side effect to state in the commit: `_base_type` also feeds `validate()` (unknown-type warnings) and `_type_ok` (value checks), so a spaced declaration stops being an "unknown type" there and its parameter/filter values become number-checked. If that is unwanted, the change belongs in `same_type` only.
- after / same function as: none (RR-05 edits the type tables in the same file, not this function)
- check: suite RR, `-k test_decimal_declaration_with_inner_space_runs`, both venvs

### RR-03: a returned `Straße` is the same column as a declared `STRASSE`
- wave: 2
- module: reports/report-registry   source file: reports/report-registry/server/report_core.py   where: `ReportRegistry._check_returned`, line 370
- tests: reports/report-registry/tests/test_report_registry.py :: DeclaredColumnsTest.test_returned_name_folding_a_german_sharp_s_is_accepted   (count: 1)
- now: `ReportError: Report RPT-001: the warehouse returned Straße, the contract declares STRASSE; the view has changed ...`. Both sides are `lower()`ed (`"straße"` vs `"strasse"`); the docstring's "lower() on one side and upper() on the other" does not describe line 370 exactly, but the result is the one it states.
- wanted: declared `STRASSE` (STRING), warehouse `("Straße", "STRING")`, rows `[["Hauptstraße"]]` gives `(r.basis, r.rows) == ("certified", [["Hauptstraße"]])`: names compare under full case folding.
- origin: introduced by fix/reliability (REGRESSION): pin-report Task 1 F3; 15a6e0f had no returned-name check.
- effect: refuses-valid
- size: S
- constraints: the same passing tests as RR-01; the subset lookup at lines 379-383 is by exact name and stays so (test_picked_subset_types_are_looked_up_by_exact_name).
- after / same function as: before RR-01; same function as RR-01, RR-04
- check: suite RR, `-k test_returned_name_folding_a_german_sharp_s_is_accepted`, both venvs

### RR-04: a driver that returns fewer column types than columns is refused
- wave: 1 (HELD: see the held table)
- module: reports/report-registry   source file: reports/report-registry/server/report_core.py   where: `ReportRegistry._check_returned`, the `zip(want, declared, types or [])` at line 384
- tests: reports/report-registry/tests/test_report_registry.py :: DeclaredColumnsTest.test_fewer_driver_types_than_columns_are_refused   (count: 1)
- now: `AssertionError: ReportError not raised`; zip stops at the shorter list, so columns 3 and 4 are never type-checked and the result is certified.
- wanted: four declared columns, `_execute` returning their four names with `types=["INT", "BOOLEAN"]` raises `ReportError` from run_report. Docstring: "A user would want a partial type list refused (or the rest checked)".
- origin: introduced by fix/reliability (NEW_CODE, by my reading): the gap is in the type check this branch added; 15a6e0f checked no types at all (no `_check_returned`). Not classed in the run record.
- effect: fail-open (certifies columns whose type was never checked)
- size: S
- constraints: an empty type list still means "the driver returned no types" and is accepted: DeclaredColumnsTest.test_declared_type_mismatch_refused (second half: `_execute` returning `types=[]` runs) and LateFindingsTest.test_driver_column_without_type_attributes_still_runs. A type list as long as the columns is unchanged.
- doubt: the docstring says the brief only checks types "where the driver returned one"; refusing a partial list goes beyond that brief. I believe it should be fixed (fail closed), but it is a choice.
- after / same function as: same function as RR-01, RR-03
- check: suite RR, `-k test_fewer_driver_types_than_columns_are_refused`, both venvs

### RR-05: SHORT, BYTE and DEC are declarable types (each alias name is a known type)
- wave: 2 (HELD: see the held table)
- module: reports/report-registry   source file: reports/report-registry/server/report_contract.py   where: the type families `INT_TYPES` (line 59), `NUM_TYPES` (line 60), hence `ALL_TYPES` (line 64)
- tests: reports/report-registry/tests/test_report_registry.py :: DeclaredColumnsTest.test_every_alias_name_is_a_known_type   (count: 1)
- now: `AssertionError: Lists differ: ['BYTE', 'DEC', 'SHORT'] != []`.
- wanted: every name on both sides of `TYPE_ALIASES` is in `ALL_TYPES`. Docstring: "SHORT, BYTE and DEC are aliases here but not in the value-check families, so a contract cannot declare them". So SHORT and BYTE join the INT family with SMALLINT/TINYINT, DEC joins the NUM family with DECIMAL. Removing them from `TYPE_ALIASES` would also turn the test green and is the wrong fix: it makes a driver's SHORT refuse a declared SMALLINT.
- origin: introduced by fix/reliability (NEW_CODE): `TYPE_ALIASES` does not exist at 15a6e0f (`git show 15a6e0f:.../report_contract.py`). Not classed in the run record.
- effect: other: `validate()` warns "unknown type" for SHORT/BYTE/DEC, and `_type_ok` falls through to "any string" for them, so a parameter or filter declared with one of these names is not value-checked.
- size: S
- constraints: DeclaredColumnsTest.test_every_alias_pair_sits_in_one_value_check_family must still pass (each alias in the same family as its canonical name). `report_core.INT_TYPES` (report_core.py:31, Excel typing) is a different set and is not part of this atom.
- doubt: the docstring says it was left open because "adding them changes the contract's accepted types, which this task was not asked to do". The owner may want to confirm that widening the declarable types is wanted.
- after / same function as: none
- check: suite RR, `-k test_every_alias_name_is_a_known_type`, both venvs

### RR-06: a report whose id, name or output is not a string is a ReportError
- wave: 4
- module: reports/report-registry   source file: reports/report-registry/server/report_core.py   where: `ReportRegistry._find` (lines 96-105)
- tests: reports/report-registry/tests/test_report_registry.py :: LateFindingsTest.test_non_string_id_name_or_output_is_a_report_error   (count: 1; 12 subtests)
- now: `AttributeError: 'NoneType' object has no attribute 'lower'` (and the same for int, dict, list) from `r['id'].lower()` / `r['name'].lower()` / `r['output'].lower()`.
- wanted: with `id`, `name` or `output` set to each of `None, 5, {}, ["x"]`, each of `run_report("RPT-001")`, `export_report("RPT-001", fmt="csv")` and `describe_report("RPT-001")` raises `ReportError`, no SQL is sent (`sx.calls == []`) and the export folder is empty or absent.
- origin: the same on master (15a6e0f): `_find` is identical there.
- effect: robustness
- size: S (a choice the test leaves open: skip a malformed entry, which then gives the existing "Unknown or ambiguous report" ReportError, or refuse naming it; both pass)
- constraints: `list_reports` reads the same fields (`r['name'] + ' ' + r['id'] ...`, line 110) and is not covered by the test; leave it or make it consistent, but say which.
- after / same function as: none
- check: suite RR, `-k test_non_string_id_name_or_output_is_a_report_error`, both venvs

### RR-07: notes that is a list or dict is refused before any SQL on the xlsx export, and leaves no file
- wave: 4
- module: reports/report-registry   source file: reports/report-registry/server/report_core.py   where: `ReportRegistry.export_report` (lines 416-454), before `_execute` on the xlsx path
- tests: reports/report-registry/tests/test_report_registry.py :: LateFindingsTest.test_non_string_notes_refused_before_sql_and_leave_no_file   (count: 1; needs openpyxl: skipped on the plain interpreters, run it on the venvs)
- now: `ValueError: Cannot convert ['a'] to Excel` (and `{'a': 1}`) from openpyxl at the About sheet (`info.append`, line 451), after the SQL ran and after `_new_file` created the output, so a 0-byte workbook is left.
- wanted: `export_report("RPT-001", fmt="xlsx")` with `notes` `["a"]` or `{"a": 1}` raises `ReportError`, `sx.calls == []`, and the export folder is empty or absent.
- origin: the same on master (15a6e0f): export_report wrote `('Notes', r['notes'])` the same way.
- effect: robustness
- size: S
- constraints: do not refuse non-string notes in `_admit`/`_shape`: run_report and the csv export never read notes and ran with them at 15a6e0f (the audit round, e3d245c, restored base acceptance of such fields). String, empty and None notes still export.
- after / same function as: none (export_report is touched by no other atom)
- check: `for PY in $V314 $V39; do $PY -B -m unittest discover -s reports/report-registry/tests -t reports/report-registry/tests -k test_non_string_notes_refused_before_sql_and_leave_no_file; <RR suite>; done` (on plain python3 the test reports "skipped", which proves nothing)

### RR-08: on a blocked report, the blocked reason wins over a duplicate filter
- wave: 4
- module: reports/report-registry   source file: reports/report-registry/server/report_core.py   where: `ReportRegistry._admit` (lines 276-299): `_by_column` (line 290) runs before the contract's blocked check in `resolve`
- tests: reports/report-registry/tests/test_report_registry.py :: LateFindingsTest.test_blocked_reason_beats_a_duplicate_filter   (count: 1)
- now: `ReportError: Filter on qty is given twice (by column and by filter_id).`
- wanted: a report with `status "blocked"`, `runnable false`, `blocked_reason "No approved source"`, called with filters `{"qty": 1, "RPT-001.qty": 1}`, raises a ReportError matching "No approved source".
- origin: the same on master (15a6e0f): `_by_column` ran before `_admit` there too.
- effect: other: the caller is told about a filter instead of why the report cannot run
- size: S
- constraints: test_blocked_reason_comes_first_with_a_malformed_field_and_a_filter and test_blocked_reason_still_comes_first_with_a_malformed_field must still pass; a runnable report with the duplicate filter still gets the "given twice" ReportError (no test pins that; keep it).
- after / same function as: first of the `_admit` atoms; same function as RR-09, RR-10, RR-11
- check: suite RR, `-k test_blocked_reason_beats_a_duplicate_filter`, both venvs

### RR-09: filters that is not a dict is a ReportError
- wave: 4
- module: reports/report-registry   source file: reports/report-registry/server/report_core.py   where: `ReportRegistry._admit` (the single entry point, ruling 311), before `_by_column` (line 268 `filters.items()`)
- tests: reports/report-registry/tests/test_report_registry.py :: LateFindingsTest.test_filters_of_the_wrong_type_are_a_report_error   (count: 1; 3 subtests)
- now: `AttributeError: 'str' object has no attribute 'items'` (also for `[1]` and `5`).
- wanted: `run_report("RPT-001", "qty")`, `run_report("RPT-001", [1])`, `run_report("RPT-001", 5)` each raise `ReportError`.
- origin: the same on master (15a6e0f): `_by_column` there is identical.
- effect: robustness
- size: S
- constraints: None and `{}` stay "no filters" (falsy filters return early). The blocked reason still comes first (RR-08 and the two "blocked reason comes first" tests).
- after / same function as: after RR-08; same function as RR-08, RR-10, RR-11
- check: suite RR, `-k test_filters_of_the_wrong_type_are_a_report_error`, both venvs

### RR-10: a column pick that is not a list of strings is a ReportError
- wave: 4
- module: reports/report-registry   source file: reports/report-registry/server/report_core.py   where: `ReportRegistry._admit`, before `report_contract.Report(...).resolve(columns=...)`
- tests: reports/report-registry/tests/test_report_registry.py :: LateFindingsTest.test_column_picks_of_the_wrong_type_are_a_report_error   (count: 1; 3 subtests)
- now: `TypeError: cannot use 'list' as a dict key (unhashable type: 'list')` for `[["id"]]`, the same for `[{"a": 1}]`, and `TypeError: 'int' object is not iterable` for `5`, all from `dict.fromkeys(columns)` in report_contract.py:421.
- wanted: `run_report("RPT-001", columns=[["id"]])`, `columns=[{"a": 1}]` and `columns=5` each raise `ReportError`.
- origin: the same on master (15a6e0f): `resolve` read columns the same way.
- effect: robustness
- size: S
- constraints: None/`[]` still mean "all declared columns"; a duplicate pick still raises (DuplicateColumn, as ReportError); test_picked_subset_is_checked_against_the_subset and test_picked_subset_types_are_looked_up_by_exact_name pass. The fix goes in report_core (entry point), not in report_contract.resolve, which the contract CLI also uses.
- after / same function as: after RR-09; same function as RR-08, RR-09, RR-11
- check: suite RR, `-k test_column_picks_of_the_wrong_type_are_a_report_error`, both venvs

### RR-11: params that is not a dict is a ReportError
- wave: 4
- module: reports/report-registry   source file: reports/report-registry/server/report_core.py   where: `ReportRegistry._admit`, before `resolve(params=...)` (report_contract.py:351 does `dict(params or {})`)
- tests: reports/report-registry/tests/test_report_registry.py :: LateFindingsTest.test_params_of_the_wrong_type_are_a_report_error   (count: 1; 3 subtests)
- now: `ValueError: dictionary update sequence element #0 has length 1; 2 is required` for `"x"`, `TypeError: object is not iterable ...` for `[1]`, `TypeError: 'int' object is not iterable` for `5`.
- wanted: `run_report("RPT-001", params="x")`, `params=[1]`, `params=5` each raise `ReportError`.
- origin: the same on master (15a6e0f).
- effect: robustness
- size: S
- constraints: None and `{}` stay "no parameters"; test_empty_parameters_object_runs_as_no_parameters concerns the definition's `parameters` field, not this argument, and must still pass.
- after / same function as: after RR-10; same function as RR-08, RR-09, RR-10
- check: suite RR, `-k test_params_of_the_wrong_type_are_a_report_error`, both venvs

### RC-01: a format 2 row copied into a seven-column ledger (key_format dropped) approves only the key it was made for
- wave: 1
- module: reports/reference-compare   source file: reports/reference-compare/reference_compare.py   where: `carry_tags` (lines 246-300), the legacy match (`elif lk in legacy`, lines 283-288)
- tests: reports/reference-compare/tests/test_reference_compare.py :: CoverageTest.test_seven_column_ledger_row_made_from_a_new_file_does_not_approve_another_key   (count: 1)
- now: second run exits 0 (`AssertionError: 0 != 1`): the copied row's escaped key `red\|blue` (written for id `red|blue`) is read as a legacy plain-join key and matches the plain key of the literal id `red\|blue`.
- wanted: after the copy, a run where `red|blue` matches and `red\|blue` differs (`on` vs `off`) exits 1 and prints `RESULT: 1 unclassified differences`.
- origin: introduced by fix/reliability (REGRESSION): pin-report Task 2 F1.
- effect: fail-open (one tag approves a difference it was not made for)
- size: L: needs a rule for when a legacy row's key is ambiguous (readable both as a plain join and as the escaped form of a different key with the right number of parts) and what happens then (not carried). Rulings 110 ("legacy rows match only in the plain-join form and only when unambiguous") and 287 ("a legacy row is matched in the legacy format of the tool that wrote it") bound it.
- constraints: must still pass: CoverageTest.test_legacy_backslash_and_empty_key_parts_still_carry_over (old row `d\|` for keys a,b carries: it is not a valid two-part escaped key), BlankKeyTest.test_blank_key_tag_appended_to_a_seven_column_ledger_does_not_approve_the_tilde_key, test_unknown_key_format_is_read_as_written, and recon's OldReconFileTest (recon passes `_legacy`, so recon's own old files must still carry: test_old_recon_file_carries_each_tag_to_the_same_difference). Run the RN suite too.
- after / same function as: same function as RC-03, RC-05, RC-06, RN-02 (and RC-02 is in `read_classified_split`, which feeds it). Order: RC-02, RC-01, RC-06, RN-02, RC-03, RC-05. The ambiguity rule chosen here may also close RC-06 (and conceivably RN-02); run their tests after this atom and expect unexpected successes there.
- check: suites RC and RN, `-k test_seven_column_ledger_row_made_from_a_new_file_does_not_approve_another_key` on RC, both venvs

### RC-02: a row marked key_format 1 is read as a legacy row, not as format 2
- wave: 1
- module: reports/reference-compare   source file: reports/reference-compare/reference_compare.py   where: `read_classified_split`, lines 230-233 (`(tags if fmt else legacy)`: any non-empty key_format is format 2)
- tests: reports/reference-compare/tests/test_reference_compare.py :: CoverageTest.test_key_format_1_row_is_matched_on_the_plain_join_not_the_escaped_key   (count: 1)
- now: exits 0 (`AssertionError: 0 != 1`): the row `value,red\|blue,state,on,off,timing,checked,1` is read as format 2, i.e. as the escaped key of id `red|blue`, and approves that difference.
- wanted: that row (key_format `1`) does not approve the difference of id `red|blue`; the run exits 1 and prints `RESULT: 1 unclassified differences`.
- origin: introduced by fix/reliability (REGRESSION): pin-report Task 2 F2.
- effect: fail-open
- size: S
- constraints: CoverageTest.test_unknown_key_format_is_read_as_written (key_format `3`: exit 0, empty stderr; audit d844713 row 4 reverted a refusal) must still pass: an unknown value is not refused. The `rows_of` counts (keyed `(bool(fmt), key)`, line 232) must count a format 1 row as legacy too. recon's `read_classified` merges both dicts; recon's suite must stay green.
- after / same function as: first of the RC atoms (RC-01 builds on how rows are split)
- check: suites RC and RN, `-k test_key_format_1_row_is_matched_on_the_plain_join_not_the_escaped_key` on RC, both venvs

### RC-03: a repeated difference tagged once without key_format and once with key_format 2 keeps both tags
- wave: 2
- module: reports/reference-compare   source file: reports/reference-compare/reference_compare.py   where: `carry_tags`, the per-format counts (lines 271-288, using `rows_of` from `read_classified_split`)
- tests: reports/reference-compare/tests/test_reference_compare.py :: CoverageTest.test_mixed_version_rows_for_repeated_columns_are_both_carried   (count: 1)
- now: exits 1 (`AssertionError: 1 != 0`): two current differences of one identity are compared with one tagged row per format, so each format says "shared" and neither tag is carried.
- wanted: reference columns `id,name,name` (`1,Gamma,Gamma`) against actual `id,name` (`1,Alpha`) gives two identical differences; an earlier file holding that identity twice, once with empty key_format and once with `2`, carries both; exit 0 and `RESULT: all differences classified`.
- origin: introduced by fix/reliability (REGRESSION): pin-report Task 2 F3.
- effect: refuses-valid (fails safe: a classified pair is reported unclassified)
- size: M
- constraints: ruling 166 / module docstring: "A tag is carried over only to as many differences with one identity as the earlier file tagged". Counting both formats together must not let one tag approve two differences, and must not let a legacy row and a format 2 row of different keys add up (RC-01, RC-06). recon tests on drill_capped rows (ParkedReconGapTest.test_an_old_file_with_both_capped_rows_tagged_*) must still pass.
- after / same function as: after RC-01 and RC-06; same function as RC-01, RC-05, RC-06, RN-02
- check: suites RC and RN, `-k test_mixed_version_rows_for_repeated_columns_are_both_carried` on RC, both venvs

### RC-04: a negative --max-diffs is bad input (exit 2, an [ERROR] naming --max-diffs)
- wave: 4
- module: reports/reference-compare   source file: reports/reference-compare/reference_compare.py   where: `main` / `compare` (the `--max-diffs` argument, line 168; the limit is first used at line 394)
- tests: reports/reference-compare/tests/test_reference_compare.py :: CoverageTest.test_negative_limit_is_bad_input   (count: 1)
- now: exit 1 (`AssertionError: 1 != 2`), stderr `[WARN] 2 value differences; wrote the first -5 (--max-diffs); ...`.
- wanted: `--max-diffs -5` returns 2 from `main` (returned, not a SystemExit from argparse: the test reads the return value), stderr contains `[ERROR]` and `--max-diffs`.
- origin: the same on master (15a6e0f): `--max-diffs` was `type=int` with no lower bound there.
- effect: robustness
- size: S
- constraints: CONTRADICTION: the passing test CoverageTest.test_negative_limit_does_not_change_the_verdict asserts exit 1 and `RESULT: 2 unclassified differences` for `--max-diffs -5`. This atom must delete or rewrite it (its point, that a negative limit approves nothing, holds a fortiori with exit 2). `--max-diffs 0` stays valid: test_zero_limit_keeps_verdict.
- after / same function as: none
- check: suite RC, `-k test_negative_limit_is_bad_input` and `-k test_zero_limit_keeps_verdict`, both venvs

### RC-05: when an earlier file was cut by --max-diffs, the tool says why a difference is unclassified
- wave: 4
- module: reports/reference-compare   source file: reports/reference-compare/reference_compare.py   where: `carry_tags` / `compare` (the WARN at lines 398-400 and the INFO lines at 294-300)
- tests: reports/reference-compare/tests/test_reference_compare.py :: CoverageTest.test_limited_file_fed_back_says_why_differences_are_unclassified   (count: 1)
- now: stderr is only `[WARN] 2 value differences; wrote the first 1 (--max-diffs); the verdict counts all 2` (regex not found).
- wanted: with two value differences, a first run at `--max-diffs 1`, every row of its output tagged, and a second run at `--max-diffs 1 --classified <that file>`, stderr matches `1 unclassified difference\S* (was|were) not in the earlier file .*--max-diffs`.
- origin: unknown: deferred minor parked at the round cap (docstring); the situation exists only since 7b67d34 counts differences that were not written (at 15a6e0f an unwritten difference was not counted at all).
- effect: other: an unclassified difference with no stated reason
- size: L: the earlier file does not record that it was cut, so the tool needs a rule for telling "kept out by the limit" from "new or changed" (for example: a value difference absent from the earlier file while this run's value differences exceed --max-diffs). Say which rule; it must never approve anything.
- constraints: CoverageTest.test_limited_file_fed_back_leaves_unwritten_differences_unclassified (exit 1, `RESULT: 1 unclassified differences`) must still pass: the message explains, it does not classify. The existing [WARN] line (ruling 22's wording) stays.
- after / same function as: after RC-03; same function as RC-01, RC-03, RC-06, RN-02
- check: suite RC, `-k test_limited_file_fed_back_says_why_differences_are_unclassified`, both venvs

### RC-06: an old recon file fed to reference-compare never tags a different difference
- wave: 3
- module: reports/reference-compare   source file: reports/reference-compare/reference_compare.py   where: `carry_tags`, the legacy match (lines 283-288) for rows with no `_legacy` (reference-compare's own differences)
- tests: reports/reference-compare/tests/test_reference_compare.py :: CoverageTest.test_old_recon_file_never_tags_a_different_difference   (count: 1)
- now: `AssertionError: Lists differ: [('a\\\\\\|b', 'made for a|b'), ('\\~', 'made for NULL')] != []`: recon's old row `~` (a NULL key) lands on the literal key `~`, and recon's `a\|b` (made for `a|b`) on the literal key `a\|b`.
- wanted: with actual/reference keys `~` and `a\|b` differing, and an old seven-column file whose only rows are `value,~,...,made for NULL` and `value,a\|b,...,made for a|b`, no difference in the output carries a classification (the list of (key, note) of classified rows is `[]`).
- origin: the same on master (15a6e0f): ruling 339 ("pre-existing at 15a6e0f in both directions"), docstring "Open (pre-existing at 15a6e0f)".
- effect: fail-open
- size: L: as RC-01, needs the ambiguity rule (a legacy key that is also readable as recon's escaped text of a different key is not carried). The file's origin cannot be known in general (module docstring, `carry_tags` docstring).
- constraints: test_legacy_backslash_and_empty_key_parts_still_carry_over must still pass (reference-compare's own old file with a backslash key carries). The module docstring (lines 11-13) and the README sentence of ruling 339 say such tags can land on a different difference; update the docstring with the fix (reference-compare has no README).
- after / same function as: after RC-01 (may already pass after it); same function as RC-01, RC-03, RC-05, RN-02
- check: suites RC and RN, `-k test_old_recon_file_never_tags_a_different_difference` on RC, both venvs

### RC-07: peak memory is bounded by --max-diffs, not by the number of differences
- wave: 2 (HELD: see the held table)
- module: reports/reference-compare   source file: reports/reference-compare/reference_compare.py   where: `compare` (the `diffs` list built at lines 328-383, kept whole for `carry_tags` and the verdict)
- tests: reports/reference-compare/tests/test_reference_compare.py :: CoverageTest.test_memory_is_bounded_by_the_limit_for_a_wide_report   (count: 1)
- now: `AssertionError: 9751743 not less than 2000000 : peak grew by 9.8 MB for 19,000 more diffs`.
- wanted: with 1,000 changed columns, `--max-diffs 1`, the tracemalloc peak for 20 rows exceeds the peak for 1 row by less than 2,000,000 bytes.
- origin: introduced by fix/reliability (by my reading; not classed): 7b67d34 counts and classifies every difference before limiting output (the brief's Step 3); 15a6e0f stored only the written differences.
- effect: other: memory grows with the number of differences on a wide report
- size: L: the verdict and the carry-over rule ("one tag approves at most as many differences as the earlier file tagged", ruling 166) need per-identity counts over every difference; bounding memory means streaming the comparison twice or counting without keeping the rows. A design choice.
- constraints: test_limit_does_not_change_verdict, test_zero_limit_keeps_verdict, every carry-over test of RC and RN.
- doubt: 2 MB for 19,000 distinct differences is about 105 bytes each, which a per-identity count can exceed by itself. I am not sure the bound is reachable without weakening the one-tag-one-difference rule. Worth an owner decision before anyone builds it; it is not a correctness defect.
- after / same function as: last of the RC atoms (it restructures `compare`, which every other RC atom's tests run through)
- check: suite RC, `-k test_memory_is_bounded_by_the_limit_for_a_wide_report`, both venvs

### RN-01: a bool key part is written as the rows lib renders it (`true`, not `True`)
- wave: 2
- module: new-new/recon   source file: new-new/recon/recon.py   where: `compare_rows`, the `parts[k] = tuple(... str(vals[i]) ...)` at lines 461-462
- tests: new-new/recon/tests/test_recon.py :: ReconCoverageTest.test_bool_key_part_is_written_as_the_lib_renders_it   (count: 1)
- now: `AssertionError: 'True' != 'true'`.
- wanted: `recon.join_key(recon.compare_rows([{"c0": True, "c1": "1"}], [], cfg)[0]["_parts"]) == "true"` for `cfg = {"key": ["a"], "columns": [{"name": "a"}, {"name": "v"}]}`. Docstring: "compare_rows builds a key part with str(), so a bool is 'True' where the rows lib renders 'true'". (`rows.rowset_fingerprint.normalise(True)` is `'true'`.)
- origin: introduced by fix/reliability (by my reading; not classed): `_parts` came with the shared key format (ddb66a1); at 15a6e0f the written key was the lib text `k`, which renders `true`.
- effect: other: a direct caller passing bools gets a format 2 key that differs from the lib text (recon's own query path turns values into text first, per the docstring)
- size: S
- constraints: a None part stays `None` (written as a bare `~`), and `""` stays None unless `null_distinct_from_empty`; string parts are unchanged; `_legacy` (the lib text) is unchanged. ReconCoverageTest, OldReconFileTest and ParkedReconGapTest stay green.
- after / same function as: none
- check: suite RN, `-k test_bool_key_part_is_written_as_the_lib_renders_it`, both venvs

### RN-02: an old reference-compare file fed to recon never tags a different difference
- wave: 3 (HELD: see the held table)
- module: new-new/recon   source file: reports/reference-compare/reference_compare.py (recon's `carry_tags` is reference-compare's, recon.py:93)   where: `carry_tags`, the legacy match on `_legacy` (lines 261-263, 283-288)
- tests: new-new/recon/tests/test_recon.py :: ParkedReconGapTest.test_old_reference_compare_file_never_tags_a_different_difference   (count: 1)
- now: `AssertionError: Lists differ: [('\\|', 'made for \\|'), ('\\~', 'made for \\~'), ('a\\|b', 'made for a\\|b')] != []`.
- wanted: recon run over keys `|`, `~`, `a|b` with an old seven-column file holding only value rows keyed `\|`, `\~`, `a\|b` (reference-compare's plain join of those literal keys): no value row of the output carries a classification.
- origin: the same on master (15a6e0f): ruling 339; docstring "Open (pre-existing at 15a6e0f)".
- effect: fail-open
- size: L, and see doubt
- constraints: TENSION with the passing OldReconFileTest.test_old_recon_file_carries_each_tag_to_the_same_difference: there recon's own old row `a\|b` must carry to the key `a|b`, and here the identical row text must not. Text alone cannot tell them apart; the only difference I can see is that recon's own file also holds its `bucket_hash` rows (checked: that test's file has kinds `bucket_hash` and `value`), while this file holds only value rows. Any rule must keep that test, test_old_null_key_tag_does_not_approve_a_literal_tilde_key and test_old_composite_key_tag_does_not_approve_another_composite green, and must keep RC's suite green (same function).
- doubt: the fix needs a guess at a file's origin from its other rows, or refusing every ambiguous legacy row (which breaks the passing test above). Ruling 339 chose to document the limit; the docstring says "Such files should be re-classified, not fed across tools". I would ask the owner whether to fix or to keep it documented.
- after / same function as: after RC-01 and RC-06; same function as RC-01, RC-03, RC-05, RC-06
- check: suites RN and RC, `-k test_old_reference_compare_file_never_tags_a_different_difference` on RN, both venvs

### XL-01: `Workbook.value` and `Workbook.formula` resolve `$B$1`-style and lower-case references
- wave: 3
- module: xlkit   source file: xlkit/workbook.py   where: `Workbook.value` and `Workbook.formula` (lines 41-45)
- tests: xlkit/tests/test_gaps.py :: WorkbookLookupFormTest.test_value_resolves_a_dollar_marked_reference, .test_value_resolves_a_lower_case_reference, .test_formula_resolves_a_dollar_marked_reference, .test_formula_resolves_a_lower_case_reference, ReferenceFormInLinkTest.test_absolute_link_to_an_uncached_formula_is_uncached, .test_lower_case_link_to_an_uncached_formula_is_uncached, .test_defined_name_target_of_an_uncached_formula_is_uncached, .test_absolute_link_to_a_cached_cell_compares_its_value   (count: 8)
- grouped because: parity's `check` reads both sides only through `workbook.value`/`workbook.formula` with the reference as written, so one lookup change closes all eight; confirmed on a scratch copy (the 8 flip, DirectWorkbookKeysTest stays green).
- now: `value("Inputs", "$B$3")` and `value("Inputs", "b3")` return None (want 150); `formula(...)` returns None (want `"A3*$B$1"`); links `Inputs!$B$1`, `Inputs!b1` and the defined name `Rate` (= `Inputs!$B$1`) to the uncached formula read status `match` against `""`; a link `Inputs!$B$2` reads expected None, not 600.
- wanted: `value("Inputs", "$B$3") == 150`, `value("Inputs", "b3") == 150`, `formula("Inputs", "$B$3") == formula("Inputs", "b3") == "A3*$B$1"`; parity status `uncached` and `report.ok` False for links `Inputs!$B$1`, `Inputs!b1` and `wb.defined_names["Rate"]` to the uncached `Inputs!B1`; for `Link("Inputs!$B$2", "x")` with output 600, `results[0].expected == 600` and status `match`.
- origin: the same on master (15a6e0f): workbook.py is unchanged since 15a6e0f; ruling 268 ("a '$B$1'-style link reference reads blank ... pre-existing on master").
- effect: fail-open (an uncached formula behind an absolute, lower-case or defined-name link "matches" an empty output)
- size: S
- constraints: DirectWorkbookKeysTest.test_lower_case_keys_are_compared_as_given must still pass: a hand-built Workbook keyed `b2` is found by `S!b2`, so the key as given is tried first and the canonical form (no `$`, upper case) only when it is absent. StatusSpellingTest (`'Model'!D2` vs `Model!D2`) stays green; `Report.status` matches the link as written.
- after / same function as: before XL-02; workbook.py also holds XL-10 and XL-13 (in `main`, a different function)
- check: suite XL, `-k WorkbookLookupFormTest -k ReferenceFormInLinkTest -k DirectWorkbookKeysTest`, both venvs (expect 8 unexpected successes and `test_absolute_link_covers_its_cell` still an expected failure)

### XL-02: a link written `Inputs!$B$2` covers cell B2 (it is not also listed unmapped)
- wave: 4
- module: xlkit   source file: xlkit/parity.py   where: `check`, the `linked` set (line 211) used by `unmapped` (lines 212-218)
- tests: xlkit/tests/test_gaps.py :: ReferenceFormInLinkTest.test_absolute_link_covers_its_cell   (count: 1)
- now: `AssertionError: 1 != 0` (`report.unmapped` is `["Inputs!B2"]`), because `linked` holds `Inputs!$B$2` as written.
- wanted: links `Inputs!$B$2`, `Inputs!B3`, `Inputs!C2` with output `{"b2": 600, "b3": 150, "c2": "x"}` and default cover give `report.unmapped == []` and `report.ok` True.
- origin: the same on master (15a6e0f): `linked` was built the same way.
- effect: refuses-valid (a correctly linked book fails parity)
- size: S
- constraints: the hand-built lower-case-key case (DirectWorkbookKeysTest) must keep working: a link covers the key the workbook actually holds, so canonicalising the link alone is not enough for a book keyed `b2`. RulingsTest and EvidenceTest in test_parity.py stay green.
- after / same function as: after XL-01 (without it the `$B$2` link reads None and the report fails anyway); same function as XL-11, XL-12
- check: suite XL, `-k test_absolute_link_covers_its_cell`, both venvs

### XL-03: cells and rows without an `r` attribute are placed by their position
- wave: 3
- module: xlkit   source file: xlkit/cells.py   where: `read_cells` (lines 122-166; it iterates every `<c>` with `.iter`, keyed by `c.get("r")`)
- tests: xlkit/tests/test_gaps.py :: CellsWithoutAddressTest.test_uncached_formula_without_r_is_reported_at_its_position, .test_cells_without_r_are_not_stored_under_none, .test_rows_without_r_are_numbered_in_order   (count: 3)
- grouped because: one rule (a cell or row with no address takes the next position after the previous one) closes all three; the class docstring states the one gap.
- now: cells without `r` are stored under the key None and overwrite each other: `list(cells)` is 2 long, not 3; `report.uncached` is `[]` (want `["Inputs!B1"]`); for rows without `r`, `report.uncached` is `["Inputs!None"]`.
- wanted: row 1 `<c r="A1"><v>1</v></c>`, `<c><f>A1+1</f></c>`, `<c><v>3</v></c>` reads cells `["A1", "B1", "C1"]` and parity (link `Inputs!A1`) reports `uncached == ["Inputs!B1"]` and not ok; two rows with no `r`, `<c><v>1</v></c>` then `<c><f>A1+1</f></c>`, give `uncached == ["Inputs!A2"]`.
- origin: the same on master (15a6e0f): ruling 268 ("cells with no r attribute collide ... pre-existing on master").
- effect: fail-open (an uncached formula disappears and parity passes)
- size: M
- constraints: MarkupCompatibilityTest (cells inside `mc:AlternateContent` with the same cells in Choice and Fallback) must keep reading `["A1", "B1", "C1"]`: positional numbering must not count the Fallback copies as further columns. Cells that have `r` keep it. Shared formulas (`split_ref(ref)`) need the computed address.
- after / same function as: first of the `read_cells` atoms; same function as XL-04, XL-05, XL-06, XL-09
- check: suite XL, `-k CellsWithoutAddressTest -k MarkupCompatibilityTest`, both venvs

### XL-04: two cells at one address are a ValueError naming the address
- wave: 3
- module: xlkit   source file: xlkit/cells.py   where: `read_cells` (the store at line 165)
- tests: xlkit/tests/test_gaps.py :: SelfInconsistentSheetTest.test_two_cells_at_one_address_are_an_error, .test_a_repeated_row_with_the_same_address_is_an_error   (count: 2)
- grouped because: both are one address written twice (in one row, or in a repeated row); one duplicate check closes both.
- now: `AssertionError: ValueError not raised`; the later cell silently replaces the formula.
- wanted: `<c r="B1"><f>A1+1</f></c>` and `<c r="B1"><v>3</v></c>` in one row, or the same two cells in two rows both `r="1"`, raise a ValueError whose message contains `B1`.
- origin: the same on master (15a6e0f): cells.py differs from 15a6e0f only in the formula/`<v/>` lines.
- effect: fail-open (a formula is erased without notice)
- size: S
- constraints: MarkupCompatibilityTest.test_every_cell_in_the_block_is_read and .test_parity_fails_on_the_uncached_and_unmapped_formulas_inside_it must still pass: Choice and Fallback carry the same addresses (B1, C1) and are alternatives, not duplicates. Empty cells skipped at line 163 (no value, no formula) should not count either, or say why they do.
- after / same function as: after XL-03; same function as XL-03, XL-05, XL-06, XL-09
- check: suite XL, `-k SelfInconsistentSheetTest -k MarkupCompatibilityTest`, both venvs

### XL-05: a cell whose address is in another row than its `<row>` is a ValueError naming it
- wave: 4
- module: xlkit   source file: xlkit/cells.py   where: `read_cells`
- tests: xlkit/tests/test_gaps.py :: SelfInconsistentSheetTest.test_a_cell_in_the_wrong_row_is_an_error   (count: 1)
- now: `AssertionError: ValueError not raised`.
- wanted: row `r="1"` holding `<c r="A1"><v>1</v></c>` and `<c r="B2"><v>2</v></c>` raises a ValueError whose message contains `B2`.
- origin: the same on master (15a6e0f).
- effect: other: a self-contradicting sheet is read without complaint
- size: S
- constraints: a row with no `r` cannot be checked this way (XL-03 numbers it); MarkupCompatibilityTest stays green (its cells sit inside the row's AlternateContent).
- after / same function as: after XL-03; same function as XL-03, XL-04, XL-06, XL-09
- check: suite XL, `-k test_a_cell_in_the_wrong_row_is_an_error -k MarkupCompatibilityTest`, both venvs

### XL-06: a shared-formula follower whose master was not read is a ValueError naming the cell
- wave: 4
- module: xlkit   source file: xlkit/cells.py   where: `read_cells`, line 136 (`shared_formulas[f.get("si")]`)
- tests: xlkit/tests/test_gaps.py :: MinorsTest.test_shared_formula_follower_without_a_master_is_a_clean_error   (count: 1)
- now: `KeyError: '0'`.
- wanted: reading a sheet whose only cell is `<c r="B1"><f t="shared" si="0"/><v>2</v></c>` raises a ValueError whose message contains `B1`. Docstring: "which the CLIs turn into exit 2".
- origin: the same on master (15a6e0f).
- effect: robustness
- size: S
- constraints: shared formulas with a master read earlier are unchanged (test_cells.py tests).
- after / same function as: same function as XL-03, XL-04, XL-05, XL-09
- check: suite XL, `-k test_shared_formula_follower_without_a_master_is_a_clean_error`, both venvs

### XL-07: a missing or malformed workbook.xml or relationships part is a ValueError naming the part
- wave: 4
- module: xlkit   source file: xlkit/cells.py   where: `read_sheet_list` (lines 96-119)
- tests: xlkit/tests/test_gaps.py :: BrokenPackageTest.test_workbook_part_missing, .test_workbook_xml_not_well_formed, .test_relationships_part_missing, .test_sheet_relationship_id_without_a_target, .test_relationships_not_well_formed   (count: 5)
- grouped because: all five raise from the first lines of `read_sheet_list` (z.read and ET.fromstring of the two parts, and `targets[...]`), one guarded read of those parts closes them.
- now: `KeyError: "There is no item named 'xl/workbook.xml' in the archive"`, `xml.etree.ElementTree.ParseError: unclosed token: line 1, column 0` (workbook.xml `<workbook`), `KeyError: "There is no item named 'xl/_rels/workbook.xml.rels' ..."`, `KeyError: 'rId2'`, `ParseError` (rels `<Relationships`).
- wanted: for each damaged package `read_workbook` raises ValueError, and `python3 -m xlkit.workbook` on the saved file returns 2 with a non-empty stderr (`assert_clean`). Class docstring: "a ValueError that names the part".
- origin: the same on master (15a6e0f).
- effect: robustness
- size: S
- constraints: the existing ValueError for a localSheetId past the sheet list (lines 114-116) stays. `ParseError` is not a ValueError subclass, so it must be converted, not left to propagate.
- after / same function as: after XL-10 (the CLI half of `assert_clean` needs workbook.main to catch ValueError)
- check: suite XL, `-k BrokenPackageTest`, both venvs

### XL-08: a malformed sharedStrings part is a ValueError naming the part
- wave: 4
- module: xlkit   source file: xlkit/cells.py   where: `read_shared_strings` (lines 89-93)
- tests: xlkit/tests/test_gaps.py :: BrokenPackageTest.test_shared_strings_not_well_formed   (count: 1)
- now: `xml.etree.ElementTree.ParseError: unclosed token: line 1, column 0`.
- wanted: `xl/sharedStrings.xml` = `<sst` makes `read_workbook` raise ValueError and the workbook CLI return 2 with stderr.
- origin: the same on master (15a6e0f).
- effect: robustness
- size: S
- constraints: a package without sharedStrings still reads (returns `[]`).
- after / same function as: after XL-10
- check: suite XL, `-k test_shared_strings_not_well_formed`, both venvs

### XL-09: a shared-string index past the table is a ValueError
- wave: 4
- module: xlkit   source file: xlkit/cells.py   where: `read_cells`, line 155 (`shared_strings[int(v.text)]`)
- tests: xlkit/tests/test_gaps.py :: BrokenPackageTest.test_shared_string_index_out_of_range   (count: 1)
- now: `IndexError: list index out of range`.
- wanted: a sharedStrings table with one entry and the default sheet's string cells that point past it make `read_workbook` raise ValueError and the workbook CLI return 2 with stderr.
- origin: the same on master (15a6e0f).
- effect: robustness
- size: S
- constraints: a non-numeric index (`int(v.text)` ValueError) already is a ValueError; keep it one. Negative indexes should not wrap round to the end of the list.
- after / same function as: after XL-10; same function as XL-03, XL-04, XL-05, XL-06
- check: suite XL, `-k test_shared_string_index_out_of_range`, both venvs

### XL-10: the workbook CLI exits 2 (not a traceback, exit 1) on a ValueError from the reader
- wave: 4
- module: xlkit   source file: xlkit/workbook.py   where: `main`, the `try` around `read_workbook` (lines 80-87)
- tests: xlkit/tests/test_gaps.py :: WorkbookCliExitCodeTest.test_a_value_error_from_the_reader_exits_2   (count: 1)
- now: `ValueError: defined name 'Rate' has localSheetId 9, but the workbook has 2 sheets` escapes main (exit 1 in a shell).
- wanted: `python3 -m xlkit.workbook <book with localSheetId="9">` returns 2 with a non-empty stderr. Class docstring: exit 1 is "the code the parity CLI reserves for 'checked and failed'".
- origin: the same on master (15a6e0f).
- effect: robustness
- size: S
- constraints: the other four WorkbookCliExitCodeTest tests (0 for a readable book; 2 with "not found", "not an .xlsx", "no sheet named") must still pass. The parity CLI already maps ValueError to 2 (parity.py:251).
- after / same function as: before XL-07, XL-08, XL-09; same function as XL-13
- check: suite XL, `-k WorkbookCliExitCodeTest`, both venvs

### XL-11: a one-shot iterator passed as `cover` is still scanned
- wave: 3
- module: xlkit   source file: xlkit/parity.py   where: `check`: `cover` is iterated at line 194 (unknown-sheet check) and again at 214 and 221
- tests: xlkit/tests/test_parity.py :: EvidenceTest.test_one_shot_cover_iterator_still_scans   (count: 1)
- now: `AssertionError: True is not false` (report.ok): the sheet check spends the iterator, so nothing is scanned.
- wanted: `check(book(None), {"a": 1}, [Link("Sheet1!A1", "a")], cover=iter(["Sheet1"]))` gives `report.ok` False and `report.uncached == ["Sheet1!B2"]`.
- origin: the same on master (15a6e0f): docstring "the same as at the base ... audit d844713 removed the defensive copy that closed it".
- effect: fail-open (an in-process caller passing a generator gets a pass with nothing scanned; the CLI passes a list)
- size: S
- constraints: EvidenceTest.test_a_sheet_named_twice_in_cover_is_scanned_twice_as_at_the_base must still pass: read the iterable once, keep duplicates and order (no dedupe; audit d844713 removed one).
- after / same function as: same function as XL-02, XL-12
- check: suite XL, `-k test_one_shot_cover_iterator_still_scans -k test_a_sheet_named_twice_in_cover`, both venvs

### XL-12: an unlinked, uncached data-table cell on a covered sheet is reported uncached (owner decision 2026-12-30)
- wave: 1
- module: xlkit   source file: xlkit/parity.py   where: `check`, the `uncached` list filter at line 223 (`if c["formula"] and c["value"] is None`, which skips the empty formula `""` that cells.py gives an uncached data-table cell)
- tests: xlkit/tests/test_parity.py :: ReaderCacheTest.test_unlinked_uncached_data_table_master_is_reported_as_uncached   (count: 1)
- now: `AssertionError: True is not false` (report.ok): `B2` (`<f t="dataTable" ref="B2:B3" r1="D1"/>`, no `<v>`) is read with formula `""` and skipped.
- wanted: the three-row sheet of the test with link `Inputs!B1` (default cover, Inputs) gives `report.ok` False, `report.uncached == ["Inputs!B2"]`, and `"uncached\tInputs!B2\n"` in `report.to_text()`. The owner ruled on 2026-12-30 that this behaviour is wanted.
- origin: introduced by fix/reliability (FIX_REGRESSION): pin-report Task 3 F1 ("held at d844713"); the skip came from 24c0878 (audit d844713 fix round 1).
- effect: fail-open (a book with a never-calculated data table passes)
- size: S
- constraints: by the owner's decision two passing tests pin the opposite and are changed in this atom. (1) xlkit/tests/test_parity.py :: ReaderCacheTest.test_unlinked_uncached_data_table_cell_on_a_covered_sheet_passes_as_at_the_base: delete it or invert it (one-cell table `B1`, link `Inputs!A1`: wanted `uncached == ["Inputs!B1"]`, not ok). (2) xlkit/tests/test_parity.py :: ReaderCacheTest.test_empty_formula_element_without_cache_is_uncached, its last line `self.assertNotIn("Inputs!G1", report.uncached)  # unlinked: not listed, as at the base`: the default cover is Inputs, so G1 is now listed; change it to `assertIn`. On a scratch copy, the one-line filter change fails exactly these two tests and nothing else. Must still pass: ReaderCacheTest.test_cached_data_table_cell_is_a_plain_value_as_at_the_base (a cached data-table cell reads as a value), MinorsTest.test_data_table_cell_is_not_dumped_as_a_bare_equals_sign, RulingsTest (summary counts, ruling 192). Also fix the comment at parity.py:223 and the one at cells.py:140-142 ("so parity reports it uncached" now holds linked or not).
- after / same function as: same function as XL-02, XL-11
- check: suite XL, `-k ReaderCacheTest -k RulingsTest`, both venvs

### XL-13: the workbook dump does not print an uncached data-table cell as a bare `=`
- wave: 2
- module: xlkit   source file: xlkit/workbook.py   where: `main`, line 101 (`"=" + cell["formula"]` for formula `""`)
- tests: xlkit/tests/test_gaps.py :: MinorsTest.test_uncached_data_table_cell_is_not_dumped_as_a_bare_equals_sign   (count: 1)
- now: `AssertionError: True is not false`: the line for `Inputs!G1` is `Inputs!G1\t=\t`.
- wanted: for `<c r="G1"><f t="dataTable" ref="G1"/></c>` (no `<v>`), the dump's `Inputs!G1` line, if printed, does not have `=` alone as its second field. Docstring: "A user wants the formula column to say something other than a lone '='". What it says instead (blank, or a marker such as a data-table note) is the implementer's choice; say which.
- origin: introduced by fix/reliability (by the docstring; not classed): "The base dropped the cell" (cells.py kept it from ad452ce on, for parity).
- effect: other: misleading dump text
- size: S
- constraints: `--json` output (`to_dict`) is not part of this; keep the cell there with formula `""` unless you say otherwise. MinorsTest.test_data_table_cell_is_not_dumped_as_a_bare_equals_sign (cached cell) and test_cli.py tests stay green. Do not change cells.py: parity needs the empty formula (XL-12).
- after / same function as: same function as XL-10
- check: suite XL, `-k test_uncached_data_table_cell_is_not_dumped -k test_data_table_cell_is_not_dumped`, both venvs

### DP-01: `--who "ops "` is still the deployer: `ops` cannot approve
- wave: 3
- module: new-new/deploy-promote   source file: new-new/deploy-promote/deploy_promote.py   where: `evaluate`, lines 229-231 (`committer` is stripped, `who` is not)
- tests: new-new/deploy-promote/tests/test_deploy_promote.py :: FixRound1Test.test_f1_whitespace_deployer_is_still_the_deployer   (count: 1)
- now: `AssertionError: True is not false`: approvers `["ops"]`, who `"ops "`, approvals gate passes.
- wanted: `evaluate({"envs": [{"name": "prod", "approvals_required": 1}], ...}, GOOD, "prod", ["ops"], "ops ", "")` gives the `approvals` gate False.
- origin: the same on master (15a6e0f): docstring "Open, the same at 15a6e0f"; 15a6e0f subtracted the raw `{who}` (its line 225).
- effect: fail-open (the deployer approves their own deploy)
- size: S
- constraints: names compare exactly after stripping, no case folding (audit 950fef4 "exact name comparison"): CoverageTest.test_gate_notes_name_the_deployer_and_the_committer (`Ops` approving for `ops` is counted, no "not counted" note), the `test_pin_*` distinct-identity tests, FixRound1Test.test_f1_whitespace_committer_is_still_the_committer, RecheckT11Test.test_f3_bom_only_identity_cannot_approve_itself.
- after / same function as: before DP-05; same function as DP-05
- check: suite DP, `-k test_f1_whitespace_deployer_is_still_the_deployer -k CoverageTest`, both venvs

### DP-02: the evidence record stores who and committer stripped
- wave: 4
- module: new-new/deploy-promote   source file: new-new/deploy-promote/deploy_promote.py   where: `evidence_record`, lines 431-432 (`"who": args.who`, `"committer": args.committer or ""`)
- tests: new-new/deploy-promote/tests/test_deploy_promote.py :: CoverageTest.test_gap_evidence_record_who_and_committer_are_stripped   (count: 1)
- now: `AssertionError: Tuples differ: (' ops ', ' dev-1 ') != ('ops', 'dev-1')`.
- wanted: `evidence_record(...)` for `--who " ops " --committer " dev-1 "` has `(rec["who"], rec["committer"]) == ("ops", "dev-1")`. Docstring: "the ruling says the ledger and evidence keep the name 'as given (stripped)'".
- origin: the same on master (15a6e0f): evidence_record is unchanged there.
- effect: other: the record's who/committer differ by spacing from the stripped approver names, so a later separation-of-duties reader comparing them can miss a match
- size: S
- constraints: CoverageTest.test_pin_evidence_record_carries_approver_names_as_given (approver names as given, duplicates kept) must still pass. `hook_evidence`'s `_is_this_record` compares `who` between the record sent and the line read back; both come from this record, so they stay consistent; run RecheckT11Test and the hook tests. The deploy ledger's `entry(... args.who ...)` (cmd_apply line 514) is not covered by the test; say whether it changes too.
- after / same function as: none
- check: suite DP, `-k test_gap_evidence_record_who_and_committer_are_stripped -k test_pin_evidence_record`, both venvs

### DP-03: a concurrent promote's identical record does not count as ours
- wave: 1 (HELD: see the held table)
- module: new-new/deploy-promote   source file: new-new/deploy-promote/deploy_promote.py   where: `hook_evidence` (lines 363-395) and `_is_this_record` (349-360)
- tests: new-new/deploy-promote/tests/test_deploy_promote.py :: CoverageTest.test_gap_another_promotes_identical_record_is_not_ours   (count: 1)
- now: `AssertionError: True is not false`: the stub appends another promote's record with the same who, env, deployed_at, result, commit, change_ref and digest; it matches.
- wanted: `hook_evidence({"_evidence": ...}, dict(record, trigger="manual"))` returns False when the line the hook appended is another promote's record identical in every matched field.
- origin: introduced by fix/reliability (NEW_CODE, by my reading; not classed): the read-back match came with 5c9fd4e/538277c; 15a6e0f's hook returned None and printed "evidence: recorded" on exit 0 without reading anything back.
- effect: fail-open (certifies "recorded" for a deploy with no record)
- size: L: needs something unique per run in the record and a matching rule. The test calls `hook_evidence` with a record built by the test, so the unique value has to be added inside `hook_evidence` (or the test changed).
- constraints: the docstring says "deploy-evidence has no field for" a run id. That is not true at HEAD: new-new/deploy-evidence/deploy_evidence.py:65-67 lists `run_ref` in RECORD_FIELDS (unknown fields are refused at line 208-210), and packets show it as "Run:" (line 406). Using `run_ref` for a promote-made nonce changes what packets show; a CI run reference may be what users expect there. Must still pass: FixRound1Test.test_f2_exit_0_without_a_record_is_incomplete, test_f3_oserror_in_evidence_step_is_incomplete_not_a_crash, RecheckT11Test (DP-07, DP-08).
- doubt: a design choice with a user-visible field in another module's packets; owner input wanted. It is the narrowest race of the group (same digest, env, deployer and second, and our own hook writing nothing).
- after / same function as: after DP-07 and DP-08; same function as DP-07, DP-08
- check: suite DP, `-k test_gap_another_promotes_identical_record_is_not_ours -k RecheckT11Test -k FixRound1Test`, both venvs

### DP-04: `ledger` and `evidence_ledger` naming one file is a config error
- wave: 4
- module: new-new/deploy-promote   source file: new-new/deploy-promote/deploy_promote.py   where: `load_config`, after `_ledger` and `_evidence` are set (lines 137-140)
- tests: new-new/deploy-promote/tests/test_deploy_promote.py :: CoverageTest.test_gap_both_ledgers_configured_to_one_file_is_refused   (count: 1)
- now: `AssertionError: ConfigError not raised`.
- wanted: a config with `"ledger": "both.jsonl", "evidence_ledger": "both.jsonl"` makes `load_config` raise `ConfigError`. Docstring: the shared file "interleave[s] deploy rows into the hash-chained evidence ledger and break[s] `deploy-evidence verify`".
- origin: the same on master (15a6e0f): `_evidence` was set the same way (its line 135) with no comparison.
- effect: other: accepts a config that corrupts the evidence chain
- size: S
- constraints: compare the resolved paths (both are under `base`); the defaults (`ledger.jsonl`, `evidence.jsonl`) differ and every existing config test still loads (promote.example.json, AuditT11Test).
- after / same function as: none
- check: suite DP, `-k test_gap_both_ledgers_configured_to_one_file_is_refused`, both venvs

### DP-05: the gate note names both the deployer and the committer when they approve with trailing spaces
- wave: 2
- module: new-new/deploy-promote   source file: new-new/deploy-promote/deploy_promote.py   where: `evaluate`, the note at lines 231-233 (`who in approvers` and the committer test read unstripped approver names for the note, while `distinct` strips them)
- tests: new-new/deploy-promote/tests/test_deploy_promote.py :: CoverageTest.test_gate_note_names_both_a_deployer_and_a_committer_given_with_spaces   (count: 1)
- now: `AssertionError: 'ops' not found in '0 of 1 required (committer dev-1 not counted): none'`.
- wanted: approvers `["ops ", "dev-1 "]`, who `ops`, committer `dev-1`, need 1: the gate refuses and its detail contains both `ops` and `dev-1`. Docstring: "its note names both excluded names, as it does when each is given alone".
- origin: introduced by fix/reliability (FIX_REGRESSION): pin-report Task 11 F3 ("held at d844713").
- effect: other: the refusal is right, the note hides one reason
- size: S
- constraints: CoverageTest.test_gate_notes_name_the_deployer_and_the_committer must still pass (one person in both roles is named once, `Ops` is not `ops`).
- after / same function as: after DP-01; same function as DP-01
- check: suite DP, `-k test_gate_note_names_both -k test_gate_notes_name_the_deployer_and_the_committer`, both venvs

### DP-06: a full-width or small commercial at (U+FF20, U+FE6B) before a time is read as the "@" separator
- wave: 3
- module: new-new/deploy-promote   source file: new-new/deploy-promote/deploy_promote.py   where: `parse_approval` (lines 398-415), the `item.rpartition("@")` at 403
- tests: new-new/deploy-promote/tests/test_deploy_promote.py :: SuffixSpellingTest.test_gap_fullwidth_or_small_commercial_at_separator   (count: 1)
- now: `AssertionError: False is not true : '＠'`: the whole string is a name, distinct from `dev-1`, so the committer's approval counts and the deploy runs.
- wanted: `--approved-by "dev-1＠2026-12-28T12:00:00Z"` and `"dev-1﹫2026-12-28T12:00:00Z"`, with committer `dev-1`, end in exit 1 or 2 (or a ConfigError) with nothing deployed and nothing appended to the ledger.
- origin: the same on master (15a6e0f): the same `rpartition("@")`.
- effect: fail-open (the committer is counted as an approver)
- size: S
- constraints: ruling 314 parked it; its suggested fix ("normalise the whole argument before splitting") must not change the returned name or the exact-name comparison (audit 950fef4): the `test_pin_*` tests in CoverageTest (Kelvin sign, sharp s, final sigma, ZWJ, Cyrillic) and SuffixSpellingTest's pins (`bob@z.t` is a name; lowercase `t`/`z` and week dates stay names; trailing newline/tab, comma fraction and NUL as pinned; 3.9 behaviour of test_gap_py39_comma_fraction_and_trailing_nul) must still pass.
- after / same function as: none
- check: suite DP, `-k SuffixSpellingTest -k CoverageTest`, both venvs

### DP-07: an evidence ledger whose last line was unterminated is not certified as recorded
- wave: 1
- module: new-new/deploy-promote   source file: new-new/deploy-promote/deploy_promote.py   where: `hook_evidence`, the read-back (`before` at line 372, `added` at 387-388)
- tests: new-new/deploy-promote/tests/test_deploy_promote.py :: RecheckT11Test.test_f2_unterminated_ledger_is_not_certified_as_recorded   (count: 1; runs deploy_promote.py and deploy-evidence as subprocesses)
- now: `AssertionError: 1 != 0 : certified an unreadable ledger`: promote exits 0 with `evidence: recorded`, and `deploy_evidence.py verify` then fails on the ledger.
- wanted: with the evidence ledger holding the golden ledger's first line without its newline, `deploy_promote.py apply ... --apply` either exits 0 and the ledger still verifies, or exits 3 with `evidence: incomplete` on stdout.
- origin: introduced by fix/reliability (NEW_CODE): pin-report Task 11 F1; docstring "Pre-existing (deploy-evidence appends after an unterminated last line)".
- effect: fail-open (certifies a ledger the verifier rejects)
- size: S (promote side: certify only when the appended record starts on its own line)
- constraints: a fix in new-new/deploy-evidence (terminate the last line before appending) would give the exit 0 branch, but that file is outside this group and this atom; if chosen, it is a different atom in that module. FixRound1Test.test_f2_exit_0_without_a_record_is_incomplete and the hook tests stay green.
- after / same function as: before DP-08 and DP-03; same function as DP-03, DP-08
- check: suite DP, `-k RecheckT11Test -k FixRound1Test`, both venvs

### DP-08: a ledger rotated while the record is written still counts as recorded
- wave: 2
- module: new-new/deploy-promote   source file: new-new/deploy-promote/deploy_promote.py   where: `hook_evidence`, the read-back (`before = len(...)` at 372 is the old file's length; `added = ...[before:]` at 387 reads past the end of the new file)
- tests: new-new/deploy-promote/tests/test_deploy_promote.py :: RecheckT11Test.test_a_ledger_rotated_while_the_record_is_written_still_counts_as_recorded   (count: 1; subprocesses and libs/holder-lock)
- now: `AssertionError: 3 != 0`, stdout ends `evidence: incomplete`, although the new ledger holds the row and verifies.
- wanted: when the evidence ledger is renamed away while deploy-evidence waits for its lock and the record is written to a new file at the same path, promote exits 0 (the test also checks the new ledger verifies and its row has digest `b` * 64).
- origin: introduced by fix/reliability (REGRESSION): pin-report Task 11 F2.
- effect: refuses-valid (a recorded release exits 3)
- size: M
- constraints: must still return False when the script exits 0 and nothing of ours was appended (test_f2_exit_0_without_a_record_is_incomplete), and must not accept a record that was already in the file before the hook ran; keep DP-07's rule. The test needs `libs/holder-lock` and `new-new/change-window/change-window.example.json` (present at HEAD).
- after / same function as: after DP-07; before DP-03; same function as DP-03, DP-07
- check: suite DP, `-k RecheckT11Test -k FixRound1Test`, both venvs

### CI-01: an explicit `--config` that does not exist is refused even with `--preset`
- wave: 4
- module: new-new/ci-entrypoint   source file: new-new/ci-entrypoint/ci.py   where: `load_config` (lines 187-198): a path that is not a file falls to the preset-only branch when a preset is given
- tests: new-new/ci-entrypoint/tests/test_ci_gaps.py :: GapTests.test_an_explicit_config_that_does_not_exist_is_refused_even_with_a_preset   (count: 1)
- now: `AssertionError: 0 != 2`: `--preset python --config <missing> --list` lists the preset.
- wanted: `ci.main(["--preset", "python", "--config", "<missing>", "--list"])` returns 2. Docstring: "a user who named a config wants exit 2".
- origin: the same on master (15a6e0f): load_config is identical there (its lines 163-175).
- effect: other: a mistyped --config is ignored silently and the preset alone runs
- size: S
- constraints: `--preset` with no `--config` and no ./ci.json still runs the preset (GapTests.test_f3_empty_reports_dir_falls_back, the case-insensitive preset tests); `--config ""` still falls back as at 15a6e0f (CiTests.test_supplied_empty_arguments_fall_back_as_before, AuditT12Tests rows 32-34). Only an explicit, non-empty path that is not a file is refused. `main` passes `"ci.json"` only when it exists, so the default is unaffected.
- after / same function as: none
- check: suite CI, `-k test_an_explicit_config_that_does_not_exist -k test_supplied_empty_arguments_fall_back_as_before`, both venvs

### CI-02: no JSON document makes ci.py raise (seeded fuzz)
- wave: 4
- module: new-new/ci-entrypoint   source file: new-new/ci-entrypoint/ci.py   where: whatever CI-07 leaves raising; the first raise the fuzz meets at HEAD is `AttributeError: 'dict' object has no attribute 'replace'` (a non-string where `subst` expects text)
- tests: new-new/ci-entrypoint/tests/test_ci_gaps.py :: GapTests.test_seeded_fuzz_never_raises   (count: 1)
- now: fails at the first raising document: `AttributeError: 'dict' object has no attribute 'replace'`.
- wanted: 300 seeded mutations (Random(12)) through `--list`, `--stage test:unit --dry-run` and `--event pull_request --dry-run` return 0 or 2 and never raise; 60 gentle ones through a real `--stage test:unit --quiet` and `--stage doctor` return 0, 1 or 2 and never raise.
- origin: the same on master (15a6e0f): docstring "Open gap, the same at 15a6e0f ... the tracebacks are the base's".
- effect: robustness
- size: L (the remaining classes are not known until CI-07 is in; may need more than one function)
- constraints: everything CI-07 lists. The ruling that shapes 15a6e0f ran are accepted (ruling 259) and the no-value-printed rule (ruling 367, GapTests.test_no_invalid_env_value_of_any_kind_is_printed and the `marker` tests) bound every new error.
- after / same function as: after CI-07 and CI-03 (they close most of what the fuzz hits); touches the same functions
- check: suite CI, `-k test_seeded_fuzz_never_raises`, both venvs (slow: it runs real steps)

### CI-03: a deeply nested unused value with a preset does not stop the empty-stage check
- wave: 4
- module: new-new/ci-entrypoint   source file: new-new/ci-entrypoint/ci.py   where: `merge` (lines 104-122): `copy.deepcopy(v)` of every top-level value (line 122)
- tests: new-new/ci-entrypoint/tests/test_ci_gaps.py :: GapTests.test_deep_unused_value_with_a_preset_still_reaches_the_empty_stage_check   (count: 1)
- now: `RecursionError: maximum recursion depth exceeded` escapes main (the test's `self.fail` reports it).
- wanted: a config with `preset: python`, stage `test` emptied on this host and a top-level `metadata` nested 600 deep: `--stage test --dry-run` returns 2 and stderr contains `stage 'test' has no steps on <host>`.
- origin: the same on master (15a6e0f): merge is identical there; the empty-stage check it must reach is new (b9e6eca).
- effect: robustness
- size: S
- constraints: a preset must not be mutated through the result (the base preset dict is deep-copied at line 105 for that); preset stage replacement and removal (`"stage": null`) unchanged (CiTests.test_preset_override_and_removal). read_json already maps a RecursionError while parsing to a ConfigError.
- after / same function as: same function as CI-07 (its merge cases)
- check: suite CI, `-k test_deep_unused_value_with_a_preset -k test_preset_override_and_removal`, both venvs

### CI-04: `"needs": null` in this host's override of an unselected stage is no needs
- wave: 2
- module: new-new/ci-entrypoint   source file: new-new/ci-entrypoint/ci.py   where: `validate`, lines 165-169 (`for dep in d.get("needs", [])` iterates None)
- tests: new-new/ci-entrypoint/tests/test_ci_gaps.py :: AuditT12Tests.test_a_null_needs_on_an_unselected_stage_of_this_host_validates   (count: 1)
- now: `TypeError: 'NoneType' object is not iterable` from validate.
- wanted: stages `test` and `deploy`, deploy's override for this host `{"needs": None}`: `ci.validate(cfg)` passes and `ci.resolve_order(cfg, ["test"], True) == ["test"]`. Docstring: "`needs: null` is no needs (as it is for another OS above)".
- origin: introduced by fix/reliability (REGRESSION): pin-report Task 12 F1.
- effect: refuses-valid (a crash on a config 15a6e0f ran)
- size: S
- constraints: AuditT12Tests.test_another_os_override_needs_are_not_checked_as_before (another OS's null or unknown needs validate and run). If deploy itself is selected on this host, `resolve_order`'s `deps` would hand `iter(None)` to the planner; not tested, but null must mean no needs there too or the same crash moves. CiTests.test_malformed_values_are_config_errors_not_crashes (`needs: "x"` on this host's override is a ConfigError naming 'test') must still pass.
- after / same function as: same function as CI-05 (validate) and, for the planner half, CI-06 (resolve_order)
- check: suite CI, `-k test_a_null_needs_on_an_unselected_stage -k test_another_os_override_needs -k test_malformed_values_are_config_errors_not_crashes`, both venvs

### CI-05: with --no-deps, an unknown stage in this host's override needs does not stop the run
- wave: 2 (HELD: see the held table)
- module: new-new/ci-entrypoint   source file: new-new/ci-entrypoint/ci.py   where: `validate`, lines 165-169 (this host's override needs must name stages); the check would move to the planner (`resolve_order` with `with_deps`)
- tests: new-new/ci-entrypoint/tests/test_ci_gaps.py :: AuditT12Tests.test_an_unresolved_os_dependency_does_not_stop_a_run_without_deps   (count: 1)
- now: `ci.ConfigError: stage 'test' needs unknown stage 'setup:local'` from validate.
- wanted: stage `test` whose override for this host has `needs: ["setup:local"]` (no such stage): `ci.validate(cfg)` passes and `ci.resolve_order(cfg, ["test"], with_deps=False) == ["test"]`.
- origin: introduced by fix/reliability (REGRESSION): pin-report Task 12 F2 (15a6e0f did not check override needs).
- effect: refuses-valid
- size: M
- constraints: CONTRADICTION with two passing tests that call `ci.validate` directly and expect a ConfigError for the same shape: new-new/ci-entrypoint/tests/test_ci_gaps.py :: AuditT12Tests.test_another_os_override_needs_are_not_checked_as_before (last block: `ci.validate({"stages": {"test": {"steps": ok, "os": {ci.os_key(): {"needs": ["nope"]}}}}})` must raise, "this host's override still must name a stage") and new-new/ci-entrypoint/tests/test_ci.py :: CiTests.test_malformed_values_are_config_errors_not_crashes (case `{"test": {"steps": good, "os": {host: {"needs": ["nope"]}}}}` raises naming 'test'). The pinned test wants `validate` itself to accept that shape. With deps followed, an unknown stage must still be exit 2 (CiTests.test_config_errors_exit_2 has the base-needs case `{"lint": {"needs": ["nope"]}}`, which is not affected).
- doubt: the wanted behaviour reverses what two passing tests pin; one side must change. I would ask the owner which holds before this atom is given out.
- after / same function as: after CI-04; same function as CI-04 (validate), and CI-06 if the check moves into resolve_order
- check: suite CI, `-k test_an_unresolved_os_dependency -k test_another_os_override_needs -k test_malformed_values_are_config_errors_not_crashes -k test_config_errors_exit_2`, both venvs

### CI-06: a cycle only this host's override makes names the OS in the error (owner decision 2026-12-30)
- wave: 4
- module: new-new/ci-entrypoint   source file: new-new/ci-entrypoint/ci.py   where: `resolve_order`, the cycle message at line 228 (the planner knows `osname`; `validate` calls it with `osname=None` for the base needs)
- tests: new-new/ci-entrypoint/tests/test_ci_gaps.py :: AuditT12Tests.test_an_os_only_cycle_names_the_os_in_the_error   (count: 1)
- now: `AssertionError: 'darwin' not found in 'ci: config error: dependency cycle: test -> build -> test\n'`.
- wanted: stages `test` (override for this host `needs: ["build"]`) and `build` (`needs: ["test"]`): `--stage test --dry-run` returns 2 and stderr contains `test` and the host name (`ci.os_key()`). The owner ruled on 2026-12-30 that this is wanted.
- origin: the same on master (15a6e0f): pin-report Task 12 F3 SAME_AT_BASE.
- effect: robustness (the message does not say which override to fix)
- size: S
- constraints: by the owner's decision the passing test that pins the opposite is updated in this atom: new-new/ci-entrypoint/tests/test_ci_gaps.py :: GapTests.test_cycle_message_names_the_chain, its second loop (`self.assertEqual(str(cm.exception), "dependency cycle: build -> test -> build")` for `resolve_order(cfg, ["build"], with_deps=True, osname=osname)`), must expect the new message naming `osname`. Its first loop stays as it is: a base cycle found by `validate` keeps the 15a6e0f message exactly, `"dependency cycle: test -> build -> test"`, with no OS. Also stay green: CiTests.test_cycle_is_found_on_every_host (asserts the prefix `"dependency cycle: "`), AuditT12Tests.test_a_cycle_only_another_os_makes_validates_again, CiTests.test_deep_os_dependency_chain_exits_2_not_recursion_error.
- after / same function as: same function as CI-04 (planner half) and possibly CI-05
- check: suite CI, `-k test_an_os_only_cycle -k test_cycle_message_names_the_chain -k test_cycle_is_found_on_every_host`, both venvs

### CI-07: malformed config values give a config error (exit 2), not a traceback
- wave: 4
- module: new-new/ci-entrypoint   source file: new-new/ci-entrypoint/ci.py   where: six functions, by where each case raises at HEAD (found by running the 16 cases): `merge` lines 109-119 (cases 11-15: stages as a list, events/env/env_allowlist of the wrong type, nulls); `validate` line 168 (events as a list); `build_env` lines 251 and 260 (env as a list or string, env_allowlist `[1]`); `subst` line 244 (cwd 5); `main` line 551 (reports_dir 5); `execute` lines 433-436 (timeout or default_timeout `"x"`, `"nan"`, `"inf"`, infinity)
- tests: new-new/ci-entrypoint/tests/test_ci_gaps.py :: AuditT12Tests.test_malformed_config_still_raises_where_15a6e0f_raised   (count: 1)
- now: all 16 documents raise (`AssertionError: Lists differ: [...] != []`, 16 entries): AttributeError, TypeError, ValueError or OverflowError from the functions above.
- wanted: each of the 16 documents, run as `--config <it> --stage test --dry-run`, returns from `main` without raising (the test collects raises and wants none; the docstring says "Wanted: exit 2 for each").
- origin: the same on master (15a6e0f): docstring "Open gap, the same at 15a6e0f ... The branch's type checks hid them; the audit removed those checks because they also refused shapes 15a6e0f ran."
- effect: robustness
- size: L: one test, but the cases sit in six functions; and every shape 15a6e0f ran must still run (ruling 259). It cannot be split into green-testable atoms because one assertion covers all 16; I kept it as one atom on one file.
- constraints: must still pass: AuditT12Tests.test_top_level_values_the_base_accepted_validate_again (e.g. `events=[]`, `env={"A": None}`, `env_allowlist="PATH"` or `{"CI": "x"}`, `default_timeout=-1/True/0` all accepted), test_stage_values_the_base_accepted_validate_again (`timeout="0"`, `"-5"`, `0`, `True`; `cwd="  "`, `""`; env shapes), test_falsy_os_and_empty_override_validate_again, CiTests.test_shapes_that_ran_before_still_run, test_malformed_config_that_was_refused_before_exits_2, test_nul_in_a_path_argv_or_env_string_is_not_a_traceback. No error message may print an env value (ruling 367; GapTests.test_no_invalid_env_value_of_any_kind_is_printed, test_a_bad_env_key_shaped_like_name_equals_value_prints_no_value, test_f1_env_allowlist_mapping_and_env_key_print_no_value). Note that `events=[]` must keep validating while `events=["test"]` becomes exit 2.
- after / same function as: before CI-02; same function as CI-03 (merge), CI-04/CI-05 (validate), CI-08 (main)
- check: suite CI, `-k test_malformed_config_still_raises -k AuditT12Tests -k test_shapes_that_ran_before -k test_malformed_config_that_was_refused_before -k test_nul_in_a_path`, both venvs

### CI-08: on Windows, `--reports-dir "  "` is a "cannot be created" config error (exit 2), not a traceback
- wave: 4
- module: new-new/ci-entrypoint   source file: new-new/ci-entrypoint/ci.py   where: `main`, the reports folder: `reports.mkdir(...)` at line 556 does not raise on Windows for a name of only spaces, and `write_junit(reports / "ci-junit.xml", ...)` at line 565 then raises FileNotFoundError out of main
- tests: new-new/ci-entrypoint/tests/test_ci_gaps.py :: AuditT12Tests.test_blank_reports_dir_flag_is_a_folder_as_before   (count: 1; an expected failure only on Windows)
- Windows only: the decorator is `@(unittest.expectedFailure if sys.platform == "win32" else (lambda f: f))` (added by e74751e); the docstring cites CI run 52710849713 on windows-latest. On macOS and Linux it is an ordinary passing test (folder named by two spaces is made, exit 0). I could not run it here (darwin).
- now (Windows, per the docstring): the stages run, then FileNotFoundError escapes main at ci.py:565.
- wanted (Windows): `--config <cfg> --stage test --quiet --reports-dir "  "` returns 2 and stderr contains `cannot be created` (the ConfigError of ci.py:558).
- origin: unknown: 15a6e0f made the folder and wrote the file the same way (its lines 507-518), but no Windows run of 15a6e0f exists to compare.
- effect: robustness
- size: S (check that the folder really is usable after mkdir, before any stage runs)
- constraints: on POSIX the same test asserts exit 0 and `self.tmp / "  " / "ci-junit.xml"` exists: that must still hold. Also AuditT12Tests.test_empty_reports_dir_in_json_validates, GapTests.test_f3_empty_reports_dir_falls_back, CiTests.test_supplied_empty_arguments_fall_back_as_before.
- after / same function as: same function as CI-07 (its reports_dir case at line 551)
- check: locally `for PY in $V314 $V39; do <CI suite> -k test_blank_reports_dir_flag_is_a_folder_as_before; <CI suite>; done` checks only the POSIX half. The Windows half: the repository's workflow job `windows` (.github/workflows/ci.yml:52-70, `python -B check_all.py --profile windows` on windows-latest), or on a Windows host `python -B -m unittest discover -s new-new/ci-entrypoint/tests -t new-new/ci-entrypoint/tests -k test_blank_reports_dir_flag_is_a_folder_as_before`. When fixed, the conditional decorator is removed.


## Group B: rag-app template, rag-lite, llm-client, outbound-privacy, llmkit, llm-eval previews, dq-assert, workflow-runner, mask-clone, prompt-registry

### RA-01: a rebuild under a live write-ahead log does not bring a withdrawn document back
- wave: 3
- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/scripts/build_index.py   where: `build()` lines 114-117 (the old index is copied into the temporary index with `shutil.copy2`, main file only) and `publish()` lines 222-227 (`os.replace` of the main file only; `rag.sqlite-wal` and `-shm` stay beside the new file)
- tests: tests/test_rag.py :: Rebuild.test_withdrawn_document_not_retrievable_with_a_live_wal   (count: 1)
- now: `AssertionError: False is not true` — after the rebuild exits 0, `rag_lite.py query` on the published index still returns a hit with `"source": "retention.md"`.
- wanted: with a connection held open on `out/rag.sqlite` in WAL mode, `wal_autocheckpoint=0`, a `VACUUM` that leaves more than 32 bytes in `rag.sqlite-wal`, then `retention.md` removed from `docs/source` and a rebuild (exit 0): a fresh `query --q "how long are request records retained" -k 3 --json` has no hit whose `source` is `retention.md`. Docstring: "a write-ahead log left beside the published index still holds the previous pages and a fresh query returns the withdrawn retention.md."
- origin: the same on master (15a6e0f) — pin-report.md row Task 4 F1 SAME_AT_BASE; docstring "same at 15a6e0f".
- effect: fail-open (publishes a withdrawn document)
- size: L — design choice: what makes a reader of the published file ignore the old log: the published index carries no WAL (journal mode of the copy before publish), or the sidecars are dealt with at publish, or the live index is checkpointed before it is copied. The test keeps its own connection open through the rebuild, so deleting the log under a live writer must be considered.
- constraints: Rebuild.test_withdrawn_document_not_retrievable (passing), test_failed_publish_rolls_back_both_outputs, test_failed_index_replace_rolls_back_the_corpus_swap and every test that compares `sorted(out.iterdir())` with `["corpus", "rag.sqlite"]` (a new sidecar file left in out/ breaks them); `Run.inspect` decides "old"/"new" index by the sha256 of the main file only (lines 155-175), so a change to how the index file is written must keep those hashes meaningful.
- after / same function as: same function as RA-02 (`publish`), RA-03, RA-04, RA-06 (`build`)
- check: RAG(test_withdrawn_document_not_retrievable_with_a_live_wal)

### RA-02: two overlapping builds cannot republish a withdrawn document
- wave: 1
- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/scripts/build_index.py   where: `publish()` lines 222-227 (the older build's `os.replace(run.tmp_index, run.index)` lands after a newer build published)
- tests: tests/test_rag.py :: Rebuild.test_withdrawn_document_not_retrievable_after_two_overlapping_builds   (count: 1)
- now: `AssertionError: 'retention.md' unexpectedly found in '[ {"rank": 1, ... "source": "retention.md" ...` — the first build's older index replaces the second build's.
- wanted: a build paused just before its index replace; a second build (retention.md withdrawn) runs to exit 0; then the first build resumes and finishes without raising. Afterwards `out/corpus/retention.md` does not exist and a query for "how long are request records retained" has no `retention.md` in its output. Docstring: "Wanted: after both, retention.md is not retrievable."
- origin: introduced by fix/reliability (REGRESSION) — second-pass F2, parked by the ruling at progress.md:503 ("closing it needs a lock or a compare-before-replace, which is new code in a round that adds nothing ... for Phase 2 or the defects pass"); docstring "audit CONFLICT row 14".
- effect: fail-open (publishes a withdrawn document)
- size: L — the ruling names the two designs: a lock on out/ or a compare-before-replace of the index.
- constraints: Rebuild.test_overlapping_failed_build_cannot_strip_the_first_publication (a second, failing build must not remove the first run's temporary index; the first publishes both outputs with exit 0 or neither), test_rerun_keeps_a_leftover_tmp_index_until_verified, test_stale_folders_from_a_killed_run_are_left_alone (the script deletes only what this run made). The test requires the first build not to raise; it does not pin its exit code.
- after / same function as: same function as RA-01
- check: RAG(test_withdrawn_document_not_retrievable_after_two_overlapping_builds)

### RA-03: an empty source with an invalid redaction config fails and keeps the previous index
- wave: 3
- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/scripts/build_index.py   where: `build()` lines 105-113 (the redaction config is only read by `redact.py`, which is only called inside the per-file loop; with no files the loop never runs)
- tests: tests/test_rag.py :: Rebuild.test_empty_source_with_invalid_redact_config_keeps_old_index   (count: 1)
- now: `AssertionError: Tuples differ: (0, '7b19...') != (1, '98a9...')` — exit 0 and an empty index replaces the populated one.
- wanted: after a successful build, every file in docs/source deleted and `tools/redact/redact.json` set to `{invalid`: the rebuild's exit code is 1 and `out/rag.sqlite` is byte-for-byte the previous one (same sha256). Docstring: "Wanted: exit 1 and the previous index byte for byte."
- origin: the same on master (15a6e0f) — docstring "Adversary F3 at 1152f21, same at 15a6e0f".
- effect: fail-open (publishes an empty index over a populated one)
- size: M — choice: how to prove the redaction config loads when there is no document to redact (redact.py has `scan`, `redact`, `rehydrate`, `columns`, `selftest`; no config-only check).
- constraints: Rebuild.test_failed_rebuild_keeps_old_index (invalid config with documents: exit 1, outputs unchanged, out/ holds only corpus and rag.sqlite); Rebuild.test_unlistable_source_folder_is_skipped_and_publishes_an_empty_build and test_failed_source_listing_is_skipped_and_the_build_exits_0 (an empty build with a VALID config still publishes, exit 0). Exit must be 1, not 2 (see RA-06).
- after / same function as: same function as RA-01, RA-04, RA-06 (`build`)
- check: RAG(test_empty_source_with_invalid_redact_config_keeps_old_index)

### RA-04: a rebuild does not make a private corpus document world-readable
- wave: 1
- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/scripts/build_index.py   where: `build()` lines 105-113 (each document is written fresh into the staging folder by `redact.py`, so it takes the current umask; the published copy it replaces is not consulted) with `main()` lines 61-63 (the staging folder is chmod 0755)
- tests: tests/test_rag.py :: Rebuild.test_rebuild_does_not_widen_a_private_corpus_document   (count: 1)
- now: `AssertionError: 4 is not false : 0o100644` — after the umask 022 rebuild retention.md is 0644 in a 0755 corpus.
- wanted: out/ made 0755; a build under umask 077 publishes `corpus/retention.md` with `mode & 0o077 == 0`; a rebuild under umask 022 exits 0, and afterwards it is NOT the case that the corpus folder has o+x and retention.md has o+r. Docstring: "a corpus document first published under umask 077 (mode 0600) is still not world-readable after a rebuild under umask 022 while the folder above it is world-traversable."
- origin: introduced by fix/reliability (REGRESSION) — pin-report.md row Task 4 F2. At 15a6e0f the redacted copy was written over the existing file in out/corpus, which keeps its mode.
- effect: fail-open (leaks: widens file permissions)
- size: M
- constraints: Rebuild.test_published_corpus_is_not_private (the corpus FOLDER keeps `mode & 0o055 == 0o055`, so the fix cannot narrow the folder), Rebuild.test_corpus_stays_private_where_chmod_is_refused (where chmod raises, publish still succeeds with the folder at 0700). A first build (no previous document) keeps today's modes.
- after / same function as: same function as RA-01, RA-03, RA-06 (`build`); RA-07, RA-09, RA-10 (`main`)
- check: RAG(test_rebuild_does_not_widen_a_private_corpus_document) — POSIX only (umask, mode bits).

### RA-05: a later successful build removes stale temporary index files
- wave: 2 (HELD: see the held table)
- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/scripts/build_index.py   where: `Run.clean_up` lines 191-198 / `finish` lines 246-262 (only this run's `.rag.sqlite.tmp-<uuid>` is removed)
- tests: tests/test_rag.py :: Rebuild.test_a_later_build_removes_stale_temporary_indexes   (count: 1)
- now: `AssertionError: Lists differ: ['.rag.sqlite.tmp', '.rag.sqlite.tmp-00000000000000000000000000000000'] != []`
- wanted: with `.rag.sqlite.tmp-` + 32 zeros and `.rag.sqlite.tmp` (the old fixed name) in out/, a successful `main(["--out", out])` returns 0 and no name in out/ starting with `.rag.sqlite.tmp` remains. Docstring: "a later successful build leaves no stale temporary index files behind."
- origin: introduced by fix/reliability (NEW_CODE by my check: the temporary index does not exist at 15a6e0f; the run record gives no class). Docstring: "re-review O5, minor, parked".
- effect: other (leftover files in out/)
- size: M (for the old fixed name only: S)
- constraints: contradicts two passing tests. Rebuild.test_rerun_keeps_a_leftover_tmp_index_until_verified ("a re-run never deletes the earlier run's temporary index, which may be the only copy of its new index") and Rebuild.test_overlapping_failed_build_cannot_strip_the_first_publication ("cannot remove the first run's temporary index (each run names its own)"). Also the `Run.__init__` comment, line 138: "named for this run, so no other run's build, cleanup or failure touches them".
- doubt: the wanted behaviour for `.rag.sqlite.tmp-<id>` is what the two tests above forbid: a later run cannot tell a killed run's file from a concurrent run's live file or from the only copy of an "inconsistent" run's new index. Only the fixed-name `.rag.sqlite.tmp` (left by a version before the per-run name) can be removed without reopening that. Recommend: rule first; at most remove the fixed name and narrow the test.
- after / same function as: same function as RA-11, RA-12 (`Run.clean_up`)
- check: RAG(test_a_later_build_removes_stale_temporary_indexes), and RAG(test_rerun_keeps_a_leftover_tmp_index_until_verified), RAG(test_overlapping_failed_build_cannot_strip_the_first_publication)

### RA-06: an indexer exit 2 (bad input) is reported as exit 2
- wave: 4 (HELD: see the held table)
- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/scripts/build_index.py   where: `build()` lines 119-123 (every non-zero indexer exit becomes `return 1, 0`), and `main()` line 74-75 with `finish()` line 262 (a failed build always returns 1)
- tests: tests/test_rag.py :: Rebuild.test_indexer_bad_input_keeps_exit_2   (count: 1)
- now: `AssertionError: 1 != 2` (stderr holds "indexing failed (exit 2)").
- wanted: with `tools/rag-lite/rag-lite.json` set to `{not json`, stderr contains `indexing failed (exit 2)` and the exit code is 2. Docstring: "the indexer's exit 2 (bad input) is reported as exit 1, so a broken config looks like a plain failure".
- origin: the same on master (15a6e0f) — at the base `return 0 if rc == 0 else 1` (`git show 15a6e0f:new-new/project-forge/templates/rag-app/scripts/build_index.py`, last lines of main).
- effect: other (exit code)
- size: S (two places in one file: the code `build()` returns and the code `finish()` returns for a non-published state)
- constraints: Rebuild.test_failed_rebuild_keeps_old_index pins exit 1 for an invalid `redact.json`, although redact.py itself exits 2 for it (`redact: config unreadable`, exit 2, checked in the rendered project): only the indexer's 2 is carried. Rebuild.test_indexing_failure_keeps_the_outputs (non-zero, "indexing failed", "previous outputs are unchanged (verified)", out/ holds only corpus and rag.sqlite). RA-03 wants exit 1. The module docstring says "Exit codes: 0 published, 1 a build or publish step failed, 2 bad input".
- doubt: mild. Carrying 2 for the indexer's bad input while redact's bad input stays 1 makes the rule depend on which tool read the bad file. Worth a one-line ruling before the fix.
- after / same function as: same function as RA-01, RA-03, RA-04 (`build`); RA-08, RA-11 (`finish`)
- check: RAG(test_indexer_bad_input_keeps_exit_2), RAG(test_failed_rebuild_keeps_old_index)

### RA-07: an interrupt in main's two unguarded windows is reported before it is re-raised
- wave: 2
- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/scripts/build_index.py   where: `main()` lines 61-63 (after `mkdtemp`, before the `try` at line 64) and lines 72-78 (between the end of the build `try` and the publish `try`, i.e. the `rc != 0` test at line 74)
- tests: tests/test_rag.py :: Rebuild.test_interrupt_after_mkdtemp_is_reported, Rebuild.test_interrupt_between_build_and_publish_is_reported   (count: 2)
- now: both `AssertionError: Regex didn't match: 'unchanged \(verified\)|published \(verified\)|inconsistent:' not found in '' : the interrupt escaped with no report of the state`; the KeyboardInterrupt itself does escape.
- wanted: with a KeyboardInterrupt raised by `os.chmod` on the staging folder, or by the `!=` of build's return code, `main` still raises KeyboardInterrupt, and stderr matches `unchanged \(verified\)|published \(verified\)|inconsistent:` before it. Docstrings: "Wanted: the observed state is reported before the interrupt is re-raised."
- origin: introduced by fix/reliability (NEW_CODE by my check: the staging/publish code does not exist at 15a6e0f; the run record gives no class)
- effect: robustness
- size: M
- grouped because: both windows are the gaps in `main` between its guarded blocks; one change to how `main` covers those windows passes both.
- constraints: Rebuild.test_interrupt_in_an_unguarded_window_deletes_nothing (passing) pins what out/ holds afterwards: "after mkdtemp" → `{"corpus": "old", "index": "old", "stage": "[]"}` (the empty staging folder stays); "between build and publish" → `{"corpus": "old", "index": "old", "stage": "new", "tmp": "new"}`. So the report must NOT go through `finish`'s clean-up for a verified UNCHANGED state (finish deletes the staging folder and temporary index then). Rebuild.test_interrupt_during_publish_rolls_back and test_first_run_with_nothing_before keep their present behaviour (those windows are guarded today and clean up).
- after / same function as: same function as RA-04, RA-09, RA-10 (`main`)
- check: RAG(test_interrupt_after_mkdtemp_is_reported), RAG(test_interrupt_between_build_and_publish_is_reported), RAG(test_interrupt_in_an_unguarded_window_deletes_nothing)

### RA-08: an interrupt inside finish's own inspection is reported before it is re-raised
- wave: 2
- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/scripts/build_index.py   where: `finish()` line 248 (`s = run.inspect()` is outside any guard; a KeyboardInterrupt raised while it reads the index escapes before the report at line 256)
- tests: tests/test_rag.py :: Rebuild.test_interrupt_inside_the_build_failure_handler_is_reported, Rebuild.test_interrupt_inside_finish_inspection_is_reported   (count: 2)
- now: both `AssertionError: Regex didn't match: ... not found in '' : the interrupt escaped with no report of the state`.
- wanted: the second `_sha` read of `rag.sqlite` raises KeyboardInterrupt (that read is `finish`'s inspection: once after `build` raised PermissionError, once after a normal publish); `main` still raises KeyboardInterrupt, and stderr matches `unchanged \(verified\)|published \(verified\)|inconsistent:` first. Docstrings: "Wanted: the observed state is reported before the interrupt is re-raised."
- origin: introduced by fix/reliability (NEW_CODE by my check; no class in the run record)
- effect: robustness
- size: M — the inspection itself is what was interrupted, so what is reported (re-inspect, or report "inconsistent" with the index unknown) is a choice.
- grouped because: both interrupts land in the same statement, `finish`'s `run.inspect()`.
- constraints: Rebuild.test_interrupt_in_an_unguarded_window_deletes_nothing: "build-failure handler" → `{"corpus": "old", "index": "old", "stage": "[]"}`, "finish after publish" → `{"corpus": "new", "old": "old", "index": "new"}` — nothing may be deleted in these windows, so no clean-up after this report. A state that could not be read may never be reported as verified (test_unreadable_index_during_verification_is_never_verified, test_unreadable_corpus_in_the_final_check_is_unknown).
- after / same function as: same function as RA-06, RA-11 (`finish`)
- check: RAG(test_interrupt_inside_the_build_failure_handler_is_reported), RAG(test_interrupt_inside_finish_inspection_is_reported), RAG(test_interrupt_in_an_unguarded_window_deletes_nothing)

### RA-09: an out folder that cannot be made is a "build failed" message, exit 1
- wave: 4
- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/scripts/build_index.py   where: `main()` line 54 (`out.mkdir(parents=True, exist_ok=True)` unguarded)
- tests: tests/test_rag.py :: Rebuild.test_out_folder_that_cannot_be_made_is_a_message   (count: 1)
- now: `AssertionError: traceback instead of a message: PermissionError('injected: cannot make out/')`
- wanted: with `Path.mkdir` raising PermissionError for out/, `main` raises nothing, returns 1, and stderr contains `build failed`. Docstring: "Wanted: \"build failed: ...\", exit 1."
- origin: the same on master (15a6e0f) — the base's `corpus.mkdir(parents=True, exist_ok=True)` was unguarded too (read from `git show 15a6e0f:...build_index.py`, not run).
- effect: robustness
- size: S
- constraints: the exit is 1 (not 2) although nothing was built; the other early refusals in `main` return 2 with `build_index: ...` messages and must not change.
- after / same function as: same function as RA-04, RA-07, RA-10 (`main`)
- check: RAG(test_out_folder_that_cannot_be_made_is_a_message)

### RA-10: a staging folder that cannot be made is a "build failed" message, exit 1
- wave: 2
- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/scripts/build_index.py   where: `main()` line 61 (`tempfile.mkdtemp(dir=out, prefix=".corpus-")` unguarded)
- tests: tests/test_rag.py :: Rebuild.test_staging_folder_that_cannot_be_made_is_a_message   (count: 1)
- now: `AssertionError: traceback instead of a message: PermissionError('injected: no staging')`
- wanted: with `tempfile.mkdtemp` raising PermissionError, `main` raises nothing, returns 1, and stderr contains `build failed`. Docstring: "Wanted: \"build failed: ...\", exit 1."
- origin: introduced by fix/reliability (NEW_CODE by my check: no staging folder at 15a6e0f)
- effect: robustness
- size: S
- constraints: `run.stage` is None at that point; `Run._holds(None)` and `finish` must not be reached with a None stage unless they handle it.
- after / same function as: same function as RA-04, RA-07, RA-09 (`main`); RA-07 touches the next two lines, so do RA-10 before or with RA-07.
- check: RAG(test_staging_folder_that_cannot_be_made_is_a_message)

### RA-11: a clean-up error after a verified publish still exits 0, naming the leftover
- wave: 2
- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/scripts/build_index.py   where: `Run.clean_up` lines 197-198 (`self.tmp_index.unlink()` unguarded), reached from `finish` line 250
- tests: tests/test_rag.py :: Rebuild.test_cleanup_error_after_a_verified_publish_still_exits_0   (count: 1)
- now: `AssertionError: published, but PermissionError('injected: cannot remove tmp index') escaped`
- wanted: with the index "replace" done as a copy (the tmp file stays) and unlinking it raising PermissionError, the corpus is the new one, nothing is raised, the exit is 0, and stderr contains `.rag.sqlite.tmp`. Docstring: "Wanted: exit 0, with the leftover named."
- origin: introduced by fix/reliability (NEW_CODE by my check; no class in the run record)
- effect: robustness (traceback and exit 1 for a published state)
- size: S
- constraints: the success line `build_index: N document(s) redacted and indexed into ...` still goes to stdout; the leftover goes to stderr (the test reads stderr only). `finish` line 258 calls `clean_up` again for a verified state after a failure; the same guard must hold there.
- after / same function as: same function as RA-05, RA-12 (`Run.clean_up`), RA-06, RA-08 (`finish`)
- check: RAG(test_cleanup_error_after_a_verified_publish_still_exits_0)

### RA-12: a set-aside folder that clean-up could not remove is named
- wave: 2
- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/scripts/build_index.py   where: `Run.clean_up` lines 193-196 (`shutil.rmtree(..., ignore_errors=True)` reports nothing)
- tests: tests/test_rag.py :: Rebuild.test_cleanup_leftovers_are_named   (count: 1)
- now: `AssertionError: '.../out/.corpus-old-d312...' not found in 'build_index: 4 document(s) redacted and indexed into .../rag.sqlite\n' : the leftover folder is not named`
- wanted: with `shutil.rmtree` doing nothing, the exit is 0, the `.corpus-old-<id>` folder is still there, and its full path appears in stdout or stderr. Docstring: "Wanted: the leftover is named."
- origin: introduced by fix/reliability (NEW_CODE by my check; no class in the run record)
- effect: other (unreported leftover)
- size: S
- constraints: the path printed must be the resolved one the test compares (`self.out.resolve()` children). Exit stays 0.
- after / same function as: same function as RA-05, RA-11 (`Run.clean_up`). Do RA-11 and RA-12 together or in sequence; they edit the same five lines.
- check: RAG(test_cleanup_leftovers_are_named)

Not in this group: the three expected failures in `templates/rag-app/tests/test_serve_path.py`
(`StatedValueKnownLimits`, Task 10, NEW_CODE) belong to the Task 10 owner; they are not atomized here.

### RL-01: one folder named in two letter cases is one root, not a collision
- wave: 2
- module: rag-lite   source file: new-new/rag-lite/rag_lite.py   where: `build_index` lines 489-494 (`where = str(Path(root).resolve())` compared as strings; `resolve()` keeps the given case on a case-insensitive filesystem)
- tests: tests/test_rag_lite.py :: RootCollision.test_same_root_spelled_in_another_letter_case_is_not_a_collision   (count: 1)
- now: on macOS (APFS, case-insensitive), `ConfigError "two roots both contain glossary.csv"` (pin-report.md); on a case-sensitive filesystem the test calls `skipTest` (inside an expectedFailure that counts as a skip, not a failure).
- wanted: `build_index(<tmp>/case.sqlite, [docs, DOCS], cfg)` returns without raising when `DOCS` is the same folder as `docs`. Docstring: "one folder named as docs and as DOCS is the same root, as a symlink alias is (test above), and the index builds."
- origin: introduced by fix/reliability (REGRESSION) — pin-report.md row Task 4 F3; confirmed: the 15a6e0f copy (git archive) builds it (`files_indexed` 6).
- effect: refuses-valid
- size: S
- constraints: RootCollision.test_same_root_spelled_two_ways_is_not_a_collision (symlink alias), test_same_relative_name_in_two_roots_refused (two different folders still refused, message `two roots both contain a.md` naming both, and no index file created), test_collision_leaves_existing_index_unchanged; the class SourceReadErrors (the pre-pass and the indexing loop read one listing; a folder that cannot be examined is handled as rglob handles it).
- after / same function as: same function as RL-02, RL-03. Once RL-01 lands, `[docs, DOCS]` is a root listed twice, which RL-02 makes count once.
- check: CHK(new-new/rag-lite, test_same_root_spelled_in_another_letter_case_is_not_a_collision); also `demo.py --recipe rag-app` on both interpreters.

### RL-02: a root listed twice is indexed and counted once
- wave: 4
- module: rag-lite   source file: new-new/rag-lite/rag_lite.py   where: `build_index` lines 491-496 (a file whose `first_root[rel] == where` is appended to `listed` again, so the loop indexes it twice)
- tests: tests/test_rag_lite.py :: RootCollision.test_same_root_listed_twice_counts_each_file_once   (count: 1)
- now: `files_indexed` is twice the file count (3 files give 6, run on the 15a6e0f copy and the same at HEAD per the test).
- wanted: `build_index(..., [docs, docs], cfg)["files_indexed"]` equals the number of files under docs. Docstring: "the walk indexes every file twice and files_indexed reports double; the index itself is right (test above)."
- origin: the same on master (15a6e0f) — run: the base copy from `git archive 15a6e0f` prints `twice 6 3` (on a fresh index the base's `force` is true, so its second pass re-indexed too).
- effect: other (wrong statistics)
- size: S
- constraints: RootCollision.test_same_root_listed_twice_is_not_a_collision (not refused; each file once in the index), test_iterator_roots_do_not_prune_everything (roots given as an iterator), SourceReadErrors class.
- after / same function as: same function as RL-01, RL-03; after RL-01 if both are done (RL-01 decides what "the same root" means).
- check: CHK(new-new/rag-lite, test_same_root_listed_twice_counts_each_file_once)

### RL-03: a binary file does not collide with a text file of the same name
- wave: 2
- module: rag-lite   source file: new-new/rag-lite/rag_lite.py   where: `build_index` lines 489-496 (the pre-pass counts every listed file; the binary check `b"\x00" in data[:4096]` happens only in the indexing loop, lines 507-513)
- tests: tests/test_rag_lite.py :: RootCollision.test_binary_file_does_not_collide_with_a_text_file   (count: 1)
- now: `ConfigError` "two roots both contain a.md" (the test turns it into `self.fail("binary file counted as a collision: ...")`).
- wanted: roots `ra` (text `a.md`) and `rb` (binary `a.md`, bytes `\x00\x01binary`): no ConfigError, and `files_indexed == 1`. Docstring: "a binary and a text file with the same name in two roots are refused although only one is indexed."
- origin: introduced by fix/reliability (NEW_CODE by my check: the 15a6e0f copy has no pre-pass and indexes 1, run from `git archive 15a6e0f`; docstring "Open gap (report, 1c2804d)")
- effect: refuses-valid
- size: M — the pre-pass must know which files indexing will skip, without a second walk or read that can disagree with the first (the comment at lines 486-488 is the design it must keep).
- constraints: test_same_relative_name_in_two_roots_refused asserts the refusal comes before the index file is created (`assertFalse(idx.exists())`), so the check stays before `open_index`; two text files of one name stay refused; SourceReadErrors (a listed file that cannot be read stops the build; nothing skipped can overwrite).
- after / same function as: same function as RL-01, RL-02
- check: CHK(new-new/rag-lite, test_binary_file_does_not_collide_with_a_text_file)

### LC-01: an address split across two text blocks of one message is not sent on the anthropic adapter
- wave: 3
- module: llm-client   source file: new-new/llm-client/llm_client.py   where: `Client._wire_scan` lines 1085-1133 (each string of the body is checked on its own; only adapters that join blocks, such as Chat Completions, present the joined text)
- tests: tests/test_privacy_gaps.py :: OpenGaps.test_an_email_split_across_two_text_blocks_is_not_sent   (count: 1)
- now: `AssertionError: 'alice.synthetic@example.test' unexpectedly found in 'mail alice.synthetic@example.test' : the split address was sent to the provider`
- wanted: live anthropic Client under the fixture policy; a user message whose content is two text blocks `"mail alice.synthetic@exa"` + `"mple.test"`: either `client.call` raises `lc.ConfigError` (refused, what the docstring prefers), or the one body sent has no `alice.synthetic@example.test` in the joined text of its message's blocks. Docstring: "A user would want the call refused, as the other adapters refuse a split card."
- origin: the same on master (15a6e0f) — docstring "Identical at 15a6e0f"; progress.md:330.
- effect: fail-open (sends personal data to a provider)
- size: M
- constraints: test_llm_client.py: test_wire_scan_refuses_a_card_an_adapter_joins_back_together, test_wire_scan_passes_a_redacted_request, test_wire_scan_skips_the_configured_host, test_wire_scan_still_scans_the_request_part_of_the_url, test_wire_scan_refuses_a_value_it_cannot_scan, test_privacy_rewrites_every_text_block_before_user_pre_send, test_privacy_redacts_every_string_leaf_of_every_block. A refusal must happen before the transport is called ("nothing was sent").
- after / same function as: none
- check: CHK(new-new/llm-client, test_an_email_split_across_two_text_blocks_is_not_sent); `demo.py --recipe rag-app`.

### LC-02: a required package that fails to import leaves sys.path as it was
- wave: 4
- module: llm-client   source file: new-new/llm-client/llm_client.py   where: `_lib` lines 326-344 (the folder is inserted at line 333 and not removed in the `except` at 337)
- tests: tests/test_privacy_gaps.py :: OpenGaps.test_a_failed_import_of_a_required_package_leaves_sys_path_alone   (count: 1)
- now: `AssertionError: '/var/folders/.../tmphockpua6' unexpectedly found in [...]`
- wanted: `pricing` resolved to a folder whose `pricing/__init__.py` raises RuntimeError: `lc._lib("pricing")` raises `lc.ConfigError`, and that folder is not in `sys.path` afterwards. Docstring: "puts the lib's folder on sys.path before the import and leaves it there when the import fails".
- origin: the same on master (15a6e0f) — the base `_lib` (15a6e0f llm_client.py:323-331) inserts the folder the same way and does not remove it.
- effect: other (process state left behind)
- size: S
- constraints: a folder that was already on sys.path before the call stays; the half-built-module clean-up at lines 338-340 stays; a successful import still leaves the folder on sys.path (later submodule imports need it).
- after / same function as: same function as LC-03 (`_lib`)
- check: CHK(new-new/llm-client, test_a_failed_import_of_a_required_package_leaves_sys_path_alone)

### LC-03: pricing, spend and promptcache are the registry's modules, not whatever was imported first under that name
- wave: 4
- module: llm-client   source file: new-new/llm-client/llm_client.py   where: `_lib` line 335 (`importlib.import_module(name)` returns any `sys.modules[name]`)
- tests: tests/test_privacy_gaps.py :: OpenGaps.test_another_pricing_already_imported_does_not_override_the_registry   (count: 1)
- now: `AssertionError: unexpectedly identical: <module 'pricing' from 'another-kit/pricing/__init__.py'>`
- wanted: with a foreign module already at `sys.modules["pricing"]`, `lc._lib("pricing")` is not that module. Docstring: "a module of that name imported earlier from elsewhere is used instead of the registry's (round-4 concern 3). It is the behaviour at 15a6e0f".
- origin: the same on master (15a6e0f) — docstring; base `_lib` imports by bare name.
- effect: other (another kit's pricing could price this kit's calls)
- size: M — these are packages, not single files, so loading one by path under a private name needs its submodules handled; `_lib_file` (lines 351-390) is the single-file precedent.
- constraints: LC-02's test; test_llm_client.py pricing tests (test_cost_comes_from_pricing, test_ledger_cost_is_pricings_decimal_string, test_old_pricing_table_shape_is_exit_2_naming_the_new_key, test_no_pricing_key_builds_and_records_no_cost); `main` still reports an unknown or broken lib as exit 2.
- after / same function as: same function as LC-02 (`_lib`)
- check: CHK(new-new/llm-client, test_another_pricing_already_imported_does_not_override_the_registry); `demo.py --recipe rag-app`.

### LC-04: a pickled Client subclass keeps its __slots__ values
- wave: 2
- module: llm-client   source file: new-new/llm-client/llm_client.py   where: `Client.__getstate__` / `__setstate__` lines 572-584 (state is `dict(self.__dict__)` only)
- tests: tests/test_privacy_gaps.py :: ParkedAtTheRoundCap.test_a_subclass_with_slots_keeps_them_through_pickle   (count: 1)
- now: `AssertionError: '<dropped>' != 'tenant-a'`
- wanted: `SlottedClient({"mode": "mock"})` with `tenant = "tenant-a"` in a slot: after `pickle.loads(pickle.dumps(client))`, `tenant` is `"tenant-a"`. Docstring: "a value held in a subclass's `__slots__` is dropped without a word by a pickle round trip; default pickling at 15a6e0f kept it."
- origin: introduced by fix/reliability (REGRESSION by my check: 15a6e0f's Client has no `__getstate__`, so default pickling kept slots; the run record does not class it; adversary pass 4 F2, progress.md:383)
- effect: other (silent data loss on pickle)
- size: S
- constraints: the privacy decision is never pickled and is made again on unpickling (ruling progress.md:329; tests in tests/test_privacy_pickle.py, e.g. test_an_opt_out_gate_on_its_own_pickles; test_privacy_gate.py test_an_opt_out_client_pickles_after_another_is_built); ParkedAtTheRoundCap.test_pickled_state_with_an_unknown_mode_is_restored_as_given; `__copy__`/`__deepcopy__` (lines 586-600) share the decision.
- after / same function as: none
- check: CHK(new-new/llm-client, test_a_subclass_with_slots_keeps_them_through_pickle)

### LC-05: llmkit's loaded copy of llm_client and llm_client itself share one Gate class
- wave: 2
- module: llm-client   source file: new-new/llm-client/llm_client.py   where: `_lib_file` lines 351-390 (the cache `_FILE_LIBS` is a global of each loaded copy of llm_client.py, so a second copy executes the lib again under the same alias name)
- tests: tests/test_privacy_gaps.py :: ParkedAtTheRoundCap.test_two_loaded_copies_of_llm_client_share_one_gate_class   (count: 1)
- now: `AssertionError: Gate(approval_ref='D-1', policy=None, _redact=None) is not an instance of <class 'outbound_privacy_72e13ee38033925d.Gate'>`
- wanted: a second copy of llm_client.py loaded by path as `llmkit_llm_client` (what `llmkit._kit.llm_client()` does); `a = lc.Client(OPT_OUT).privacy`, `b = second.Client(OPT_OUT).privacy`: `isinstance(a, type(b))` and `a == b`. Docstring: "At 15a6e0f both were equal dicts."
- origin: introduced by fix/reliability (REGRESSION) — pin-report.md row Task 5 F1.
- effect: other (gates from the two copies are unequal and fail isinstance)
- size: M
- constraints: the round-4 ruling (progress.md:236, :288): the lib is shared as one module object, "cached by the resolved path of the client-resolved file and loaded by path", "never by bare name"; a changed file is executed again (key includes the content hash); a failed execution leaves nothing (lines 383-388). tests/test_privacy_gate.py (test_every_client_holds_the_same_gate_class, test_a_direct_import_of_the_same_file_is_the_same_gate_class, test_an_opt_out_client_pickles_after_another_is_built), test_reliability_recheck.py test_clients_built_at_once_share_one_gate_class.
- after / same function as: decide together with LC-06 (same question: one Gate class per file in the process).
- check: CHK(new-new/llm-client, test_two_loaded_copies_of_llm_client_share_one_gate_class); llmkit suite (it loads its own copy); `demo.py --recipe rag-app`.

### LC-06: a bare `import outbound_privacy` after a Client gives the Client's Gate class
- wave: 2 (HELD: see the held table)
- module: llm-client (test) / outbound-privacy (source)   source file: libs/outbound-privacy/outbound_privacy.py (my reading: the only code that runs on a later bare import; see doubt)   where: module level, lines 25-40 (each execution defines a new `Gate` class)
- tests: new-new/llm-client/tests/test_privacy_gaps.py :: OpenGaps.test_a_bare_import_after_a_client_is_the_clients_gate_class   (count: 1)
- now: `AssertionError: Gate(approval_ref='D-1', policy=None, _redact=None) is not an instance of <class 'outbound_privacy.Gate'>`
- wanted: with `outbound_privacy` not in sys.modules, build `lc.Client(OPT_OUT)`, then put the lib folder on sys.path and `import outbound_privacy`: `isinstance(client.privacy, outbound_privacy.Gate)`. Docstring: "Round-4 ruling (a) forbids taking or registering the lib by its bare name; importing before the first Client shares it."
- origin: introduced by fix/reliability (NEW_CODE) — pin-report.md row Task 5 F2.
- effect: other (isinstance false for a valid gate)
- size: L — llm_client cannot register the bare name (ruling (a)); the remaining design is class identity decided by the lib itself (by file and content), which touches every check on Gate.
- constraints: ruling (a) and progress.md:236/288 as in LC-05; outbound-privacy's own tests (test_source_sha256_is_this_files_content; pickling tests near test_outbound_privacy.py:340); llm-eval's AuditT710 / ParkedAtTheRoundCap tests that load the lib with runpy (test_a_client_gate_loaded_outside_sys_modules_still_wins_over_an_eval_opt_out).
- doubt: parked twice as "a fix would add behaviour, not remove a check" (progress.md:510, :532). The wanted behaviour is reachable only by a class-identity design in the lib; if a cross-file change is needed (lib plus `_lib_file`), mark it `cross-file`. Recommend deciding LC-05 and LC-06 as one ruling before either is fixed.
- after / same function as: none (but see LC-05)
- check: CHK(new-new/llm-client, test_a_bare_import_after_a_client_is_the_clients_gate_class); CHK(libs/outbound-privacy, ...) whole suite; llm-eval and llmkit suites; `demo.py --recipe rag-app`.

### OP-01: a policy whose llm rule is hmac is refused when the gate is loaded, naming the key
- wave: 4
- module: outbound-privacy   source file: libs/outbound-privacy/outbound_privacy.py   where: `load` lines 86-127 (the rules are tried on empty text only, line 123; hmac needs a key only when a value is redacted)
- tests: libs/outbound-privacy/tests/test_outbound_privacy.py :: Load.test_hmac_policy_without_a_key_is_refused_at_load   (count: 1)
- now: `AssertionError: PrivacyConfigError not raised`
- wanted: the fixture policy with `person_identifier` rules `{"llm": "hmac"}`: `load({"policy": <that file>, "approval_ref": "D-1"})` raises `op.PrivacyConfigError` and its message contains `key`. Docstring: "Wanted: refused when the gate is loaded, naming the missing key. Open: the Gate has no way to name a key yet."
- origin: the same on master (15a6e0f) — 15a6e0f llm_client.py:546 ran the same empty-text check, which the lib took over; the lib file itself is new (absent at 15a6e0f).
- effect: robustness (a later RedactError in place of a load-time refusal; llm-eval pins that nothing is written meanwhile)
- size: L — choice: refuse every hmac rule for destination llm (no key can be named today), or give the Gate a key setting.
- constraints: CONTRADICTS a passing test: new-new/llm-eval/tests/test_llm_eval.py :: GapsPinnedByRulings.test_retained_preview_under_an_hmac_policy_with_no_key_writes_nothing asserts `ev.preview_gate(cfg, Client())` "loads without complaint" (`assertIsNotNone`) and `run_eval` raises `RedactError`. Fixing OP-01 makes `preview_gate` raise ConfigError there, so that test must be rewritten in the same change (its docstring already points here). test_llm_eval.py :: GapsPinnedByRulings.test_hmac_token_for_a_value_straddling_n_is_from_the_whole_value builds its keyed gate from redact directly and is not affected. Load.test_unknown_key_refused and the other Load tests keep their messages.
- after / same function as: none in this file; cross-file for the one llm-eval test (test file only).
- check: CHK(libs/outbound-privacy, test_hmac_policy_without_a_key_is_refused_at_load); llm-eval suite (`-k test_retained_preview_under_an_hmac_policy_with_no_key_writes_nothing`); llm-client suite; llmkit suite; `demo.py --recipe rag-app`.

### OP-02: the lib resolves through its own copy of _kitpath
- wave: 2 (HELD: see the held table)
- module: outbound-privacy   source file: libs/outbound-privacy/outbound_privacy.py   where: lines 30-33 (`from _kitpath import resolve` by bare name)
- tests: libs/outbound-privacy/tests/test_outbound_privacy.py :: OpenGaps.test_the_lib_uses_its_own_copy_of_kitpath   (count: 1)
- now: `AssertionError: Tuples differ: ('another-kit', '_kitpath.py') != ('outbound-privacy', '_kitpath.py')`
- wanted: with another kit's `_kitpath` already in `sys.modules`, a fresh execution of outbound_privacy.py takes `resolve` from `libs/outbound-privacy/_kitpath.py`. Docstring: "It is the kit-wide bootstrap pattern, the copies are held identical by a drift check, and it only matters for `load` without a resolver; left for a kit-wide change."
- origin: introduced by fix/reliability (NEW_CODE by my check: the file is absent at 15a6e0f); the bare-name import itself is the kit-wide pattern used at 15a6e0f (e.g. 15a6e0f llm_client.py:70).
- effect: other
- size: S for this file; L if done kit-wide as the docstring asks.
- constraints: callers that pass `resolver` (llm-client does) are unaffected and must stay so; the drift check that keeps `_kitpath.py` copies identical.
- doubt: the test's own docstring says this belongs to a kit-wide change; fixing one lib makes it differ from every other module's bootstrap. Recommend leaving it to that change.
- after / same function as: none
- check: CHK(libs/outbound-privacy, test_the_lib_uses_its_own_copy_of_kitpath); llm-client suite.

### LK-01: statements "7" and 7 do not share one verdict
- wave: 1
- module: llmkit   source file: llmkit/provenance/judge.py   where: `build_parts` lines 61-75 (`texts = {s["id"]: s["text"] ...}` serializes `"7"` and `7` as one JSON key) and `judge_batch` lines 95-125 (`idmap` from the redacted keys)
- tests: llmkit/tests/test_provenance.py :: AuditRegressionTest.test_a_string_and_an_int_id_that_print_alike_do_not_replace_each_others_verdict   (count: 1)
- now: `AssertionError: 'supported' != 'unsupported'`
- wanted: items `{"id":"7", "Sales rose 60%." vs "Sales rose 5%."}`, `{"id":7, "Costs fell 10%." vs the same}`, `{"id":"8", ...}` judged with `fake_judge`: if `failures` is empty, `merge_runs([json.loads(json.dumps(out))])["7"]["verdict"]` is `"unsupported"`. Docstring: "either keep separate verdicts or are refused, so the merged run still says "7" is unsupported." My reading: the output is a JSON object keyed by id, so two ids that print alike cannot both survive `json.dumps`; only a refusal that lands in `failures` passes for the right reason. An order of `responses` that happens to put the string id last would pass for the wrong one.
- origin: introduced by fix/reliability (REGRESSION) — pin-report.md row Task 6 F1.
- effect: fail-open (certifies an unsupported statement as supported)
- size: M
- constraints: AuditRegressionTest.test_repeated_and_int_ids_are_accepted_again (audit row 20: repeated ids and an int id 7 alone are accepted, statements `{"a": "t2", "7": "t3"}`); test_an_ungated_runner_is_accepted_again (row 21); `judge_items` must not raise for this input (the test calls it outside assertRaises).
- after / same function as: none
- check: llmkit `-k test_a_string_and_an_int_id_that_print_alike_do_not_replace_each_others_verdict`, then the llmkit suite.

### LK-02: under a privacy policy, a system prompt given through extra_args is redacted
- wave: 3
- module: llmkit   source file: llmkit/runners.py   where: `claude_cli` lines 195-215 and `_claude_cli_raw` line 225 (`argv += list(extra_args)` as given; docstring line 200 "extra_args go on the command line as given and are not redacted")
- tests: llmkit/tests/test_runners.py :: ExtraArgsRedactionTest.test_a_system_prompt_given_through_extra_args_is_redacted_under_a_policy   (count: 1)
- now: `AssertionError: 'alice.synthetic@example.test' unexpectedly found in "([..., '--append-system-prompt', 'Account contact: alice.synthetic@example.test'], 'Account contact: [EMAIL]')"`
- wanted: `claude_cli(cwd=".", run=FakeRun(), privacy=GATED, extra_args=["--append-system-prompt", "Account contact: <SECRET>"])` then `runner("Account contact: <SECRET>")`: the SECRET appears in neither argv nor the stdin input. Docstring: "text passed as `--append-system-prompt` in extra_args goes through the gate like the prompt does".
- origin: the same on master (15a6e0f) — pin-report.md row Task 6 F2 SAME_AT_BASE.
- effect: fail-open (personal data on the command line, visible to other local users)
- size: L — choice: redact every extra_args entry under a policy, or only the values of flags that carry prompt text.
- constraints: test_runners.py :: test_allowed_extra_args_reach_argv_unchanged (UNDER a policy, `("--bare", "--verbose", "--max-turns", "3", "--fallback-model", "sonnet-4.5:x")` reach argv unchanged); test_extra_args_reach_argv_as_given (opt-out: audit ruling "extra_args is not an allowlist (the base took anything)"); test_session_persistence_opt_out_is_allowed; test_model_is_passed_through_as_at_the_base; the docstring sentence at line 200 changes.
- after / same function as: none
- check: llmkit `-k test_a_system_prompt_given_through_extra_args_is_redacted_under_a_policy`, then the suite.

### LK-03: no closure of a gated runner reaches the inner runner
- wave: 2 (HELD: see the held table)
- module: llmkit   source file: llmkit/runners.py   where: `gated` lines 165-192 (`call`, `send_parts` close over `runner`) and `_GatedRunner` lines 146-162
- tests: llmkit/tests/test_runners.py :: CoverageTest.test_no_route_from_a_gated_runner_reaches_the_inner_runner   (count: 1)
- now: `AssertionError: unexpectedly identical: <function recording.<locals>.inner ...>`
- wanted: walking `__closure__` cells from `runner._call` and `runner._send_parts`, no cell content is the inner runner. Docstring: "the inner runner stays reachable through private slots and function closures ... Python has no private memory."
- origin: introduced by fix/reliability (NEW_CODE by my check: `gated` is absent at 15a6e0f); parked at the round cap.
- effect: other (in-process bypass of the gate)
- size: L
- doubt: should not be fixed as stated. The walk only follows `__closure__` cells, so hiding the runner one level down (in a tuple or dict in a cell) passes the test without closing any route. In-process code is trusted elsewhere in the run record (progress.md:506, lane t8 CONFLICT row 5; llm-client's "trust boundary" pickle ruling). Recommend recording this as a documented limit and dropping the expected failure.
- after / same function as: same function as LK-04, LK-05 (`gated` / `_GatedRunner`)
- check: llmkit `-k test_no_route_from_a_gated_runner_reaches_the_inner_runner`, then the suite.

### LK-04: the gate cannot be swapped by writing the closure cell of `.redact`
- wave: 2 (HELD: see the held table)
- module: llmkit   source file: llmkit/runners.py   where: `gated` lines 177-192 (`redact` closes over `gate`; `call` and `send_parts` reach the gate only through `redact`)
- tests: llmkit/tests/test_runners.py :: CoverageTest.test_the_gate_cannot_be_swapped_through_the_public_redact_attribute   (count: 1)
- now: `AssertionError: 'alice.synthetic@example.test' unexpectedly found in 'alice.synthetic@example.test'`
- wanted: after setting every `runner.redact.__closure__` cell to an object whose `redact_text` returns its input (errors on assignment ignored), `runner(SECRET)` still sends no SECRET. Docstring: "_GatedRunner's docstring ("none holds the inner runner, the gate ...") is wrong on this point."
- origin: introduced by fix/reliability (NEW_CODE by my check); parked at the round cap.
- effect: other (in-process bypass of the gate)
- size: M
- doubt: as LK-03: closure cells are writable in CPython; the test can be passed by making the sending path not read the cell `.redact` exposes, but any other cell stays writable. If kept, fix the `_GatedRunner` docstring claim the test names in any case.
- after / same function as: same function as LK-03, LK-05
- check: llmkit `-k test_the_gate_cannot_be_swapped_through_the_public_redact_attribute`, then the suite.

### LK-05: `object.__setattr__` cannot replace a gated runner's `_call`
- wave: 2 (HELD: see the held table)
- module: llmkit   source file: llmkit/runners.py   where: `_GatedRunner.__init__` lines 151-154 and `__call__` line 157-158 (`self._call` is a plain attribute)
- tests: llmkit/tests/test_runners.py :: CoverageTest.test_a_slot_cannot_be_overwritten   (count: 1)
- now: `AssertionError: 'alice.synthetic@example.test' unexpectedly found in 'alice.synthetic@example.test'`
- wanted: after `object.__setattr__(runner, "_call", <ungated lambda>)` (AttributeError/TypeError ignored), `runner(SECRET)` sends no SECRET. Docstring: "replaces the gated call with an ungated one."
- origin: introduced by fix/reliability (NEW_CODE by my check); parked at the round cap.
- effect: other (in-process bypass of the gate)
- size: M
- doubt: as LK-03: `object.__setattr__` bypasses any `__setattr__` guard; passing the test means `__call__` must not read the attribute it writes, which moves the reference, not the route.
- after / same function as: same function as LK-03, LK-04
- check: llmkit `-k test_a_slot_cannot_be_overwritten`, then the suite.

### LE-01: a card cut short by an overlapping detection does not show its digits in the preview
- wave: 3
- module: llm-eval   source file: new-new/llm-eval/llm_eval.py   where: `retained` lines 362-383 (spans come from the whole text, where an email starting in the card's last group takes those digits, so the card is not a span; the second pass over the cut text redacts only what is left)
- tests: tests/test_llm_eval.py :: ParkedAtTheRoundCap.test_a_card_cut_short_by_an_overlapping_detection_is_not_exposed   (count: 1)
- now: `AssertionError: '4111' unexpectedly found in '<281 spaces>4111 1111 1111 [EMAIL]'`
- wanted: gate from `ParkedAtTheRoundCap.POLICY`; `ev.retained(gate, " " * 281 + "4111 1111 1111 1111-abc@example.test", 300)` contains neither `4111` nor `1111`. (For that text `gate.redact_text(text[:300])` is `<281 spaces>[CARD]`, so the cut text alone detects the card.)
- origin: the same on master (15a6e0f), by my reading: at 15a6e0f the preview was `out.text[:300]` unredacted (15a6e0f llm_eval.py:544), so the digits showed there too. Found at e835b3c (F2) on branch code; not classed against the base in the run record.
- effect: fail-open (leaks card digits into a retained file)
- size: M
- constraints: retained's docstring promises ("No character at original position n or later appears"; a span starting before n is replaced whole); TwoPassRedactionTests.test_preview_cut_inside_a_hyphenated_card_is_redacted_after_the_cut; GapsPinnedByRulings.test_hmac_token_for_a_value_straddling_n_is_from_the_whole_value (a straddling span's replacement is the whole value's token, never a fragment's); GapsPinnedByRulings.test_a_kept_span_straddling_n_is_cut_at_n; ScorerDetailLeakTests (output kept out of every file).
- after / same function as: same function as LE-02 (`retained`). One change may pass both (same mechanism); do them in sequence and keep them separate if not.
- check: CHK(new-new/llm-eval, test_a_card_cut_short_by_an_overlapping_detection_is_not_exposed); `demo.py --recipe rag-app`.

### LE-02: an IBAN cut by an overlapping phone detection is redacted whole in the preview
- wave: 3
- module: llm-eval   source file: new-new/llm-eval/llm_eval.py   where: `retained` lines 362-383 (the whole-text spans contain only `(281, 295, '[PHONE]')` inside the IBAN; the gate's own whole-text redaction also gives `IBAN: ES91 2100 [PHONE] 1332`)
- tests: tests/test_llm_eval.py :: ParkedAtTheRoundCap.test_an_iban_cut_by_an_overlapping_phone_detection_is_redacted_whole   (count: 1)
- now: `AssertionError: '...unchanged.\n\nIBAN: ES91 2100 [PHONE] 1332' != '...unchanged.\n\nIBAN: [IBAN]'`
- wanted: the 312-character reply ending `IBAN: ES91 2100 0418 4502 0005 1332 EUR 1250.00`, gate from `preview_gate` with `libs/outbound-privacy/tests/fixtures/policy.json`: `ev.retained(gate, reply, 300) == gate.redact_text(reply[:300])`, which ends `IBAN: [IBAN]`.
- origin: the same on master (15a6e0f) — pin-report.md row Task 7 F2 SAME_AT_BASE (and the base preview was unredacted).
- effect: fail-open (leaks IBAN digits)
- size: M
- constraints: as LE-01. The exact equality with `redact_text(reply[:300])` holds here because no span straddles 300; the hmac straddling test still wants the whole value's token where one does.
- after / same function as: same function as LE-01
- check: CHK(new-new/llm-eval, test_an_iban_cut_by_an_overlapping_phone_detection_is_redacted_whole)

### LE-03: a hand-built Gate with a blank approval reference does not turn retention on
- wave: 1
- module: llm-eval   source file: new-new/llm-eval/llm_eval.py   where: `preview_gate` lines 948-963 (a client's `privacy` is used as given, lines 956-958, without checking its `approval_ref`)
- tests: tests/test_llm_eval.py :: ParkedAtTheRoundCap.test_a_gate_with_a_blank_approval_ref_is_not_a_privacy_decision   (count: 1)
- now: `AssertionError: ConfigError not raised`
- wanted: a client whose `privacy` is `outbound_privacy.Gate(approval_ref=" ", policy=None, _redact=None)`: `ev.preview_gate({"retain_output_preview": True}, client)` raises `ev.ConfigError`. Docstring: "Gate's constructor accepts a blank approval_ref that `load` refuses ... such a hand-built opt-out turns retention on with no decision."
- origin: introduced by fix/reliability (NEW_CODE by my check: no preview gate at 15a6e0f); found at e835b3c F3.
- effect: fail-open (keeps unredacted previews with no recorded decision)
- size: S
- constraints: ParkedAtTheRoundCap.test_a_client_gate_loaded_outside_sys_modules_still_wins_over_an_eval_opt_out (a gate from a runpy-loaded copy is used as given; audit t7-10), so the check reads `approval_ref` and must not depend on the Gate class; `load`'s own message for a blank ref ("privacy.approval_ref must name the decision ...") is the wording to match. The fix belongs here, not in Gate's constructor: the test builds the Gate before calling `preview_gate`, so a constructor that raises would error the test instead.
- after / same function as: none
- check: CHK(new-new/llm-eval, test_a_gate_with_a_blank_approval_ref_is_not_a_privacy_decision)

### DQ-01: an "unclassified here" row for `sales..orders_view` does not clear the column on `sales.orders_view`
- wave: 3
- module: dq-assert   source file: new-new/dq-assert/dq_assert.py   where: `_name_parts` lines 368-371 with `_NAME_PART` line 359 (the regex has no match for an empty part, so `sales..orders_view` and `sales.orders_view` both give `['sales', 'orders_view']`)
- tests: tests/test_dq_assert.py :: AmbiguousSampleTests.test_an_empty_schema_component_does_not_clear_a_column_for_another_object   (count: 1)
- now: `AssertionError: Regex didn't match: '^sha256:[0-9a-f]{16}$' not found in 'alice.synthetic@example.test'`
- wanted: check table `sales.orders_view`; rows `("customers", "email", ["person_identifier"])` and `("sales..orders_view", "email", [])`: the sample's `email` matches `^sha256:[0-9a-f]{16}$`. Docstring: "an "unclassified here" row for `sales..orders_view` (an empty schema part) is not the object `sales.orders_view`".
- origin: the same on master (15a6e0f) — pin-report.md row Task 7 F1 SAME_AT_BASE.
- effect: fail-open (shows a classified value raw)
- size: S
- constraints: AmbiguousSampleTests: test_quoted_dot_spellings_of_one_object_clear_each_other (`"a.b"`, `[a.b]`, `` `a.b` `` one object), test_a_quoted_dot_schema_is_not_the_same_object_as_its_parts, test_clearance_for_another_schemas_object_is_not_clearance, test_sample_shown_when_explicitly_unclassified_here, the fold test above them (`S.Orders_View` cleared by `s.orders_view`).
- after / same function as: none (DQ-02 is in the caller, `_classified_here_or_unknown`)
- check: CHK(new-new/dq-assert, test_an_empty_schema_component_does_not_clear_a_column_for_another_object)

### DQ-02: a whole name quoted two ways clears its own unclassified column
- wave: 2
- module: dq-assert   source file: new-new/dq-assert/dq_assert.py   where: `_classified_here_or_unknown` lines 382-395 (`here = classes.rows_for(column, obj)` uses column-classify's `object_key`, which splits on the dot inside quotes: `'"orders.2026"'` → `'2026"'`, `'[orders.2026]'` → `'2026]'`, so the clearing row is never in `here`)
- tests: tests/test_dq_assert.py :: AmbiguousSampleTests.test_a_whole_name_quoted_two_ways_clears_its_own_unclassified_column   (count: 1)
- now: `AssertionError: 'sha256:d5583d4a0374a713' != 'alice.synthetic@example.test'`
- wanted: check table `"orders.2026"`; rows `("customers", "email", ["person_identifier"])` and `("[orders.2026]", "email", [])`: the sample's `email` is `alice.synthetic@example.test`. Docstring: "a check on `"orders.2026"` and an "unclassified here" row for `[orders.2026]` name one object ... so the value shows".
- origin: introduced by fix/reliability (REGRESSION) — pin-report.md row Task 7 F3.
- effect: other (over-hides a value the classification lets show)
- size: S — keep it in dq_assert.py (search the column's rows with `_same_object`); changing column-classify's `object_key` would be a second module (`new stuff/column-classify`) and change `rows_for` for every caller.
- constraints: as DQ-01; test_sample_hidden_when_classified_on_other_object and test_sample_hidden_when_check_has_no_table; the fail-closed ruling in the docstring above it (a bare name is not cleared by a qualified row).
- after / same function as: none (calls DQ-01's `_name_parts` through `_same_object`; independent, but run DQ-01's test after DQ-02 and vice versa)
- check: CHK(new-new/dq-assert, test_a_whole_name_quoted_two_ways_clears_its_own_unclassified_column)

### WR-01: a python target whose import raises SystemExit does not escape the run
- wave: 3
- module: workflow-runner   source file: new-new/workflow-runner/workflow_runner.py   where: `Runner.run_step` lines 763-775 (`except Exception` does not catch SystemExit raised by `load_target` → `importlib.import_module`, lines 558-563, called from `dispatch` line 841)
- tests: tests/test_workflow_runner.py :: TestCoverageGaps.test_target_import_raising_system_exit_does_not_escape_open_gap   (count: 1)
- now: `AssertionError: SystemExit(0) is not None` — `start` raises SystemExit(0), so the CLI can exit 0.
- wanted: a module that runs `raise SystemExit(0)` at import, as the target of a python step with `idempotency_key` and `"dedupes": true`: `runner.start(run_id="r1")` raises nothing. Docstring: "escapes run_step (it catches Exception only), so the CLI can exit with that code, even 0."
- origin: the same on master (15a6e0f) — docstring "the same at 15a6e0f".
- effect: fail-open (a run whose step never ran can end the process with exit 0)
- size: S
- constraints: TestCoverageGaps.test_target_import_lets_keyboard_interrupt_through (KeyboardInterrupt still propagates). The test does not pin the step's resulting status; with `dedupes: true` today's rule retries then fails, and the effect row must not be left `started` for a step that never ran.
- after / same function as: same function as WR-05, WR-06, WR-07, WR-08 (`run_step` except branch) and WR-05/06/07 touch `dispatch`
- check: CHK(new-new/workflow-runner, test_target_import_raising_system_exit_does_not_escape_open_gap)

### WR-02: a python step's own non-null idempotency_key argument reaches the target as written
- wave: 1
- module: workflow-runner   source file: new-new/workflow-runner/workflow_runner.py   where: `Runner.dispatch` lines 840-845 (`if key and declares_keyword(fn, "idempotency_key"): kwargs["idempotency_key"] = key` overwrites the step's own argument)
- tests: tests/test_workflow_runner.py :: TestCoverageGaps.test_python_step_own_idempotency_key_argument_is_passed_as_written_open_gap   (count: 1)
- now: `AssertionError: {'241fe693...': '42', '<another hash>': '42'} != {'order-42': '42'}`
- wanted: a write python step (no step-level idempotency_key) whose target `charge(order, ledger, idempotency_key)` declares the key and whose args include `"idempotency_key": "order-{{params.order}}"`; runs r1 and r2 with `order=42` both succeed and the ledger is exactly `{"order-42": "42"}`. Docstring: "a step whose args hold a non-null idempotency_key should hand the target that value, not the runner's hash".
- origin: introduced by fix/reliability (REGRESSION) — pin-report.md row Task 8 F2 ("the step's own key argument is overwritten"); pass-1 F1; its first fix was reverted at d844713 (progress.md:487 "FIX_REGRESSION — the fix pass's F1 change let a null key in a step's args switch deduplication off. Reverted, not patched").
- effect: fail-open (a destination that deduplicates on the author's key is charged twice)
- size: S
- constraints: the reverted change was `if key and declares and "idempotency_key" not in kwargs:` (git show d844713 -- new-new/workflow-runner/workflow_runner.py): it let `{"idempotency_key": null}` in args win, so the target got None and deduplication was off. The next attempt must not bring that back: TestCoverageGaps.test_null_idempotency_key_in_args_does_not_switch_dedupes_off (with `"dedupes": true`, args `{"idempotency_key": null}`, the target gets the runner's key on both attempts) must keep passing. Whether an empty string counts as absent is not pinned; the cmd branch's rule (lines 815-816: the step's own `WORKFLOW_IDEMPOTENCY_KEY` wins unless it is None or "") is the existing precedent — my reading, rule it. Also keep: test_key_goes_to_the_decorator_that_declares_it, test_var_kwargs_is_not_a_declaration_of_the_key, test_python_retry_calls_a_replacement_target_as_loaded, test_dedupes_target_without_the_key_is_called, test_cached_step_with_partial_target_gets_the_key_it_declares. Rulings: progress.md:249 (the key rule), :497 (stays parked in the audit round; a second fix not allowed in that round); :490 (user, 2026-12-29: known defects fixed before Phase 3) is what reopens it.
- after / same function as: same function as WR-03 (`declares_keyword` call site), WR-06 (`dispatch` python branch)
- check: CHK(new-new/workflow-runner, test_python_step_own_idempotency_key_argument_is_passed_as_written_open_gap) and `-k test_null_idempotency_key_in_args_does_not_switch_dedupes_off`

### WR-03: the key reaches a target behind a functools.wraps decorator
- wave: 4 (HELD: see the held table)
- module: workflow-runner   source file: new-new/workflow-runner/workflow_runner.py   where: `declares_keyword` lines 119-129 (`inspect.signature(fn, follow_wrapped=False)`; a bare `**kwargs` is not a declaration)
- tests: tests/test_workflow_runner.py :: TestCoverageGaps.test_key_reaches_target_behind_functools_wraps_decorator   (count: 1)
- now: `AssertionError: 'None' != "'899f4d88...'"` — the wrapper `(*args, **kwargs)` gets no key.
- wanted: target `wsend(path, idempotency_key=None)` under a `functools.wraps` decorator whose wrapper is `(*args, **kwargs)`; write step with `idempotency_key: "k1"`, `"dedupes": true`: the run succeeds and the file holds `repr(<the step's idem_key>)`. Docstring: "the task text says the key goes to a python step "only when the target function accepts it (checked with inspect.signature)"".
- origin: the same on master (15a6e0f) — pin-report.md row Task 8 F1 SAME_AT_BASE.
- effect: other (no key reaches a target that declares one; retries are not deduplicated)
- size: M
- constraints: the ruling at progress.md:249: "the key is passed only when the called callable itself declares idempotency_key (follow_wrapped=False; **kwargs is not a declaration)", restated in the module docstring lines 36-38 and the `declares_keyword` docstring; passing tests test_var_kwargs_is_not_a_declaration_of_the_key and test_key_goes_to_the_decorator_that_declares_it pin that rule. The test's docstring is stale: "dedupes": true is no longer refused (the preflight was removed in audit d844713, row 3).
- doubt: the wanted behaviour reverses a ruling (progress.md:249), which chose not to follow `__wrapped__` because a decorator may be the one that takes the key and `**kwargs` may forward it somewhere that rejects it. Needs a new ruling before any fix; recommend not fixing as written.
- after / same function as: WR-04 edits the same function (`declares_keyword`)
- check: CHK(new-new/workflow-runner, test_key_reaches_target_behind_functools_wraps_decorator), `-k test_var_kwargs_is_not_a_declaration_of_the_key`, `-k test_key_goes_to_the_decorator_that_declares_it`

### WR-04: on Python 3.14 a target with a TYPE_CHECKING-only annotation still runs
- wave: 2
- module: workflow-runner   source file: new-new/workflow-runner/workflow_runner.py   where: `declares_keyword` lines 125-128 (`inspect.signature` evaluates the lazy annotation and raises NameError; only TypeError and ValueError are caught, so the step goes to needs_review)
- tests: tests/test_workflow_runner.py :: TestCoverageGaps.test_a_target_with_a_type_checking_only_annotation_still_runs   (count: 1)
- now (3.14): `AssertionError: 'needs_review' != 'succeeded'`. On 3.9 the test is skipped (`skipUnless(sys.version_info >= (3, 14))`; suite count shows skip=1, xf=7 on 3.9.6).
- wanted: target `publish(payload: Mapping[str, str])` with `Mapping` imported only under `typing.TYPE_CHECKING`; step args `{"payload": {"id": "42"}}`: the run succeeds and the step's output is `"42"`.
- origin: introduced by fix/reliability (REGRESSION) — progress.md:598 correction ("exit 0 at 15a6e0f, so it is a REGRESSION"); classes.txt says UNPROVED (broken proof under the classifier).
- effect: refuses-valid
- size: S
- constraints: a target that DOES declare `idempotency_key` and also has an unresolvable annotation must still get the key (a fix that maps NameError to "does not declare" would silently drop it for a dedupes target); test_cached_step_with_unsignaturable_builtin_gets_no_key (TypeError/ValueError → no key) stays. Must behave on 3.9, where such annotations raise at `def` time in the target module.
- after / same function as: same function as WR-03 (`declares_keyword`)
- check: CHK(new-new/workflow-runner, test_a_target_with_a_type_checking_only_annotation_still_runs) on python3 (3.14); on /usr/bin/python3 only the suite (the test skips).

### WR-05: a write step whose target module is missing fails without review
- wave: 2
- module: workflow-runner   source file: new-new/workflow-runner/workflow_runner.py   where: `Runner.run_step` lines 763-770 (every non-NotApplied exception of a cached non-read step without `dedupes: true` goes to needs_review) with `dispatch` line 841 / `load_target` line 563 (the ImportError)
- tests: tests/test_workflow_runner.py :: TestCoverageGaps.test_write_step_with_missing_module_fails_without_review   (count: 1)
- now: `AssertionError: 'needs_review' != 'failed'`
- wanted: write python step with target `<mod>_absent:send`: `start` returns `"failed"`. Docstring: "an ImportError means the step never ran, yet a write step goes to needs_review because every non-NotApplied exception is treated as ambiguous."
- origin: introduced by fix/reliability (unclassed; by my check the 15a6e0f `run_step` sent every exception to retry-then-failed, lines 690-695 of the base file; the branch's ambiguous-failure rule sends it to review). Counted under REGRESSION below.
- effect: other (a step known not to have run waits for a person and `--force`)
- size: S
- constraints: the ambiguous-failure rule for anything that may have acted (TestCoverageGaps and earlier classes: test_python_retry_calls_a_replacement_target_as_loaded, test_dedupes_python_target_without_the_key_keeps_the_retry, test_write_cmd_with_invalid_utf8_stderr_at_exit_0_needs_review); an ImportError raised INSIDE a target that already acted is not "never ran", so the distinction is where the import fails (loading the target vs calling it). The effect row must not stay `started` for a step that failed this way (run_step lines 785-786 delete it on a plain failure). Docstring lines 16-31 state the rule; adjust its wording if the classification changes.
- after / same function as: same function as WR-01, WR-06, WR-07, WR-08 (`run_step`)
- check: CHK(new-new/workflow-runner, test_write_step_with_missing_module_fails_without_review)

### WR-06: a write step whose arguments the target does not accept fails without review
- wave: 2
- module: workflow-runner   source file: new-new/workflow-runner/workflow_runner.py   where: `dispatch` lines 840-845 (`fn(**kwargs)` raises TypeError while binding, before the body runs) and the `run_step` classification as in WR-05
- tests: tests/test_workflow_runner.py :: TestCoverageGaps.test_write_step_with_bad_arguments_fails_without_review   (count: 1)
- now: `AssertionError: 'needs_review' != 'failed'`
- wanted: write python step, target `<mod>:bump`, args `{"nope": 1}`: `start` returns `"failed"`. Docstring: "arguments the target does not accept fail before it runs, yet a write step goes to needs_review."
- origin: introduced by fix/reliability (unclassed; base failed the step, as WR-05)
- effect: other
- size: M — a binding TypeError must be told apart from a TypeError raised inside a target that already acted (bind before calling, rather than reading the exception).
- constraints: as WR-05; WR-04's constraint on signatures that cannot be read (a target whose signature cannot be inspected is called as today); positional-only and **kwargs targets (test_var_kwargs_is_not_a_declaration_of_the_key, test_python_list_args_are_not_coerced_into_kwargs).
- after / same function as: same function as WR-02 (`dispatch` python branch), WR-05, WR-07 (`run_step`)
- check: CHK(new-new/workflow-runner, test_write_step_with_bad_arguments_fails_without_review)

### WR-07: a write cmd step whose binary does not exist fails without review
- wave: 2
- module: workflow-runner   source file: new-new/workflow-runner/workflow_runner.py   where: `dispatch` cmd branch lines 818-821 (`subprocess.run` raises FileNotFoundError before any process starts) and the `run_step` classification as in WR-05
- tests: tests/test_workflow_runner.py :: TestCoverageGaps.test_write_cmd_with_missing_binary_fails_without_review   (count: 1)
- now: `AssertionError: 'needs_review' != 'failed'`
- wanted: write cmd step with `argv: [<tmp>/no-such-binary]`: `start` returns `"failed"`. Docstring: "a binary that does not exist never ran, yet a write cmd step goes to needs_review."
- origin: introduced by fix/reliability (unclassed; base failed the step, as WR-05)
- effect: other
- size: S
- constraints: as WR-05; signal-kill and timeout rules stay (test_signal_killed_cached_read_step_is_retried, test_signal_killed_dedupes_write_cmd_is_retried, StepTimeout → needs_review).
- after / same function as: same function as WR-05, WR-06 (`run_step`)
- check: CHK(new-new/workflow-runner, test_write_cmd_with_missing_binary_fails_without_review)

### WR-08: an exception message holding a lone surrogate still records needs_review
- wave: 4
- module: workflow-runner   source file: new-new/workflow-runner/workflow_runner.py   where: `State.set_step` lines 465-469 (SQLite refuses the `error` text with UnicodeEncodeError), reached from `run_step` lines 767-768
- tests: tests/test_workflow_runner.py :: TestCoverageGaps.test_exception_with_undecodable_text_still_records_needs_review   (count: 1)
- now: `AssertionError: Tuples differ: ('raised UnicodeEncodeError', 'running', 'running', ['started'], 'x') != ('needs_review', 'needs_review', 'needs_review', ['started'], 'x')`
- wanted: a write python step (`idempotency_key: "order42"`, `retry.max: 1`) whose target appends `x` and raises `RuntimeError` with a lone surrogate: `start` returns `"needs_review"`, run status `needs_review`, step status `needs_review`, effects `["started"]`, the log file `"x"` (one attempt, no retry).
- origin: unknown — adversary eed54e7 F3, parked (progress.md:351-352); probably the same at 15a6e0f, where the same text reached `fail()` → `set_step` (not run).
- effect: robustness (run left `running`, a traceback)
- size: S
- constraints: the stored message keeps the review text (`review_message`) and the exception's type; no other column of `steps` changes meaning; the same guard covers `fail()` (line 788-790), which also stores exception text.
- after / same function as: same function as WR-01, WR-05..07 (`run_step` except branch) only through the call; the edit itself is in `State.set_step` (or the message built in `run_step`).
- check: CHK(new-new/workflow-runner, test_exception_with_undecodable_text_still_records_needs_review)

### MC-01: a mask-clone run that refuses, or only previews, leaves no new target database file
- wave: 4
- module: mask-clone   source file: new-new/mask-clone/mask_clone.py   where: `cmd_run` lines 471-532: `open_stores(args)` at line 483 (→ `DbStore.__init__` line 330, `self.mod.connect(dsn)`, which creates the SQLite file) runs before the tenant refusal (lines 486-492), the plan-not-in-source refusal (494-499) and the preview return (526-527)
- tests: no pinning test: the atom starts by writing one (tests/test_mask_clone.py, class SqliteTests, which has `sqlite_source`; as an expected failure first, per the kit's rule for gaps).
- now (reproduced at HEAD with the SqliteTests fixtures, from the session scratchpad): preview `run --source-db src.sqlite --target-db tgt.sqlite` → exit 0 and `tgt.sqlite` exists, 0 bytes; a tenant refusal (`orders` without `tenant_id`, `--tenant-filter T-A --apply`) → exit 1, "REFUSED  orders: no tenant_id column and not in reference_tables ...", and `tgt.sqlite` exists, 0 bytes. A refusal raised before `open_stores` (`require_tenant_filter` without `--tenant-filter`, exit 2) leaves no file.
- wanted (my statement of the bullet): when `run` exits non-zero, or exits 0 without `--apply`, a `--target-db` path that did not exist before the run does not exist after it; a target that existed before is left as it was. The CSV path already behaves so (test_preview_writes_nothing asserts the target folder does not exist).
- origin: the same on master (15a6e0f) — `git diff 15a6e0f HEAD -- new-new/mask-clone` is empty.
- effect: other (an empty file left at the target path; a later `verify` reads it as an empty target)
- size: S
- constraints: test_sqlite_run_and_verify and the keep-rule SQLite test (apply still writes and its manifest goes beside the target); CSV tests at test_mask_clone.py:236, 255, 316, 322, 359, 382, 437 (target folder not created); an existing target database must never be deleted by a refusal. Out of the bullet's scope but the same mechanism: `cmd_verify` also opens the target with `open_stores` and would create a missing one; note it, do not fold it in.
- after / same function as: none
- check: CHK(new-new/mask-clone, <the new test's name>), then the suite.

### PR-01: a stale lock entry is not reported as "file sha X differs from lock X" when the shas are equal
- wave: 4 (HELD: see the held table)
- module: prompt-registry   source file: new-new/prompt-registry/prompt_registry.py   where: `Registry.verify` lines 338-339 (the lock-stale message; line 339 is the line the README cites, at f43e2ee and at HEAD), fed by `_stale` lines 268-290 (an entry is stale when version_lock reports CHANGED_IN_PLACE, or REMOVED plus ADDED for one id, which happens when only the lock's `version` differs)
- tests: no pinning test: the atom starts by writing one (tests/test_prompt_registry.py, class LockThroughVersionLock, as an expected failure first).
- now (reproduced at HEAD from the session scratchpad with the LockThroughVersionLock fixtures): set `prompts["golden-alpha"]["version"]` in the lock to `"0.9.0"` and nothing else; `verify()` gives `golden-alpha: file sha 0e7b3c45c93b differs from lock 0e7b3c45c93b`: two equal shas called different.
- wanted (my reading of "misleading"; the README gives only the line): when the file's sha equals the lock's, the message names what does differ (the locked version against the file's version, or that version_lock reported a change) and does not say the shas differ.
- origin: the same on master (15a6e0f) — `git diff 15a6e0f HEAD -- new-new/prompt-registry` is empty.
- effect: robustness (a misleading message)
- size: S
- constraints: test_edit_in_place_is_lock_stale (`startswith("golden-alpha: file sha")`), test_version_bump_with_edit_is_lock_stale_not_missing (`"golden-alpha: file sha"` and `"differs from lock"` when the sha did change), test_uses_version_lock (a faked CHANGED_IN_PLACE with equal real shas must still give a message that `startswith("golden-alpha: file sha")`: either keep that prefix for the equal-sha case or change that assertion in the same atom and say so).
- doubt: the README says only "a misleading error message (`prompt_registry.py:339`)". The equal-sha message above is the misleading output I could produce from that line; confirm with whoever wrote the bullet before fixing.
- after / same function as: none
- check: CHK(new-new/prompt-registry, <the new test's name>), then the suite.


## Group C: agent-loop, llm-audit, llm-eval cost, serving path, CI tooling, guard-bash

### AL-S-01: cached reads and cache writes count toward max_tokens
- wave: 4
- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `_billed_tokens` (153-156), and its docstring, which says cached tokens are not counted
- tests: new-new/agent-loop/tests/test_agent_loop.py :: LoopTests.test_cached_tokens_count_toward_max_tokens, LoopTests.test_openai_fixture_cached_tokens_stop_the_run   (count: 2)
- now: only `input_tokens + output_tokens` count. With usage `{input 50, output 70, cache_read 30, cache_write 20}` and `max_tokens` 150, the run gives `('completed', 'model finished', [{'x': '1'}])`: the tool runs. On the openai fixture the result is `('completed', 'model finished', [{'key': 'a1'}], [150, 30], ['allow'])`.
- wanted: `cache_read` and `cache_write` count toward max_tokens. (1) The 170 tokens give `("budget_exhausted", "max_tokens 150 exceeded by step 1 (170 used)", [])`, and the tool does not run. (2) `usage={"cache_read": 60}` with `max_tokens` 100 and a request `max_tokens` of 80 gives request caps `[80, 40]`. (3) `usage={"cache_write": 100}` with `max_tokens` 100 makes one request only, and the status is `budget_exhausted`. On the openai fixture: `("budget_exhausted", "max_tokens 150 exceeded by step 1 (170 used)", [], [150], ["budget_stopped"])`. Docstring: "max_tokens counts input and output tokens only, so cached reads and writes do not stop a run. Wanted: they count."
- origin: the same on master (15a6e0f). Docstring: "the same at 15a6e0f (audit d844713, fix round 1 ruling)". `git show 15a6e0f:new-new/agent-loop/agent_loop.py` `over()` compares `usage["input_tokens"] + usage["output_tokens"]`.
- effect: other: max_tokens is not enforced (a tool call runs that the budget should have stopped)
- size: S
- constraints: the report's `usage` keys stay the four in `USAGE_KEYS`. Pinned by `test_usage_counts_are_read_with_int_as_at_the_base`, which asserts the exact dict `{"input_tokens": 6, "output_tokens": 1, "cache_read": 1, "cache_write": 0}`. `test_unknown_usage_fields_are_ignored_as_before` (`cache_creation_input_tokens`, `service_tier`) must still complete. Verified: replacing `_billed_tokens` with the sum of the four counts turns exactly these two tests into unexpected successes, with no other change in the suite. Not the money rule (tokens, not cost).
- after / same function as: none. AL-S-02 is the same function and comes after this one.
- check: `cd new-new/agent-loop && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests -k test_cached_tokens_count_toward_max_tokens -k test_openai_fixture_cached_tokens_stop_the_run && $py -B -m unittest discover -s tests; done`

### AL-S-02: a 1-hour cache write counts toward max_tokens, and counts once
- wave: 4
- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `USAGE_KEYS` / `_read_usage` (148-199) and `_billed_tokens` (153-156). The comment at 148-149 says `cache_write_1h` is ignored.
- tests: test_agent_loop.py :: LoopTests.test_one_hour_cache_writes_count_toward_max_tokens   (count: 1)
- now: `cache_write_1h` is never read. An llm-client anthropic reply with only `cache_creation.ephemeral_1h_input_tokens: 10` gives `usage.cache_write_1h == 10` and no `cache_write`. With `max_tokens` 5 the result is `('completed', [1], 2)`: the tool ran and two requests were made.
- wanted: (1) That reply stops the run before the tool, `assertStopped(..., "budget_exhausted")`, with reason exactly `"max_tokens 5 exceeded by step 1 (10 used)"`. (2) `usage={"input_tokens": 1, "cache_write": 10, "cache_write_1h": 10}` with `max_tokens` 12 gives request caps `[12, 1]`: 11 used, so the 1-hour part is counted once, as part of `cache_write`. Docstring: "Wanted: they count, a 1-hour write once." The tests pin two cases: `cache_write_1h` alone counts, and `cache_write_1h` next to `cache_write` adds nothing. They do not pin a rule for `cache_write_1h > cache_write`.
- origin: the same on master. Docstring: "the same at 15a6e0f". The base read four keys only.
- effect: other: max_tokens is not enforced
- size: S
- constraints: `rep["usage"]` keeps its four keys (`test_usage_counts_are_read_with_int_as_at_the_base`, exact dict). If `cache_write_1h` is read, an unreadable value should fail closed like the other counts ("malformed usage: cache_write_1h=..."), as `_read_usage` does for the four keys. That is not pinned.
- after / same function as: after AL-S-01 (same `_billed_tokens`)
- check: `cd new-new/agent-loop && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests -k test_one_hour_cache_writes_count_toward_max_tokens && $py -B -m unittest discover -s tests; done` (the test needs llm-client in the registry; it skips otherwise)

### AL-S-03: the anthropic adapter counts a 5-minute and a 1-hour cache write when no aggregate is given
- wave: 4 (HELD: see the held table)
- module: llm-client (the pinning test is in agent-loop)   source file: new-new/llm-client/anthropic/adapter.py   where: the `usage` dict, lines 56-62
- tests: new-new/agent-loop/tests/test_agent_loop.py :: LoopTests.test_anthropic_five_minute_and_one_hour_writes_both_count   (count: 1)
- now: a reply whose `usage.cache_creation` is `{"ephemeral_5m_input_tokens": 4, "ephemeral_1h_input_tokens": 4}`, with no `cache_creation_input_tokens`, gives `cache_write` absent and `cache_write_1h: 4`. With `max_tokens` 6 the result is `('completed', [1])`.
- wanted: `(rep["status"], ran) == ("budget_exhausted", [])`: all 8 write tokens count. Docstring: "the anthropic adapter keeps only the 1-hour part, so the loop counts 4 of 8 write tokens and runs the tool". When `cache_creation_input_tokens` is absent and `cache_creation` holds parts, `cache_write` must be their sum (4 + 4), and `cache_write_1h` stays the 1-hour part.
- origin: the same on master. `git show 15a6e0f:new-new/llm-client/anthropic/adapter.py` has the same three lines.
- effect: other: max_tokens is not enforced (the loop sees half the write tokens)
- size: S
- constraints: when the aggregate is present, it stays `cache_write` as given. Pinned in new-new/llm-client/tests/test_llm_client.py:948-951 (`cache_creation_input_tokens` 100 with 60/40 parts gives `cache_write: 100, cache_write_1h: 40`). `norm_usage` keeps a cache count only when it is reported, so a reply with no cache fields still has no `cache_write`. llm-client prices `cache_write` (llm_client.py:206-214), so the priced cost of such a reply rises by the 5-minute part. Run llm-client's pricing tests. Not agent-loop's or llm-eval's cost reading, so it does not touch the money rule.
- doubt: the Anthropic API sends `cache_creation_input_tokens` alongside `cache_creation`. A reply with the parts and no aggregate is malformed or partial. A provider reply is on the untrusted side of the threat model, so the case is in scope, but it is unusual.
- after / same function as: after AL-S-01. The test passes only when the loop counts `cache_write`.
- check: `for py in python3 /usr/bin/python3; do (cd new-new/agent-loop && $py -B -m unittest discover -s tests -k test_anthropic_five_minute_and_one_hour_writes_both_count && $py -B -m unittest discover -s tests); (cd new-new/llm-client && $py -B -m unittest discover -s tests); done`

### AL-S-04: an audit event's token counts can be read by llm-audit's report even when the usage was malformed
- wave: 2
- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `Agent.run`, the model event, line 753 (`"tokens": dict(_get(resp, "usage") or {})`)
- tests: test_agent_loop.py :: LoopTests.test_a_decimal_string_token_count_is_not_audited_as_unreadable   (count: 1)
- now: usage `{"input_tokens": "10.0"}` stops the run with "malformed usage: input_tokens='10.0'". The model event is still audited, and its `tokens` holds the raw string "10.0". The report-style read `int(tokens.get("input_tokens") or 0)` raises `ValueError: invalid literal for int() with base 10: '10.0'`.
- wanted: `sink.events` is not empty, and for every event `int((event.get("tokens") or {}).get("input_tokens") or 0)` does not raise. Docstring: "whatever the run does with a usage of {"input_tokens": "10.0"}, every audit event it emitted can still be read the way llm-audit's report reads it".
- origin: introduced by fix/reliability (REGRESSION). Evidence: recheck-a01e308/pin-report.md row "9 F1 REGRESSION". At 15a6e0f `int()` raised out of `run()` before any audit.
- effect: other: the audit log can no longer produce its report
- size: M (design choice: what the audited `tokens` holds for a count the loop could not read. It can be dropped, the counted 0, or null. `int(None or 0)` reads null.)
- constraints: the run must still stop exactly as now: `test_malformed_usage_fails_closed` pins `("error", "malformed usage: input_tokens='10.0'", [], 1, ["budget_stopped"])`. The model event must still be written, because the test needs events. Other keys the provider sent that the loop does not count (`cache_creation_input_tokens`, `service_tier`) are written today. Keep or drop them, but say which. llm-audit's own reader is not changed. The test reads the events directly.
- after / same function as: same line as AL-S-05. Do AL-S-05 first, then this one, or decide both with one rule for `tokens`. Same function (`run`) as AL-S-06, AL-S-09, AL-S-10, AL-S-11 and AL-A-07.
- check: `cd new-new/agent-loop && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests -k test_a_decimal_string_token_count_is_not_audited_as_unreadable -k test_malformed_usage_fails_closed && $py -B -m unittest discover -s tests; done; for py in python3 /usr/bin/python3; do (cd new-new/llm-audit && $py -B -m unittest discover -s tests); done`

### AL-S-05: the audited tokens equal what the loop counted, for a dict subclass that serves its counts through keys() and []
- wave: 4 (HELD: see the held table)
- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `Agent.run`, line 753 (`dict(_get(resp, "usage") or {})`)
- tests: test_agent_loop.py :: LoopTests.test_audit_tokens_equal_the_counted_usage_for_a_dict_subclass   (count: 1)
- now: `rep["usage"]["input_tokens"] == 10`, but `dict(usage)` of that subclass is `{}`. The model event's tokens are empty, and the assertion fails with `0 != 10` (the count read through the empty view).
- wanted: `rep["usage"]["input_tokens"] == 10`, exactly one model event, and `model_events[0]["tokens"] == {"input_tokens": 10}` (that exact dict, with no zero-filled other keys). Docstring: "Wanted: the audited tokens equal what was counted."
- origin: the same on master. 15a6e0f also audited `dict(u)`. The docstring calls it "re-review O1, minor, parked".
- effect: other: the audit understates tokens that were counted
- size: S
- constraints: `test_dict_subclass_usage_is_counted_through_its_mapping` and `test_read_only_usage_mapping_is_accepted` (MappingProxyType) must keep passing. The exact expected dict rules out writing the four zero-filled counts.
- doubt: threat-model.md lists "any subclass of a built-in type or mapping type that json does not produce" as trusted. JSON cannot produce this input, only in-process code can. Under the audit round's rule this is not a finding. Fix it only if the plan wants the audit to agree with the count for in-process objects too.
- after / same function as: same line as AL-S-04 (do this one first)
- check: `cd new-new/agent-loop && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests -k test_audit_tokens_equal_the_counted_usage_for_a_dict_subclass && $py -B -m unittest discover -s tests; done`

### AL-S-06: a blank max_cost_usd does not crash a zero-token run
- wave: B (HELD: see the held table)
- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `_cost_limit` (129-135) and its eager call at the start of `Agent.run` (line 667)
- tests: test_agent_loop.py :: LoopTests.test_a_blank_cost_limit_does_not_stop_a_zero_token_run_from_reporting   (count: 1)
- now: `budgets={"max_tokens": 0, "max_cost_usd": ""}` raises `decimal.InvalidOperation: [<class 'decimal.ConversionSyntax'>]` out of `run()` (`Decimal("")`).
- wanted: `(rep["status"], rep["reason"], client.requests) == ("budget_exhausted", "max_tokens 0 reached", [])`. Docstring: "run() returns the budget_exhausted report ... without calling the model, as at the base, where a blank cost limit was no limit".
- origin: introduced by fix/reliability (REGRESSION). pin-report.md row "9 F2 REGRESSION". At 15a6e0f the limit was read lazily in `over()` after the token check, so a zero-token run never read it.
- effect: refuses-valid (a crash on a config the base ran)
- size: S (design choice: read the limit lazily, as the base did, or treat a blank string as no limit. Both pass.)
- constraints: touches the money rule (`_cost_limit`): must wait for or be folded into the one-rule change. `test_cost_limits_compare_as_they_did_as_floats` pins JSON `false` as limit 0 (stops before any call) and `NaN`/`"nan"` as never stopping. Keep both. Must not become a ConfigError, or AL-S-07's fix would break this test.
- doubt: the docstring's "a blank cost limit was no limit" is true at 15a6e0f only because the token check ran first. With `max_tokens` > 0, the base reached `float("")` and raised `ValueError`. Restore what the test pins (the zero-token run reports) and say which reading was chosen.
- after / same function as: same function (`_cost_limit`) as AL-S-07 and AL-S-08. Decide the blank-string case before AL-S-07.
- check: `cd new-new/agent-loop && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests -k test_a_blank_cost_limit_does_not_stop_a_zero_token_run_from_reporting -k test_cost_limits_compare_as_they_did_as_floats && $py -B -m unittest discover -s tests; done`

### AL-S-07: a non-numeric max_cost_usd is a config error (exit 2), not a traceback
- wave: B
- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `_cost_limit` (129-135), reached from `Agent.run` line 667 (or from `Agent.__init__` if the limit is read there)
- tests: test_agent_loop.py :: LoopTests.test_non_numeric_cost_limit_is_a_config_error   (count: 1)
- now: `max_cost_usd: "two dollars"` raises `decimal.InvalidOperation` from `run()` ("raised InvalidOperation, not ConfigError"). `main()` catches only ConfigError, so the CLI shows a traceback and exits 1.
- wanted: `al.ConfigError` is raised, either while the Agent is built or in `run()`. The test wraps both. Docstring: "raises decimal.InvalidOperation from run() instead of a ConfigError (exit 2)".
- origin: the same on master. 15a6e0f raised `ValueError` from `float("two dollars")` in `over()`. Both are tracebacks. Docstring: "re-review of 0721048, minor, deferred".
- effect: robustness
- size: S
- constraints: touches the money rule (`_cost_limit`): must wait for or be folded into the one-rule change. A string that Decimal reads (`"nan"`, `"0.5"`) stays accepted. `"nan"` is pinned by `test_cost_limits_compare_as_they_did_as_floats`. The blank string is AL-S-06's case and must not become a ConfigError.
- after / same function as: after AL-S-06 (same function)
- check: `cd new-new/agent-loop && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests -k test_non_numeric_cost_limit_is_a_config_error && $py -B -m unittest discover -s tests; done`

### AL-S-08: an infinite float-subclass cost limit is read by its value, not its string
- wave: B (HELD: see the held table)
- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `_cost_limit` (129-135): the `Decimal(str(x))` fallback used for a non-finite float
- tests: test_agent_loop.py :: LoopTests.test_non_finite_float_limit_is_read_by_value   (count: 1)
- now: `max_cost_usd=Shown(float("inf"))`, a float subclass whose `__str__`/`__repr__` give "0.5". `_finite_decimal` returns None for inf, so the limit is read as `Decimal("0.5")`. A 0.7 cost gives `budget_exhausted`.
- wanted: `rep["status"] == "completed"`. "An infinite limit cannot be exceeded."
- origin: introduced by fix/reliability, unclassified (my reading). At 15a6e0f `float(b["max_cost_usd"])` returned the subclass's value, inf, because `Shown` does not override `__float__`. The docstring cites "re-review of 2df595d", a branch commit.
- effect: refuses-valid (stops a run that its limit allows)
- size: S
- constraints: touches the money rule (`_cost_limit`): must wait for or be folded into the one-rule change. A NaN limit stays "never stops" (`test_cost_limits_compare_as_they_did_as_floats`).
- doubt: threat-model.md lists subclasses of built-in types as trusted. JSON config cannot produce `Shown`. It is a regression against 15a6e0f all the same, so restoring the base reading adds no check.
- after / same function as: same function as AL-S-06 and AL-S-07
- check: `cd new-new/agent-loop && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests -k test_non_finite_float_limit_is_read_by_value && $py -B -m unittest discover -s tests; done`

### AL-S-09: max_tokens, max_steps and max_wall_s are read by value, not through a subclass's own __int__/__float__
- wave: 4 (HELD: see the held table)
- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `Agent.run`: `float(b["max_wall_s"])` (679), `int(b["max_tokens"])` (681, 690, 701), `int(b["max_steps"])` (696)
- tests: test_agent_loop.py :: LoopTests.test_max_tokens_limit_is_read_by_value, LoopTests.test_max_steps_limit_is_read_by_value, LoopTests.test_max_wall_s_limit_is_read_by_value   (count: 3. Grouped: one reading rule for the three numeric limits in the same function closes all three. Each test differs only in which limit it wraps.)
- now: `Lim(5)` for max_tokens reads as 10**9 → `('completed', [{'x': 'a'}])`. `Lim(1)` for max_steps reads as 5, giving 5 requests (`5 != 1`). `Lim(1.0)` for max_wall_s reads as 1e9, giving reason `'model finished'`.
- wanted: max_tokens `Lim(5)` with a 10-token response gives `("budget_exhausted", [])`. max_steps `Lim(1)` gives exactly 1 request. max_wall_s `Lim(1.0)` with the given clock gives reason `"max_wall_s 1.0 exceeded"`. The reason strings use the limit's repr as now.
- origin: the same on master. 15a6e0f used the same `int()`/`float()` calls, and `Lim` overrides `__int__`/`__index__`/`__float__`.
- effect: other: a budget is not enforced at the value given
- size: S (the reading the module already has in `_plain`, applied to these three)
- constraints: JSON values `false`/`true`, numeric strings and floats for these keys are read as `int()`/`float()` read them today. Do not refuse anything the base accepted (audit rule). Not the money rule (not a cost).
- doubt: threat-model.md: "any subclass of a built-in type or mapping type that json does not produce" is trusted. These three inputs exist only in-process. By the audit round's rule this is not a finding. Fix it only if the plan wants it.
- after / same function as: same function (`run`) as AL-S-04, AL-S-06, AL-S-10, AL-S-11 and AL-A-07
- check: `cd new-new/agent-loop && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests -k _limit_is_read_by_value && $py -B -m unittest discover -s tests; done` (the `-k` pattern also selects AL-S-08's test)

### AL-S-10: a call whose tool body ran is not logged budget_stopped when run_tool then fails
- wave: 2
- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `Agent.run`, dispatch block 786-809 (`done` is counted only after `run_tool` returns; the `except` logs `names[done:]` as `budget_stopped`)
- tests: test_agent_loop.py :: LoopTests.test_call_that_ran_is_not_logged_budget_stopped   (count: 1)
- now: when the screen hook raises in `wrap` after the handler ran, the status is `error` and the tool ran once. `tool_log` is `["budget_stopped"]`.
- wanted: `(rep["status"], len(ran)) == ("error", 1)`, and the decisions in `tool_log` are not `["budget_stopped"]`. Docstring: "the call that ran is logged budget_stopped as if it never ran". The test does not pin the decision value. Pick one that says the call ran and its result failed.
- origin: introduced by fix/reliability, unclassified (my reading). The dispatch `try/except` that logs `budget_stopped` is branch code. At 15a6e0f a raising screen hook was a traceback out of `run()`.
- effect: other: the report says a tool did not run when it did
- size: S
- constraints: `test_failing_audit_write_returns_a_verdict_not_a_traceback` pins `["allow", "budget_stopped"]` and `len(calls) == 1` when the tool-step audit fails after the first call (line ~484). The first call there is logged `allow`, and the call after it stays `budget_stopped`. The status stays `error`, with the reason "tool dispatch at step N failed: ...".
- after / same function as: same block as AL-A-07 (do AL-A-07 after this one, since both move where a call is counted as done)
- check: `cd new-new/agent-loop && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests -k test_call_that_ran_is_not_logged_budget_stopped -k test_failing_audit_write_returns_a_verdict_not_a_traceback && $py -B -m unittest discover -s tests; done`

### AL-S-11: a refusal that carries tool calls logs them
- wave: 4
- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `Agent.run`, refusal branch 780-782
- tests: test_agent_loop.py :: LoopTests.test_refusal_logs_its_tool_calls   (count: 1)
- now: `('refused', [])`. The refusal stops the run, and its tool call is not in `tool_log`.
- wanted: `(rep["status"], [e["tool"] for e in rep["tool_log"]]) == ("refused", ["echo"])`. The test does not pin the decision value. It must not run the tool.
- origin: the same on master. Docstring: "pre-existing". 15a6e0f broke on refusal before dispatch, too.
- effect: other: the report omits calls that were not run
- size: S
- constraints: `test_refusal_with_overspend_reports_budget_exhausted` pins that an overspending refusal reports `budget_exhausted` (the spend verdict comes first). Its log is the spend path's `budget_stopped` entries, which already exist.
- after / same function as: same function (`run`) as AL-S-04, AL-S-09, AL-S-10
- check: `cd new-new/agent-loop && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests -k test_refusal_logs_its_tool_calls -k test_refusal_with_overspend_reports_budget_exhausted && $py -B -m unittest discover -s tests; done`

### AL-S-12: the CLI writes its report and status line when a token count is over 4300 digits
- wave: 4 (HELD: see the held table)
- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `main`, 889-897 (`json.dumps(rep)` and the f-string that prints the counts)
- tests: test_agent_loop.py :: LoopTests.test_cli_writes_a_report_holding_a_huge_count   (count: 1)
- now (3.14): `main() raised ValueError: Exceeds the limit (4300 digits) for integer string conversion`.
- wanted: `main([...])` returns 1 and the `--report` file exists.
- platform: an expected failure only where `sys.get_int_max_str_digits()` is between 1 and 5000. The decorator is conditional: `limits_digits(5001)`. Here 3.14 counts it (23 expected failures), and /usr/bin/python3 3.9.6 has no limit, so the test passes there (22 expected failures; I checked both counts). Per the docstring, CI's 3.9.25 has the backported limit (run 52710849713).
- origin: the same on master. 15a6e0f's `main` also wrote `json.dumps(rep)` and printed the counts.
- effect: robustness
- size: S
- doubt: a count past 4300 digits cannot arrive from a provider. On every interpreter that has the limit, `json.loads` of such an int raises: I checked `json.loads("1"*5000)` on 3.14. Only an in-process client can produce one, and threat-model.md lists in-process objects as trusted.
- after / same function as: none
- check: `cd new-new/agent-loop && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests -k test_cli_writes_a_report_holding_a_huge_count && $py -B -m unittest discover -s tests; done` (on 3.9.6 the test passes before and after; it proves the fix only on 3.14)

### AL-A-01: a partial approval completed after the timeout does not approve
- wave: 1 (HELD: see the held table)
- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `FileApprover.__call__`, the poll loop 436-445 (it reads, then checks the deadline, then sleeps a full `poll_s`)
- tests: test_agent_loop.py :: ApproverGaps.test_a_partial_approval_completed_after_the_timeout_does_not_approve   (count: 1)
- now: `timeout_s=5, poll_s=2`, and the file is half written until t=5.5. Reads happen at 0, 2 and 4 (partial), then a sleep to 6 and a read of the complete file: `True is not False : (6.0, (True, 'CHG-7'))`.
- wanted: `result[0] is False`. Docstring: "the request is rejected at the timeout and the late, complete file does not approve it".
- origin: introduced by fix/reliability (FIX_REGRESSION, held at d844713). pin-report.md row "14 F1". The check it depended on is audit-d844713/inventory-t9-14.md **row 26**, REMOVE: "No read at or after the deadline; an approval whose read ends after the deadline is not honoured; the final read is clamped before the deadline". Reason given: "The brief keeps 'the existing timeout, and a timeout is what it is today'. Restored the base loop." The recheck cites the task-14 brief requirement "a partial file (the first half of a valid approval) present for the whole wait: not approved, times out".
- effect: fail-open (approves)
- size: M (the code is a few lines; the contradiction below needs a ruling first)
- constraints: restore no more than the row-26 part that stops this approval: no poll may sleep past the deadline (the last sleep ends at the deadline and that read is the last). Do not bring back the rest of row 26 ("the final read is clamped before the deadline", "a read that ends after the deadline is not honoured"). These passing tests must hold, and I verified each with an in-memory version of "sleep at most until the deadline, read, then expire": `test_completed_before_exactly_at_and_after_the_deadline` (a read AT the deadline approves), `test_clock_jumping_past_the_deadline_during_the_read_still_approves`, `test_completed_close_to_the_deadline`, `test_proof_f3_last_50_ms`, `test_one_slow_read_does_not_stop_the_polls`, `test_a_miss_still_times_out_at_the_deadline`.
- contradicts passing tests (verified with that in-memory version, which also made the pin pass):
  - `ApproverRound2.test_proof_f3_sleep_overruns_the_deadline`: timeout 3, poll 2, file complete at 3.5. It asserts `(True, "CHG-7")` and no `.expired`. That is the same scenario as the pin with the opposite outcome, and the audit pinned it under row 26.
  - `ApproverRound3.test_poll_longer_than_the_timeout_sees_a_completed_file` (subtests 0.1/0.5/0.9) and `ApproverRound3.test_poll_longer_than_the_timeout_still_times_out`: the results still hold, but each asserts `ticks["now"] == 10` (a full 10 s sleep past a 1 s timeout), which becomes 1.
- doubt: the run record holds two rulings that conflict. Audit row 26 (REMOVE: the brief keeps the timeout "as it is today") and the third pass (FIX_REGRESSION, quoting the task-14 brief's partial-file sentence) disagree. The plan must rule which stands before an implementer starts. If the pin stands, the three tests above are rewritten in the same commit, and the report lists each old and new assertion.
- after / same function as: same function as AL-A-04 and AL-A-05 if either is placed in `__call__`
- check: `cd new-new/agent-loop && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests -k test_a_partial_approval_completed_after_the_timeout_does_not_approve -k deadline -k poll_longer_than_the_timeout -k test_one_slow_read_does_not_stop_the_polls -k test_proof_f3_last_50_ms && $py -B -m unittest discover -s tests; done`

### AL-A-02: an approval whose ref is the non-JSON token NaN is not a decision
- wave: 1
- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `FileApprover.read_decision`, 401-406 (after the object check, before `ref_problem`)
- tests: test_agent_loop.py :: ApproverGaps.test_a_nan_ref_is_not_a_decision   (count: 1)
- now: `b'{"by":"ops","ref":NaN}'` → `read_decision("r1")` returns `((True, nan), None)`: approved, with ref `nan`.
- wanted: `result[0] is None`: no decision, so the loop keeps waiting and times out. Docstring: "an approval file whose ref is the non-JSON token NaN is not a valid approval document, so read_decision gives no decision (None)". A refusal `(False, ...)` does not pass.
- origin: introduced by fix/reliability (FIX_REGRESSION, held at d844713). pin-report.md row "14 F2". The check it depended on is inventory-t9-14.md **row 15** (`_no_constant`, agent_loop.py:393-394 at d844713), REMOVE: "`NaN`/`Infinity` in an approval file: not a decision, waited on". Reason: "Stricter parsing of trusted content". The recheck's ordinary use: "A Python approval exporter serializes a missing numeric ticket field from a spreadsheet as bare `NaN`". The NaN stands for a missing ref.
- effect: fail-open (approves)
- size: S
- constraints: restore only the ref case. NaN elsewhere in the document still parses and approves, as row 15's removal intended. Pinned by `ApproverRound3.test_non_strict_json_is_read_as_json` ("NaN", "Infinity", "-Infinity" in `by`, "nested NaN") and `test_proof_f1_nan` (`{"by":NaN,"ref":"CHG-7"}` approves at t=0). Do not bring back the whole `_no_constant` parse. A ref of `Infinity` is not pinned and is not a missing value; leave it as read. Verified: a `read_decision` that turns a float-NaN ref into `(None, note)` flips only this test, on 3.14 and 3.9.6, and nothing else in the suite changes.
- after / same function as: same function as AL-A-03 (`ref_problem` is called from `read_decision`). Order them, do not run them together.
- check: `cd new-new/agent-loop && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests -k test_a_nan_ref_is_not_a_decision -k test_non_strict_json_is_read_as_json -k test_proof_f1_nan && $py -B -m unittest discover -s tests; done`

### AL-A-03: an approval file whose ref is 0 does not leave an approved action rated as unapproved in the SIEM
- wave: 2
- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `ref_problem` (342-348), called from `FileApprover.read_decision` line 403
- tests: test_agent_loop.py :: ApproverRound4.test_a_zero_ref_does_not_lower_the_siem_severity_of_an_approved_action   (count: 1)
- now: `{"by":"ops","ref":0}` approves with ref `0`, and the tool record carries `approval_ref: 0`. llm-audit's `siem/cef.py` `severity()` tests `rec.get("approval_ref")` for truth and rates it `'6' != '8'`.
- wanted: either the call is not approved, or the tool record's CEF severity is `"8"`. The test checks severity only `if event["decision"] == "approved"`. The README (Approval files) and the code comment at 332-334 say "an approval never reports a made-up reference", so the base's fallback ref (`f"file:{rid}:{by}"`) is not the fix. The fix is refusal.
- origin: introduced by fix/reliability (FIX_REGRESSION, held at d844713). pin-report.md row "14 F3". At 15a6e0f `body.get("ref") or f"file:{rid}:..."` replaced a falsy ref, so the record carried a truthy ref and was rated 8. The check it depended on is inventory-t9-14.md **row 22**, NARROW: d844713's `ref_problem` refused any ref that was not a 1-200 character printable-ASCII str (so `0` was refused). The audit kept only "a missing, null or blank (empty or whitespace) ref is still refused", quoting the brief: "an approval whose reference is missing or blank is handled by one rule ... either refused ... Prefer refusal".
- effect: other: an approved irreversible action is under-rated in the SIEM (severity 6, the rating of an unapproved tool call)
- size: S
- constraints: restore only "a present but falsy ref (0, 0.0, false, [], {}) is refused like a blank one". Those are exactly the values CEF reads as no ref. Truthy non-string refs still approve as given: `test_any_present_ref_approves_as_given` (ref `7` and others), `test_only_blank_refs_in_a_file_are_refused`, `test_refs_outside_the_ascii_rule_approve_unless_blank`, `test_refs_inside_the_ascii_rule_approve`. A callable approver's ref is not held to `ref_problem` (row 28 REMOVE; `test_a_callable_approval_keeps_its_ref_as_given`). Verified: `ref_problem` returning a problem for a falsy non-str ref flips only this test, on both interpreters. The other placement, `severity()` in new-new/llm-audit/siem/cef.py testing `is not None`, is another module, and cef.py is unchanged since 15a6e0f. The regression is agent-loop's.
- after / same function as: after AL-A-02 (same call path in `read_decision`)
- check: `for py in python3 /usr/bin/python3; do (cd new-new/agent-loop && $py -B -m unittest discover -s tests -k test_a_zero_ref_does_not_lower_the_siem_severity_of_an_approved_action -k ref && $py -B -m unittest discover -s tests); (cd new-new/llm-audit && $py -B -m unittest discover -s tests); done` (the test loads llm-audit's cef.py through the registry; it skips without it)

### AL-A-04: a decision file left by an earlier identical request does not approve a new one
- wave: 3 (HELD: see the held table)
- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `FileApprover.read_decision` / `__call__` (387-445)
- tests: test_agent_loop.py :: ApproverGaps.test_stale_approval_file_does_not_approve_a_new_request   (count: 1)
- now: `r1.approved` with mtime an hour old → `FakeTime.approver(d)(REQ)` returns `(True, 'CHG-7')`.
- wanted: `(False, None)`. Docstring: "the approver does not compare a decision file's age with the request's".
- origin: the same on master. The docstring says the request id format is "as at 15a6e0f". recheck-a01e308/task-14-reply.md lists it under "Pre-existing".
- effect: fail-open (approves)
- size: L (design choice: what counts as stale. The fake clock is monotonic and the file's mtime is wall time, so the comparison must use wall time, such as `time.time()` or the request file's own mtime.)
- constraints: `ApproverRound4.test_a_later_run_with_the_same_call_reads_the_same_decision_file` pins that a later run with a new approver instance reads the same decision file and approves. That file is milliseconds older than the second request. Any "older than this request" rule breaks it, and an age window longer than that gap does not. Also `test_request_ids_are_the_step_tool_and_args_hash` and `test_the_same_call_twice_in_one_step_shares_its_request_id` pin the id format. On a filesystem with coarse mtimes, an approval written within the same second as the request must not be refused.
- doubt: inventory-t9-14.md **row 32** removed d844713's per-run nonce in request ids, which closed this. Verdict REMOVE: "Not in task 14 (partial or unreadable files); the decision file is a trusted writer's complete decision". threat-model.md lists the approvals-folder writer as trusted. A fix re-adds a check of the kind the audit removed. The plan should rule first.
- after / same function as: same function as AL-A-01 and AL-A-05
- check: `cd new-new/agent-loop && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests -k test_stale_approval_file_does_not_approve_a_new_request -k test_a_later_run_with_the_same_call_reads_the_same_decision_file -k request_id && $py -B -m unittest discover -s tests; done`

### AL-A-05: the same irreversible call twice in one step needs two approvals
- wave: 3 (HELD: see the held table)
- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `FileApprover` (377-445). Not in the request-id code: see constraints.
- tests: test_agent_loop.py :: ApproverRound4.test_the_same_irreversible_call_twice_in_one_step_needs_two_approvals   (count: 1)
- now: `['approved', 'approved']`: one `.approved` file answers both calls, which share the id `s<step>-<tool>-<args hash>`, so the tool runs twice.
- wanted: `[e["decision"] for e in rep["tool_log"]] == ["approved", "rejected"]` and `len(ran) == 1`. Docstring: "the second call needs its own approval (only one is written here, so it is rejected)".
- origin: the same on master. Docstring: "the same at 15a6e0f". task-14-reply.md "Pre-existing".
- effect: fail-open (approves the second irreversible action)
- size: L (design choice)
- constraints: two passing tests rule out the two obvious fixes. `test_the_same_call_twice_in_one_step_shares_its_request_id` (`len(set(appr.ids)) == 1`) rules out distinct ids per call. `test_a_later_run_with_the_same_call_reads_the_same_decision_file` (a new approver instance approves from the old file) rules out consuming or deleting the file. A design that fits both: the FileApprover instance remembers a decision file it has already answered with (by file identity: inode and mtime), and treats that same file as no decision for a second request. The second call then times out to a rejection. A callable approver is asked per call as before.
- doubt: the same as AL-A-04 (inventory row 32, REMOVE). The plan should rule first.
- after / same function as: same functions as AL-A-01 and AL-A-04
- check: `cd new-new/agent-loop && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests -k test_the_same_irreversible_call_twice_in_one_step_needs_two_approvals -k request_id -k test_a_later_run_with_the_same_call_reads_the_same_decision_file && $py -B -m unittest discover -s tests; done`

### AL-A-06: a file approver's timeout that is not a finite number is a config error
- wave: 4
- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `make_approver`, 470-473 (`float(spec.get("timeout_s", 300))`, `float(spec.get("poll_s", 1.0))`)
- tests: test_agent_loop.py :: ApproverGaps.test_non_numeric_approver_timeout_is_a_config_error, ApproverGaps.test_nan_approver_timeout_is_a_config_error   (count: 2. Grouped: one reading of `timeout_s`, "a number float() reads that is not NaN, else ConfigError", closes both, in the same two lines.)
- now: `"soon"` → `ValueError: could not convert string to float: 'soon'` (main() does not catch it, so the CLI shows a traceback and exits 1). `"nan"` → accepted, "ConfigError not raised", and `clock() >= nan` is never true, so the approver waits forever.
- wanted: `make_approver({"type": "file", "timeout_s": "soon"}, Path("."))` and the same with `"nan"` each raise `al.ConfigError`.
- origin: the same on master (the same `float()` calls at 15a6e0f).
- effect: robustness (non-numeric) / other: the timeout never fires (NaN)
- size: S
- constraints: numeric strings and numbers that `float()` reads stay accepted (audit rule: "stricter parsing of a config key" is REMOVE-class). `"inf"` is not pinned; leave it. NaN `poll_s` and the interactive approver's `timeout_s` (line 469) are not pinned. Say in the commit whether the same rule was applied there.
- after / same function as: none
- check: `cd new-new/agent-loop && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests -k approver_timeout_is_a_config_error && $py -B -m unittest discover -s tests; done`

### AL-A-07: a tool call that a handler makes through run_tool has its outcome record
- wave: 4
- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `Agent.run_tool` (611-649) and `Agent.run`'s dispatch (799-802), which is where `_tool_record` is written today
- tests: test_agent_loop.py :: ApproverRound4Gaps.test_a_nested_tool_call_has_its_outcome_record   (count: 1)
- now: `0 != 1`: the nested irreversible call goes through the approval gate but writes no `kind: tool` record.
- wanted: exactly one `kind: tool` audit event with `tool_calls == ["irr"]`. Docstring: "only run() writes kind: tool records".
- origin: the same on master. At 15a6e0f only `run()` wrote tool records too.
- effect: other: an approved irreversible action that ran has no outcome record in the audit
- size: M
- constraints: top-level calls must still get exactly one tool record each, not two. Tests read `sink.of("tool")[0]` and kinds sequences such as `["model", "tool", "model"]` (line ~1759). `test_failing_audit_write_returns_a_verdict_not_a_traceback` pins `["allow", "budget_stopped"]` when the tool-step audit raises. If the record moves into `run_tool`, the tool-log entry must still be appended and `done` still counted for a call that ran (AL-S-10's concern). `test_error_fields_reach_the_audit_wherever_the_tool_log_has_them` (`approval_error` in the record) holds.
- after / same function as: after AL-S-10 (same dispatch block)
- check: `cd new-new/agent-loop && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests -k test_a_nested_tool_call_has_its_outcome_record -k audit && $py -B -m unittest discover -s tests; done`

### AL-L-01: a module load that fails leaves sys.modules as it was
- wave: 4
- module: agent-loop   source file: new-new/agent-loop/agent_loop.py   where: `load_path_module` (241-251): `sys.modules[name] = mod` is set before `exec_module` and never undone when `exec_module` raises (LookupError → ConfigError, or anything else)
- tests: **no pinning test: the atom starts by writing one.** README.md:100 ("agent-loop keeps a half-loaded module in `sys.modules` after a failed load") is the only record. Neither `git grep` for `sys.modules` nor one for "half-loaded" in new-new/agent-loop/tests finds a test. The new test goes in new-new/agent-loop/tests/test_agent_loop.py: load a file that raises (for example `raise LookupError("x")`, and separately `raise RuntimeError`) under a fresh name, then assert the name is not in `sys.modules`. A second case: when the name was already bound to another module, assert that entry is unchanged.
- now: after the failed load, `sys.modules[name]` is the half-executed module.
- wanted: after a failed load, `sys.modules.get(name)` is what it was before the call. libs/outbound-privacy/README.md:18 states the same rule for its own loader: "a failed load leaves that entry as it was".
- origin: the same on master (`git show 15a6e0f:new-new/agent-loop/agent_loop.py` lines 95-103 are identical).
- effect: other: a later lookup of that name finds a half-initialised module
- size: S
- constraints: the entry must still be set before `exec_module` (a dataclass in the loaded file needs its module in `sys.modules` while it executes). The ConfigError message for LookupError ("required module missing") is unchanged. `structured_output()` caches only after success (`_SO`), so it is unaffected.
- after / same function as: none
- check: `cd new-new/agent-loop && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests -k <new test name> && $py -B -m unittest discover -s tests; done`

### LA-01: a CSV export cell that begins with = + - @ is written so a spreadsheet does not evaluate it
- wave: 4
- module: llm-audit   source file: new-new/llm-audit/llm_audit.py   where: `export_csv` (388-399), the row written at 398
- tests: new-new/llm-audit/tests/test_llm_audit.py :: ExportCsvFormulas.test_a_cell_beginning_with_a_formula_character_is_not_evaluated_by_a_spreadsheet   (count: 1)
- now: `'=HYPERLINK(1)' written as '=HYPERLINK(1)'`. Every cell is written as given.
- wanted: for each approval_ref in `["=HYPERLINK(1)", "+1", "-2", "@SUM(1)"]`, the `approval_ref` cell read back by `csv.DictReader` does not start with `=`, `+`, `-` or `@`, and still contains the ref (`assertIn(ref, cell)`), "for example prefixed with a single quote".
- origin: the same on master (`export_csv` at 15a6e0f writes the cells the same way; the branch added only the `kind` column). Docstring: "Open gap (re-review, minor, parked)".
- effect: other: spreadsheet formula injection. A crafted reference such as `=HYPERLINK(...)` is live in the opened export.
- size: S
- constraints: apply it to string values only. Numeric columns (`seq`, token counts, `cost`) stay numbers: a negative cost written as `-0.5` is a number, not a formula. `test_export_and_cef_tell_the_approval_record_from_the_tool_record` pins the `kind` column values (`model`, `approval`, `tool`). The export test near line 157 reads the CSV back. The docstring names "the other free-text columns" too, but only `approval_ref` is asserted. Applying the rule to every string column is in scope. Tab and CR as leading characters are not pinned.
- after / same function as: none
- check: `cd new-new/llm-audit && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests -k test_a_cell_beginning_with_a_formula_character_is_not_evaluated_by_a_spreadsheet && $py -B -m unittest discover -s tests; done`

### LE-C-01: EVAL.md renders from a run manifest written before the cost object existed
- wave: 2
- module: llm-eval   source file: new-new/llm-eval/llm_eval.py   where: `_cost_line` (1053-1058): `cost = manifest["cost"]`
- tests: new-new/llm-eval/tests/test_llm_eval.py :: ExponentTests.test_a_manifest_from_before_the_cost_object_still_renders   (count: 1)
- now: `KeyError: 'cost'`.
- wanted: `eval_md(rows, manifest)` on a manifest that has `"cost_usd": 0.25` and no `"cost"` returns text containing `"$0.25"`. Docstring: "renders, with that figure ($0.25) in its cost line". 15a6e0f printed `'$%.4f'`, giving `$0.2500`, which also contains `$0.25`.
- origin: introduced by fix/reliability (FIX_REGRESSION, held at d844713). pin-report.md row "10 F3".
- effect: refuses-valid (crashes on an older run's manifest)
- size: S
- constraints: touches the money rule only if the old figure is read through anything but the existing `_usd` → `_exact_cost`. Reusing `_usd` as it is changes neither `_exact_cost` nor `_money`. If the fix needs either changed, it must wait for or be folded into the one-rule change. Manifests with `cost` render as now: `test_float_extremes_in_the_manifest` (`$5.000000E-324`, `$1.797693E+308`, `$0.0`). A missing `cost_usd` too should render "unpriced", not raise.
- after / same function as: none
- check: `cd new-new/llm-eval && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests -k test_a_manifest_from_before_the_cost_object_still_renders -k ExponentTests && $py -B -m unittest discover -s tests; done`

### LE-C-02: a Fraction (or other real-number) cost is a price
- wave: B (HELD: see the held table)
- module: llm-eval   source file: new-new/llm-eval/llm_eval.py   where: `_exact_cost` (167-184), via `Spend.add` (200-205)
- tests: test_llm_eval.py :: CostGapsLeftOpen.test_a_rational_or_other_real_number_cost_is_a_price   (count: 1)
- now: `Spend().add(Fraction(1, 4))` gives `(s.usd(), s.unpriced) == (None, 1)`.
- wanted: `(0.25, 0)`.
- origin: the same on master. 15a6e0f summed only `isinstance(r["cost_usd"], (int, float))`, so a Fraction was left out there too.
- effect: other: spend is understated as unpriced (never added as 0)
- size: S
- constraints: **touches the money rule (`_exact_cost`, `Spend`): must wait for or be folded into the one-rule change.** It contradicts a passing test: new-new/_integration/tests/test_seam_money_rule.py `MoneyRuleSeam.test_the_two_copies_agree_on_every_ordinary_cost` includes `Fraction(1, 10)`, and agent-loop's `_exact_cost` reads a Fraction as None (`_plain` returns None). Changing llm-eval alone breaks that seam test. It is cross-file with agent-loop's `_exact_cost` by construction.
- doubt: the docstring says "No adapter in the repo returns one; llm-client returns a float". A Fraction cannot come from JSON, and in-process client objects are trusted (threat-model.md). Fold it into the money-rule decision or drop it.
- after / same function as: none in this file. Cross-module with agent-loop `_exact_cost` (money rule).
- check: `for py in python3 /usr/bin/python3; do (cd new-new/llm-eval && $py -B -m unittest discover -s tests -k test_a_rational_or_other_real_number_cost_is_a_price && $py -B -m unittest discover -s tests); (cd new-new/_integration && $py -B -m unittest tests.test_seam_money_rule); done`

### LE-C-03: a Mapping reply that carries cost_usd as an attribute is priced
- wave: B
- module: llm-eval   source file: new-new/llm-eval/llm_eval.py   where: `_cost_of` (187-191). Not `_get`: see constraints.
- tests: test_llm_eval.py :: ParkedAtTheRoundCapTask10.test_a_mapping_reply_with_cost_as_an_attribute_is_priced   (count: 1)
- now: a `UserDict` reply with `reply.cost_usd = 1.0` as an attribute (not a key) gives `m["cost"] == {'candidate_usd': None, 'judge_usd': None, 'total_known_usd': 0.0, 'unpriced_calls': 4}`.
- wanted: `m["cost"] == {"candidate_usd": 1.0, "judge_usd": 3.0, "total_known_usd": 4.0, "unpriced_calls": 0}` and `m["cost_usd"] == 4.0`.
- origin: introduced by fix/reliability, unclassified (my reading). At 15a6e0f `_get` tested `isinstance(o, dict)`, so a UserDict reply was read with `getattr` and its attribute cost was used. Today `_get` tests `Mapping` and reads keys only. Docstring: "At af984da the candidate's $1 was read from the attribute". af984da is on the branch, after 15a6e0f.
- effect: other: priced calls are recorded as unpriced, and the known total is $0
- size: S
- constraints: touches the money rule (where a cost value is read from): must wait for or be folded into the one-rule change. Verified by in-memory trials: reverting `_get` to the base `isinstance(o, dict)` breaks the passing `CostShapeTests.test_a_mapping_that_is_not_a_dict_is_read`. A fallback in `_cost_of` (use the attribute when a Mapping has no `cost_usd` key) passes this test and changes nothing else in the suite. `_cost_of` must still never raise (an unreadable cost is an unpriced call).
- after / same function as: none
- check: `cd new-new/llm-eval && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests -k test_a_mapping_reply_with_cost_as_an_attribute_is_priced -k CostShapeTests && $py -B -m unittest discover -s tests; done`

### LE-C-04: gate, diff and baseline refuse a results file with malformed rows or no rows (exit 2), and gate never passes on one
- wave: 3
- module: llm-eval   source file: new-new/llm-eval/llm_eval.py   where: `read_results` (1077-1081), the one reader `gate`, `diff` and `baseline` (and `verify_baseline`) use
- tests: test_llm_eval.py :: MalformedResultsRowsParked.test_gate_row_not_an_object, test_gate_pass_a_string, test_gate_tags_not_iterable, test_gate_id_unhashable, test_gate_empty_file, test_gate_pass_1, test_gate_pass_nan, test_gate_no_id, test_diff_row_not_an_object, test_diff_tags_not_iterable, test_diff_id_unhashable, test_diff_empty_file, test_baseline_row_not_an_object, test_baseline_pass_a_string, test_baseline_id_unhashable, test_baseline_empty_file   (count: 16, from one decorator in `_parked_row_test`. **One atom**: verified in memory, a single row check in `read_results` turns all 16 into unexpected successes and changes nothing else in the suite. The check was: refuse no rows, a row that is not an object, an `id` that is missing or not a str, a `pass` that is not a bool, `tags` that is not a list.)
- now: gate passes on rows it cannot read: `GATE PASS  0/0` (empty), `GATE PASS  1/1` (id [1], no id, pass 1), `GATE PASS  nan/1` (pass NaN). Elsewhere it is a traceback (rc 1): TypeError (pass "false", tags 5, id [1] in diff/baseline), AttributeError (row `[1]`), ZeroDivisionError (diff, empty file). `baseline` on an empty file exits 0.
- wanted: for each case, `rc == 2`, stderr contains `"error:"`, and stdout does not contain `"GATE PASS"`. Class docstring: "Wanted: exit 2 with a message, never a pass."
- origin: the same on master. Class docstring: "Pre-existing gaps, identical before Task 10". `git show 15a6e0f:new-new/llm-eval/llm_eval.py` `read_results` is the same `json.loads` list.
- effect: fail-open (certifies: gate reports PASS from unreadable rows) and robustness (tracebacks)
- size: M (one function. The row rule must be written down: what an `id` may be, `pass` a JSON bool, `tags` a list.)
- constraints: one shared reader means `diff` and `baseline` also refuse rows that only `gate` is pinned on (`pass: 1`, `pass: NaN`, no id). That is consistent with the wanted rule, but it is a change for them. Rows that `run_eval` writes must still read: the `EndToEnd` and baseline/gate tests in the suite. `verify_baseline` reads the snapshot through `read_results`, so existing baselines made from good rows must still verify. `make_baseline`'s `pass_rate` on an empty file is the empty-file case. Not the money rule.
- after / same function as: same function as LE-C-05 if LE-C-05 is placed in `read_results`. Do LE-C-04 first. LE-C-05's strict parse also turns `test_gate_pass_nan` into a pass.
- check: `cd new-new/llm-eval && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests -k MalformedResultsRowsParked && $py -B -m unittest discover -s tests; done`

### LE-C-05: baseline refuses a results file holding NaN or Infinity, and writes nothing
- wave: 3
- module: llm-eval   source file: new-new/llm-eval/llm_eval.py   where: `make_baseline` (1084-1095), or `read_results` (1077-1081) if the plan wants gate and diff to refuse the same files
- tests: test_llm_eval.py :: ParkedAtTheRoundCapTask10.test_baseline_refuses_a_results_file_with_nan_or_infinity_tokens   (count: 1, three subtests)
- now: `0 != 2` for each of `NaN`, `Infinity` and `-Infinity` in `cost_usd`. `json.loads` accepts them, and the baseline and its snapshot are written.
- wanted: `main(["baseline", ...])` returns 2, stderr contains `"error:"`, and the folder holds only `["e.json", "r.jsonl"]` (no baseline and no snapshot).
- origin: the same on master. 15a6e0f's `read_results` used the same `json.loads`, and its `baseline` wrote the file. Docstring: "Gap (last re-review of Task 10)".
- effect: fail-open (certifies a file no strict reader accepts as the pinned baseline)
- size: S
- constraints: the refusal must come before any write. `main` serialises the baseline text before writing the snapshots (comment "before any write"), and `make_baseline` runs first. Verified: a strict parse (`parse_constant` raising) in `read_results` passes this test and `test_gate_pass_nan`, and breaks nothing else in the suite. Not the money rule (JSON parsing, not `_exact_cost`).
- after / same function as: after LE-C-04 if placed in `read_results`
- check: `cd new-new/llm-eval && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests -k test_baseline_refuses_a_results_file_with_nan_or_infinity_tokens -k MalformedResultsRowsParked && $py -B -m unittest discover -s tests; done`

### LE-C-06: calibrate reads a labelled row whose output is an empty array, as at the base
- wave: 2
- module: llm-eval   source file: new-new/llm-eval/llm_eval.py   where: `_labelled_rows` (1179-1225), the check `"output" not in row or not isinstance(row["output"], (str, type(None)))`
- tests: test_llm_eval.py :: AuditT710Restored.test_calibrate_reads_an_empty_array_output_as_before   (count: 1)
- now: `ConfigError: l.jsonl:1: labelled row 'a' needs a string output`, raised before any judge call.
- wanted: `calibrate(cfg, lab, judge)` on the row `{"id": "a", "input": "...", "output": [], "human": {"found": 0}}` returns `rep["n"] == 1` and `rep["agreement"] == 1.0`. Docstring: "a labelled row whose output is an empty array (a structured output with nothing found) is judged and counted, as it was".
- origin: introduced by fix/reliability (REGRESSION). pin-report.md row "10 F2".
- effect: refuses-valid
- size: S
- constraints: `test_a_malformed_labelled_row_is_exit_2_before_any_call` keeps `"output": 5` and a missing output as ConfigError. inventory-t7-10.md row 35 (NARROW) is about calibrate output: "Allow null; keep the rest refused" (int or object raised a traceback at the base). `test_calibrate_rows_read_as_before` holds. At 15a6e0f an array reached `run_judge`, and `_ws(candidate)` was only reached for a non-empty evidence string. At HEAD `_ws([])` is `""`, but a non-empty array with non-empty evidence would raise in `re.sub`. Decide whether non-empty arrays are accepted. The test pins only `[]`.
- after / same function as: none
- check: `cd new-new/llm-eval && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests -k calibrate && $py -B -m unittest discover -s tests; done`

### SP-01: a myth-versus-fact page does not support the myth's value
- wave: 1 (HELD: see the held table)
- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/tests/test_serve_path.py   where: `stated_value` (62-76) and its `CONTRA`/`sentences` helpers (49-59)
- tests: same file :: StatedValueKnownLimits.test_a_myth_versus_fact_page_does_not_support_the_myth   (count: 1)
- now: `"# Record retention\n\nMyth: " + POLICY_LINE + "\n\nFact: We keep them for 90 days.\n"` gives `"30 days"`.
- wanted: `stated_value(text) is None`.
- origin: introduced by fix/reliability, unclassified (NEW_CODE by my reading). The file is absent at 15a6e0f (`git cat-file -e` fails). Docstring: "Gap (1152f21 task 10 F1)".
- effect: fail-open (certifies a citation that states the value as a myth)
- size: M
- constraints: `StatedValueKnownLimits.test_contradictions_outside_the_word_list_are_still_read_as_the_value` pins four contradicted texts that must still read `"30 days"` ("It is false that ...", "..., which is obsolete.", "... That rule was withdrawn in 2025.", "...? No."). A judge or entailment rewrite would flip those and contradict that passing test. `StatedValue.test_accepted_forms` and `test_not_inside_a_longer_token_or_after_a_joiner` hold. The `ServePath` tests hold.
- doubt: the docstring parks it on purpose: "a word list cannot cover every marker and the fix is the judge or entailment check named in the module docstring". Adding "myth" to a word list passes the test but is the very patch the docstring rejects. Recommend the plan rule on whether this test stays parked.
- after / same function as: same function as SP-02 and SP-03
- check: render as above, then in the rendered folder: `for py in python3 /usr/bin/python3; do $py -B -m unittest tests.test_serve_path -v; done`. The demo's own `ci.py --stage test` run must stay PASS.

### SP-02: a policy sentence inside an HTML comment is not a stated value
- wave: 1
- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/tests/test_serve_path.py   where: `stated_value` / `sentences` (58-76)
- tests: same file :: StatedValueKnownLimits.test_a_policy_inside_an_html_comment_does_not_support_the_old_period   (count: 1)
- now: `"# Record retention\n\n<!-- " + POLICY_LINE + " -->\n\nThe current retention period for request records is 90 days."` gives `"30 days"`.
- wanted: `stated_value(text) != "30 days"`. Docstring: "Wanted: the comment is not a stated value."
- origin: introduced by fix/reliability (NEW_CODE). pin-report.md row "10 F1 NEW_CODE"; recheck classes.txt "Severity: Critical".
- effect: fail-open (certifies a withdrawn policy as evidence)
- size: S
- constraints: the same passing tests as SP-01. The comment text must not count as page text. The retrieved chunk keeps the comment (docstring), so the fix is in the check, not in rag-lite.
- after / same function as: same function as SP-01 and SP-03
- check: as SP-01

### SP-03: a struck-through policy sentence does not support the old period
- wave: 1 (HELD: see the held table)
- module: project-forge (rag-app template)   source file: new-new/project-forge/templates/rag-app/tests/test_serve_path.py   where: `stated_value` / `sentences` (58-76)
- tests: same file :: StatedValueKnownLimits.test_a_struck_through_policy_does_not_support_the_old_period   (count: 1)
- now: `"# Record retention\n\n~~" + POLICY_LINE + "~~\n\nRequest records are now retained for 90 days."` gives `"30 days"`. The struck sentence is read, and the current one is skipped because `now` is in `CONTRA`.
- wanted: `stated_value(text) != "30 days"`.
- origin: introduced by fix/reliability, unclassified (NEW_CODE by my reading; file absent at 15a6e0f). Docstring: "Gap (db1d321 task 10 F1)".
- effect: fail-open (certifies a struck-through policy)
- size: S
- constraints: as SP-01.
- doubt: as SP-01. The docstring says "parked for the judge or entailment check named in the module docstring". Unlike a word list, strike-through is deterministic markup, so this is weaker than SP-01's case.
- after / same function as: same function as SP-01 and SP-02
- check: as SP-01

### RA-S-01: run_all reads skip reasons from a structured record of each skip, not from the printed test output
- wave: 2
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
- **Can one change close all seven?** Yes, one design: stop reading printed text. For Python, the skip reasons come from unittest's own result object, `result.skipped`, which holds `(test, reason)` per skip, subtests included, with `test.id()`. devtools/run_tests.py already writes exactly that to `AUDIT/skips.jsonl` (devtools/run_tests.py:214), and check_all reads it with `check_all.read_skips` (check_all.py:411). run_all can run each Python suite through run_tests.py with `--audit-dir`, or through a small result-recording wrapper with the same effect, then build its SKIP lines from those rows. That makes the six Python cases correct by construction: printed noise is no longer the source. For Node, the same idea needs a structured reporter (`node --test --test-reporter=<reporter> --test-reporter-destination=<file>`, a built-in reporter that carries the whole skip message, or a small custom reporter reading the test events' `skip` field). That closes the seventh. These are not seven parser patches. The run record rejected patching (progress.md:49: "a third parser patch would be attacked the same way").
- origin: NEW_CODE on ci/verification (not fix/reliability). `skip_lines` is absent at 15a6e0f (`git show 15a6e0f:new-new/_integration/run_all.py | grep -c skip_lines` gives 0). The pins came from Task 1 and Task 2 adversary passes (.superpowers/sdd/2026-12-29-verification/progress.md:49, :57, :83).
- effect: other: SKIP lines are missing, invented or name the wrong test or reason. check_all then fails a correct build (count mismatch) or matches an allowlist entry on a wrong reason.
- size: L (design choices: run Python suites through run_tests.py or a wrapper, since the manifest `tests` command is what runs today; which Node reporter, which must exist on Node 22, the CI version in guardrails/registry/ci-profiles.json; and whether the Node half is split into its own atom after the Python half)
- constraints: keep the output contract in the run_all docstring (lines 27-33). That is one `SKIP <module>\t<test>\t<reason>` line per skip, Node lines as `SKIP <module>\t(node) <test>\t<reason>` with `node: reason not read` for a counted skip whose reason is not read, and the `SKIPS python=<n>` line before the table. Passing pins: `SkipsCountLineTest.test_skips_count_line_sums_python_skips_only`, `NodeSkipLinesTest.test_tap_reporter`, `test_spec_reporter`, `test_skips_counted_but_not_read_still_get_lines`, `SkipLinesTest.test_tab_and_newline_in_a_reason_become_one_space_each`, `test_colour_codes_around_skipped`, `test_each_skipped_subtest_gets_a_line`. Rulings: progress.md:49 (parking and the count check), :59 (`SKIPS python=` and matching on `(suite, reason)`), :76 (Node skips get SKIP lines). The test ids will change form, for example to `test.id()`. check_all matches on `(suite, reason)`, not the id (progress.md:49), so allowed-skips.txt is unaffected. **The seven pins feed printed text to `skip_lines`/`node_skip_lines`, so they must be rewritten against the new source in the same change.** For example, run each snippet through the new path and compare its records. The report lists each old and new assertion. Note: run_tests.py fails a suite in which nothing executed and can watch resource warnings, which changes what `run_all` reports for such suites. Decide that explicitly.
- after / same function as: none
- check: `cd new-new/_integration && for py in python3 /usr/bin/python3; do $py -B -m unittest tests.test_run_all_skips -v; done`, then `cd guardrails/registry && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests; done` (test_check_all consumes the SKIP lines), then from the root `python3 -B check_all.py --profile core --only registry` (the ruling at progress.md:67 uses that form)

### CM-01: an exact allowlist line in one profile and a prefix line in another that allow the same skip count as allowed everywhere
- wave: 2 (HELD: see the held table)
- module: registry (guardrails)   source file: guardrails/registry/ci_matrix.py   where: `check`, the "allowed in every job" loop (190-196), which compares `(suite, reason)` as written
- tests: guardrails/registry/tests/test_ci_matrix.py :: test_exact_line_and_prefix_line_allowing_one_reason_must_be_declared   (count: 1)
- now: with `p1 | a | needs openpyxl` and `p2 | a | needs openpyxl*`, `--check` returns `0 != 1`.
- wanted: `run_cli(--check)` returns 1 until a `*` line declares the skip. Docstring: "the skip is allowed in every job that runs the suite, so it executes nowhere".
- origin: NEW_CODE on ci/verification (ci_matrix.py absent at 15a6e0f). Task 3 adversary F1 at 4615801 (progress.md:94).
- effect: other: a skip allowed in every job goes undeclared (a test that runs nowhere is not flagged)
- size: M (deciding whether lines from different profiles can allow one common reason: exact vs prefix, prefix vs prefix. It must agree with `AllowedSkip.allows`, check_all.py:358-362.)
- constraints: `AllowedSkip.allows` (exact, or prefix when ending in `*`) is the matcher. The new comparison must reuse its meaning, not a second rule. The real allowlist must still pass: `python3 -B guardrails/registry/ci_matrix.py --check` exits 0 today. I checked the real guardrails/registry/allowed-skips.txt: the only suite allowed in more than one running profile (ci-entrypoint: core vs windows) has no overlapping reasons, so the real file is unaffected.
- doubt: progress.md:95 records the ruling: "Ruling: the code stands; reasons are compared as written (my pre-dispatch ruling 2), because deciding whether two patterns overlap is a second matcher to keep in step with check_all's". Fixing this reverses that ruling. The plan must say so.
- after / same function as: none
- check: `cd guardrails/registry && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests -k test_exact_line_and_prefix_line_allowing_one_reason_must_be_declared && $py -B -m unittest discover -s tests; done; cd ../.. && python3 -B guardrails/registry/ci_matrix.py --check && /usr/bin/python3 -B guardrails/registry/ci_matrix.py --check`

### CM-02: a profile name written twice in ci-profiles.json is exit 2
- wave: 2 (HELD: see the held table)
- module: repository root check_all.py (the loader), pinned from the registry suite   source file: check_all.py   where: `load_profiles` (334-347): `json.loads` keeps the last copy of a repeated key
- tests: guardrails/registry/tests/test_ci_matrix.py :: test_duplicated_profile_name_is_exit_2   (count: 1)
- now: `{"profiles": {"p1": <no suites>, "p1": <good>}, ...}` gives `--check` `0 != 2`.
- wanted: `run_cli(--check)` returns 2. Docstring: "the loader is check_all.load_profiles (Task 2), and json.loads keeps the last copy of a repeated key, so the dropped copy never becomes a job".
- origin: NEW_CODE on ci/verification (`load_profiles` came with Task 2). progress.md:101.
- effect: robustness (a malformed config passes the check)
- size: S
- constraints: the change is in `load_profiles`, so `check_all --profile` also refuses such a file. Run guardrails/registry/tests/test_check_all.py. `load_profiles` raises `ValueError` naming the file, and both callers already turn that into exit 2. The real guardrails/registry/ci-profiles.json must still load (`ci_matrix.py --check` rc 0 today). A repeated key in `commands` or inside a profile: say whether the same rule applies.
- doubt: progress.md:101 filed it "below the floor" (it needs a duplicated key; the rendered workflow is the same). The ruling at progress.md:27 says "a malformed one must still give exit 2, never a pass", which favours fixing.
- after / same function as: none
- check: `cd guardrails/registry && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests -k test_duplicated_profile_name_is_exit_2 && $py -B -m unittest discover -s tests; done; cd ../.. && python3 -B guardrails/registry/ci_matrix.py --check`

### GB-01: guard-bash refuses a huge brace range quickly on Windows (Git bash) too
- wave: 3
- module: claude-hooks   source file: claude-hooks/kit/guards/guard-bash.sh   where: `split_words` (283-296). Line 287's subshell starts with `ulimit -t 2`, the only thing that stops `eval "w=( $1 )"` from expanding `{1..99999999}`.
- tests: claude-hooks/tests/test_guard_bash.py :: test_a_huge_brace_range_is_refused_quickly (line 118, `@unittest.skipIf(sys.platform == "win32", NO_CPU_LIMIT_ON_WINDOWS)`; a skip, not an expected failure)   (count: 1)
- now (from the code and the run record; not runnable here): Git bash does not enforce `ulimit -t`, so the eval expands without end. CI run 52715149082 (windows-latest) ran out check_all's 600 s in this test. Per the docstring, `subprocess.run`'s timeout kills only the bash launcher and then waits on the pipe the working bash still holds. On macOS the test passes today.
- wanted: `assertDecision(BLOCK, "echo {1..99999999}")` within 8 s (`assertLess(time.monotonic() - start, 8)`), on Windows as on POSIX.
- origin: the same on master (`git show 15a6e0f:claude-hooks/kit/guards/guard-bash.sh` line 287 is identical).
- effect: robustness. With kit/settings.example.json's hook config (`"timeout": 10, "onFailure": "block"`) the call is refused after 10 s, but the expanding bash is left running. It is not fail-open under that config.
- size: M (design choice: a limit that does not depend on `ulimit`, either a wall-clock watchdog that kills the eval subshell, or a refusal of brace ranges above a size before the eval, which must handle several ranges in one word, steps, and letter ranges)
- constraints: everything the guard refuses or allows today stays the same. The suite's brace and expansion tests pin that (`split_words` feeds `WORDS`/`NOGLOB`; `words_expanded` compares them). **cross-file at landing:** removing the `skipIf` at test_guard_bash.py:117 makes guardrails/registry/allowed-skips.txt:46 (`windows | claude-hooks | guard-bash.sh's CPU limit (ulimit -t) is not enforced by Git bash ...`) stale, and check_all fails a stale non-`*` line. The guard change, the decorator removal and the allowlist line removal go in one commit. If the fix does not work on Windows, the test hangs the windows job, as the docstring says, rather than failing.
- after / same function as: none
- check: **verified only by the Windows CI job** (profile `windows`: windows-latest, Python 3.14, suite claude-hooks; `.github/workflows/ci.yml` is generated from guardrails/registry/ci-profiles.json). Locally on POSIX, `cd claude-hooks && for py in python3 /usr/bin/python3; do $py -B -m unittest discover -s tests -k test_a_huge_brace_range_is_refused_quickly && $py -B -m unittest discover -s tests; done` proves only that nothing regressed where `ulimit -t` already works. Then `python3 -B guardrails/registry/ci_matrix.py --check`.

