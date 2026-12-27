# capabilities

Reusable capabilities extracted from the architecture study of shipped systems. Each one is a small,
self-contained mechanism that a competent system keeps needing — not a product, not a module, not a
framework.

A capability sits deliberately below a `new-new/` module. A module is a tool you run; a capability is
something you paste into whatever you are already building. Several capabilities may end up inside one
module, and the same capability may appear in several.

## The contract

Each capability is one file, `<capability_name>.py`, stdlib-only Python 3.9+, and carries in its
docstring the five things that make it reusable:

1. **Capability** — one line: what it does.
2. **Design problem** — stated generally, so it reads the same for a CI pipeline, a data job, an API
   client or an agent loop. If it only makes sense in one domain, it is not a capability.
3. **Shape** — the signatures, their inputs, their returns.
4. **Deliberately not** — what it refuses to do. This is the most important section. A capability that
   also decides policy, also writes files and also formats output is three capabilities wearing a coat.
5. **Evidence** — the failure class it came from, and the pattern-library entries that argue for it.

Rules that come from the study itself, and are therefore not negotiable here:

- **Stdlib only.** No third-party imports, ever. A capability with a dependency is not pasteable.
- **Injectable time and roots.** Anything reading a clock takes a `now` argument; anything resolving a
  path takes an explicit `root`. Both because it is the only way to test them, and because an absolute
  path in generated output discloses whoever ran the generator.
- **Never default a verdict to pass.** Absence of evidence is its own state.
- **Raise, do not exit.** A capability raises `ValueError` on bad input; the caller decides that this
  means exit 2. A capability never calls `sys.exit`, never prints, and never logs.
- **No I/O unless the capability IS the I/O.** Return the data; let the caller write it.

## Testing

From inside this folder, matching how every `new-new/` module runs its own suite:

```sh
cd new-v3/capabilities && python3 -m unittest discover -s tests
```

Offline and deterministic, like everything else in the kit. 2735 tests at present.

Each capability's *defining* behaviour — the reason it is worth pasting — carries a test that would
fail if that behaviour were removed. A suite that only covers the happy path would pass against a
capability gutted to `return PASS`, so each suite leads with the unsafe default that capability
exists to prevent: empty input must not read as pass, an unsealed record must not read as unchanged,
pages from two snapshots must not arrive concatenated, an unproven endpoint's "not found" must not
read as absence, an unreadable claim row must not read as a duplicate, and a stream that drips
forever must be stopped while one that merely finished late must not be thrown away.

## Index

| Capability | Solves | Failure class |
|---|---|---|
| [`verdict_rollup.py`](verdict_rollup.py) | Three-state verdicts, declared bands, worst-wins rollup that is inconclusive on empty input | 1 (silent success), 5 (asserting more than you know) |
| [`artifact_evidence.py`](../../libs/artifacts/artifacts/artifact_evidence.py) | Bind an evidence record to the bytes it describes, and verify it still does. Moved to artifacts as `artifacts.artifact_evidence` (consolidation Task 4) | 3 (evidence that does not describe what shipped), 4 (identity in artifacts) |
| [`stable_paging.py`](stable_paging.py) | Collect every page of ONE answer or fail — never stitch two snapshots, never read absence as emptiness | 1 (silent wrong result), 5 (asserting more than you know) |
| [`endpoint_proof.py`](endpoint_proof.py) | Prove an endpoint is the service before its "not found" is allowed to mean the record does not exist | 5 (asserting more than you know), 1 (silent success) |
| [`leased_claim.py`](leased_claim.py) | Resolve a refused first-seen claim into acquired / duplicate / busy, never guessing "duplicate"; size a lease against the redelivery window | 1 (silent wrong result — a dropped event) |
| [`deadline_read.py`](../../libs/budgets/budgets/deadline_read.py) | Bound a chunked read by total elapsed time rather than per-operation timeout, without discarding an answer that finished late. Moved to budgets as `budgets.deadline_read` (consolidation Task 13) | 2 (a bound that does not bind) |
| [`opaque_failure.py`](opaque_failure.py) | Report a failure by the shape of the operation, not the identifier it was attempted on, and prove the identifier did not escape | 4 (identity in artifacts that outlive their access controls) |
| [`parent_forest.py`](parent_forest.py) | Roots, chains and cycles from parent pointers in one pass; a cycle has no root and a chain through one raises | 1 (silent wrong result) |
| [`accepted_baseline.py`](accepted_baseline.py) | Compare against the last *accepted* state, so one bad run cannot become the standard that certifies the next | 1 (a check that certifies what it exists to catch) |
| [`published_pointer.py`](published_pointer.py) | Readers follow one forward-only pointer, so a half-written or refused version is invisible | 3 (an artifact that does not describe what shipped) |
| [`rowset_fingerprint.py`](../../libs/rows/rows/rowset_fingerprint.py) | Engine-independent row-set fingerprint, bucketed so a mismatch says *where* it is. Moved to rows as `rows.rowset_fingerprint` (consolidation Task 20) | 1 (silent wrong result), 3 |
| [`field_allowlist.py`](field_allowlist.py) | Screen caller-controlled input: reject identity fields outright, record compatibility fields that are not honoured | 6 (trusting a channel that lacks the guarantee) |
| [`tool_schema.py`](tool_schema.py) | Validate against the schema the pinned tool publishes, with a cache that refuses to serve another version's | 5 (asserting more than you know), 3 |
| [`generated_artifact.py`](../../libs/artifacts/artifacts/generated_artifact.py) | Prove a committed generated file is still regenerable — including that orphans are gone. Moved to artifacts as `artifacts.generated_artifact` (consolidation Task 4) | 3 |
| [`address_guard.py`](address_guard.py) | Decide whether a host may be fetched, and return the addresses to dial so the name cannot re-resolve | 6 |
| [`submission_ledger.py`](submission_ledger.py) | Idempotence against a non-idempotent, read-gated remote; an unknown outcome is never retried | 1, 5 |
| [`review_hash.py`](../../libs/content-pins/content_pins/approval.py) | Bind an approval to what a document means, not its bytes, and scope it so it cannot be transplanted. Moved to content-pins as `content_pins.approval` (consolidation Task 8) | 3 |
| [`qualified_name.py`](qualified_name.py) | Compare prefixed identifiers by what they denote; an unresolvable prefix raises rather than matching nothing | 1 |
| [`decision_merge.py`](decision_merge.py) | Merge machine proposals into human decisions without overwriting them, and without versioning unreviewed fields | 1, 4 (destroying human work) |
| [`revision_guard.py`](revision_guard.py) | Optimistic concurrency: refuse a write built on a stale revision, and tell a conflict from a missing document | 4 |
| [`scope_stamp.py`](scope_stamp.py) | Stamp every row with the scope it was produced under, so a partial run cannot claim completeness | 5, 3 |
| [`usage_meter.py`](../../libs/budgets/budgets/usage_meter.py) | Total metered usage without double-counting repeated reports, and without dropping what cannot be attributed. Moved to budgets as `budgets.usage_meter` (consolidation Task 13) | 1 |
| [`link_graph.py`](link_graph.py) | Reconcile a registry against the tree: ghosts (declared, unbuilt), dangling links, orphans (built, unindexed) | 3, 1 |
| [`step_outcome.py`](step_outcome.py) | Run a step after a SKIPPED dependency but not a FAILED one, and never report green for work that was skipped | 1 |
| [`freshness_window.py`](freshness_window.py) | Five-state freshness: ready / stale / still-arriving / empty / unreadable, with a cursor and a stability window | 1, 5 |
| [`readiness.py`](readiness.py) | Ready only when every positive signal is present, every busy signal absent, for N consecutive samples | 2 (a check that does not check) |
| [`remote_command.py`](remote_command.py) | Allow-list then quote every value reaching a shell; quoted heredocs for payloads; the precondition runs remotely | 6 |
| [`parameter_registry.py`](parameter_registry.py) | Resolve every externalised business parameter up front, typed, scoped and as-of — all faults at once, before any write | 1, 5 |
| [`public_projection.py`](public_projection.py) | Project an internal record onto a public surface by whitelist, recursively, with text scrubbing and a not-yet-public gate | 4 |
| [`deterministic_archive.py`](../../libs/artifacts/artifacts/deterministic_archive.py) | A zip whose bytes depend only on its contents: fixed epoch, sorted entries, stored, pinned permissions, LF. Moved to artifacts as `artifacts.deterministic_archive` (consolidation Task 4) | 3 |
| [`test_report_gate.py`](../../libs/testgate/testgate/report_gate.py) | Judge a test run by what actually ran — zero collected and any skip are failures, whatever the exit status. Moved to testgate as `testgate.report_gate` (consolidation Task 24) | 1 |
| [`template_params.py`](template_params.py) | Reconcile a deployment payload against the parameters its template declares, before the deploy | 5, 1 |
| [`batch_envelope.py`](../../libs/rows/rows/batch_envelope.py) | Pack rows into messages bounded by count *and* measured serialized size; row ids from identity, not position. Moved to rows as `rows.batch_envelope` (consolidation Task 20) | 1, 2 |
| [`sql_identifier.py`](sql_identifier.py) | Identifiers allow-listed then quoted, values bound — the two paths made non-interchangeable | 6 |
| [`lazy_dependency.py`](lazy_dependency.py) | Import a heavy or optional dependency at point of use, failing with what is missing and how to install it | 2 |
| [`refusal.py`](refusal.py) | A refusal carries facts and a closed reason code, never prose; each surface renders its own sentence | 4, 1 |
| [`checked_population.py`](checked_population.py) | A floor so a check that discovered too little fails, and a census so a NEW subject forces a decision | 1, 5 |
| [`sub_deadline.py`](../../libs/budgets/budgets/sub_deadline.py) | Nested budgets: refuse a sub-step that cannot finish before starting it, and reserve a margin for closing work. Moved to budgets as `budgets.sub_deadline` (consolidation Task 13) | 2 |
| [`redact_or_fail.py`](redact_or_fail.py) | Redact, then re-scan the result — a transform that no-ops must refuse, not ship | 4 |
| [`verified_escalation.py`](verified_escalation.py) | Escalate until the goal is observed; reaching it only via a degraded rung fails rather than passing silently | 1 |
| [`carry_forward.py`](carry_forward.py) | A prior blocking finding survives at its original severity unless positively disproved; absence is not disproof | 5, 1 |
| [`loosening_audit.py`](loosening_audit.py) | Report a control moved in its declared permissive direction, as a class distinct from any change | 2, 1 |
| [`single_root.py`](single_root.py) | Refuse a name two resolvers can both resolve, and flag one resolving into a retired tree | 6, 1 |
| [`canonical_json.py`](../../libs/ground-rules/ground_rules/canonical.py) | A byte-stable canonical form, because `sort_keys=True` is not a fingerprint. Moved to ground-rules as `ground_rules.canonical` (consolidation Task 1) | 3 |
| [`settle.py`](settle.py) | A poll loop with three outcomes, so an unreadable probe never becomes success | 1 |
| [`temporary_lifecycle.py`](../../libs/temporaries/temporaries/temporary_lifecycle.py) | One rule for flags, waivers and pins: owner, expiry, closed-ticket coupling, and the retirement asymmetry. Moved to temporaries as `temporaries.temporary_lifecycle` (consolidation Task 17) | 2 |
| [`suppression_hygiene.py`](../../libs/temporaries/temporaries/suppression_hygiene.py) | A waiver that dies with the line it excuses; an unused one reports itself. Moved to temporaries as `temporaries.suppression_hygiene` (consolidation Task 17) | 2, 5 |
| [`quantity.py`](../../libs/rows/rows/quantity.py) | The unit travels with the value, and the converter refuses a conversion it was not told how to make. Moved to rows as `rows.quantity` (consolidation Task 20) | 1 |
| [`segment_prefix.py`](segment_prefix.py) | Whole-segment prefix matching, so `billing` never matches `billing_admin` | 6 |
| [`immutable_archive.py`](../../libs/artifacts/artifacts/immutable_archive.py) | Refuse to republish a name with different bytes; an identical retry is a silent no-op. Moved to artifacts as `artifacts.immutable_archive` (consolidation Task 4) | 3 |
| [`oracle_independence.py`](../../libs/static-scan/static_scan/oracle_independence.py) | Prove an answer key was not computed by the thing it judges. Moved to static-scan as `static_scan.oracle_independence` (consolidation Task 5) | 5 |
| [`deferral_markers.py`](../../libs/temporaries/temporaries/deferral_markers.py) | Every parked thing cites an open row, in both directions, with a parse floor. Moved to temporaries as `temporaries.deferral_markers` (consolidation Task 17) | 5 |
| [`blind_scanner.py`](../../libs/testgate/testgate/blind_scanner.py) | A negative assertion must plant a canary and find it, or it proves nothing. Moved to testgate as `testgate.blind_scanner` (consolidation Task 24) | 1, 5 |
| [`provenance_origin.py`](../../libs/evidence/evidence/provenance_origin.py) | A default that cannot impersonate a claim; absent authority is the lowest, not the highest. Moved to evidence as `evidence.provenance_origin` (consolidation Task 10) | 5 |
| [`issue_catalogue.py`](issue_catalogue.py) | A closed code registry that is the only constructor; literal wording; three-way reconciliation | 1, 4 |
| [`coverage_denominator.py`](coverage_denominator.py) | A coverage figure that states its denominator and counts what it never observed | 5 |
| [`hook_liveness.py`](hook_liveness.py) | A guard's health signal independent of what it guards, so a guard that stopped cannot report clean | 1 |
| [`landed_assertion.py`](landed_assertion.py) | Read the remote back and compare identity; an idempotent no-op is not a publication | 1 |
| [`capacity_preflight.py`](../../libs/budgets/budgets/capacity_preflight.py) | Assert consumable capacity before the first write, summing every pending demand. Moved to budgets as `budgets.capacity_preflight` (consolidation Task 13) | 2 |
| [`approval_digest.py`](../../libs/content-pins/content_pins/approval.py) | An approval invalidated by content change AND by upstream movement, with defaults omitted. Moved to content-pins as `content_pins.approval` (consolidation Task 8) | 3 |
| [`stream_reducer.py`](stream_reducer.py) | Fold frames absorbingly: ignore everything after terminal, count what was dropped | 1 |
| [`spec_loader.py`](spec_loader.py) | Id equals file stem, no duplicate ids, non-finite refused at the parse boundary, inert keys rejected | 1, 3 |
| [`keyed_random.py`](../../libs/rows/rows/keyed_random.py) | Per-entity streams from a stable key, so adding an entity reshuffles nothing; algorithm recorded. Moved to rows as `rows.keyed_random` (consolidation Task 20) | 3 |
| [`destructive_plan.py`](destructive_plan.py) | Account assertion, typed phrase, ordered phases, and an unrecognised match left alone and reported | 4 |
| [`result_envelope.py`](result_envelope.py) | A result that states what it could not do, separating failed from never-attempted | 1 |
| [`decay_pin.py`](decay_pin.py) | Knowledge that reports its own age; a stale fact is readable but not assertable | 2, 5 |
| [`engine_attestation.py`](../../libs/evidence/evidence/engine_attestation.py) | Prove a run was served by the engine asked for, from the runner's records — never from the reply, since a denial contains the sentinel. Moved to evidence as `evidence.engine_attestation` (consolidation Task 10); it moves on to llm-eval in folds Task 32 | 3, 5 |
| [`gate_command.py`](../../libs/static-scan/static_scan/gate_command.py) | Lint the command string that registers a gate: unquoted interpolation, bare interpreter, tolerant tail, unbalanced quoting. Moved to static-scan as `static_scan.gate_command` (consolidation Task 5) | 2, 1 |
| [`effect_adjudication.py`](../../libs/static-scan/static_scan/effect_adjudication.py) | Adjudicate by the effect an executable produces, not by a wrapper's name; indirected payloads deny. Moved to static-scan as `static_scan.effect_adjudication` (consolidation Task 5) | 2 |
| [`enumeration_anchor.py`](enumeration_anchor.py) | Recount an artifact's own members from a declared anchor; an unrecognised anchor skips, and columns are declared apart from rows | 3 |
| [`reciprocity.py`](reciprocity.py) | Edges whose target exists and does not answer back, as a class distinct from dangling | 1, 5 |
| [`clause_sync.py`](clause_sync.py) | Keep N copies of one instruction in step by clause rather than by bytes, so wording may differ | 2, 6 |
| [`supersession_sweep.py`](supersession_sweep.py) | Stop retired terminology spreading without flagging the dated records that must keep it | 2, 3 |
| [`prefilter_parity.py`](../../libs/evidence/evidence/prefilter_parity.py) | Prove a cheap pre-filter admits every positive the expensive gate would find, on a declared sample. Moved to evidence as `evidence.prefilter_parity` (consolidation Task 10) | 2, 3 |
| [`headroom.py`](../../libs/budgets/budgets/headroom.py) | Banded distance to a ceiling on every observation, with projected exhaustion from a supplied previous reading. Moved to budgets as `budgets.headroom` (consolidation Task 13) | 2, 1 |
| [`refutation.py`](../../libs/evidence/evidence/refutation.py) | A claim stands only if a refutation ran and failed; the default for "could not test" is declared in advance. Moved to evidence as `evidence.refutation` (consolidation Task 10) | 5, 1 |
| [`attested_verdict.py`](attested_verdict.py) | A verdict carrying the population it was reached over; empty, incomplete and inconsistent are their own statuses | 1, 3 |
| [`suite_floor.py`](../../libs/testgate/testgate/suite_floor.py) | Per-group floors on executed cases, so a suite cannot shrink behind a flat total; a raise is proposed, not applied. Moved to testgate as `testgate.suite_floor` (consolidation Task 24) | 1, 2 |
| [`gap_register.py`](gap_register.py) | Monotonic never-reused identifiers and an answer against a closed id that writes nothing | 4, 1 |
| [`catalog_parity.py`](catalog_parity.py) | Join a manifest against its catalog row in both directions, counting the rows that cannot be checked | 3 |
| [`intent_pin.py`](../../libs/content-pins/content_pins/intent_pin.py) | Structural equality with placeholder masking, so a redacted record proves identical to its filled copy. Moved to content-pins as `content_pins.intent_pin` (consolidation Task 8) | 3, 6 |
| [`unfilled_slot.py`](unfilled_slot.py) | Whole-tree placeholder sweep with no extension exemption; a leftover template is itself a finding | 1, 3 |
| [`witness_quorum.py`](../../libs/evidence/evidence/witness_quorum.py) | Independent witnesses of different kinds agreeing about one named subject; one failure outranks any number of successes. Moved to evidence as `evidence.witness_quorum` (consolidation Task 10) | 6, 3 |
| [`set_manifest.py`](../../libs/artifacts/artifacts/set_manifest.py) | A set-level record beside N archives, so a missing or extra member is visible though each verifies. Moved to artifacts as `artifacts.set_manifest` (consolidation Task 4) | 3 |
| [`router_reachability.py`](router_reachability.py) | Every routing entry resolves or carries a status from a closed set; prose is not a status | 2, 6 |
| [`propagation_diff.py`](propagation_diff.py) | From a diff alone: content changed with a stalled currency date, a new file absent from its index, an unanswered reference | 3, 1 |
| [`doc_claims.py`](doc_claims.py) | Resolve a document's path references and recompute the counts it declares, now | 3 |
| [`plan_status.py`](../../libs/temporaries/temporaries/plan_status.py) | A machine-readable status per plan item, and a deferral whose own closure condition now holds. Moved to temporaries as `temporaries.plan_status` (consolidation Task 17) | 3 |
| [`verdict_tripwire.py`](../../libs/evidence/evidence/verdict_tripwire.py) | Prove an optimisation changed no verdict, with loosening and tightening as separate classes. Moved to evidence as `evidence.verdict_tripwire` (consolidation Task 10) | 2 |
| [`hand_count.py`](hand_count.py) | Byte-identical duplicates under two roots (high confidence) and prose numbers near a recomputable population (low, and said so) | 3 |
| [`fidelity_ledger.py`](fidelity_ledger.py) | Kept, dropped and altered per unit with a reason from a closed vocabulary, recounted against the output | 3, 1 |
| [`junit_gate.py`](../../libs/testgate/testgate/junit.py) | A vendor runner's report gated on executed cases and a skip budget; an unparseable report raises. Moved to testgate as `testgate.junit` (consolidation Task 24) | 1, 3 |
| [`precondition_ledger.py`](precondition_ledger.py) | Preconditions as data: verified, reused-or-created, owned, reversible, with `unknown` first class | 5, 1 |
| [`translation_ledger.py`](translation_ledger.py) | Per-element fate and a refusal to emit while anything is unmapped, dropped or guessed | 3, 5 |
| [`ignore_contract.py`](ignore_contract.py) | The tracked index against the ignore claim, plus secret-shaped names and editor lock files — path and reason only | 4, 2 |
| [`exception_register.py`](../../libs/temporaries/temporaries/exception_register.py) | A register of exceptions checked in both directions, with exactly one entry per subject. Moved to temporaries as `temporaries.exception_register` (consolidation Task 17) | 3 |
| [`owner_sweep.py`](../../libs/temporaries/temporaries/owner_sweep.py) | Sweep by owner-process liveness rather than age, and return leaks as a named failure. Moved to temporaries as `temporaries.owner_sweep` (consolidation Task 17) | 4, 1 |
| [`experiment_quarantine.py`](../../libs/static-scan/static_scan/experiment_quarantine.py) | Isolation as a test: every import of a quarantined module, with its line, and no exemption for tests. Moved to static-scan as `static_scan.experiment_quarantine` (consolidation Task 5) | 5 |
| [`parameter_contract.py`](parameter_contract.py) | Supplied values against a declared schema; a placeholder is fatal for the stage about to run and reported for the rest | 1, 2 |
| [`descriptor_identity.py`](../../libs/content-pins/content_pins/descriptor_identity.py) | The reviewed descriptor against the copy at the reference, artifacts resolved on that reference, secrets compared masked, a failed fetch fatal. Moved to content-pins as `content_pins.descriptor_identity` (consolidation Task 8) | 3, 6 |
| [`version_skew.py`](version_skew.py) | Load today's content with the deployed revision's code; skew, regression and content error as separate classes | 6, 3 |
| [`pointer_publish.py`](pointer_publish.py) | Revision-addressed prefix, pointer last, previous set retained, and a refused publish returned as an observable value | 1, 6 |
| [`version_lock.py`](../../libs/content-pins/content_pins/version_lock.py) | `key` and `version` pinned to their content digest (entry id built with `encode_parts`); an in-place change is an error and additions are not. Moved to content-pins as `content_pins.version_lock` (consolidation Task 8) | 3, 2 |
| [`unfalsifiable_test.py`](../../libs/static-scan/static_scan/unfalsifiable_test.py) | Tests that cannot fail: no assertion, a swallowed exception, a discarded comparison — and an empty collection. Moved to static-scan as `static_scan.unfalsifiable_test` (consolidation Task 5) | 1 |
| [`dead_flag.py`](dead_flag.py) | Configuration keys written and never read, with the key's own tests excluded from the read side | 2, 1 |
| [`dead_definition.py`](dead_definition.py) | Exports with no shipping importer, separating test-only from unused, honouring a declared interface | 3 |
| [`stale_comment.py`](stale_comment.py) | A comment stating a number the code beside it no longer uses | 3 |
| [`history_sweep.py`](history_sweep.py) | Coverage over the declared revision range, with any unreadable object a hard failure, path and kind only | 4, 3 |
| [`step_binding.py`](../../libs/artifacts/artifacts/step_binding.py) | Each artifact bound to its declared step, in order, at the declared count, with nothing unlisted. Moved to artifacts as `artifacts.step_binding` (consolidation Task 4) | 3 |
| [`secret_sink.py`](secret_sink.py) | Mask at a log sink, raise at every other sink, naming the secret by key and never by value | 4, 6 |
| [`nested_budget.py`](../../libs/budgets/budgets/nested_budget.py) | An outer budget must exceed its children's worst case, counting retries and the per-child misreading. Moved to budgets as `budgets.nested_budget` (consolidation Task 13) | 2 |
| [`path_budget.py`](path_budget.py) | A hash-shortened name within a length budget, or an error — never a clamp | 1, 2 |
| [`absence_verdict.py`](absence_verdict.py) | Present / proven-absent / could-not-read, freshness taken as the oldest source's, with a lookup witness | 5, 1 |
| [`held_removal.py`](held_removal.py) | A destructive decision held until the same set is confirmed repeatedly from complete reads; a flap resets | 4, 1 |
| [`blast_radius.py`](blast_radius.py) | Fraction, floor and cap together, refusing a configuration whose cap can never bind | 2 |
| [`run_budget.py`](../../libs/budgets/budgets/run_budget.py) | A side-effect cap scoped to the logical run, latching on breach, refusing when prior work cannot be read. Moved to budgets as `budgets.run_budget` (consolidation Task 13) | 2 |
| [`may_have_landed.py`](may_have_landed.py) | Landed / not-landed / may-have-landed, where only a proven pre-effect failure is safe to retry | 1, 5 |
| [`evaluated_scope.py`](evaluated_scope.py) | Pass / fail / unevaluated with operand counts, ran-of-registered summaries, and a non-zero code for incomplete coverage | 1, 3 |
| [`vouched_freshness.py`](vouched_freshness.py) | Fresh / stale-ok / refuse from two windows, a future timestamp as a clock fault, and a marker expiry aligned to its data | 1, 2 |
| [`fail_closed_rollup.py`](fail_closed_rollup.py) | Allow only when every expected rule ran and allowed; unknown denies, empty is not-evaluated | 1, 2 |
| [`three_stage_ladder.py`](three_stage_ladder.py) | Off / parity / on, where parity lets the old path decide and a new-side exception is a disagreement | 2, 1 |
| [`deploy_certify.py`](deploy_certify.py) | A settle window plus a changed-since clock, where any transition restarts the clock and unreadable never certifies | 3, 6 |
| [`check_executed.py`](../../libs/testgate/testgate/check_executed.py) | Each required check completed, non-skipped and non-cancelled, on this exact commit. Moved to testgate as `testgate.check_executed` (consolidation Task 24) | 1, 3 |
| [`shrink_gate.py`](shrink_gate.py) | Refuse, prove-each or proceed on a vanished share — and an empty live population returned as blind | 1, 4 |
| [`merge_lint.py`](../../new-new/sql-lint/databricks/rules.py) | A merge with no by-source arm and an overwrite with no column list, over comment- and literal-stripped text. Moved to static-scan (consolidation Task 5), then into sql-lint as three Databricks rules (folds Task 31) | 1 |
| [`key_fitness.py`](../../libs/rows/rows/key_fitness.py) | The declared write key asserted unique on the input, bound to the statement, naming the duplicate values. Moved to rows as `rows.key_fitness` (consolidation Task 20) | 1 |
| [`watermark_advance.py`](watermark_advance.py) | Advance by maximum with four named outcomes; opaque cursors are replaced, and holds carry their reason | 1 |
| [`peer_guard.py`](peer_guard.py) | Skip / proceed / refuse on a peer's activity, failing closed on unreadable, with an asymmetric wait | 6 |
| [`subject_claim.py`](subject_claim.py) | An expiring lease per subject, holder-conditional release, a reserve-respecting retry, and a stamp minted inside the claim | 6, 4 |
| [`one_way_verb.py`](one_way_verb.py) | A larger quorum for a one-way step, withheld by name on a shortfall, with gates re-checked after a cooling window | 4, 3 |
| [`destructive_replace.py`](destructive_replace.py) | Four barriers before a replace: every unit reported, weights equal, scope equal in both directions, written equals reported | 4, 1 |
| [`evidence_rollup.py`](../../libs/evidence/evidence/evidence_rollup.py) | Weighted noisy-OR with contest detection, declared keys forced to review, and review state derived rather than stored. Moved to evidence as `evidence.evidence_rollup` (consolidation Task 10) | 5 |
| [`threshold_margin.py`](../../libs/budgets/budgets/threshold_margin.py) | Thresholds refusing a margin of one, an empty table and a code default, with a propose-to-review path. Moved to budgets as `budgets.threshold_margin` (consolidation Task 13) | 2 |
| [`shrink_ratchet.py`](shrink_ratchet.py) | A set that may only shrink by membership, with the parsed set proved equal to the one in force | 2 |
| [`chain_verify.py`](../../libs/content-pins/content_pins/chain_verify.py) | Verify before append, a null link only at index zero, a sealer separate from the writer, anchored verification. Moved to content-pins as `content_pins.chain_verify` (consolidation Task 8) | 3, 4 |
| [`gate_harness.py`](../../libs/testgate/testgate/gate_harness.py) | Drive a gate from synthetic input with its own path overridable, so the suite can be proved to fail. Moved to testgate as `testgate.gate_harness` (consolidation Task 24) | 3 |
| [`harness_reachability.py`](harness_reachability.py) | Tracked, not ignore-listed, and carrying no home-rooted path | 6 |
| [`refusal_registry.py`](../../libs/testgate/testgate/refusal_registry.py) | One refusal interface across every fake, one shared clock, and an unconsumed injection failing at teardown. Moved to testgate as `testgate.refusal_registry` (consolidation Task 24) | 1 |
| [`fixture_provenance.py`](fixture_provenance.py) | Provenance per committed fixture, with a sensitive-shaped one requiring a named voucher | 4, 5 |
| [`secret_alphabet.py`](secret_alphabet.py) | Size a secret's alphabet against the strictest comparator that will see it, and report the resulting entropy | 5, 2 |
| [`privacy_scan.py`](privacy_scan.py) | Allowlist by field name AND value shape, then rescan the assembled output | 4 |
| [`decide_number.py`](decide_number.py) | Land-time allocation with branch reservations, visible collisions, and a churn signal | 4 |
| [`monolith_pin.py`](../../libs/static-scan/static_scan/monolith_pin.py) | Per-definition AST digests and a control-flow-keyed module digest, for a file that cannot be imported. Moved to static-scan as `static_scan.monolith_pin` (consolidation Task 5) | 3 |
| [`config_cache_key.py`](../../libs/content-pins/content_pins/config_cache_key.py) | The whole resolved contract in the key, with identifying values hashed so none appears in the key text. Moved to content-pins as `content_pins.config_cache_key` (consolidation Task 8) | 1, 4 |
| [`fitness_envelope.py`](fitness_envelope.py) | An unreadable response as a row with an explicit no-claim value, capped envelope and named exception | 1, 3 |
| [`partial_batch.py`](partial_batch.py) | A ledger row for every planned action, blocked classes included, so a partial batch reconstructs from the ledger | 3, 1 |
| [`escalate_once.py`](escalate_once.py) | Alert on what is new, never on recovery, and never remind on a breach that declared itself unclearable | 2 |

Failure classes are defined in [`../pattern-library-seed.md`](../pattern-library-seed.md).

## Provenance

Each capability is abstracted, not copied: no company, product, account, host or table identifier
appears, and the shape of the estate it came from is stated rather than cited. Observed constants are
kept, because a constant is the reusable part.

| Source shape | Capabilities |
|---|---|
| The architecture study of shipped systems | `verdict_rollup`, `artifact_evidence` |
| An event-publisher estate — webhook intake, a leased-claim table in front of a fan-out bus, and a read client for a background-synced identity cache | `stable_paging`, `endpoint_proof`, `leased_claim`, `deadline_read`, `opaque_failure` |
| A weekly usage/cost reporting pipeline over an organisation snapshot | `parent_forest`, `accepted_baseline`, `published_pointer` |
| A warehouse-to-lakehouse dual-run reconciliation | `rowset_fingerprint` |
| A token-relay endpoint behind a gateway authorizer | `field_allowlist` |
| An offline validator and config generator for a declarative API gateway | `tool_schema`, `generated_artifact` |
| A read-only prober for endpoints named in intake tickets | `address_guard` |
| A CI job syncing repository artifacts into an enterprise registry | `submission_ledger` |
| A semantic-layer contract validator and ontology-generation diagnostic | `review_hash`, `qualified_name` |
| A reporting knowledge base reconciled by machine and stewarded by hand | `decision_merge` |
| A valuation store with per-document revisions and append-only outcomes | `revision_guard` |
| A metadata harvest scopeable from whole-estate down to one schema | `scope_stamp` |
| A session recorder and federation crawler over a knowledge estate | `usage_meter`, `link_graph` |
| A multi-stage deployment workflow with optional, scope-selected stages | `step_outcome` |
| A scheduler's upstream-data check over an object store | `freshness_window` |
| A browser test harness with composite page-readiness | `readiness` |
| A console driving a batch scheduler over SSH | `remote_command` |
| A transform whose business parameters live in a temporal registry table | `parameter_registry` |
| A release-notes generator publishing to a public static site | `public_projection` |
| A reproducible deploy-bundle builder with a staleness check | `deterministic_archive` |
| A repository template whose CI fails the run if any test was skipped | `test_report_gate` |
| A hand-maintained template estate deployed by a payload-driven pipeline | `template_params` |
| A knowledge-graph platform: change-data feeds, a tenant registry on an Iceberg catalog, and a load journal over two adopted tables | `batch_envelope`, `sql_identifier`, `lazy_dependency`, `refusal` |
| Unbuilt capability proposals from the survey notes, re-derived against the sources | `checked_population`, `sub_deadline`, `redact_or_fail`, `verified_escalation`, `carry_forward`, `loosening_audit`, `single_root` |
| The remaining proposals from those notes, written without regard to overlap | `canonical_json`, `settle`, `temporary_lifecycle`, `suppression_hygiene`, `quantity`, `segment_prefix`, `immutable_archive`, `oracle_independence`, `deferral_markers`, `blind_scanner`, `provenance_origin`, `issue_catalogue`, `coverage_denominator`, `hook_liveness`, `landed_assertion`, `capacity_preflight`, `approval_digest`, `stream_reducer`, `spec_loader`, `keyed_random`, `destructive_plan`, `result_envelope`, `decay_pin` |
| A documentation-generation estate: a plugin registry, a multi-agent authoring pipeline, and the gates registered around them | `engine_attestation`, `gate_command`, `effect_adjudication`, `enumeration_anchor`, `reciprocity`, `clause_sync`, `supersession_sweep`, `prefilter_parity`, `headroom`, `refutation`, `attested_verdict`, `suite_floor`, `gap_register`, `catalog_parity`, `intent_pin`, `unfilled_slot`, `witness_quorum`, `set_manifest`, `router_reachability`, `propagation_diff`, `doc_claims`, `plan_status`, `verdict_tripwire`, `hand_count`, `fidelity_ledger` |
| A browser test estate driven by a vendor runner, with a translated suite and a swept scratch tree | `junit_gate`, `precondition_ledger`, `translation_ledger`, `ignore_contract`, `exception_register`, `owner_sweep`, `unfalsifiable_test`, `dead_flag`, `dead_definition`, `stale_comment`, `history_sweep`, `step_binding`, `secret_sink`, `nested_budget`, `path_budget` |
| A valuation platform with job descriptors, a parked experiment tree and a pointer-published model set | `experiment_quarantine`, `parameter_contract`, `descriptor_identity`, `version_skew`, `pointer_publish`, `version_lock` |
| A data-access acceleration estate: reconciliation against several sources, a staged cutover, and a replace-in-place load | `absence_verdict`, `held_removal`, `blast_radius`, `run_budget`, `may_have_landed`, `evaluated_scope`, `vouched_freshness`, `fail_closed_rollup`, `three_stage_ladder`, `deploy_certify`, `check_executed`, `shrink_gate`, `merge_lint`, `key_fitness`, `watermark_advance`, `peer_guard`, `subject_claim`, `one_way_verb`, `destructive_replace`, `evidence_rollup`, `threshold_margin`, `shrink_ratchet`, `chain_verify`, `gate_harness`, `harness_reachability`, `refusal_registry`, `fixture_provenance`, `secret_alphabet`, `privacy_scan`, `decide_number`, `monolith_pin`, `config_cache_key`, `fitness_envelope`, `partial_batch`, `escalate_once` |

## Three rules the sources agreed on without talking to each other

Worth recording as pattern-library entries rather than as code, because they are design rules and not
mechanisms. Each was found independently in three or more unrelated repositories:

1. **Separate observation from interpretation.** A diagnostic pass emits facts — a count, a name, a
   status — and no verdicts, confidences or thresholds. It can then run against broken output and
   still produce a usable report, and the interpretation layer can change without regenerating the
   evidence.
2. **Keep the hard logic pure.** Predicate building, scope resolution and column contracts live in
   modules with no SDK, no clock, no environment and no network, so the part that is actually
   difficult is testable in milliseconds instead of on a cluster. This folder is that rule applied to
   itself.
3. **An escape hatch carries its retirement condition.** A compatibility flag, an accepted exception
   or a legacy-format allowance is written with the date or condition under which it is removed —
   otherwise it is permanent, and the check it bypasses is gone.
