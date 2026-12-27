# Capability Consolidation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the 147 single-file capabilities in `new-v3/capabilities/` into one core lib plus 25 mechanism libs under `libs/`, fixing all 70 verified defects test-first and losing none of the 2,735 tests.

**Architecture:**
- **`ground-rules` (Task 1)** enforces the six cross-cutting input rules once: empty input, non-finite numbers, repeated names, a lone string, canonical bytes, and escaped separators. It also holds the one verdict vocabulary, the two exception bases, and the shared property harness.
- **25 mechanism libs (Tasks 2–25)** each depend on `ground-rules` and nothing else. Each one is built the same way:
  1. `git mv` the capabilities and their tests in.
  2. Merge APIs where the spec says so.
  3. Add a contract suite and one named failing test per defect.
  4. Fix.
- **A test ledger** proves after every task that each of the 2,735 original tests still exists and passes.

**Tech Stack:** Python 3.9+ standard library only, `unittest`, git. Built on the migration plan's Part A tooling: `registry.json`, `build_registry.py`, `_kitpath.resolve`, `check_all.py`.

**Spec:** `docs/superpowers/specs/2026-12-25-capability-consolidation-design.md` (the design). Section numbers below (§1.3, §2.9 and so on) refer to it. Supporting documents:
- the reviews in `docs/reviews/2026-12-25-new-v3/batch-{1,2,3}.md`, cited as `b1 D7`, `b2 D18` or `b3 12`;
- `NEW-MODULES-ANALYSIS.md`, section "new-v3/capabilities".

**Where this sits in the whole effort:** step 3 of the order in `2026-12-19-module-layout-migration.md`, alongside the folds.
- **Prerequisite:** that plan's Parts A and B are merged, so `registry.json`, `_kitpath.resolve` and `check_all.py` exist on master.
- **Branch:** `refactor/capability-consolidation`, off master.
- **Before Part C:** this plan creates libs directly in `libs/`, so Part C has nothing of new-v3 left to move.

## Tasks already run on `refactor/folds` (Ruling R1)

The folds plan (`2026-12-25-folds`) needed nine of these tasks before its own, so they ran on its branch, `refactor/folds`, each just before the first folds task that used it (Ruling R1 in that run's `progress.md`). This plan's run must skip them and account for them at T26. The ranges below are from that `progress.md`:

| Task | Commits (BASE..last fix) |
|---|---|
| T1 `ground-rules` | 9563855..36fb245 |
| T4 | 6d1ae48..06bcbde |
| T5 | f173b66..bf2332f |
| T8 | 658508a..ce8613f |
| T10 | c9bdec9..102ffe6 |
| T13 | 945e187..82674e2 |
| T17 | 2df8585..ac55867 |
| T20 | 605749c..cff8272 |
| T24 | d18336f..15d100a |

Carried to T26 (close-out) from that run:
- Ruling R8: the optional cross-interpreter step in `check_all.py` (spec §3.3) belongs to T26.
- Delete `libs/ground-rules/tests/test_v3_ledger.py` together with the ledger.
- The folds run once recorded that Python 3.9 was "checked by reading only". That is superseded: its final review ran every lib and tool suite under `/usr/bin/python3` (3.9.6), and `python3 -B -m ground_rules.contract --interpreters python3 /usr/bin/python3 --all` exits 0 (it now selects only libs that carry `tests/test_contract.py`).

## Global Constraints

- Stdlib Python 3.9+ only. No third-party import, ever.
- A lib never calls `sys.exit`, never prints and never logs. It raises `InputError` (a ValueError, so exit 2 at a CLI) or `Unsatisfied` (not a ValueError, so exit 1) (§1.2).
- Anything that reads a clock takes `now`, and anything that resolves a path takes an explicit `root`. Generated output never contains an absolute path.
- Never default a verdict to pass. Empty, non-finite, duplicated, lone-string or unreadable input never yields PASS or a permissive action (§1.4).
- A lib lives at `libs/<kebab>/`, with its package at `libs/<kebab>/<snake>/` and its tests at `libs/<kebab>/tests/`. That keeps it two levels under `libs/`.
- `module.json` has `name` = `<kebab>`, `exports` with one key per submodule, and `depends_on: ["ground-rules"]` (empty for ground-rules itself). This follows the migration plan's Task 0 format.
- No lateral dependencies between mechanism libs. Combinations are packs (`packs/<name>.json`), not imports.
- No package or submodule name starts with `test` or shadows a stdlib module (`CONVENTIONS.md`).
- Every capability and its test file move with `git mv`, so history follows. Test files keep the capability's name, even when the capability merges into another submodule.
- The ledger total is exactly 2,735. A test may be `deleted` only where a row cites a decision by Malik.
- Every verified defect gets a named failing test before its fix: `test_<defect-id>_<short>`, for example `test_b1_D9_nat64_is_private`.
- Run Python with `-B`. Never open the network or run a vendor CLI in tests.
- Pattern-library updates go through a librarian agent, never by hand.
- `registry.json` is regenerated with `build_registry.py --write` in every commit that adds a lib.

## Rulings on the spec's open questions (§7)

The plan follows the spec's recommendation on each. Malik confirmed all seven on 2026-12-25.

| # | Question | Ruling taken | Task affected |
|---|---|---|---|
| 1 | Package layout and import bootstrap | (a): kebab folder with the package inside. Tests find their dependencies through `tests/_libpath.py`, which calls `_kitpath.resolve`. | Task 1, then every task |
| 2 | tool_schema: delete or fix | Fix: the fetch reports the version it served | Task 25 |
| 3 | check_executed: is any success enough? | Add `started_at: float` to `Run`. The latest run per name decides, and an in-progress rerun gives not-completed. | Task 24 |
| 4 | fixture_provenance with `synthetic=False` | Requires `vouched_by` | Task 16 |
| 5 | Does `spend` build on `budgets`? | Yes, for the identity-counted cap. The folds plan decides the rest. Implemented by folds Task 21: `spend.memory.Spend` counts calls through `budgets.run_budget`. | none here |
| 6 | Packs | `privacy` += disclosure, untrusted-input; `scaffolding` += testgate; new `delivery` and `review` packs | Task 26 |
| 7 | peer_guard WAIT | Add `WAIT`, not permissive | Task 7 |

## Review Focus

1. **A lib escapes the contract suite by not registering a function.** Expected: property P11 fails on any public function that is neither a Subject nor exempt with a reason. Pinned in Task 1 by `test_unregistered_public_function_fails`.
2. **The harness itself cannot fail.** A property that is green against broken code proves nothing. Expected: each of P1–P11 reports a deliberately broken fake. Pinned in Task 1 by one `test_property_P<n>_catches_broken_fake` per property.
3. **A test is lost in a move or merge.** Expected: `v3_ledger.py check` exits 1 when an `old_id` has neither a pending nor a new id. Pinned in Task 1 by `test_missing_moved_test_fails`, and run at the end of every task.
4. **A digest changes by interpreter or hash seed.** Expected: P6 runs a subprocess per seed, P7 compares against committed literals, and a named interpreter that is missing fails rather than skips. Pinned in Task 1 by `test_seed_digests_differ_is_caught` and `test_missing_interpreter_fails`.
5. **A rebased exception turns a FAIL into exit 2, or the reverse.** Expected: every former verdict exception is an `Unsatisfied` subclass, and every former input exception an `InputError` subclass (§1.2 lists both). Pinned in each lib's contract suite by `test_exception_bases`, which the harness generates from `VERDICT_EXCEPTIONS` and `INPUT_EXCEPTIONS` declared in the lib's `__init__`.

---

## Task 1: `ground-rules`, the contract harness, and the test ledger

**Files:**
- Create: `libs/ground-rules/module.json` (`name: ground-rules`, `depends_on: []`), `libs/ground-rules/README.md`
- Create: `libs/ground-rules/ground_rules/__init__.py`, `errors.py`, `require.py`, `verdict.py`, `contract.py`
- Move: `git mv new-v3/capabilities/canonical_json.py libs/ground-rules/ground_rules/canonical.py`, and its test to `libs/ground-rules/tests/test_canonical_json.py`
- Create: `libs/ground-rules/tests/_libpath.py`, `test_errors.py`, `test_require.py`, `test_verdict.py`, `test_contract.py`
- Create: `new-v3/v3_ledger.py`, and `docs/superpowers/plans/v3-test-ledger.tsv`
- Modify: `new-new/_integration/golden-drift.json`. Add the group `libpath`, with canonical `libs/ground-rules/tests/_libpath.py`.

**Interfaces:**
- Produces, exactly as specified in the spec (later tasks rely on these names):
  - §1.2 `errors`: `InputError(ValueError)`, `EmptyInput`, `NonFinite`, `DuplicateName(.names)`, `LoneString`, `NotCanonical`, and `Unsatisfied(Exception)` taking `(message, *, verdict=FAIL, result=None)`.
  - §1.3 `require`: `require_nonempty`, `require_finite`, `require_finite_or_none`, `require_count`, `require_sequence_not_str`, `require_unique_names`, `require_names` and `time_fault`, with those exact signatures.
  - §1.4 `verdict`: `PASS`, `INCONCLUSIVE`, `UNREADABLE` and `FAIL`; `VERDICTS`; `worst`; `from_counts`; `exit_code`; `check_vocabulary`; `check_permissive`.
  - §1.5 `canonical`: `canonical`, `encode`, `digest` (`"sha256:<hex>"`), `bytes_digest`, `encode_parts`, `parts_digest` and `escape_join`.
  - §3.2 `contract`: `Param`, `ROLES`, `Subject`, `contract_tests(subjects, *, package, exempt) -> load_tests hook`, `seed_digests`; and the CLI `python3 -m ground_rules.contract --interpreters ... (--lib NAME ... | --all)`. `--all` runs every registered lib that depends on ground-rules.
  - `_libpath.py`: on import, puts this lib's folder and every lib in its `module.json` `depends_on` (resolved through `_kitpath.resolve`) on `sys.path`. It finds `_kitpath` by walking up to `registry.json`.
  - `v3_ledger.py`:
    - `build` writes the TSV from `unittest.defaultTestLoader.discover("new-v3/capabilities/tests")`, all rows `pending`.
    - `check` applies rules 1–4 of §4.2 and exits 0, 1 or 2. `check --final` also requires `pending == 0`.
    - `set --old-id ID --new-id ID --status S [--note N]` updates one row; `--from-map FILE` does a batch.

- [ ] **Step 1: Build the ledger before anything moves.** Run `python3 -B new-v3/v3_ledger.py build`. Expected: `v3-test-ledger.tsv` has 2,735 data rows, all `pending`. Then run `python3 -B new-v3/v3_ledger.py check`. Expected: exit 0.
- [ ] **Step 2: Write the failing tests for `errors`, `require` and `verdict`.**
  - `test_unsatisfied_is_not_value_error`
  - `test_input_errors_are_value_errors`
  - `test_require_finite_rejects_nan_inf_bool_str`
  - `test_require_count_floor_one_rejects_zero` (b1 D4's root)
  - `test_require_sequence_not_str_rejects_str_bytes_mapping`
  - `test_require_unique_names_lists_every_repeat_in_first_seen_order`
  - `test_require_unique_names_casefold` (b1 D22's root)
  - `test_require_names_rejects_blank_and_empty`
  - `test_time_fault_missing_nonfinite_future`
  - `test_worst_empty_is_inconclusive`
  - `test_worst_unknown_raises`
  - `test_fail_outranks_unreadable`
  - `test_from_counts_zero_checked_is_inconclusive`
  - `test_exit_code_only_pass_is_zero`
  - `test_check_vocabulary_unmapped_state_raises`
- [ ] **Step 3: Move `canonical_json`, keeping its tests green.** `git mv` the file and its test. Change the test import to `import _libpath` plus `from ground_rules import canonical as cj`. Run `python3 -B -m unittest discover -s libs/ground-rules/tests -t libs/ground-rules`. Expected: the 22 moved tests pass. Then mark them `moved` with `v3_ledger.py set`.
- [ ] **Step 4: Write the failing defect and digest tests for `canonical`.**
  - `test_b1_D3_key_collision_raises` (`{1:'a','1':'b'}` raises `NotCanonical`)
  - `test_b1_D3_default_compares_type` (`{'k':True}` with `defaults={'k':1}` keeps `k`)
  - `test_sets_sort_by_encoded_bytes`
  - `test_digest_is_algorithm_prefixed`
  - `test_encode_parts_distinct_for_collision_pairs`, using every pair in §3.3 P8
  - `test_escape_join_round_trips_sep_and_escape`
  - `test_golden_digests`, against literals committed in the test file

  Run them. Expected: they FAIL.
- [ ] **Step 5: Implement `errors`, `require`, `verdict` and the `canonical` changes (§1.5, "Changes from canonical_json").** Run the suite. Expected: PASS.
- [ ] **Step 6: Write the failing harness tests (`tests/test_contract.py`).** For each property P1–P11 there is one `test_property_P<n>_catches_broken_fake`. Each runs `contract_tests` over a tiny fake package whose single function breaks exactly that property. The breaks are:
  - P1: passes on empty;
  - P2: NaN reads as within;
  - P3: a future timestamp reads as fresh;
  - P4: the last duplicate wins;
  - P5: it iterates a string;
  - P6: it hashes a set in iteration order;
  - P7: it returns a literal that differs from golden;
  - P8: it joins with `|`;
  - P9: it raises TypeError;
  - P10: it has an unmapped state;
  - P11: it has an unregistered public function.

  Each test asserts that the generated suite reports failures. Also write:
  - `test_unregistered_public_function_fails`
  - `test_exempt_needs_a_reason`
  - `test_seed_digests_differ_is_caught`
  - `test_missing_interpreter_fails`
  - `test_valid_call_must_pass` (a Subject whose `valid` call does not judge PASS is a harness error)

  Run them. Expected: they FAIL.
- [ ] **Step 7: Implement `contract.py` (§3.2, §3.3).** P6 runs `sys.executable -I -c` once per seed, with `PYTHONPATH` taken from the parent's `sys.path`. The `--interpreters` CLI fails on an interpreter that is missing. Run the suite. Expected: PASS.
- [ ] **Step 8: Contract suite for ground-rules itself.** Register `canonical.digest`, `parts_digest` and `escape_join` as Subjects with `golden` values, and every `require_*` as a Subject. Run the suite. Expected: PASS. P11 must find no unregistered function.
- [ ] **Step 9: Ledger tests.** In `libs/ground-rules/tests/test_v3_ledger.py` (it imports `new-v3/v3_ledger.py` by path), write:
  - `test_missing_moved_test_fails`
  - `test_total_must_be_2735`
  - `test_duplicate_new_id_fails`
  - `test_deleted_needs_decision_note`
  - `test_failing_new_id_fails`
  - `test_malformed_ledger_exits_2`

  Implement until they pass.
- [ ] **Step 10: Register and verify.** Run, in order:
  - `python3 -B guardrails/registry/build_registry.py --write`
  - `python3 -B new-v3/v3_ledger.py check` (exit 0)
  - `cd new-v3/capabilities && python3 -B -m unittest discover -s tests`. Expected: 2,713 tests (2,735 minus the 22 moved), and `approval_digest` now imports through ground-rules, as the spec's Facts note.
  - `python3 -B check_all.py --fail-on-skip`. Expected: exit 0.

  `approval_digest` is the only capability that imports `canonical_json`. Point it at `ground_rules.canonical` with a temporary `sys.path` line, which Task 8 removes when it moves.
- [ ] **Step 11: Commit** with the message `libs/ground-rules: core rules, verdicts, canonical form, contract harness, test ledger; fix b1 D3`.

---

## Tasks 2–25: the mechanism libs

Every lib task has the same steps (§5.2). The task blocks below give only what differs: the files, the spec section that is its requirements, the API merges and test inversions, the defects, and the rulings.

**Steps in every lib task:**
- [ ] **Step 1: Scaffold.** Create `libs/<lib>/module.json`, `libs/<lib>/<pkg>/__init__.py` and `libs/<lib>/tests/_libpath.py` (a copy; add it to the `libpath` drift group). `__init__` must:
  - export submodule names only;
  - declare `VERDICT_OF` and/or `PERMISSIVE` (§1.4 table, the rows for this lib's capabilities);
  - declare `VERDICT_EXCEPTIONS` and `INPUT_EXCEPTIONS` (§1.2 lists).
- [ ] **Step 2: Move.** `git mv` each capability to `libs/<lib>/<pkg>/<submodule>.py` and each test to `libs/<lib>/tests/test_<capability>.py`. Fix the imports. Rebase exceptions onto `InputError` or `Unsatisfied`, keeping the class names. Run `python3 -B -m unittest discover -s libs/<lib>/tests -t libs/<lib>`. Expected: the moved count passes. Then mark those tests `moved` in the ledger.
- [ ] **Step 3: Merge APIs** where the block says so. Re-point the merged tests (`rewritten`) or invert them (`inverted`, with the note naming the defect). Run the suite. Expected: PASS.
- [ ] **Step 4: Red.** Write `tests/test_contract.py`, registering every public function (§3.2), and one named failing test per defect listed. Run the suite. Expected: FAIL. Record the red count in the task report.
- [ ] **Step 5: Green.** Fix each defect, replacing per-file guards with `ground_rules.require_*` and `ground_rules.canonical`. Then run:
  - the lib's suite. Expected: PASS.
  - `python3 -B new-v3/v3_ledger.py check`. Expected: exit 0.
  - `python3 -B guardrails/registry/build_registry.py --write`
  - `python3 -B check_all.py --fail-on-skip`. Expected: exit 0.
- [ ] **Step 6: Commit** with the message `libs/<lib>: consolidate <n> capabilities; fix <defect ids>`. The message body gives the new-test count: contract cases plus named defect tests.

The order puts security and state-destroying defects first. After Task 1 the libs are independent, but they still run one at a time, so the ledger and the registry never conflict.

### Task 2: `untrusted-input` (§2.17)
- Members: `remote_command`, `sql_identifier`, `address_guard`, `field_allowlist`. 91 tests.
- Defects:
  - b1 D9: NAT64 `64:ff9b::/96` and IPv4-compatible `::a.b.c.d` are judged by their embedded IPv4 address.
  - b1 D22: the identity guard casefolds and strips `_` and `-`.
  - b3 12 (`sql_identifier`): a lone string raises `LoneString`.

### Task 3: `disclosure` (§2.18)
- Members: `privacy_scan`, `public_projection`, `redact_or_fail`, `secret_sink`, `opaque_failure`. 93 tests.
- Defects:
  - b2 D22: the placeholder is inserted literally (a function replacement, not a template), and a bad placeholder raises `InputError`.
  - b2 D24: blank-only identifiers raise `EmptyInput`.
  - b2 D26: a non-scalar under `True` raises.
  - b2 D31: `test_opaque_failure.py:54` uses the 3.9-safe `format_exception(type(e), e, e.__traceback__)`. This is a test fix, so the row is marked `rewritten`.
  - b3 3: bytes are decoded, Mappings and sequences are walked, and other types raise.

### Task 4: `artifacts` (§2.19)
- Members: `artifact_evidence`, `deterministic_archive`, `immutable_archive`, `set_manifest`, `generated_artifact`, `step_binding`. 106 tests.
- Split `tests/test_capabilities.py`: `TestArtifactEvidence`, 12 tests, goes to `test_artifact_evidence.py`. The other 9 tests go in Task 9.
- Defects:
  - b1 D12: `normalise_newlines` defaults to False. Invert `test_deterministic_archive.test_crlf_sources_give_the_same_bytes_as_lf`.
  - b1 D14: `verify` refuses any path that resolves outside `root`.
  - b2 D28: error types are rebased.
  - b3 7: duplicate observed names raise `DuplicateName`.
- Hashing goes through `ground_rules.bytes_digest`.

### Task 5: `static-scan` (§2.14)
- Members: `experiment_quarantine`, `oracle_independence`, `monolith_pin`, `unfalsifiable_test`, `effect_adjudication`, `gate_command`, `merge_lint`. 132 tests.
- Defects:
  - b1 D15: every command in the segment is adjudicated, including substitutions, background `&` and backticks. Unparseable input is denied.
  - b1 D20: quarantine compares full dotted prefixes.
  - b1 D25: unreadable or malformed files are findings.
  - b2 D11 (§2.14 `merge_lint` notes).
  - b2 D12: the digest comes from a version-independent normalised token stream, not `ast.dump`. It gets a P7 golden.
  - b2 D14: aliases and `from sys import ...` are tracked.
  - b3 16: `assertIsInstance` and `pytest.raises` count as assertions, and a syntax error is a finding.
- Later home: `merge_lint` moves to sql-lint, as a fold (§6). Done in folds Task 31: static-scan now has 6 members. The closed ledger TSV gets a note row for each moved test file, with no status change, saying where the tests went.

### Task 6: `decisions` (§2.10)
- Members: `decision_merge`, `gap_register`, `decide_number`, `carry_forward`. 74 tests.
- Defects:
  - b1 D2: rows are keyed by `(key, version)`.
  - b1 D10: supersede cycles are refused, and landing one branch twice returns the same number.
  - b1 D24: `open_item` carries the register's prefix and width.

### Task 7: `effects` (§2.5)
- Members: `submission_ledger`, `may_have_landed`, `landed_assertion`, `revision_guard`, `leased_claim` + `subject_claim` (→ `claims`), `peer_guard`, `escalate_once`. 138 tests.
- Merge: `effects/claims.py`, per §2.5. `test_leased_claim.py` and `test_subject_claim.py` are re-pointed (`rewritten`).
- Defects:
  - b2 D28: error types are rebased.
  - b3 14: `confirm` raises unless the remote id is unchanged.
- Ruling 7: add the `WAIT` action to `peer_guard`.

### Task 8: `content-pins` (§2.9)
- Members: `approval_digest` + `review_hash` (→ `approval`), `config_cache_key`, `descriptor_identity`, `intent_pin`, `version_lock`, `chain_verify`. 136 tests.
- Merge: `content_pins/approval.py`, per §2.9. Remove the temporary `sys.path` line from Task 1.
- Defects:
  - b1 D1: `verify(records, *, digest_of)` recomputes each digest, and a checkpoint past the end raises.
  - b1 D5: a mark that recorded upstream digests needs `upstream` supplied.
  - b1 D8 and b3 9: digests go through `ground_rules.digest`.
  - b3 13 (`version_lock`): an empty current lock is inconclusive.

### Task 9: `verdicts` (§2.1)
- Members: `verdict_rollup` (→ `grade`), `fail_closed_rollup` (→ `fail_closed`), `evaluated_scope`, `attested_verdict`, `coverage_denominator`, `checked_population`, `step_outcome`. 124 tests.
- From `tests/test_capabilities.py`, take `TestWorst`, `TestBand` and `TestRollup` (9 tests) into `test_verdict_rollup.py`, then delete the emptied file.
- Defects:
  - b1 D4: floor < 1 raises.
  - b1 D18: duplicate outcomes raise.
  - b1 D21: duplicate rules raise.

### Task 10: `evidence` (§2.2)
- Members: `evidence_rollup`, `witness_quorum`, `refutation`, `provenance_origin`, `engine_attestation`, `prefilter_parity`, `verdict_tripwire`. 114 tests.
- Defects:
  - b1 D16: a missing `result` record is inconclusive.
  - b1 D19: evidence is collapsed by source.
  - b2 D19: zero positives is undersampled.
  - b3 13 (`verdict_tripwire`): zero cases is inconclusive.
- Later home: `engine_attestation` moves into llm-eval (§6). Done in folds Task 32: evidence now has 6 members. The closed ledger TSV gets a note row for each moved test file, with no status change, saying where the tests went.

### Task 11: `remote-truth` (§2.3)
- Members: `absence_verdict`, `endpoint_proof`, `stable_paging`, `freshness_window`, `vouched_freshness`, `decay_pin`, `hook_liveness`. 122 tests.
- Defects:
  - b1 D13, b1 D23 and b2 D2: these go through `time_fault` and `require_finite`. Add the `idle` state for a heartbeat with `ran_checks=0`.
  - b2 D3: `check_all` reports the expected name and flags a mismatched heartbeat name.

### Task 12: `polling` (§2.4)
- Members: `settle`, `deploy_certify`, `readiness`, `verified_escalation`, `stream_reducer`. 91 tests.
- Defects:
  - b1 D11: `deploy_certify` fixes as §2.4 specifies.
  - b2 D21: an unobserved forbidden signal is not ready.

### Task 13: `budgets` (§2.6)
- Members: `sub_deadline`, `nested_budget`, `deadline_read`, `headroom`, `threshold_margin`, `capacity_preflight`, `run_budget`, `usage_meter`. 150 tests.
- Defects:
  - b2 D1, b2 D13 (an equal pair is its own finding), and b3 15: these go through `require_finite`.
  - b3 2: `load(table, *, min_margin=0.0)`. The margin must be above `min_margin` and smaller than the value's magnitude (§2.6).
  - b3 12 (`run_budget`): a lone string raises.

### Task 14: `destructive-guard` (§2.7)
- Members: `destructive_plan`, `destructive_replace`, `blast_radius`, `shrink_gate`, `held_removal`, `one_way_verb`. 106 tests.
- Defects:
  - b1 D7: `permitted` is at most the population.
  - b2 D5: no named sources raises `EmptyInput`.
- Later consumer: the planned mass-change cap.

### Task 15: `monotonic` (§2.8)
- Members: `accepted_baseline`, `shrink_ratchet`, `loosening_audit`, `pointer_publish` + `published_pointer` (→ `pointer`), `watermark_advance`. 113 tests.
- Merge: `monotonic/pointer.py`. Invert `test_published_pointer.test_republishing_the_same_version_is_refused` (b2 D18c).
- Defects:
  - b2 D10: knobs are matched whole-word against their declared names.
  - b2 D18: retained prefixes are de-duplicated.
  - b3 8: a `None` side is unreadable.

### Task 16: `repo-hygiene` (§2.15)
- Members: `ignore_contract` + `harness_reachability` (→ `tracked_index`), `history_sweep`, `fixture_provenance`. 68 tests.
- Merge: one gitignore matcher in `tracked_index`.
- Defects:
  - b2 D4: duplicate declared revisions raise.
  - b2 D7: an anchored `/build` matches `build/...` at the root only.
- Ruling 4: `synthetic=False` requires `vouched_by`.

### Task 17: `temporaries` (§2.11)
- Members: `temporary_lifecycle`, `suppression_hygiene`, `exception_register`, `deferral_markers`, `plan_status`, `owner_sweep`. 116 tests.
- Defects:
  - b2 D17: the vague-condition test matches words, and dates compare as dates.
  - b3 11: "matched nothing" is judged per rule.
- Later fold: feature-flags `flags_lint` switches to `temporary_lifecycle`.

### Task 18: `reconcile` (§2.12)
- Members: `link_graph`, `reciprocity`, `parent_forest`, `catalog_parity`, `router_reachability`, `dead_definition`, `dead_flag`, `propagation_diff`. 131 tests.
- Defects:
  - b2 D25: no relation kinds declared raises, and an empty diff is inconclusive.
  - b3 13 (`router_reachability`): empty input raises.

### Task 19: `doc-facts` (§2.13)
- Members: `doc_claims`, `hand_count`, `enumeration_anchor`, `clause_sync`, `stale_comment`, `supersession_sweep`, `unfilled_slot`. 125 tests.
- Merge: `hand_count.suspect_counts` and `doc_claims.counts_claimed` share one detector (§2.13).
- Defects:
  - b1 D17: the id token stops at punctuation.
  - b3 1: a trailing comment is compared with its own line.
  - b3 10: a term with non-word edges is matched with lookarounds.
  - b3 13 (`unfilled_slot`): zero files is inconclusive.
  - b3 17: template markers are suffix matches.

### Task 20: `rows` (§2.21)
- Members: `rowset_fingerprint`, `key_fitness`, `batch_envelope`, `keyed_random`, `quantity`. 113 tests.
- Defects:
  - b1 D6 and b2 D9: these use `encode_parts`.
  - b2 D20: `Quantity` is no longer a tuple, and comparison across units raises.
  - b2 D23: empty input is undersampled, and keys are repr-safe.
  - b2 D28: error types are rebased.
  - b3 4: rows use `escape_join`.
  - b3 5: bucket sums are order-independent (`math.fsum` over sorted values).
  - b3 6: a non-finite metric raises `NonFinite`.
- Later fold: recon adds `REPLACE` escaping on the SQL side.

### Task 21: `names` (§2.16)
- Members: `qualified_name`, `segment_prefix`, `single_root`, `path_budget`, `secret_alphabet`. 110 tests.
- Defects:
  - b2 D16: a name that fits is returned unchanged, and distinct inputs never collide (append a short `parts_digest` when sanitising changed the name).
  - b2 D28: error types are rebased.
  - b3 12 (`single_root`): a lone string raises.

### Task 22: `params` (§2.22)
- Members: `parameter_contract`, `template_params`, `parameter_registry`, `spec_loader`. 91 tests.
- Defects:
  - b2 D15: a row whose `valid_from` is in the future is not in force, and `as_of` is required.

### Task 23: `ledgers` (§2.23)
- Members: `result_envelope`, `partial_batch`, `fitness_envelope`, `fidelity_ledger`, `translation_ledger`, `scope_stamp`, `precondition_ledger`. 132 tests.
- Defects:
  - b3 12 (`scope_stamp`): a lone string raises.
  - b3 13 (`result_envelope`, `translation_ledger`): empty input is inconclusive and not emittable.

### Task 24: `testgate` (§2.24)
- Members: `junit_gate` (→ `junit`), `test_report_gate` (→ `report_gate`), `suite_floor`, `check_executed`, `gate_harness`, `refusal_registry`, `blind_scanner`. 128 tests.
- Merge: one judge, `report_gate.Gate`. `junit` becomes a parser into `Counts`.
- Defects:
  - b2 D6: nested suites are counted once, and per-case `<skipped/>` counts.
  - b2 D28: error types are rebased.
  - b3 13 (`suite_floor`): empty input is inconclusive.
- Ruling 3: `Run.started_at`, and the latest run decides.
- Later fold: `deploy_evidence.junit_summary` switches to `junit`.

### Task 25: `compat` and `issue-codes` (§2.20, §2.25)
- Members:
  - `compat`: `three_stage_ladder`, `version_skew`, `tool_schema`, `lazy_dependency`;
  - `issue-codes`: `issue_catalogue`, `refusal`.
  - 109 tests.
- Two libs, two commits.
- Defects:
  - b2 D8: a blocking ERROR without `http_status` raises at declaration, and `Issue.detail` is fixed as §2.25 says.
  - b2 D28: error types are rebased.
- Ruling 2: `tool_schema`'s fetch returns the version it served, which makes `StaleSchema` reachable. Add the test `test_stale_schema_is_reachable`.

---

## Task 26: Close-out

- [ ] **Step 1:** Run `python3 -B new-v3/v3_ledger.py check --final`. Expected: exit 0, `pending == 0`, `deleted == 0`, and moved + rewritten + inverted == 2,735. Save its summary output for Step 4.
- [ ] **Step 2:** Move the contract text from `new-v3/capabilities/README.md` into `libs/ground-rules/README.md`, as "The capability contract", updated for libs. Remove the README's paste-in framing, because libs are imported and packs export them. If migration Part C has already created `standards/`, write it as `standards/CAPABILITY-CONTRACT.md` instead and link it from the README.
- [ ] **Step 3:** Run `git rm -r new-v3/capabilities new-v3/v3_ledger.py`. Keep `docs/superpowers/plans/v3-test-ledger.tsv` as the record.
- [ ] **Step 4:** Edit `NEW-MODULES-ANALYSIS.md`, section "new-v3/capabilities": "Done at <commit>: 26 libs, 70 defects fixed, ledger 2,735 accounted for", with the Step 1 summary pasted in.
- [ ] **Step 5:** Add packs per Ruling 6: edit `packs/privacy.json` and `packs/scaffolding.json`, and create `packs/delivery.json` and `packs/review.json`. `packs/privacy.json` may already exist from folds Task 19; edit it rather than create it. `packs/ai.json` is the folds plan's. If Part D has not yet created `packs/`, create the files in its format (`{"name", "modules": [...]}`) and note in Part D's Task 13 that they exist.
- [ ] **Step 6:** Run, in order:
  - `python3 -B guardrails/registry/build_registry.py --write`
  - `python3 -B check_all.py --fail-on-skip`. Expected: exit 0.
  - `python3 -B -m ground_rules.contract --interpreters python3.9 python3 --all`. Expected: exit 0. If `python3.9` is not installed, the run fails. Install it, or record in the analysis doc that P7 was checked only against the committed literals.
- [ ] **Step 7:** Commit with the message `new-v3: capabilities consolidated into libs/; ledger closed`.
- [ ] **Step 8:** Ask a librarian to update `projects/productivity-aids.md` and to commit and push the library:
  - **Adopt rows:** move the 86 capability rows from `candidate` to `adopted` only for libs whose contract suite and named defect tests are green, citing `libs/<lib>/`. A row stays `candidate` where no kit module consumes the lib yet, unless the README's definition of `adopted` covers library code with no consumer; the librarian decides by that definition.
  - **Avoids rows:** move the 45 defect rows and the 7 class rows from `seen` to `countered`, each naming its named test or the contract property that pins it.
  - **The patterns behind this plan:** `each-suite-tests-only-the-default-its-module-owns` becomes countered, and `shared-property-suite-run-over-every-implementation` becomes adopted, naming `ground_rules/contract.py` and `test_property_P*_catches_broken_fake`.

## Changes to other plans

- `2026-12-19-module-layout-migration.md`, the order block, step 3: add "and the capability consolidation (`2026-12-25-capability-consolidation.md`), after the folds' shared prerequisites". In Part C Task 12, add `libs/ground-rules` and the 25 mechanism libs to what already sits in `libs/`, with nothing to move.
- The folds plan is `2026-12-25-folds.md`: F1–F6 are its Tasks 25–30, merge_lint is Task 31 and engine_attestation is Task 32. Task 26 Step 5 here edits `packs/privacy.json` if folds Task 19 already created it; `packs/ai.json` belongs to the folds plan. Ruling 5 is implemented by folds Task 21.
