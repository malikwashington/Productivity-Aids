# Review of batch 2 (49 capabilities, gate_harness .. refusal)

Scope: `new-v3/capabilities/<name>.py`, tests in `new-v3/capabilities/tests/`. Nothing in the repo was changed.
Tests: the 49 batch test modules (926 tests) pass on Python 3.14 and 3.11. On 3.9 (README says 3.9+) one test fails: see D31.
Repros: scripts in `repro/batch-2/` (`r1.py` .. `r6.py`), run as `python3 -B -I rN.py` from that dir; each printed line is labelled with the R-id quoted below.
Overlap vocabulary: `duplicate` = same mechanism exists in a module; `partial` = module has a weaker/narrower version; `would-serve` = no copy, a named module should consume it; `none`.
Counts: duplicate 1, partial 12, would-serve 19, none 17 (total 49).

## Table

| capability | what it does | overlap (kind: module/file) | placement | contract issues |
|---|---|---|---|---|
| gate_harness | Drives a gate with synthetic records through an injected `invoke`, with the gate path overridable; garbage sweep on exit codes; `prove_suite_can_fail` against a broken copy | none (devtools/testkit.py is the nearest host); caps: unfalsifiable_test, blind_scanner | libs/ (devtools) | none |
| generated_artifact | Compares rendered vs present bytes into stale/missing/orphaned/matching, CRLF-normalised | duplicate: `new stuff/knowledge-pack/knowledge_pack.py` `cmd_verify` (369-393: STALE/MISSING/ORPHAN, no newline handling); narrower: `new-new/handover-pack/handover_pack.py:480` `stale_generated` | libs/ | raises TypeError not ValueError on non-bytes (:141) |
| hand_count | `duplicate_files` (same path, same digest under 2 roots) and `suspect_counts` (integer near a population word) | partial: `new-new/golden-run` drift check of copied helper files; cap `doc_claims.counts_claimed` is the same prose-count mechanism | libs/ (or tools/ docs check) | none |
| harness_reachability | Required files must be tracked, not ignore-matched, and free of home-rooted paths | would-serve: `new-new/git-hooks/hook_runner.py` (uses `ls-files`); same `_matches` as ignore_contract | libs/ | none; D7 |
| headroom | Banded distance-to-ceiling reading (ok/warn/critical/exceeded) with optional runway from previous value | none; caps threshold_margin, run_budget, usage_meter, capacity_preflight; `llmkit/toolbudget.py` enforces caps but reports no bands | libs/ | NaN reads as ok (D1) |
| held_removal | Hold/release/clear state machine: N consecutive complete reads of the same set digest before a removal is released | none; cap shrink_gate, destructive_plan | libs/ | releases on empty `named_sources` (D5) |
| history_sweep | Adjudicates a scan over revisions: INCOMPLETE if any declared revision unscanned or object unreadable; findings carry path+kind only | would-serve: `claude-hooks/kit/secrets-scan`, `new-new/git-hooks` (neither scans history); caps blind_scanner, coverage_denominator | libs/ (consumed by a guardrail) | duplicate declared revisions give CLEAN (D4) |
| hook_liveness | Heartbeat staleness/version check so a guard that stopped running cannot report clean; `check_all` iterates the expected set | would-serve: `new-new/git-hooks`, `new-new/env-doctor`; caps blind_scanner, check_executed | libs/ | NaN reads LIVE (D2); keyed by wrong name (D3) |
| ignore_contract | Compares tracked paths to ignore patterns; also flags secret-shaped basenames and editor lock files | would-serve: `new-new/git-hooks/hook_runner.py`, `claude-hooks/kit/secrets-scan`, `repo-bootstrap`; duplicates harness_reachability's `_matches` | libs/ (guardrails/git consumer) | D7 |
| immutable_archive | Refuses to write a name that already holds different bytes; same bytes = SKIP; per-name override | would-serve: `new-new/artifact-attest`, `deploy-promote` (no existence check); partial: `new-new/release-version/release.py:320` (tags only); caps version_lock, deterministic_archive | libs/ | `AlreadyPublished` is an Exception not ValueError (by design); TypeError on non-bytes |
| intent_pin | Reduces a structure to key-path to kind, masks placeholder-shaped scalars, compares/hashes shapes | partial: `llmkit/structdiff.py` (canonical form, digest, path-wise differences, no placeholder masking); would-serve `new-new/golden-run` drift check, `config-contract` | libs/ | none |
| issue_catalogue | Closed code catalogue as the only constructor of an Issue (severity/status from declaration, literal messages, three-way reconcile) | none; cap overlap: refusal (closed reason codes) | libs/ | `UndeclaredCode` is KeyError; D8 |
| junit_gate | Totals JUnit XML, refuses nothing-ran / over-skip-budget / unparseable / contradictory | partial: `new-new/deploy-evidence/deploy_evidence.py:417` `junit_summary` (no skipped, no zero-run refusal, direct children only); would-serve `new-new/ci-entrypoint`; cap test_report_gate (same gate, summary-line input) | libs/ | does I/O in `read_reports` (documented, takes `root`); D6; OverflowError on `inf` |
| key_fitness | Checks that a declared write key is unique in the input rows; reports duplicate values | partial: `new-new/dq-assert` (SQL `unique` check on a table); `load-patterns` dedupes by key | libs/ | empty rows give ok (D24) |
| keyed_random | Per-entity `random.Random` seeded from sha256(seed, key, purpose); `provenance()` records algorithm | partial: `new-new/synth-data/synth_data.py:77` `rng_for` (same sha256 of `\x1f`-joined parts, keyed by table/column, digest truncated to 8 bytes so streams differ) | libs/ | D9 |
| landed_assertion | Compares the remote read-back identity to what was sent: LANDED/UNCHANGED/MISSING/DIVERGED | would-serve: `new-new/deploy-evidence`, `deploy-promote`, `smoke-probe`; caps may_have_landed, settle, submission_ledger | libs/ | `unlanded` not in `__all__` |
| lazy_dependency | Deferred, cached import of an optional dependency with an install hint | none | libs/ | catches every Exception at import and relabels it MissingDependency (suspected S3) |
| leased_claim | Classifies a refused claim into ACQUIRED/DUPLICATE/BUSY (unknown = BUSY); lease length bounds | would-serve: `new-new/webhook-intake` (lease/ack queue), `workflow-runner` (idempotency keys); cap subject_claim | libs/ | `{}` prior reads DUPLICATE (S4); `inf` gives OverflowError |
| link_graph | Reconciles declared registry vs present tree vs links: ghosts, dangling edges, orphans, containment closure | partial: `utilities/markdown-checks/check-body-links.py` (dangling only); caps catalog_parity, router_reachability, reciprocity | libs/ | none |
| loosening_audit | Flags a numeric knob moved in its permissive direction between before/after lines | none; caps shrink_ratchet, threshold_margin, accepted_baseline, suppression_hygiene (same class, other mechanisms) | libs/ (guardrail consumer) | D10 |
| may_have_landed | Classifies one attempted effect LANDED / NOT_LANDED / MAY_HAVE_LANDED from a persisted plan and an error | would-serve: `new-new/workflow-runner` (irreversible steps), `notify`; caps landed_assertion, submission_ledger, step_outcome | libs/ | none |
| merge_lint | Lexical lint: MERGE without NOT MATCHED BY SOURCE, INSERT OVERWRITE without column list | partial: `new-new/sql-lint/databricks/rules.py` (`insert-overwrite-all` only: partition rule, no MERGE rule); `load-patterns` emits the safe forms | libs/ (lives as a sql-lint rule: guardrails/ci) | D11 |
| monolith_pin | Per-function AST digest pin of a file that cannot be imported; diff of two pins | none; cap approval_digest (digest of items) | libs/ | SyntaxError not ValueError (D12) |
| nested_budget | Checks that an outer timeout budget exceeds the worst case of nested budgets, with repeats | would-serve: `new-new/pipeline-lint` (flags missing timeouts only), `workflow-runner` (timeout x retries); cap sub_deadline | libs/ | D13 |
| one_way_verb | Higher quorum, cooling window and approval age for one-way steps; others withheld by name | would-serve: `new-new/workflow-runner` approval steps (no quorum), `change-window`; caps witness_quorum, destructive_plan | libs/ | none |
| opaque_failure | `clean_raise` (severs cause AND context) and `free_of` (refuses a message naming known identifiers) | none; cap secret_sink (fail-not-mask at a sink) | libs/ | `free_of` vacuous on blank values (S5) |
| oracle_independence | Static check that an oracle imports only allowed modules, no loaders, no eval, no sys.path edits | none | libs/ (or guardrails/) | empty allowlist on 3.9 (documented); D14 |
| owner_sweep | Sweep directories by owner-pid liveness plus age; leaks are failures | none (3 copies of a pid-alive `_holderlock.py` exist in deploy-evidence, llm-audit, llm-client, different job) | libs/ | none |
| parameter_contract | Supplied values vs declared parameter schema per stage: unknown key, missing required, unfilled placeholder sentinel | partial: `new-new/config-contract` (required/unknown), `new stuff/param-template`; caps template_params, unfilled_slot | libs/ | sentinels exact-case only (S6) |
| parameter_registry | Resolves typed, scoped, as-of business parameters from registry rows; collects all faults | none; (could serve `reports/` report-registry) | libs/ | D15 |
| parent_forest | Forest from parent pointers: roots, cycles, open chains, chains, depths, subtree sizes | partial: `new-new/dag-spec/dag_spec.py:83` `find_cycle` (one cycle, deps not parents); `lineage graph/` | libs/ | none. Fuzzed 3000 random maps against a naive walk: 0 mismatches |
| partial_batch | Ledger giving every planned action a performed/blocked(class, reason)/UNACCOUNTED row | would-serve: `new-new/backfill-plan`, `workflow-runner`; caps batch_envelope, step_outcome, verdict_rollup | libs/ | `blocks` for unplanned actions ignored silently (S7) |
| path_budget | Shortens a name to head-digest-extension within a budget, or raises | would-serve: `new-new/naming-tagging/naming_tagging.py:145` (validates length, never shortens) | libs/ | D16 |
| peer_guard | PROCEED/SKIP/REFUSE from a peer's active runs, unreadable = REFUSE | none; cap subject_claim | libs/ | no WAIT decision (S8) |
| plan_status | Requires `status:`/`date:`/`closes-when:` headers; retires satisfied deferrals | partial: `utilities/markdown-checks/check-freshness.py` (date aging), `new-new/adr-log` (statuses); caps deferral_markers, temporary_lifecycle, gap_register | libs/ (or tools/) | `parse` doc says `| None` but returns Declaration; D17 |
| pointer_publish | Plans a revision-addressed prefix, verifies the member set, moves the pointer forward only; retention list | would-serve: `new-new/deploy-promote`, `load-patterns` (swap); DUPLICATE of published_pointer + partial watermark_advance | libs/ | D18 |
| precondition_ledger | Preconditions as data; verify, optionally establish, re-verify; empty ledger INCONCLUSIVE | would-serve: `new-new/env-doctor`, `smoke-probe` | libs/ | none |
| prefilter_parity | Runs prefilter and gate on a sample and proves the prefilter admits every gate positive | partial: `llmkit/filtercheck.py` (false-negative hunting for a rule filter: capture/diff/rank, not a parity proof) | libs/ | D19 |
| privacy_scan | Allowlist by field name and value shape (`project`), then rescans assembled output for rejected values | partial: `new-new/mask-clone/mask_clone.py:576-595` (post-write "no source value survived" rescan), `redact`, `safe-extract`; caps field_allowlist, public_projection | libs/ | values under 4 chars never detected (S9) |
| propagation_diff | From a change set, flags stale currency date, unindexed new file, unanswered reference | would-serve: `utilities/markdown-checks`, `new-new/adr-log`; overlaps reciprocity (UNANSWERED_REFERENCE = ONE_WAY) | libs/ (or guardrails/ci) | empty change set passes |
| provenance_origin | Ordered authority (absent < default < inferred < declared < attested); conflict at equal rank raises | none; (`llmkit/provenance` is the LLM judge gate, different) | libs/ | none |
| public_projection | Whitelist (nested) projection of records onto a public surface with scrub, time gate, dedupe | none in modules; overlaps privacy_scan.project and field_allowlist | libs/ | `True` spec passes nested containers whole (S10) |
| published_pointer | Forward-only version pointer; readers see only versions at or before it | would-serve: `new-new/deploy-promote`; duplicate of pointer_publish.advance; partial watermark_advance | libs/ | D18 |
| qualified_name | Expands prefixed names via a prefix map and compares what they denote; unknown prefix raises | none | libs/ | KeyError subclass; full IRIs raise (S11) |
| quantity | Value+unit NamedTuple whose `+ - * /` refuse mismatched units; explicit conversion tables | none (`finkit/units.py` resolves XBRL unit declarations, unrelated) | libs/ | D20 |
| readiness | Required signals present and forbidden absent, N consecutive samples | would-serve: `new-new/smoke-probe`, `env-doctor`; cap settle | libs/ | D21 |
| reciprocity | Finds relations whose target exists but does not answer back (symmetric / directed inverse) | would-serve: `utilities/markdown-checks`, `new stuff/kb-id`; overlaps propagation_diff, link_graph | libs/ | no declared relations gives ok (see Overlap) |
| redact_or_fail | Redacts named tokens then rescans the result; raises RedactionFailed with survivors | would-serve: `new-new/redact`, `notify` (neither rescans a named-token redaction); cap secret_sink | libs/ | D22 |
| refusal | Exception carrying reason code + facts, closed `Reasons` set, per-surface `render` templates | none; cap overlap issue_catalogue (closed codes) | libs/ | none |

## Verified defects

Repro form: `cd repro/batch-2/ && python3 -B -I rN.py` and read the line with the stated R-id.

D1. headroom.py:105-112. NaN is not rejected. Repro r1.py R2/R2b: `measure(float('nan'), 100, bands=Bands(.8,.95)).band` and `measure(50, float('nan'), ...)`. Observed `ok` for both. Expected ValueError (comparisons with NaN are all False so it falls through to OK). Fix: reject non-finite `used`/`ceiling`.

D2. hook_liveness.py:145-168. NaN `at` or NaN `max_age_seconds` yields LIVE (r1.py R5/R5b: both `live`). Expected UNREADABLE. Also R5c: a heartbeat with `ran_checks=0` is `ok` though the docstring calls "alive and useless" a state worth distinguishing. Fix: `math.isfinite` guards; return a distinct state (or `ok=False`) for zero checks.

D3. hook_liveness.py:184-205 (`check_all`). Looks up `heartbeats.get(name)` but reports the heartbeat's own `name`. r1.py R5d: `check_all({"guardA": Heartbeat("guardB",...)}, expected=["guardA"], ...)` returns one entry named `guardB`, LIVE; `guardA` is absent from the result. Expected: an entry for every expected name, and a mismatch (UNREADABLE) for a heartbeat whose name differs from its key. Fix: build Health with `name=name` and compare names.

D4. history_sweep.py:125-138. Duplicate entries in `declared_revisions` make `declared=2, covered=1` but the status is still CLEAN with every revision scanned (r1.py R4: `clean: 1 of 2 revision(s) covered (50.0%)`). Also R4b: a Finding whose revision is not in the declared range is accepted (`found`). Fix: reject duplicate declared revisions; reject findings outside the declared set.

D5. held_removal.py:110. With `named_sources=[]` and `complete=True`, `observe` releases (r1.py R3: `release` at 3 confirmations, no source ever read). Absent evidence becomes permission. Expected ValueError when no sources are named. Fix: require a non-empty `named_sources`.

D6. junit_gate.py:170, :110. (a) Nested suites double count: r1.py R8, `<testsuites><testsuite tests=10><testsuite tests=4/></testsuite></testsuites>` totals 14, while the same file with `<testsuite>` as root totals 10 (R8b); the two roots are handled inconsistently. (b) A suite with `tests="3"` and three `<testcase><skipped/>` children but no `skipped` attribute passes (R8c: `3 executed, 0 skipped`), the exact all-skipped-reads-green case the capability exists to stop; `disabled=` is ignored too (R8e). (c) `tests="inf"` raises OverflowError, not ValueError (R8d). Fix: count leaf `testcase` children (`skipped`, `failure`, `error` elements) rather than suite attributes, or only suites with no suite parent.

D7. harness_reachability.py:81 and ignore_contract.py:127 (same `_matches` copied). (a) An anchored pattern `/build` never matches `build/run.sh` (r1.py R1a, R1e: harness_reachability `ok=True`, ignore_contract `[]`), so a tracked-and-ignored file is missed. (b) harness_reachability has no negation handling: `["*.log","!keep.log"]` flags `keep.log` (R1d `False`); ignore_contract.py:127 `parse_ignore` handles negations but `scan` treats any matching negation as excusing regardless of order (R1g). (c) ignore_contract.py:145 flags `.env.example`, `.env.sample`, `config/.env.sample` as SECRET_SHAPED (R1f), which are meant to be committed. Fix: anchor leading `/`, share one matcher, evaluate negations last-match-wins, exempt `.example/.sample/.template` suffixes.

D8. issue_catalogue.py:191-197 and :125. (a) `status_for` returns None for a blocking ERROR declared without `http_status` (r1.py R7), the same value it returns when nothing blocks, so a handler cannot tell. (b) `Issue.detail` has a shared mutable default `{}` (R7c: `Issue(..).detail is Issue(..).detail` is True). Fix: require `http_status` for ERROR in `Catalogue.__init__`; use `Optional` default and set `{}` per instance.

D9. keyed_random.py:93. The docstring claims "two different triples cannot collide by concatenation", but `\x1f` can occur in a seed or key. r1.py R9: `stream_for("a\x1fb", key="c")` and `stream_for("a", key="b\x1fc")` give the same stream. R9b: key `1` and `"1"` share a stream. Fix: length-prefix each component (or JSON-encode the triple) and reject non-str keys.

D10. loosening_audit.py:155, :69, :142. (a) `\btimeout\b` matches `timeout-minutes`, contradicting the Knob docstring ("matches `timeout-minutes` only if that is declared too"); r1.py R10 reports a loosening for `timeout-minutes: 5 -> 90` under knob `timeout`. (b) Numbers lose their sign: `_NUMBER` has no `-`, so `retries: 3 -> retries: -1` (R10c) and `max_retries = -1 -> 5` (R10b) read as 3->1 and 1->5; an unlimited (-1) setting is not seen. (c) Two knobs whose names differ only by case silently collapse; `Timeout` UP + `timeout` DOWN reports nothing (R10d). Fix: lookarounds that exclude `-` and `.` as name characters, include an optional sign, raise on duplicate lowercased names.

D11. merge_lint.py:87, :63, :69, :107. (a) `strip_noise` removes `--` line comments before string literals, so a literal `'--'` or `'/*'` swallows the rest of the statement: r2.py R11a, a MERGE with `note='--' ... when not matched by source then delete` is reported MISSING_BY_SOURCE_ARM (control without the dashes: no finding); R11e likewise. (b) `insert overwrite table t partition (dt='1') (a,b) select ...` and `... partition (dt) select ...` are both flagged OVERWRITE_WITHOUT_COLUMNS (R11b/b2): the regex tests the character right after the table name, so a PARTITION clause is read as no column list. (c) The authority words match inside function names: a MERGE using `replace(x,..)` is escalated to `high` (R11d). (d) `lint({})` returns `()` and `assert_clean({})` passes (R11c). Fix: tokenise comments and strings in one pass; allow `partition (...)` before the column list; word-boundary the claims; refuse an empty mapping. Also by design the BY SOURCE arm does not exist in Snowflake/Postgres/Oracle MERGE, so the rule is permanently noisy there.

D12. monolith_pin.py:92, :118, :110. (a) The digest is `ast.dump`, which differs across Python versions: r4.py gives different digests for the same source on 3.11 (`1d356029...`), 3.12 (`f4372365...`) and 3.14 (`4a2c84f8...`), identical only on 3.9/3.11. The docstring promises "stable on any supported version". A pin made on one runtime fails on another. (b) Two top-level definitions with the same name: only the last digest is kept, so editing the first is not reported (r2.py R12c, `diff` returns `()` after the first `f` body changed). (c) Tuple targets and augmented assignments are not in `module_keys` (R12d `()`). (d) A syntax error raises SyntaxError, not ValueError (R12b). Fix: hash a version-independent normalisation (or record `sys.version_info` in the Pin and refuse cross-version compare); key duplicates by `name#n`; wrap SyntaxError.

D13. nested_budget.py:171. Documented behaviour is unreachable: `audit` says margin defaults to zero "so an exactly-equal pair is visible as its own finding", but `seconds < demand + 0` is the OVERRUN test, so equality yields no finding (r2.py R13: outer 60 over one child 60 gives `()`; R13b: 90 over 30x3 retries gives `()`). NaN `seconds` over children also passes (R13d), and a negative leaf budget is accepted (R13c). Fix: use `<=` for the no-margin case or change the docs; reject NaN/negative.

D14. oracle_independence.py:133-147. The `sys.path/modules/meta_path/path_hooks` check only matches the literal `sys.<attr>`. r2.py R15b `from sys import path` then `path.insert(0,'x')` and R15c `import sys as s; s.path.insert(...)` both return `[]`; R15a (`sys.path` literal) is caught. `subprocess`, `os`, `ctypes` imports and `getattr(__builtins__, ...)` also pass (R15d/e) while the docstring says "every route". Fix: flag `from sys import path/modules/...`, track aliases, and flag spawn/ctypes modules or document them as out of scope.

D15. parameter_registry.py:206-213 and :81. (a) With `as_of=None` only `valid_to is None` is tested, so an open row whose `valid_from` is in the future is "in force" (r2.py R16: `Row("k","5","int",date(2099,1,1),None)` resolves to 5). (b) A SQL NULL value (`None`) for kind `string` becomes the string `"None"` (R16b). (c) `float` accepts `nan` (R16c). Fix: require `as_of` (the contract forbids reading a clock, so make it mandatory), reject `None` values, reject non-finite floats.

D16. path_budget.py:56, :96. Sanitising is lossy, so distinct names that fit are not distinct: r2.py R17 `shorten("文档", budget=50)` and `shorten("报告", budget=50)` both return `unnamed`; R17b `"a b"` and `"a_b"` both return `a_b`. R17c: a name that "already fits" is altered (`my report (final).txt` becomes `my_report_final_.txt`), contradicting "does not alter a name that already fits" and "collision avoidance by construction". Fix: add the digest whenever sanitising changed the name, or raise on unsafe characters.

D17. plan_status.py:200, :179, :69-71. (a) Vague-condition test is a substring match: `closes-when: exists src/soonest_module.py` is rejected as UNRETIRABLE (r2.py R18a) because it contains `soon`. (b) `today` and the date are compared as strings with no validation: `today="2026-9-1"` makes a `2026-12-30` item not future-dated (R18c); `date: 2026-13-45` is accepted as a date (R18d). (c) `check({})` returns ok (R18b). (d) `**Status:** open` is not read (R18e, reported as MISSING_STATUS, so it fails closed). Fix: word-boundary the hints; parse with `datetime.date.fromisoformat`; refuse an empty `files`.

D18. pointer_publish.py:214, :144; published_pointer.py:94. (a) `retained_prefixes(keep=2)` does not de-duplicate, so a history containing the same pointer twice returns `('p2','p2')` and the rollback target is not retained (r3.py R19). (b) Nothing checks that the new plan's prefix differs from the live pointer's prefix; `prefix_for=lambda r: "shared"` publishes r2 over r1's set (R19b: returns the new pointer, no refusal), which the module exists to prevent. (c) The two pointer capabilities disagree on idempotence: `pointer_publish.advance` accepts the same revision/key again (R19d), `published_pointer.advance(Pointer(5), 5)` raises BackwardMove with the message "never withdrawn by moving the pointer back" (R19c), so a retried pointer move fails. Fix: dedupe by prefix; refuse equal prefixes for different revisions; make one rule for same-version re-advance.

D19. prefilter_parity.py:136-143. `check_parity([], ...)` and a sample with zero gate positives both return PROVEN (r3.py R20, R20b) when `min_sample` is None. A superset claim over no positives proves nothing. Fix: refuse an empty sample and report UNDERSAMPLED (or a new state) when `gate_positives == 0`.

D20. quantity.py:122. Quantity is a NamedTuple, so tuple comparison and `*` stay live: r3.py R21 `Quantity(5,"s") > Quantity(3,"ms")` is True (docstring: "Comparison and arithmetic refuse a different unit"), R21f `sorted` mixes units, R21 `2 * Quantity(5,"s")` returns the tuple `(5, 's', 5, 's')` (int times tuple repeats), and `Quantity(5,"s") == (5,"s")` is True. Fix: make it a frozen dataclass with explicit `__lt__/__le__/...` and `__rmul__`, or document that only `+ - * /` are guarded.

D21. readiness.py:118-120. A forbidden-only rule is ready on an empty observation: `Readiness([], ["busy"]).check({}).ready` is True (r3.py R22), and a forbidden signal that was never observed is indistinguishable from one observed false. The docstring says an unobserved signal is "the commonest way a readiness check silently stops checking". Fix: require forbidden signals to be present in `observed` too (value falsy is fine, absent is `missing`).

D22. redact_or_fail.py:110, :139. (a) The placeholder is passed to `re.subn` as a template: `"<\\n>"` becomes a newline (r3.py R23b), `"C:\\x"` raises `re.error` (R23c, not ValueError), `\g<0>` reinserts the token (R23d, caught by the rescan, so it fails closed). (b) An empty or all-blank token list returns the text unchanged as a success (R23, R23e): nothing was named, nothing was checked. Fix: `lambda m: placeholder` as the replacement; raise ValueError on no usable tokens.

D23. key_fitness.py:143, :173. `check([], ...)` is `ok` (r1.py R32); an unhashable key part (list) raises TypeError (R32b); `1` and `True` count as one key (R32c). Fix: refuse empty rows (or mark UNDERSAMPLED), repr-key unhashable values.

D24. opaque_failure.py:133, :117-128. `free_of(text, [])` and `free_of(text, ["", None, "  "])` return the text as clean (r3.py R34, R34b): a call whose identifiers were all blank (typically an unset variable) certifies the message. Fix: raise ValueError when no usable value remains.

D25. reciprocity.py:88 and propagation_diff.py:90. `audit(edges)` with neither `symmetric` nor `directed` returns ok with `checked_edges=0` (r3.py R38), and `inspect([])` is ok (R26). Vacuous pass, against the README's "never default a verdict to pass". Fix: raise ValueError for no declared relations / no changes (or return an explicit NOTHING_CHECKED state).

D26. public_projection.py:108. A field whitelisted with `True` is documented as scalar, but a dict or list value is passed whole, by reference: r3.py R29 `project({"meta":{"internal":"s"}}, {"meta":True})` returns the same dict object including `internal`. Fix: when spec is `True`, refuse non-scalar values (or deep-copy and document).


D28. generated_artifact.py:141, immutable_archive.py (`digest_of`), junit_gate.py:110, lease/qualified/issue error types. Several raise TypeError, KeyError or OverflowError where the README says ValueError (generated_artifact.py:141, immutable_archive `digest_of`, issue_catalogue `UndeclaredCode(KeyError)`, qualified_name `UnknownPrefix(KeyError)`, quantity `NoConversion(KeyError)`, leased_claim.py `lease_seconds(float('inf'))` OverflowError, r3.py R31b). Contract nit, listed once.



D31. tests/test_opaque_failure.py:54. `traceback.format_exception(exc)` (one argument) exists only on Python 3.10+. On 3.9, which the README names as the floor, `python3 -B -m unittest tests.test_opaque_failure` errors (`/usr/bin/python3` 3.9.6: 926 tests, 1 error, `test_the_identifier_is_absent_from_the_formatted_traceback`). The capability itself works on 3.9 (r5.py: context None, secret absent). Fix: `traceback.format_exception(type(exc), exc, exc.__traceback__)`.

Total verified defects: 28 (D1-D26, D28, D31; numbering skips D27, D29, D30).

## Suspected

- S1 junit_gate.py:158: `ElementTree.fromstring` on report text from a vendor runner has no entity-expansion guard (stdlib ET is exposed to billion-laughs input). Not reproduced; XML comes from a trusted runner in the intended use.
- S2 held_removal.py: an incomplete read returns the old hold unchanged (not reset) while `decision=None` resets; plausible, but a flapping incomplete read can keep a hold alive across a long gap. Not reproduced as wrong; no minimum-gap guard.
- S3 lazy_dependency.py:133: catches `Exception`, so a SyntaxError or an import-time bug inside an installed package is reported as "optional dependency could not be imported ... Install it". The cause is chained (`from error`), so it is diagnosable; flagged for the misleading install hint.
- S4 leased_claim.py:110: `prior == {}` (a store that returned an empty normalised row) classifies as DUPLICATE, the permanent-drop direction, while `prior is None` is BUSY. The docstring justifies "no state" as a pre-lease row, but an empty mapping is equally what a failed normaliser produces. Confirmed behaviour (r3.py R31 `duplicate`); judged a design risk rather than a defect.
- S5 opaque_failure.py:135: raw and percent-encoded forms only; `+`-encoded spaces (`a+b%20c` for `a b c`, r3.py R34c) are missed. Documented ("claims nothing more").
- S6 parameter_contract.py:125: sentinels match exact case and whole value only (`changeme`, `TODO: set` pass, r2.py R16f/g) and a sentinel used as a schema `default` is returned by `resolve` (R16e).
- S7 partial_batch.py:153: a `blocks` entry for an action not in the plan is ignored silently (r3.py R39); `performed` unknowns raise but `blocks` unknowns do not.
- S8 peer_guard.py:113-130: both "still waiting" and "gave up waiting" return SKIP; the caller must parse `reason` to tell them apart, so there is no WAIT decision.
- S9 privacy_scan.py:161: rejected values shorter than 4 characters are never searched for in the output (r3.py R28: a leaked `123` passes); noted in a code comment but absent from "Deliberately not".
- S10 qualified_name.py:112: a full IRI or URL with a scheme (`http://x/Thing`) raises UnknownPrefix because `http` is read as a prefix (r3.py R30); a ":foo" leading-colon name silently drops the colon.
- S11 monolith_pin.py:61: pins cover definitions and module statements separately, so reordering a function relative to module-level code is not a change.
- S12 intent_pin.py: keys are `str()`-ed into dotted paths, so int key `1` and `"1"` (r3.py R35b) and a literal key `"a.b"` versus nested `a`->`b` map to the same path.
- S13 landed_assertion.py:42-43 points at `settle` for eventual consistency; that is the sibling capability settle.py, not a symbol in this file (doc pointer only).
- S14 hook_liveness.py: `expect_version` is not threaded through `check_all`, so fleet checks cannot detect a replaced guard.
- S15 precondition_ledger.py:121-132: if `establish()` raises after partially creating the thing, `established` stays False and no identity is recorded, so the leak is not in the ledger.

## Overlap clusters

Inside new-v3/capabilities (same mechanism, candidates to merge or share one core):

1. Pointer / forward-only publish: pointer_publish, published_pointer (same forward-only advance with different same-version rule, D18), watermark_advance (advance by max), version_lock (nothing changes in place).
2. Test-run gating: junit_gate and test_report_gate (min executed, skip budget; junit_gate could build `Counts` for test_report_gate's `Gate`), plus step_outcome / fail_closed_rollup for the rollup.
3. Tracked-vs-ignored: ignore_contract and harness_reachability carry a copied `_matches` and the same TRACKED_AND_IGNORED finding; merge into one `tracked_index` capability with three checks (ignored, secret-shaped, home-path).
4. Allowlist projection and rescan: privacy_scan (`project`), public_projection (`project`), field_allowlist; plus redact_or_fail and secret_sink for "refuse, do not mask".
5. Declared-vs-present reconciliation: link_graph, reciprocity, propagation_diff (UNANSWERED_REFERENCE = reciprocity ONE_WAY), catalog_parity, router_reachability, dead_definition.
6. Documents carrying hand counts: hand_count.suspect_counts and doc_claims.counts_claimed are the same integer-near-population-word detector.
7. Closed code registries: issue_catalogue and refusal (and the reason codes of refusal_registry).
8. Effect outcome vocabulary: may_have_landed, landed_assertion, submission_ledger, settle, step_outcome (all classify "did the write happen" with different state names).
9. Immutable names: immutable_archive and version_lock (refuse a changed digest under a used name) with deterministic_archive.
10. Budgets and deadlines: nested_budget and sub_deadline (outer must exceed inner); headroom with threshold_margin / run_budget / capacity_preflight (distance to a limit).
11. Parameter / placeholder checks: parameter_contract, template_params, unfilled_slot, spec_loader.
12. Loosening class: loosening_audit with shrink_ratchet, threshold_margin, accepted_baseline, suppression_hygiene.
13. Liveness of a guard: hook_liveness with blind_scanner and check_executed.
14. Leases and claims: leased_claim and subject_claim; held_removal with shrink_gate and destructive_plan; one_way_verb with witness_quorum.
15. Plan/deferral hygiene: plan_status with deferral_markers, temporary_lifecycle, gap_register.

Onto planned modules/folds in NEW-MODULES-ANALYSIS.md:

- `guardrails/ci` (sql-lint, pipeline-lint, policy-check): merge_lint (rule for sql-lint), nested_budget (pipeline-lint timeouts), loosening_audit (policy-check diffs), ignore_contract and harness_reachability (git guardrail), monolith_pin, oracle_independence.
- `guardrails/git` / `claude/kit/secrets-scan`: history_sweep, ignore_contract, redact_or_fail.
- `delivery/` (artifact-attest, deploy-promote, deploy-evidence, smoke-probe, change-window): immutable_archive, pointer_publish, published_pointer, landed_assertion, may_have_landed, junit_gate (replaces `deploy_evidence.junit_summary`), readiness, precondition_ledger, one_way_verb, peer_guard, headroom.
- `tools/privacy` masking fold (column-actions, data-classes, redact, mask-clone, safe-extract): privacy_scan, public_projection, redact_or_fail (the "rescan the result" step missing from the four action vocabularies).
- `tools/data` (dq-assert, load-patterns, recon, synth-data, backfill-plan): key_fitness, keyed_random (synth-data `rng_for`), partial_batch, parameter_registry, intent_pin.
- `tools/ops` (workflow-runner, webhook-intake, notify): leased_claim, may_have_landed, owner_sweep, held_removal.
- `tools/reports` (report-registry with report-contract/param-template): parameter_contract, parameter_registry.
- `libs/llmkit` neighbours: intent_pin (structdiff), prefilter_parity (filtercheck), quantity (finkit), provenance_origin.
- "Smaller items" in the analysis doc: plan_status/reciprocity/link_graph/propagation_diff sit with the markdown-checks utilities and the worklist-contract validator; generated_artifact is the shared core for knowledge-pack `verify`, handover-pack `stale_generated`, and the "contribution test per module" (forge render vs tool) in `_integration`.

## Personal data

None found. Only placeholders appear: `example.com` addresses and `a.person@` style strings in tests (tests/test_opaque_failure.py:20, tests/test_privacy_scan.py:18, tests/test_public_projection.py:27, tests/test_redact_or_fail.py:114, tests/test_refusal.py:135), fictional names (tests/test_redact_or_fail.py:114,117), and `/Users/someone`, `/home/someone` samples (tests/test_harness_reachability.py:72). `harness_reachability.py:57-58` holds the detector regexes for home paths, not a real path. No absolute path of this machine, credential, or employer/client name in code, docstrings or tests of the 49.
