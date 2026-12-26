# Review of new-v3/capabilities, batch 1 (49 capabilities)

Tests for the batch: 866 tests across 48 test files, all OK (`python3 -B -m unittest tests.test_<name> ...` from `new-v3/capabilities`). `artifact_evidence` has no `test_artifact_evidence.py`; it is covered in `tests/test_capabilities.py`. Repros were run with `python3 -B` from `repro/batch-1/` (`r1.py`, `r2.py`). Nothing in the repo was changed.

Overlap kinds: duplicate / partial / would-serve / none. A "planned" note means the analysis doc lists a module that does not exist yet and would consume it.

Contract notes used in the table:
- `empty-pass` = a verdict that returns ok/pass/allow on empty input (README: never default a verdict to pass). Reproduced for each one named.
- `imports sibling` = not a single-file paste.
- `AssertionError/Exception base` = raises a non-ValueError verdict exception (README says raise ValueError; these are deliberate verdict types, low severity).

| capability | one-line (from the code) | overlap | placement | contract issues |
|---|---|---|---|---|
| absence_verdict | Tri-state present / proven-absent / could-not-read over sources, freshness = oldest source, witness key must resolve | none. Family: endpoint_proof, freshness_window, vouched_freshness, witness_quorum | libs | NaN `sla_seconds` or `read_at` gives proven-absent (verified, D13) |
| accepted_baseline | Run gates against the last ACCEPTED baseline; a refusal returns the old baseline; override waived only for the exact candidate | none (llm-eval `baseline` is an explicit pin, same intent). Family: shrink_gate, shrink_ratchet, blast_radius | libs | none |
| address_guard | Check resolved addresses against loopback/link-local/private/public policy, return the addresses to dial | would-serve: new-new/api-pull, llmkit/fetch.py (neither has a private-address guard). egress-allowlist/egress_probe.py is the other direction | libs | NAT64 and IPv4-compatible forms pass (D9) |
| approval_digest | Approval bound to content digest plus upstream digests; states approved/changed/stale-upstream/unapproved | none (deploy-evidence records approvers, not content invalidation). Planned decision queue / review gate would consume. Family: review_hash, intent_pin | libs | imports sibling `canonical_json`; `unresolved` missing from `__all__`; omitting `upstream` approves (D5) |
| artifact_evidence | Seal an evidence record with sha256+size of artifact files under a root; verify later | partial: new-new/artifact-attest/attest.py (`verify` re-hashes SHA256SUMS), new-new/deploy-evidence (artifacts sha256). Family: set_manifest, generated_artifact | libs (file I/O is its purpose, root injected) | `verify` follows `..` out of root (D14); non-dict entry raises AttributeError |
| attested_verdict | Verdict plus eligible/judged/unjudgeable/failed counts; empty, incomplete or non-reconciling is never pass | none. Overlaps: evaluated_scope, coverage_denominator, checked_population, test_report_gate, suite_floor | libs | `floor=0` allows an empty pass (D4) |
| batch_envelope | Pack rows into messages bounded by row count and serialized bytes; stable row ids; unpack | none | libs | `row_id` collisions (D6); `pack` is quadratic (D6) |
| blast_radius | Allowance = clamp(max(fraction*pop, floor), cap) minus work already done; empty population blocked | none (planned guardrail: job-search delist mass-change cap). Family: shrink_gate, headroom | libs, or guardrail | allowance can exceed the population (D7) |
| blind_scanner | A scan only counts if a planted canary was also found; Blind / Present / report | none (injection-pack canary is a different mechanism). Family: redact_or_fail, hook_liveness, suite_floor | libs | AssertionError base |
| canonical_json | Byte-stable canonical JSON + sha256 digest; defaults omission; rejects NaN/bytes | would-serve: six private copies of `canonical()` in deploy-evidence, agent-loop, llm-eval, llm-audit, llm-client, llmkit/grounded.py | libs (shared base) | silent key collision, default hides True (D3) |
| capacity_preflight | Sum pending demands per pool against declared ceilings before the first write | none. Family: headroom, run_budget | libs | Exception base |
| carry_forward | Carry prior blocking findings forward; survive unless quote is gone AND file was touched | none (planned review gate; job-search review gate is the source). Family: supersession_sweep | libs | none |
| catalog_parity | Compare declared fields of manifests vs catalog rows; row/manifest orphans, external names | none. Family: link_graph, reciprocity, exception_register, hand_count | libs | empty-pass (both sides empty gives ok) |
| chain_verify | Verify linked records (index, previous link, null only at 0), append/seal refusal, sealer != writer | duplicate: new-new/deploy-evidence/deploy_evidence.py:160 `chain_problems`, new-new/llm-audit/llm_audit.py (both recompute the hash, so stronger). Also access-review, restore-drill | libs | `verify` never recomputes digests (D1); checkpoint past end reads intact (D1); empty chain is ok |
| check_executed | Each required check name must have a completed success on this exact commit | none. Family: test_report_gate, junit_gate, gate_harness, witness_quorum | libs | any one success hides a failure or in-progress rerun (suspected S3) |
| checked_population | Floor on discovered subjects, census equals declared set, report line with denominator | none; same job as suite_floor and coverage_denominator | libs | `report([],[])` prints `OK ... 0 checked`; AssertionError base |
| clause_sync | Per-clause regex presence/contradiction across N copies of one instruction | none. Family: stale_comment, hand_count, doc_claims | libs | empty-pass (no clauses gives ok) |
| config_cache_key | Cache key from the whole resolved contract, identifying fields hashed; explain/differs | none. Family: canonical_json (should use it) | libs | set values give unstable key (D8); `identifying` as a bare string splits to chars |
| coverage_denominator | Coverage ratio over declared population; refuses empty/duplicate; honest_ratio treats unknown as uncovered | none. Overlaps attested_verdict, evaluated_scope | libs | none |
| dead_definition | Exports no shipping code imports; test-only exports; `__all__` names not defined | none. Family: dead_flag, suppression_hygiene, router_reachability | libs, consumed by a guardrail | empty-pass |
| dead_flag | Config keys written never read, read never written, read only by tests | partial: new-new/feature-flags/flags_lint.py (unreferenced/expired only) | libs, consumed by feature-flags | empty-pass |
| deadline_read | Read a chunked stream under a TOTAL deadline; late-but-finished allowed through `is_complete` | none (llmkit/fetch.py uses per-call timeouts). Family: sub_deadline, nested_budget, settle | libs | default clock injectable, ok |
| decay_pin | Fact with confirmed_at and good_for_days: fresh/due/stale/unverified | none. Family: vouched_freshness, freshness_window, temporary_lifecycle | libs | none |
| decide_number | Reserve a decision number per branch, detect collisions, land, supersede, churn | partial: new-new/adr-log/adr_log.py `next_number`, `supersede` (no branch reservation or collision detection) | libs, consumed by adr-log | supersede cycles and double landing allowed (D10); `churn(now=)` unused |
| decision_merge | Merge machine proposals into a human-decided table without overwriting decided rows | none (planned decision queue; job-search preserve.py is the source). Family: approval_digest, gap_register | libs | destroys a decided row on the second merge (D2) |
| deferral_markers | `TODO(ID-n)` markers must cite an open register row, both directions | none. Family: gap_register, temporary_lifecycle, plan_status | libs | `unreferenced` missing from `__all__`; AssertionError base |
| deploy_certify | Fold a poll sequence into certified/not-settled/unchanged/empty/failed/timed-out/unreadable | would-serve: new-new/deploy-promote, new-new/smoke-probe (`watch`). Family: settle, witness_quorum, verified_escalation | libs, or delivery | certifies after the deadline; ignores later observations (D11) |
| descriptor_identity | Compare reviewed descriptor to the copy at the deploy reference; artifacts present there; secrets masked | none. Family: review_hash, intent_pin, generated_artifact, version_skew | libs, or delivery | empty-pass (two empty descriptors with no artifacts give ok) |
| destructive_plan | Preconditions before deletion: account assertion, ordered phases, group allowlist, typed phrase | none. Family: held_removal, one_way_verb, destructive_replace | libs, or guardrail | `Refused` is an Exception subclass; zero targets still yields a phrase |
| destructive_replace | Four barriers before an append-then-replace: units, weight, scope equality, writes | none. Family: partial_batch, may_have_landed | libs | none |
| deterministic_archive | Byte-reproducible zip from a name-to-bytes map; fixed epoch, modes, sorted | partial: new-new/artifact-attest/attest.py `write_zip` (fixed stamp, mode from disk). Family: immutable_archive, set_manifest | libs, or delivery | newline normalization on by default corrupts binary (D12) |
| doc_claims | Resolve path references and recompute `count:` claims in a document | none. Family: hand_count, stale_comment, enumeration_anchor | libs, consumed by a guardrail | empty-pass (no claims gives ok) |
| effect_adjudication | Allow/ask/deny a shell command by the effects of named scripts; fail closed on unparseable | would-serve: claude-hooks/kit/sql-and-write-gates/side_effect_gate.py, claude-hooks/guard.py (regex class gating) | guardrail logic (libs) | empty command returns allow; inspector bypass (D15) |
| endpoint_proof | An endpoint must show its marker field before its not-found may count | none. Family: absence_verdict | libs | Exception base |
| engine_attestation | Audit a runner event stream: init present, plugins/command/model as asked, no self-reported error | none. Family: witness_quorum, result_envelope | libs | init-only stream is PROVEN (D16) |
| enumeration_anchor | Recount a markdown artifact's members (table, list, heading, id prefix, regex) against a declared number | none. Family: doc_claims, hand_count, coverage_denominator | libs | `id:` anchor overcounts (D17) |
| escalate_once | Alert on a new (subject, rule) or new occurrence, remind after a window, never alert on recovery | would-serve: new-new/notify (no suppression today). Not the same as verified_escalation | libs | none |
| evaluated_scope | Pass/fail/unevaluated outcomes rolled up against a registered set; exit code | none. Overlaps attested_verdict, fail_closed_rollup, verdict_rollup | libs | duplicate outcome names: last wins, a fail is lost (D18) |
| evidence_rollup | Noisy-or of weighted evidence per value, banded, contested | none. Overlaps verdict_rollup, witness_quorum | libs | one source counted twice inflates the band (D19) |
| exception_register | Register of exceptions vs reality, both directions, cardinality | none. Family: temporary_lifecycle, link_graph, reciprocity | libs, consumed by a guardrail | empty-pass |
| experiment_quarantine | AST scan: no file imports a quarantined module | none (maps onto the planned import-confinement check, `scan_confinement`) | libs, consumed by a guardrail | empty tree gives ok; dotted names widen to the package (D20) |
| fail_closed_rollup | Allow only if every expected rule ran and allowed; missing/unrecognised/unexpected deny | none. Overlaps evaluated_scope, readiness, verdict_rollup | libs | duplicate rule: first result wins, a later deny is lost (D21) |
| fidelity_ledger | Per-unit kept/dropped/altered ledger with reason vocabulary; recount against output | none. Family: translation_ledger, partial_batch | libs | empty ledger vs empty output gives ok |
| field_allowlist | Screen caller-supplied fields: honoured / tolerated / reject; identity fields never honoured | would-serve: new-new/webhook-intake, mcp-stdio, agent-loop (each has its own allowlist) | libs | identity list is case-sensitive (D22) |
| fitness_envelope | Every external response becomes a row: covered / absent / no-claim | none. Overlaps result_envelope | libs | `coverage([]).honest` is True |
| fixture_provenance | Each fixture needs a provenance declaration; sensitive-shaped content needs a named voucher | none. Family: provenance_origin, privacy_scan | libs, consumed by a guardrail | `Provenance.synthetic` is never read (S2); empty-pass |
| freshness_window | Ready / stale / unstable / empty / unreadable from newest mtime vs cutoff or window | none. Family: vouched_freshness, decay_pin, settle | libs | future timestamp reads READY (D23) |
| gap_register | Monotonic identifiers for open gaps, answer/strike round trip, audit, restore | none. Family: deferral_markers | libs | `open_item` drops the prefix and width (D24) |
| gate_command | Lint hook/CI registration command strings: empty, no-op, bad quoting, unquoted var, bare interpreter, tolerant tail | would-serve: new-new/git-hooks, claude-hooks settings, new-new/pipeline-lint. Family: hook_liveness | libs, or guardrail | `check_registration_tree` does file I/O (explicit root); labels carry the full path; malformed or unreadable files are skipped silently (D25) |

## Verified defects

All reproduced from `repro/batch-1/r1.py` and `r2.py` (`python3 -B r1.py`, `python3 -B r2.py`).

- **D1 chain_verify.py:92-163, 109-112: `verify` checks links but never recomputes any digest, and a checkpoint past the end verifies nothing.**
  - Repro: records r0, r1, r2 chained by `D(i,p,prev)`. `Record(1,'EVIL',r0.digest,r1.digest)` replaces r1, so only the payload digest changed.
  - Observed: `verify([r0,tam,r2]).status == 'intact'`. `verify([r0,r1,r2], from_checkpoint=50)` returns `Report(status='intact', breaks=(), verified_from=0, verified_to=2)`.
  - Expected: a changed payload is a break (the docstring says `digest_of` is injected, but `verify` has no such parameter). A checkpoint beyond the last record should raise or report that nothing was verified.
  - Fix: add `digest_of` to `verify` and recompute each record; reject `from_checkpoint > last index`.
- **D2 decision_merge.py:169: the second merge destroys a decided row.**
  - Repro: `merge([Row('k','approved',...)], [Row('k','proposed',{'t':'new'})], reviewed=['t'])` gives `[approved v1 (superseded_by 2), proposed v2]`. Feeding that output back as `existing` with the same proposal gives `[('k','proposed',2,None)]`.
  - Observed: the approved v1 row vanishes. `rows = {row.key: row ...}` keeps one row per key, so the later version overwrites the decided one.
  - Expected: both versions survive a re-merge.
  - Fix: key `rows` by `(key, version)` and compare proposals to the highest version only.
- **D3 canonical_json.py:109-112 and :82-88: key collision drops data; a default hides a different value.**
  - Repro: `canonical({1:'a','1':'b'})` gives `{'1': 'b'}`. `canonical({'k':True,'z':1}, defaults={'k':1})` gives `{'z': 1}`.
  - Expected: a collision of keys after `str()` raises NotCanonical; defaults compare by type as well as value.
  - Fix: detect duplicate stringified keys; compare `type(item) is type(default) and item == default`.
- **D4 attested_verdict.py:135 (`floor`): `attest(eligible=0, judged=0, unjudgeable=0, failed=0, floor=0)` returns PASS** ("every one of the 0 eligible item(s) was judged and passed"). Expected: reject `floor < 1` as `checked_population.checked` and `blast_radius.validate` do.
- **D5 approval_digest.py:152: omitting `upstream` approves.** `state_of(Mark(digest=d, upstream={'x':'d1'}), item)` gives `state='approved'`. Expected: a mark that recorded upstream digests must not approve without the caller supplying them. Fix: raise or return STALE_UPSTREAM when `mark.upstream` is non-empty and `upstream is None`.
- **D6 batch_envelope.py:174 and :131-133.**
  - `row_id('b',['a',None]) == row_id('b',['a',''])` is True, and `row_id('b',['a\x1fb']) == row_id('b',['a','b'])` is True. Distinct identities collide. Fix: length-prefix each part and tag None.
  - `pack` re-serializes the growing list for every row: 2000 rows 0.33s, 4000 rows 1.29s (quadratic). Fix: track size incrementally or double-and-bisect.
- **D7 blast_radius.py:134-135: allowance larger than the population.** `allowance(3, Rails(0.1,5,10))` gives `permitted=5`, "5 of 3 item(s) permitted". Fix: `permitted = min(permitted, population)`.
- **D8 config_cache_key.py:58 (`default=str`): a set-valued setting gives a different key per process.** `key({'tags':{'alpha','beta','gamma','delta'}})` under `PYTHONHASHSEED=1,2,3` gives three different keys while `{'k':1}` is stable. Fix: reuse `canonical_json` (sorts sets) or raise on non-JSON types.
- **D9 address_guard.py:109-136: NAT64 and IPv4-compatible forms are allowed.** `address_problem(['64:ff9b::7f00:1'])` and `['::127.0.0.1']` return `None` under `Policy(allow_private=False)`. The IPv4-mapped form (`::ffff:127.0.0.1`) is correctly refused. Exploitable only where a DNS64/NAT64 gateway exists. Fix: unwrap `ipv4_mapped`, `sixtofour`, and the 64:ff9b::/96 and ::/96 prefixes and judge the embedded v4 address.
- **D10 decide_number.py:158-175 and :136-148.** `supersede(s,1,by=2)` then `supersede(s,2,by=1)` succeeds and leaves a cycle (1 and 2 each superseded by the other). `land(state,'b1')` twice allocates numbers 1 and 3 for one branch. Fix: refuse a supersede that creates a cycle; refuse landing a branch that has already landed. The docstring says "in both directions" but only `superseded_by` is written.
- **D11 deploy_certify.py:151-189: certifies late and ignores what follows.**
  - `certify([O(1000,'ok',1000,5),O(1100,'ok',1000,5)], submitted_at=0, settle_seconds=90, deadline_seconds=120)` gives `certified` (the first good observation is 1000s after submission, deadline 120s).
  - `[O(0,ok),O(100,ok),O(120,'failed')]` gives `certified`; the later terminal-bad observation is never read.
  - Fix: check the deadline against the settle-completing observation; evaluate trailing observations after the settle point.
- **D12 deterministic_archive.py:107-108: binary entries are corrupted by default.** `build({'img.bin': b'\x89PNG\r\n\x1a\n\x00\r\x00'})` stores `b'\x89PNG\n\x1a\n\x00\n\x00'`. Fix: default `normalise_newlines=False`, or normalise only names the caller lists as text.
- **D13 absence_verdict.py:93-122: NaN passes every comparison.** `proven_absent([Source('a',100.0,False)], key_resolves=lambda:True, now=1e9, sla_seconds=float('nan'))` gives `proven-absent`; `read_at=nan` also gives `proven-absent`. Fix: reject NaN with `math.isnan` for `sla_seconds`, `now` and `read_at`.
- **D14 artifact_evidence.py:127-133 (`verify`):** `verify({'artifacts': {'../'*12+'etc/hosts': {sha256, bytes}}}, root=tmp)` returns `[]` (verified against `/etc/hosts`); a record can make `verify` hash a file outside `root`. Also `{'artifacts':{'ok.json':'abc'}}` raises AttributeError instead of returning a problem. Fix: resolve and require `relative_to(root)`; check `isinstance(expected, dict)`.
- **D15 effect_adjudication.py:99-102: an inspector head hides anything else on the segment.** With `inspectors=['echo','grep']` and `{'deploy.sh': 'irreversible'}`: `echo $(deploy.sh)`, `echo hi & deploy.sh` and ``grep x `deploy.sh` `` all return `('allow','no effectful artifact named')`. Also `adjudicate('', ...)` returns allow. Fix: skip the segment only if it has no `$(`, backtick, `<(`, or single `&`; treat an empty command as not-evaluated.
- **D16 engine_attestation.py:110-157: a run with only an init record is PROVEN.** `audit_engine(['{"type":"init"}'])` returns `(0, [])`; a stream truncated before any `result` record is attested. Fix: missing `result` is a finding (NO_METADATA or FINDING).
- **D17 enumeration_anchor.py:165: `id:` anchor counts punctuation variants as distinct ids.** `recount('See ADR-1: Title and ADR-1. Also ADR-2, ADR-2).', 'id:ADR-')` gives 3 (expected 2): `_TOKEN` allows `.` and `:` so `ADR-1:` and `ADR-1.` differ. Fix: strip trailing `.:-` from tokens.
- **D18 evaluated_scope.py:119: duplicate outcome names, last wins.** `rollup([Outcome('x','fail'), Outcome('x','pass')], registered=['x']).failed == 0`. A repeated name in `registered` also double-counts (registered=2). Fix: raise on duplicates in outcomes and registered.
- **D19 evidence_rollup.py:132-136: one source listed twice raises the band.** `rollup([E('a','v',0.7)]).band == 'probable'` but `rollup([E('a','v',0.7),E('a','v',0.7)]).band == 'confident'`. Fix: collapse by source (max weight) before noisy-or.
- **D20 experiment_quarantine.py:104 (`_top_level` on `quarantined`):** `check({'a.py':'import app.core\n'}, quarantined=['app.experiments'])` reports a breach of `app`. Quarantining a submodule bans the whole package. Fix: compare against the full dotted name and its prefixes.
- **D21 fail_closed_rollup.py:88: duplicate rule, first result wins.** `combine([Result('r','allow'), Result('r','deny','bad')], expected=['r']).outcome == 'allow'`. Fail-open on a repeated rule. Fix: raise or deny on duplicates, or take the worst decision.
- **D22 field_allowlist.py:70-97, 148: identity guard is case-sensitive.** `screen({'Email':'x'}, honoured=['Email'])` and `honoured=['userId','tenantId']` are accepted. Fix: casefold and strip `_`/`-` before the identity check.
- **D23 freshness_window.py:165-175: a future `newest` is READY.** `assess(now+30d, now=now, window=1d).state == 'ready'`. absence_verdict treats this as a clock fault. Fix: newest > now (beyond a tolerance) gives UNREADABLE.
- **D24 gap_register.py:136: `open_item` loses the prefix and width.** `empty('DEC', width=2)`, then two `open_item` calls give ids `DEC-01` then `GAP-0002`, and the new register has `prefix='GAP', width=4`. Fix: `register._replace(counter=number, items=...)`.
- **D25 gate_command.py:157-160, 182-185: unreadable or malformed registration files read as clean.** A directory with an invalid-JSON file and a mode-0 file returned `[]`; a valid file reported its no-op finding only when readable. `harvest_commands` returns `[]` on `ValueError` and `check_registration_tree` `continue`s on `OSError`. Fix: report each as a finding (the gate it registers cannot be read).

## Suspected

- **S1** `check_executed.py:147-148`: reproduced behaviour, defect depends on intent. `audit([Run('t','c','completed','failure'), Run('t','c','completed','success')], ...)` is ok, and a success plus an `in-progress` rerun is ok. `Run` carries no timestamp, so "latest wins" cannot be implemented; decide whether any success is enough.
- **S2** `fixture_provenance.py:69-73`: `Provenance.synthetic` is never read. A fixture declared `synthetic=False` with an origin and no sensitive shape passes. Cannot tell whether that is intended.
- **S3** `descriptor_identity.py:176-183`: non-secret differences print `%r` of both values, so a secret nested inside a non-secret top-level field is printed. Not reproduced because `secret_keys` is top-level only by design.
- **S4** `deadline_read.py`: the deadline is only checked after a chunk arrives; a blocking `read` is not bounded. Probably intended (stated as a total, not per-call, bound); not reproduced.
- **S5** `escalate_once.py:108-118`: `occurrences` tuple grows without bound for a long-lived pair. Not measured.

## Overlap clusters

Same mechanism or should merge:
- **Verdict that cannot pass on empty input:** attested_verdict, evaluated_scope, fail_closed_rollup, coverage_denominator, checked_population, fitness_envelope, and (outside the batch) verdict_rollup, suite_floor, test_report_gate, readiness. Same idea in ten files; one `verdict` lib with these as modes would remove D4, D18, D21 as a class.
- **Absence is not proof:** absence_verdict, endpoint_proof, freshness_window, vouched_freshness, decay_pin, settle, witness_quorum, result_envelope. Shared NaN/future-timestamp handling (D13, D23) belongs in one place.
- **Canonical form:** canonical_json should replace config_cache_key's `_canonical`, descriptor_identity's `_canonical`, decision_merge's `fingerprint_of`, and the six module copies (deploy-evidence, agent-loop, llm-eval, llm-audit, llm-client, llmkit/grounded.py). It is the only inter-capability import in the batch (approval_digest).
- **Hash chain:** chain_verify duplicates deploy-evidence `chain_problems` and llm-audit `verify`; the kit versions recompute hashes. Fold the capability into those modules' shared lib, with the recompute (D1).
- **Register against reality, both directions:** catalog_parity, exception_register, link_graph, reciprocity, dead_definition, dead_flag, deferral_markers, gap_register. Common core: two sets, three kinds of mismatch.
- **Hand-maintained facts:** doc_claims, enumeration_anchor, clause_sync, stale_comment, hand_count.
- **Gate registration and liveness:** gate_command, hook_liveness, harness_reachability.
- **Approvals and decisions (planned decision queue / review gate):** approval_digest, decision_merge, carry_forward, gap_register, decide_number, review_hash, intent_pin. All map onto the planned "decision queue and review gate"; decide_number also onto the adr-log fold.
- **Destructive operations (planned guardrails):** destructive_plan, destructive_replace, blast_radius, held_removal, one_way_verb, partial_batch, shrink_gate. blast_radius is the planned mass-change cap from job-search.
- **Baseline:** accepted_baseline with shrink_gate, shrink_ratchet.
- **Import confinement (planned `scan_confinement`):** experiment_quarantine; D20 should be fixed before it is used.
- **Hook/command gating:** effect_adjudication belongs next to claude-hooks side_effect_gate; fix D15 first.
- **Delivery:** deploy_certify, descriptor_identity, deterministic_archive, artifact_evidence (with artifact-attest and deploy-promote), immutable_archive, set_manifest.

## Personal data

None found in the 49 files or in their test files (grep for user paths, emails, names, employer or client names, and credential shapes). `field_allowlist.py:27,58-59` mentions `client_id` as an OAuth field name only.
