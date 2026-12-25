# Review of batch 3 (49 capabilities, `new-v3/capabilities/`)

Batch tests: all 922 tests in the 48 per-capability test files pass (`python3 -B -m unittest tests.test_<name> ...`). `verdict_rollup` has no `tests/test_verdict_rollup.py`; it is covered inside `tests/test_capabilities.py` (21 tests, OK).
No file in the batch imports a third party, calls `sys.exit`, prints or logs. Clock use: `settle.py` and
`sub_deadline.py` default `clock`/`nap` to `time.monotonic`/`time.sleep` but both are injectable (acceptable). The recurring
contract issue is empty input reading as pass (see the table and the defects).

Placement: all are `libs/` unless noted. Overlap kinds: duplicate / partial / would-serve / none.

| capability | what it does | overlap (kind: module/file) | placement | contract issues |
|---|---|---|---|---|
| refusal_registry | Queue "refuse the next N calls matching X" for any test fake and fail teardown if any queued refusal was never consumed | none (sibling: refusal.py is unrelated) | libs/devtools (test support) | none; `Registry.clock` is stored but nothing reads it; docstring Shape says `consume -> outcome|None`, it returns `(registry, outcome)` |
| refutation | Rule on a claim from an attempted refutation; a crashed/absent refuter yields the claim's pre-declared default and `basis=defaulted` | none (cousins: evidence_rollup, carry_forward) | libs/ | none |
| remote_command | Allow-list a value by kind, then shlex-quote; quoted heredoc that refuses a payload holding its delimiter; remote-side `case` guard | would-serve: new-new/dag-spec (cron/airflow exporters), backfill-plan, repo-bootstrap generators all hand-roll `shlex.quote` | libs/ (security-sensitive; could be guardrails/) | none |
| result_envelope | Result object carrying ok / failed / never-attempted with a declared denominator; `complete` is a property | none (siblings: partial_batch, batch_envelope, checked_population) | libs/ | `gather([])` is `complete` (see defect 13); Shape in docstring (`ok, failed, skipped, attempted`) differs from the real fields (`ok, problems, attempted`) |
| review_hash | Approval digest over canonicalised content (sorted keys, collapsed whitespace, dropped cosmetic keys) plus a mandatory scope | would-serve: new stuff/report-pin, new-new/schema-contract, prompt-registry (all hash raw bytes). Sibling: approval_digest, canonical_json | libs/ | digest not deterministic for set values (defect 9) |
| revision_guard | Optimistic-concurrency check: conflict vs missing vs allowed, gapless next revision | none | libs/ | none |
| router_reachability | Every routing entry must resolve or carry a status from a closed vocabulary that may excuse it | none (siblings: link_graph, harness_reachability) | libs/ (or guardrails/ci) | `check([])` is ok (defect 13) |
| rowset_fingerprint | Engine-neutral row-set fingerprint: normalise NULL/bool, md5 per row, bucket by digest prefix, per-bucket count/sum/distinct | duplicate: new-new/recon/recon.py (same normalise + '\|'-join + md5 + bucket + mismatch drill) | libs/ (recon becomes its consumer; recon keeps SQL compile) | OverflowError/ValueError(not-a-ValueError) on nan/inf metric; defects 4-6 |
| run_budget | Cap side effects per logical run by effect identity, latch on breach, refuse if prior ledger unreadable | partial: llmkit/toolbudget.py (latching call caps in SQLite, no identity dedupe, no prior-ledger refusal); agent-loop budgets | libs/ | `prior="abc"` silently becomes `{a,b,c}` (suspected) |
| scope_stamp | Declare the dimensions a run was narrowed to, stamp rows with grain + filters, refuse completeness claims from a narrow run | none (sibling: evaluated_scope, checked_population) | libs/ | string dimension split into characters (defect 12) |
| secret_alphabet | Size a generated secret's entropy after case-folding/special-character removal by the strictest comparator | none | libs/ (or tools/ for credential-rotation) | `minimum_length` leaks a math domain error as ValueError text; fine |
| secret_sink | Track resolved secret values; raise if one reaches a non-log sink, mask only at log sink | would-serve: new-new/secret-adapter (Secret objects, redacted repr), log-kit, redact; claude-hooks secrets-scan. Siblings: redact_or_fail, privacy_scan | libs/ | non-str values (bytes, dict) are treated as clean (defect 3) |
| segment_prefix | `billing` matches `billing.x` but not `billing_admin`; longest-match; segment-wise common prefix | would-serve: access-policy-test, tenant-isolation, naming-tagging. Sibling: qualified_name | libs/ | none |
| set_manifest | Roll N attested archives into one set record; verify missing/extra/altered/empty members | would-serve: new-new/artifact-attest (single-archive SHA256SUMS), deploy-promote, handover-pack. Siblings: immutable_archive, deterministic_archive | libs/ (delivery/ consumer) | duplicate observed names mask a bad member (defect 7); `COLLIDING` constant unused |
| settle | Poll to terminal state with reached / refused / unreadable / timed-out; unauthoritative probes never succeed | partial: new-new/smoke-probe/smoke_probe.py (retry/backoff to a deadline, two-state). Siblings: may_have_landed, deadline_read | libs/ | none |
| shrink_gate | Judge a reconciliation by the share of known items that vanished: proceed / prove-each / refuse / blind (empty live set) | none (siblings: blast_radius, held_removal). Analysis doc "mass-change cap" is the same idea | libs/ (guardrails/ for the delist-style use) | none (0 known / 0 live proceeds, defensible) |
| shrink_ratchet | A set may only shrink; parsed set must equal runtime set; bypasses must be named | none | libs/ (guardrails/ci) | `runtime=None` skips the parse/runtime check silently (defect 8) |
| single_root | A name resolving to more than one existing root is ambiguous; flag retired-looking targets | none | libs/ | marker `old` matches `folder`, `golden` etc. (suspected); `resolve` ignores the retired check |
| spec_loader | Strict JSON (no NaN/Infinity), id equals file stem, required/unknown/inert keys, duplicate-id refusal | would-serve: new-new/config-contract, dag-spec, report-registry. Siblings: parameter_contract, ignore_contract | libs/ | duplicate JSON keys silently last-wins (suspected) |
| sql_identifier | Query builder: identifiers allow-listed then quoted, values only as bound placeholders | partial: new-new/load-patterns/load_patterns.py `ident()` (validates, no allow-list/bind), new stuff/sql-scope-guard (checks, does not build) | libs/ | `identifiers="events"` becomes a set of characters (suspected, same class as scope_stamp) |
| stable_paging | Collect all pages of one answer pinned to a version token, restart on change, never stitch | partial: new-new/api-pull/api_pull.py (resumable paging with checkpoints, no snapshot pin). Sibling: enumeration_anchor | libs/ | none |
| stale_comment | Flag a comment whose number is absent from the code it annotates | none (sibling: doc_claims) | libs/ (or guardrails/ci) | defect 1 |
| step_binding | Check artifacts against the step that produced them: step, order, count, digest | none; would-serve deploy-evidence, workflow-runner | libs/ | none |
| step_outcome | `may_run` (skip ok, fail/cancel blocks); roll-up where nothing-ran is SKIPPED and a skipped required step fails | partial: new-new/workflow-runner/workflow_runner.py (`DONE=(succeeded,skipped)`, needs) | libs/ | none |
| stream_reducer | Fold stream frames into draft / final / error; terminal frame absorbs the rest | would-serve: new-new/llm-client (streaming), llmkit | libs/ | none |
| sub_deadline | Deadline tree: sub-steps get strictly less than parent, `None` means do not start; server cap | partial: agent-loop `max_wall_s`, smoke-probe deadline clamp. Siblings: nested_budget, deadline_read | libs/ | none |
| subject_claim | One expiring lease per subject, holder-only release, monotonic stamps | partial: new-new/webhook-intake/webhook_intake.py (SQLite lease/ack queue). Sibling: leased_claim (same mechanism, different API; merge candidates) | libs/ | none |
| submission_ledger | Begin-before-send ledger; an unknown outcome is never retried; manual resolve | partial: new-new/workflow-runner (effects table, `needs_review` after crash), webhook-intake idempotency. Sibling: may_have_landed | libs/ | re-confirm overwrites the remote id (defect 14) |
| suite_floor | Per-group executed-case floors; groups that vanish are findings; floors never lowered | partial: devtools/run_tests.py (requires at least one test, no per-group floor). Siblings: test_report_gate, junit_gate | libs/devtools | `check({}, {})` ok (defect 13) |
| supersession_sweep | Sweep docs for retired terms with explicit exempt regions/paths | would-serve: new-new/adr-log (supersession). Siblings: deferral_markers, owner_sweep | libs/ (guardrails/ci) | defects 10, 11 |
| suppression_hygiene | Apply expiring owner+reason suppressions; report expired, ownerless, unused rules | partial: new-new/supply-chain-check/license_check.py (expiring ticketed waivers). Siblings: temporary_lifecycle, exception_register | libs/ (fold into temporary_lifecycle) | unused-rule check keyed on `rule.key` (defect 11) |
| template_params | Check a deploy payload vs the template's declared params: missing / undeclared / not allowed / pattern / type; sensitive values withheld | partial: new stuff/param-template (+ report-contract allowed list); different domain (reports). Siblings: parameter_contract, parameter_registry | libs/ | defaults are not checked against type/allowed (suspected) |
| temporary_lifecycle | One audit for flags/waivers/suppressions: no owner, no/bad expiry, expired, expiring, closed ticket, retired key still set, undefined | duplicate: new-new/feature-flags/flags_lint.py (same finding kinds: expired, no-owner, no-expiry, expiring); credential-rotation/rotation_check.py. Siblings: suppression_hygiene, dead_flag | libs/ (flags_lint becomes a consumer) | none |
| test_report_gate | Accept a test run only on what ran: min ran, skip budget, collected-vs-accounted, parse pytest-style summary | partial: devtools/run_tests.py (pass needs at least one non-skipped test), golden-run. Sibling: junit_gate, suite_floor | libs/devtools | none |
| three_stage_ladder | off / parity / on cutover: parity runs both and the old path decides; inner flag cannot out-rank outer | would-serve: new-new/feature-flags | libs/ | none |
| threshold_margin | Threshold table loader (no empty table, margin required and > 1) and within / in-margin / breached evaluation | none (sibling: headroom) | libs/ | NaN fails open; fractional thresholds unusable (defects 2, 15) |
| tool_schema | Per-kind schema cache keyed to one pinned tool version; absent schema raises | none (name implies validation; it only caches) | libs/ | `StaleSchema` branch unreachable without mutating attributes (suspected) |
| translation_ledger | Per-element fate (mapped / guessed / dropped / unmapped); refuse emission while unresolved | none (sibling: fidelity_ledger); would-serve lineage graph / sttm-extract | libs/ | empty ledger is emittable (defect 13) |
| unfalsifiable_test | AST scan of test sources for tests with no assertion, swallowed exceptions, discarded comparisons | none (would-serve devtools/check_map, run_tests). Siblings: landed_assertion, check_executed | libs/devtools (guardrails/ci) | defect 16 |
| unfilled_slot | Sweep a file tree for leftover `<slot>`, `{{x}}`, `${x}`, TODO, and leftover template files | would-serve: new-new/project-forge (strict render), repo-bootstrap, utilities/markdown-checks | libs/ (guardrails/ci) | empty sweep ok; substring `.in` match (defects 13, 17) |
| usage_meter | Sum metered usage by owner, de-duplicating on provider record id, unattributed bucket | partial: llmkit/agentloop.py usage accounting, new-new/llm-client ledger, llm-audit | libs/ | none |
| verdict_rollup | Six-status ordered vocabulary, worst-wins roll-up, two-edge banding; empty roll-up is INCONCLUSIVE | none (siblings: fail_closed_rollup, evidence_rollup, attested_verdict, absence_verdict) | libs/ | none; `__all__` omits two status constants |
| verdict_tripwire | Prove a fast gate never loosens a reference gate's verdict over a corpus (hole / tightening / errored) | none (sibling: prefilter_parity) | libs/ | zero cases reads as safe (defect 13) |
| verified_escalation | Try ordered fallbacks until `check()` observes the goal; reaching it past `strict_rung` still raises | none (sibling: escalate_once is different; landed_assertion) | libs/ | none |
| version_lock | Lock `key@version` to a content digest; in-place change is the only violation | duplicate: new-new/prompt-registry/prompt_registry.py (lockfile of id -> sha256 + version, verify fails on diff). Siblings: monolith_pin, immutable_archive | libs/ (prompt-registry becomes consumer) | empty `current` passes (defect 13) |
| version_skew | Load each sample with today's and the deployed revision's loader; classify skew / regression / content-error | none | libs/ (delivery/) | none (empty input is `not-checked`, correct) |
| vouched_freshness | Fresh / stale-ok / refuse from two windows; unknown age refuses; future timestamps are a clock-fault | none (siblings: freshness_window, decay_pin) | libs/ | none |
| watermark_advance | Advance a cursor by max, opaque cursors by replacement, closed set of hold reasons | partial: new-new/load-patterns (watermark = MAX(target)), api-pull checkpoints | libs/ | none |
| witness_quorum | Settle an outcome only when self-reported, exit-code and artifact witnesses of the same subject agree | would-serve: new-new/deploy-evidence, smoke-probe, deploy-promote. Siblings: oracle_independence, attested_verdict | libs/ | none; empty witnesses is correctly `unwitnessed` |

## Verified defects

All repros were run with `cd repro/batch-3/ && python3 -B -I repro.py`
(also `r2.py`), importing from `new-v3/capabilities`. Each line below is one of the labelled `t(...)` outputs.

1. **stale_comment.py:111-133 inline trailing comments are compared to the NEXT line, never their own.**
   Repro: `audit({"a.py": "timeout = 30  # 30 seconds\nretries = 5\n"}).ok`. Observed `False` (false positive, 30 vs 5).
   `audit({"a.py": "timeout = 30  # 60 seconds\n"}).ok` observed `True` (a genuinely stale inline comment is missed).
   Expected: compare against the code on the same line first. Fix: if the comment follows code on its own line, annotate with that line.
2. **threshold_margin.py:124 (and 131) margin must exceed 1, so no fractional quantity can be configured.**
   Repro: `load({"err": {"value": 0.9, "margin": 0.05}})` raises. Expected: a usable table for rates/ratios.
   Fix: make the minimum margin a parameter (or unit-aware) rather than a hard `> 1`.
3. **secret_sink.py:97-98 (`hits`) returns no hits for any non-str value, so `check_outbound` passes it.**
   Repro: `v.record("tok","supersecret-value"); check_outbound(b"x supersecret-value y", vault=v, sink="http")` and
   `check_outbound({"a":"supersecret-value"}, ...)` both return the value unchanged. A `str` raises. Expected: raise (or
   search bytes/nested values). Fix: refuse unsupported types with ValueError, decode bytes, walk mappings.
4. **rowset_fingerprint.py:94,161 the separator is not escaped, so different rows collide.**
   Repro: `row_digest(["a|b","c"]) == row_digest(["a","b|c"])` -> `True`. The docstring cites exactly this collision as the reason for the separator. Fix: reject or escape `|`/`~` in values, or length-prefix fields (changing it also means changing the SQL side, so document it).
5. **rowset_fingerprint.py:225,267-271 the bucket metric sum depends on row arrival order.** Float addition is not associative.
   Repro: seven rows landing in one width-1 bucket, all 5040 permutations through `fingerprint(..., metric=1, width=1)` gave 3 distinct digests; docstring says "the order rows arrive in cannot change it". Fix: accumulate with `math.fsum` over a sorted list, or in `decimal`.
6. **rowset_fingerprint.py:269 `_number` raises OverflowError / a bare ValueError on inf/nan metric.** Repro: `fingerprint([["a", float("inf")]], metric=1)` -> OverflowError (not a ValueError, so a caller catching ValueError misses it); nan -> ValueError "cannot convert float NaN". Fix: validate the metric with `math.isfinite` and raise a ValueError naming the row.
7. **set_manifest.py:166 `verify` keys `observed` by name, so a duplicated name hides a bad member.** Repro: `verify(rec, [Member("a","BAD",3,"p/a"), Member("a","d1",3,"p/a")]).ok` -> `True` (order `[good, bad]` -> `False`). Also a changed `source_path` verifies (`ok` True) and the record's `set_digest` is never recomputed. Fix: refuse duplicate observed names; compare `source_path`; recompute `_set_digest`.
8. **shrink_ratchet.py:133 parse-vs-runtime check is skipped when one side is None.** Repro: `check(["a","b"],["a"],parsed=["a"],runtime=None).ok` -> `True`; with `runtime=["a","b"]` -> `False`. An unreadable runtime set reads as a match, the same failure the module rejects for `current=None`. Fix: if either is given and the other is None, add an UNREADABLE defect.
9. **review_hash.py:93-98,121 set/frozenset values digest differently per process.** `canonical` returns a set unchanged and `json.dumps(default=str)` stringifies it in hash order. Repro: `review_digest({"s": {"b","a","c","zz","yy"}}, scope="x")` under PYTHONHASHSEED=0/1/2 gave three different digests. An approval pinned today fails tomorrow. Fix: canonicalise sets to sorted lists (or raise on unordered types).
10. **supersession_sweep.py:122 a retired term that starts or ends with a non-word character never matches.** Repro: `sweep({"d.md":"Use C++ here"}, [Term("C++","Rust")]).hits` -> `()`. `validate_terms` does not flag it, so the sweep passes silently. Also `exempt_paths=[""]` exempts everything (`"" in path`), and `sweep` itself does not call `validate_terms` (an empty term matches every line). Fix: use `(?<!\w)...(?!\w)` lookarounds; reject empty exempt fragments.
11. **suppression_hygiene.py:139 "matched nothing" is judged by `rule.key in used`, not per rule.** Repro: two rules with key `K`, patterns `alpha` and `zzz-never`, one finding `("K","alpha")` -> `problems == []`; the dead second rule is never reported. Fix: track used rules by index/identity.
12. **scope_stamp.py:97 (and the same trap in sql_identifier.py:112, run_budget.py:106, single_root.py:136) a bare string is iterated as characters.** Repro: `Scope({"estate": None, "catalog": "sales"}).filters()` -> `{'catalog': ('s','a','l','e','s')}`; `Query(identifiers="events").ident("e")` -> `"e"` (permitted); `open_budget("r",5,prior="ab").done` -> `{'a','b'}`. Expected: ValueError. Fix: reject `str` where an iterable of values is expected.
13. **Empty input reads as pass (README "never default a verdict to pass"):**
    - `result_envelope.gather([], run).complete` -> `True`
    - `router_reachability.check([], resolves=...).ok` -> `True`
    - `suite_floor.check({}, {}).ok` -> `True`
    - `translation_ledger.require_emittable(new("s","v"))` -> returns None (emittable; `coverage` already treats it as `None`)
    - `unfilled_slot.sweep({}).ok` -> `True` (`files_swept` 0)
    - `verdict_tripwire.assert_no_loosening([], ...)` -> `safe` True with `cases=0`
    - `version_lock.assert_locked({}, {"a@1":..,"b@1":..}).ok` -> `True` (everything reads as REMOVED, which is "fine")
    Fix: a zero-population result needs its own state (as `version_skew`, `unwitnessed`, `verdict_rollup.INCONCLUSIVE` already do), or an explicit `allow_empty` flag.
14. **submission_ledger.py:182-203 `confirm` overwrites an existing confirmation.** Repro: `begin("k"); confirm("k","id1"); confirm("k","id2").remote_id` -> `"id2"`. A confirmed key silently changes its remote id. Fix: raise unless the id is unchanged.
15. **threshold_margin.py:154-176 NaN fails open.** Repro: `load({"x":{"value":"nan","margin":5}})` loads, then `evaluate(1e9, th["x"]).state` -> `within`; `evaluate(float("nan"), Threshold("x",10.0,3.0)).state` -> `within`. Fix: reject non-finite value/margin in `load`, and treat a non-finite observation as BREACHED/ValueError.
16. **unfalsifiable_test.py:54-77 default assertion list is incomplete and syntax errors are skipped.**
    Repro: a test whose body is only `self.assertIsInstance(1,int)` -> `no-assertion`; a pytest `with pytest.raises(ValueError): f()` test -> `no-assertion`;
    `audit({"bad.py":"def test_x(:\n","good.py":"def test_b():\n    assert 1\n"}).ok` -> `True` (the broken file is dropped with no finding; only an all-broken set yields `no-tests`). Missing names include `assertIsInstance`, `assertRegex`, `assertLessEqual`, `assertGreaterEqual`, `assertSequenceEqual`, `raises`. Fix: add them and report a SyntaxError file as a finding.
17. **unfilled_slot.py:103 template-marker test is a substring match, not a suffix match.** Repro: `sweep({"src/report.index.html":"x","main.insert.py":"y"}).templates` flags both as leftover templates (`.in` is inside `.index`, `.insert`). The default `angle-slot` pattern also flags any HTML tag (`<div>`). Fix: use `endswith` on the extension; document or narrow the angle pattern.

## Suspected

- `tool_schema.py:104-110`: the `StaleSchema` branch cannot fire: `_fetched_under[kind]` is always `self.tool_version`, which is fixed at construction. Only reachable by mutating attributes. Not a defect in output, but the stated guarantee is untested by construction.
- `single_root.py:66-77`: marker `old` matches `folder`, `golden`, `bold`; verified `check({"n":["/data/folder/x"]}, exists=...)` returns a `retired` ambiguity. Documented as deliberately broad, so left as a suspected nuisance. `resolve()` never applies the retired check that `check()` does.
- `spec_loader.py:75`: duplicate keys inside one JSON object are silently last-wins (`load("a",'{"id":"a","k":1,"k":2}',known=["k"])` -> `k == 2`). The four boundary rules do not claim this, but the file's stated purpose (nothing silently ignored) argues for `object_pairs_hook`.
- `template_params.py:203`: a default is copied into `resolved` without checking it against the declared type/allowed values.
- `run_budget.py:106` / `sql_identifier.py:169`: `bind_many("abc")` binds three parameters (same string-iteration trap as defect 12).
- `secret_sink.py:85`: `record(key, value)` replaces a previous value under the same key, so a rotated secret stops being tracked.
- `version_lock.py:66`: `entry_id` is `key@version` with no escaping, so key `a@1` version `2` collides with key `a` version `1@2`.
- `submission_ledger.py:226,240`: tuple keys are serialised one level deep; a nested tuple key fails `from_dict` with an unhashable list.
- `segment_prefix.py:70`: prefix equal to the separator (`"."`) collapses to the empty prefix and then fails to match anything, while `""` matches everything.
- `scope_stamp.py:173`: `__eq__` defined without `__hash__`, so `Scope` becomes unhashable.

## Overlap clusters

Same mechanism, should merge or share one implementation (beyond this batch):
- **Leases / claims**: subject_claim + leased_claim (same acquire / holder-only release / expiry mechanism, two APIs). One of them should absorb the other; webhook-intake is the module consumer.
- **Submission / unknown outcome**: submission_ledger + may_have_landed + landed_assertion.
- **Temporary things**: temporary_lifecycle + suppression_hygiene + exception_register + dead_flag. suppression_hygiene is temporary_lifecycle with a pattern match; feature-flags/flags_lint.py is the existing copy of the same finding kinds.
- **Verdict roll-ups**: verdict_rollup + fail_closed_rollup + evidence_rollup + attested_verdict + absence_verdict + verdict_tripwire/prefilter_parity (one vocabulary, one empty-input rule; this batch has three different empty-input behaviours, see defect 13).
- **Budgets and deadlines**: sub_deadline + nested_budget + deadline_read + path_budget + run_budget.
- **Test-run honesty**: test_report_gate + junit_gate + suite_floor + check_executed + unfalsifiable_test + landed_assertion (one `libs/testgate` pack; devtools/run_tests.py already encodes the "at least one test ran, none skipped" rule).
- **Freshness / age**: vouched_freshness + freshness_window + decay_pin.
- **Envelopes and partial results**: result_envelope + partial_batch + batch_envelope + checked_population + fidelity_ledger/translation_ledger.
- **Approval pins**: review_hash + approval_digest + canonical_json + intent_pin (review_hash's canonicalisation should be canonical_json's; defect 9 is the symptom).
- **Name resolution**: single_root + qualified_name + segment_prefix + router_reachability + link_graph + harness_reachability.
- **Shrinking populations**: shrink_gate + blast_radius + held_removal (the analysis doc's "mass-change cap" delist item) + shrink_ratchet.
- **Row/digest equality**: rowset_fingerprint + recon (duplicate, recon owns SQL side).
- **Version locks**: version_lock + monolith_pin + immutable_archive + set_manifest + prompt-registry lock.
- **Evidence from independent sources**: witness_quorum + oracle_independence + attested_verdict.

Groups that map onto a planned module or fold in `NEW-MODULES-ANALYSIS.md`:
- **Masking / privacy pack (`data-classes`, `column-actions`, privacy pack)**: secret_sink (the `llm`/`message` destination rule: "refuse if a known value is present"), secret_alphabet (credential-rotation generator).
- **Message gate for outgoing messages / send-floor**: secret_sink (known-values list), unfilled_slot (draft not filled), stream_reducer (n/a).
- **Decision queue and review gate**: review_hash, suppression_hygiene, temporary_lifecycle (expiring decisions with owner), translation_ledger (sign-off list), witness_quorum, step_binding.
- **Citation engine / presence checks**: stale_comment-style number checks and supersession_sweep serve `presence-check` and docs generation.
- **LLM split (llm-client / pricing / spend)**: usage_meter (de-duplicated usage by record id), run_budget (identity-counted spend), stream_reducer, three_stage_ladder (provider cutovers), sub_deadline.
- **`libs/handoffs`, worklist-contract validator**: spec_loader (strict spec boundary), template_params, step_outcome.
- **delivery/ (artifact-attest, deploy-promote, deploy-evidence, smoke-probe, release-version)**: set_manifest, step_binding, witness_quorum, version_skew, settle, verified_escalation, three_stage_ladder, version_lock.
- **guardrails/ci (pipeline-lint, policy-check, supply-chain-check)**: shrink_ratchet, supersession_sweep, unfalsifiable_test, stale_comment, suppression_hygiene, unfilled_slot, suite_floor.
- **ai/ (prompt-registry, structured-output)**: version_lock (prompt-registry duplicate), tool_schema, refutation.
- **tools/data (recon, api-pull, load-patterns, sql-migrate)**: rowset_fingerprint (recon duplicate), stable_paging, watermark_advance, sql_identifier, shrink_gate.
- **devtools / testkit**: refusal_registry, test_report_gate, suite_floor, unfalsifiable_test.

## Personal data

None found. Checked all 49 capability files and their `tests/test_<name>.py` for absolute user paths, emails, tokens, person names and the owner/earlier-repo names; the only hits were the generic words "client" in Evidence paragraphs (revision_guard.py:11, stable_paging.py:44-46, sub_deadline.py:49), which name no employer or customer.
