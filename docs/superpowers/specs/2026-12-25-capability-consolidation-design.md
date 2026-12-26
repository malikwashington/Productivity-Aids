# Consolidation design: new-v3/capabilities into libs/

Input to an implementation plan. Read-only design; nothing in the repo was changed.

Sources:
- `new-v3/capabilities/README.md`, the capability contract.
- `NEW-MODULES-ANALYSIS.md`: Structure, Placement, Fold into existing modules, To build, and new-v3/capabilities.
- `docs/superpowers/plans/2026-12-19-module-layout-migration.md`: Global Constraints, Task 0 format, Part C.
- `docs/reviews/2026-12-25-new-v3/batch-{1,2,3}.md`. Defects are cited as `b1 D7`, `b2 D18` and `b3 12`.
- The 147 source files. Signatures were extracted with `ast`; test counts come from `def test_` per file, plus `test_capabilities.py` split 9/12 between verdict_rollup and artifact_evidence.

Result: **one core lib plus 25 mechanism libs, 26 in all.** All 147 capabilities are assigned, each exactly once (the check is in section 2.Z), and all 2,735 tests are accounted for.

Facts that shape the design:
- **No module consumes a capability today.** The only import between capabilities is `approval_digest` importing `canonical_json`, and grep finds no import from outside `new-v3/`. So when two capabilities merge, the APIs can change freely. The only callers that need remapping are the tests.
- **Each capability's contract was right, but the rule enforcing it lived in each file.** The 70 defects fall into seven classes. Six of them are inputs that no single capability owns: empty input, NaN, repeated names, a lone string, hash order and separators. Section 1 enforces those once.

Layout rules used below:
- A lib lives at `libs/<folder>/`, where `<folder>` is kebab-case.
- The package is `libs/<folder>/<pkg>/`, with `<pkg>` the snake_case form of the folder name. That keeps everything two levels under `libs/`.
- Tests live in `libs/<folder>/tests/`. `libs/<folder>/module.json` holds `name` (= `<folder>`), `exports` (one key per submodule, mapping to `<pkg>/<sub>.py`) and `depends_on`.
- Each former capability becomes one submodule, moved with `git mv` so its history follows.
- Package `__init__` files export submodule names only. Most capabilities export `check`, `audit`, `Report` and `Finding`, so flattening them into one namespace would collide.
- **No lateral dependencies.** Every mechanism lib depends on `ground-rules` and nothing else. Combinations are packs (`packs/<name>.json`), not imports.
- No package or submodule name starts with `test`. `test_report_gate` becomes `testgate.report_gate`, so a runner does not collect it as a test file. No name shadows a stdlib module (CONVENTIONS).

---

## 1. Core rules lib: `ground-rules` (package `ground_rules`)

`depends_on: []`. Every other lib has `depends_on: ["ground-rules"]`. Submodules: `errors`, `require`, `verdict`, `canonical` and `contract`. `__init__` re-exports the first four (`contract` is test support and is imported explicitly).

### 1.1 Is canonical_json the core, or beside it?

**canonical_json is the core.** It becomes `ground_rules.canonical`, and is the only canonicaliser in the kit. Three reasons:
- Four of the six cross-cutting rules are already canonical_json's rules: refuse non-finite, sort sets, stringify keys, and compare a default by type.
- Every digest defect is a private canonicaliser that skipped one of those rules:
  - `config_cache_key._canonical` (b1 D8), `review_hash.canonical` (b3 9), `descriptor_identity._canonical` and `decision_merge.fingerprint_of` each have their own.
  - `batch_envelope.row_id` (b1 D6) and `keyed_random` (b2 D9) join with `\x1f`.
  - `rowset_fingerprint` joins with `|` (b3 4).
- A separate lib would be imported by everything that imports ground-rules anyway.

### 1.2 Exceptions (`ground_rules.errors`)

```python
class InputError(ValueError):        # the caller's input is wrong; a CLI maps it to exit 2
class EmptyInput(InputError):
class NonFinite(InputError):         # NaN, +inf, -inf, or a bool or str where a number is required
class DuplicateName(InputError):     # .names: Tuple[str, ...], every repeated name, in first-seen order
class LoneString(InputError):        # a str or bytes where a sequence of values is required
class NotCanonical(InputError):      # no single canonical form exists (was canonical_json.NotCanonical)

class Unsatisfied(Exception):        # a require_*/assert_* found the world not as required; CLI exit 1
    def __init__(self, message: str, *, verdict: str = FAIL, result: object = None) -> None
```

Why `Unsatisfied` is **not** a ValueError:
- A CLI maps ValueError to exit 2 (bad input).
- Today, 19 verdict exceptions sit on four different bases:
  - `ValueError`: ChainBroken, address_guard.Refused, SecretInSink, Ambiguous, ScopeTooNarrow.
  - `AssertionError`: Blind, Present, Vacuous, ParseTooThin, LeakedIdentifier, UnconsumedRefusals.
  - `Exception`: OverCapacity, Refused, AlreadyPublished, RedactionFailed, NotVerified, Conflict.
  - `RuntimeError`: UnknownSubmission, StaleSchema.
- The ValueError-based ones turn a FAIL into exit 2.

Rebasing rule, applied in every lib task:
- **The caller can fix it by changing the input:** `InputError` subclass. Examples: TooLargeAlone, NotOpen, PlanNotPersisted, NotAllowed, Rejected, UnknownPrefix, NoConversion, IncompatibleUnits, UndeclaredCode, SpecError, CycleError, provenance Conflict, NotTheHolder, BackwardsPointer.
- **The world is not as required:** `Unsatisfied` subclass. Examples: ChainBroken, Blind, Present, Vacuous, CensusChanged, ParseTooThin, OverCapacity, destructive_plan.Refused, AlreadyPublished, RedactionFailed, NotVerified, revision Conflict/Missing, LeakedIdentifier, UnconsumedRefusals, SecretInSink, address_guard.Refused, Ambiguous, ScopeTooNarrow, UnknownSubmission, EvidenceMismatch, NotTheService, ProofMissing, ReadDeadlineExceeded, RejectedFields, MissingDependency, Unresolved, StaleSchema.
- Class names are kept. Only the bases change. `refusal.Refused` keeps its reason-code payload and is rebased to `Unsatisfied`.

This also fixes b2 D28 everywhere: TypeError, KeyError, OverflowError and AttributeError never escape on bad input. Property P8 checks it.

### 1.3 Input rules (`ground_rules.require`)

```python
def require_nonempty(items: Iterable[T], *, what: str) -> Tuple[T, ...]
def require_finite(value: object, *, what: str) -> float
        # bool, str, None, NaN, +inf, -inf -> NonFinite; int and float -> float(value)
def require_finite_or_none(value: object, *, what: str) -> Optional[float]
def require_count(value: object, *, what: str, minimum: int = 0) -> int
        # an int that is not a bool, >= minimum. Floors use minimum=1 (b1 D4)
def require_sequence_not_str(value: object, *, what: str) -> Tuple[object, ...]
        # str, bytes and bytearray -> LoneString; None or a non-iterable -> InputError;
        # a Mapping -> InputError (iterating it silently yields keys); otherwise a tuple, materialised once
def require_unique_names(items: Iterable[T], *, what: str,
                         name_of: Callable[[T], str] = str,
                         fold: Callable[[str], str] = lambda s: s) -> Tuple[T, ...]
        # DuplicateName lists every repeated folded name. Case-insensitive guards pass str.casefold (b1 D22, b2 D10)
def require_names(value: object, *, what: str, allow_empty: bool = False) -> Tuple[str, ...]
        # require_sequence_not_str, then each item a non-blank str, then unique, then non-empty unless allow_empty.
        # The one call for "a list of names" (b3 12, b2 D4, b2 D24, b2 D22)
def time_fault(at: Optional[float], *, now: float, tolerance: float = 0.0) -> Optional[str]
        # None means usable. Otherwise "missing" | "non-finite" | "future".
        # The caller maps any fault to UNREADABLE (b1 D13, b1 D23, b2 D2)
```

### 1.4 One verdict vocabulary (`ground_rules.verdict`)

```python
PASS = "pass"; INCONCLUSIVE = "inconclusive"; UNREADABLE = "unreadable"; FAIL = "fail"
VERDICTS: Tuple[str, ...] = (PASS, INCONCLUSIVE, UNREADABLE, FAIL)   # ascending severity, worst wins

def worst(verdicts: Iterable[str]) -> str                    # empty -> INCONCLUSIVE; unknown string -> InputError
def from_counts(*, checked: int, failed: int, unreadable: int = 0) -> str
        # failed > 0 -> FAIL; else unreadable > 0 -> UNREADABLE; else checked == 0 -> INCONCLUSIVE; else PASS
def exit_code(verdict: str) -> int                           # PASS 0; anything else 1. Exit 2 is reserved for InputError
def check_vocabulary(verdict_of: Mapping[str, str], *, states: Iterable[str]) -> None
        # every state is mapped, and every value is in VERDICTS; else InputError
def check_permissive(permissive: AbstractSet[str], *, actions: Iterable[str]) -> None
```

What each state means:

| State | Meaning | Absorbs today's |
|---|---|---|
| `pass` | Judged over a non-empty population and nothing failed | pass, ok, intact, clean, proven, certified, settled, ready, fresh, live, reached, landed, confirmed, holds, complete, allow |
| `inconclusive` | Not enough was judged: empty, below a floor, unevaluated, skipped, not yet settled, undersampled | empty, incomplete, unevaluated, not-evaluated, nothing-ran, not-checked, unwitnessed, undersampled, not-settled, timed-out, unverified, no-claim |
| `unreadable` | An input could not be read or trusted: parse failure, clock fault, unknown outcome | unreadable, could-not-read, clock-fault, contradictory, inconsistent, may-have-landed, unknown, fetch-failed |
| `fail` | Judged, and something failed | fail, deny, broken, found, stale, leaking, diverged, missing, refused, breached, exceeded |

Why FAIL outranks UNREADABLE: a verdict that has proven a failure reports the failure. Both block. Only PASS exits 0.

**Two kinds of output, two rules.**

1. **Judgements** (is X true?) carry a domain `state` plus `.verdict` from the four states above. Each lib declares `VERDICT_OF: Mapping[str, str]` beside its constants, and the contract suite runs `check_vocabulary` over it. Domain names stay because they carry meaning. `stale-ok` and `fresh` are both PASS, but they are different facts.
2. **Decisions** (what action to take) keep their action vocabulary. Each lib declares `PERMISSIVE: FrozenSet[str]`. The rule: empty, non-finite, duplicated or unreadable input never yields a permissive action. Forcing a claim or a hold into pass and fail would lose the action.

Mapping of every capability's states (V = judgement, D = decision; P/I/U/F = the four verdicts):

| Capability | Kind | Current states → verdict, or PERMISSIVE set |
|---|---|---|
| absence_verdict | V | present P, proven-absent P, could-not-read U (the verdict says whether the answer can be trusted; the answer stays in `state`) |
| accepted_baseline | D | PERMISSIVE {accept}; refuse |
| address_guard | D | PERMISSIVE {addresses returned}; Refused raises |
| approval_digest (+review_hash) | V | approved P, changed F, stale-upstream F, unapproved I |
| artifact_evidence | V | no problems P, any problem F, unsealed record I |
| attested_verdict | V | pass P, fail F, empty I, incomplete I, inconsistent U |
| batch_envelope | — | packing, no verdict; adversarial inputs raise |
| blast_radius | D | PERMISSIVE {allowed}; blocked-empty-population, blocked-budget-exhausted |
| blind_scanner | V | canary found and no hits P, hits F, canary not found (Blind) I |
| canonical_json | — | encoding, no verdict |
| capacity_preflight | V | from_counts(checked=pools, failed=shortfalls); no demands I |
| carry_forward | V | fixed P, not-carried P, still-present F, needs-human I |
| catalog_parity | V | from_counts; unverifiable rows U |
| chain_verify | V | intact P, broken F, empty I |
| check_executed | V | satisfied P; never-ran I, not-completed I, wrong-commit F, not-successful F |
| checked_population | V | at or above the floor and census equal P, below the floor I, census changed F |
| clause_sync | V | holds P, missing F, contradicted F, unverified I |
| config_cache_key | — | key derivation, no verdict |
| coverage_denominator | V | `.verdict(threshold)`: ratio ≥ threshold P; below it F; reachable only by counting unknown I |
| dead_definition, dead_flag | V | from_counts over symbols or keys examined |
| deadline_read | V | complete P, ReadDeadlineExceeded F |
| decay_pin | V | fresh P, due P (warn), stale F, unverified I |
| decide_number | V | audit: collisions or cycles F, else P; `reserve`/`land` raise on misuse |
| decision_merge | — | merge output; `Outcome.needs_review` true gives I |
| deferral_markers | V | dangling F, unreferenced F, parse below the floor I |
| deploy_certify | V | certified P, not-settled I, unchanged I, empty I, timed-out I, failed F, unreadable U |
| descriptor_identity | V | equal P, descriptor-differs, artifact-absent, secret-differs and secret-absent F, fetch-failed U |
| destructive_plan | D | PERMISSIVE {review returned with a phrase}; Refused raises; zero targets raise EmptyInput |
| destructive_replace | D | PERMISSIVE {may_replace}; any barrier blocks |
| deterministic_archive | — | builder, no verdict |
| doc_claims | V | from_counts; unverifiable-count I, malformed-claim U |
| effect_adjudication | D | PERMISSIVE {allow}; ask, deny; empty command I (raises EmptyInput) |
| endpoint_proof | V | proved P, NotTheService F, ProofMissing I |
| engine_attestation | V | no findings with a result record P, findings F, no result record I (b1 D16) |
| enumeration_anchor | V | pass P, fail F, skipped I |
| escalate_once | D | PERMISSIVE {suppress} (silence is the risky action here); alert, record-only |
| evaluated_scope | V | pass P, fail F, unevaluated I |
| evidence_rollup | V | confident P, probable I, weak I, no-evidence I; contested I |
| exception_register | V | from_counts over subjects |
| experiment_quarantine | V | from_counts; unparsed file U; no files I |
| fail_closed_rollup | V | allow P, deny F, not-evaluated I |
| fidelity_ledger | V | from_counts; empty ledger I |
| field_allowlist | D | PERMISSIVE {honoured fields}; RejectedFields raises |
| fitness_envelope | V | covered P, absent P (proven by the service), no-claim I |
| fixture_provenance | V | from_counts over fixtures |
| freshness_window | V | ready P, stale F, unstable I, empty I, unreadable U (and future timestamps, b1 D23) |
| gap_register | V | audit defects F, else P |
| gate_command | V | from_counts over commands; unreadable file U (b1 D25) |
| gate_harness | V | from_counts(checked=ran, failed=failures) |
| generated_artifact | V | matching only P; stale, missing or orphaned F; nothing compared I |
| hand_count | V | low-confidence suspects I, high-confidence duplicates F |
| harness_reachability (→ tracked_index) | V | from_counts; untracked F, tracked-and-ignored F, personal-home-path F |
| headroom | V | ok P, warn P, critical P (band carried), exceeded F; NaN raises |
| held_removal | D | PERMISSIVE {release}; hold, cleared |
| history_sweep | V | clean P, found F, incomplete I |
| hook_liveness | V | live P, stale F, never F, unreadable U, plus a new `idle` (ran_checks=0) I (b2 D2) |
| ignore_contract (→ tracked_index) | V | from_counts; each violation kind F |
| immutable_archive | D | PERMISSIVE {write, skip-identical}; AlreadyPublished raises |
| intent_pin | V | no differences P, differences F |
| issue_catalogue | V | the Issue severity error blocks F, warning P, info P |
| junit_gate | V | pass P, fail F, nothing-ran I, over-skip-budget F, contradictory U |
| key_fitness | V | from_counts(checked=rows); empty I |
| keyed_random | — | generator, no verdict |
| landed_assertion | V | landed P, unchanged I (a no-op is not a publication), missing F, diverged F |
| lazy_dependency | V | available P, MissingDependency F |
| leased_claim (→ claims) | D | PERMISSIVE {granted, renewed}; held-by-other, done (was duplicate) |
| link_graph | V | ghosts, dangling or orphans F, else P; no nodes I |
| loosening_audit | V | no loosening P, loosening F, no knobs I |
| may_have_landed | V | landed P, not-landed F (safe to retry), may-have-landed U |
| merge_lint | V | from_counts over statements; none I |
| monolith_pin | V | no changes P, any change kind F; SyntaxError raises InputError |
| nested_budget | V | from_counts; unbounded, overrun, per-child-budget and no-margin F |
| one_way_verb | D | PERMISSIVE {executable steps}; withheld-* |
| opaque_failure | V | free_of passes P, LeakedIdentifier F; no usable values raise EmptyInput (b2 D24) |
| oracle_independence | V | from_counts over faults |
| owner_sweep | V | no leaks P, leaks F; retained items are not failures |
| parameter_contract | V | no fatal problems P, fatal F, informational P |
| parameter_registry | V | resolved P, Unresolved F |
| parent_forest | — | structure; a chain through a cycle raises |
| partial_batch | V | complete P, blocked_* (accounted) I, blocked_unaccounted F |
| path_budget | — | name generator; raises when the budget is too small |
| peer_guard | D | PERMISSIVE {proceed}; skip, refuse (and a WAIT question, section 7) |
| plan_status | V | from_counts; missing-*, unknown-status, future-date and unretirable F, deferral-satisfied I |
| pointer_publish (+published_pointer) | V/D | verify_complete: complete P, incomplete F, unexpected-member F; advance is D with PERMISSIVE {moved} |
| precondition_ledger | V | ready P, blocked F, inconclusive I; per entry held P, not-held F, unknown U |
| prefilter_parity | V | proven P, leaking F, undersampled I (also zero gate positives, b2 D19) |
| privacy_scan | V | rescan with no leaks P, leaks F |
| propagation_diff | V | from_counts(checked=changes); empty I |
| provenance_origin | — | an authority rank, not a verdict: absent < default < inferred < declared < attested; `is_claim` is false below inferred |
| public_projection | — | projection; non-scalar under `True` raises |
| qualified_name | — | resolution; an unknown prefix raises |
| quantity | — | value type; a mixed-unit compare raises |
| readiness | V | ready P, not ready I (both missing and blocking) |
| reciprocity | V | from_counts(checked=edges); no relations declared raises (b2 D25) |
| redact_or_fail | V | no survivors P, RedactionFailed F; no tokens raise EmptyInput |
| refusal | — | exception carrier |
| refusal_registry | V | all consumed P, UnconsumedRefusals F |
| refutation | V | stands P, falls F; an `unable` refuter applies the claim's declared default and the Ruling records `basis=defaulted` |
| remote_command | D | PERMISSIVE {quoted value}; Rejected raises |
| result_envelope | V | complete P, failed F, skipped (never attempted) I, empty I (b3 13) |
| revision_guard | D | PERMISSIVE {next revision}; Conflict and Missing raise |
| router_reachability | V | from_counts; excused by status P; empty raises (b3 13) |
| rowset_fingerprint | — | fingerprint; `differing_buckets` empty means equal |
| run_budget | D | PERMISSIVE {permitted, already-done}; refused-budget-exhausted, refused-latched, refused-unreadable-ledger |
| scope_stamp | D | `claim_complete_over` raises ScopeTooNarrow |
| secret_alphabet | V | plan.ok P, below the floor F |
| secret_sink | D | PERMISSIVE {value passed to a non-log sink}; SecretInSink raises; unsupported types raise (b3 3) |
| segment_prefix | — | matcher |
| set_manifest | V | from_counts; missing, extra and altered F, empty I |
| settle | V | reached P, refused F, unreadable U, timed-out I |
| shrink_gate | D | PERMISSIVE {proceed}; prove-each, refuse, blind |
| shrink_ratchet | V | from_counts; unreadable-set U (b3 8) |
| single_root | V | no ambiguity P, ambiguous F, retired F, missing I |
| spec_loader | — | loader; every fault raises SpecError (InputError) |
| sql_identifier | D | PERMISSIVE {allow-listed identifier}; NotAllowed raises |
| stable_paging | V | Collected P, None (the answer could not be read whole) I, PagingError U |
| stale_comment | V | from_counts(checked=comments) |
| step_binding | V | from_counts |
| step_outcome | V | success P, skipped I, cancelled I, failed F |
| stream_reducer | V | final P, error F, working at end of stream I |
| sub_deadline | D | PERMISSIVE {budget returned}; None means do not start |
| subject_claim (→ claims) | D | see leased_claim |
| submission_ledger | V | confirmed P, absent I, unknown U |
| suite_floor | V | from_counts; shrunk F, missing F, unpinned I; empty I |
| supersession_sweep | V | no hits P, hits F |
| suppression_hygiene | V | problems F, else P |
| template_params | V | no faults P, any fault F |
| temporary_lifecycle | V | fatal findings F, expiring P (warn), none P |
| test_report_gate (→ report_gate) | V | Verdict.ok P; failures F; zero collected I |
| three_stage_ladder | D | PERMISSIVE {on}; off and parity are safe |
| threshold_margin | V | within P, in-margin I, breached F; non-finite U or raise (b3 15) |
| tool_schema | V | schema for the pinned version P, StaleSchema F (see section 6) |
| translation_ledger | V | mapped P, guessed I, dropped F unless signed off, unmapped F, empty I |
| unfalsifiable_test | V | from_counts; no-tests I; unparseable file U (b3 16) |
| unfilled_slot | V | from_counts(checked=files_swept); zero files I |
| usage_meter | — | totals; duplicates and unattributed records are counted, not judged |
| verdict_rollup (→ grade) | V | its six grades project: pass P, approved-exclusion P, observation P, retest-required I, inconclusive I, fail F |
| verdict_tripwire | V | safe P, hole F, errored U, tightening P (reported), zero cases I |
| verified_escalation | V | already or verified within strict_rung P, NotVerified F |
| version_lock | V | unchanged P, changed-in-place F, added P, removed P; empty current I (b3 13) |
| version_skew | V | proven P, found F, not-checked I |
| vouched_freshness | V | fresh P, stale-ok P, refuse F, cannot-vouch I, clock-fault U |
| watermark_advance | D | PERMISSIVE {advanced, set, replaced}; kept-newer, nothing-new and every hold |
| witness_quorum | V | settled+success P, settled+failure F, disputed F, unwitnessed I |

### 1.5 Canonical bytes and digests (`ground_rules.canonical`)

```python
def canonical(value: object, *, defaults: Optional[Mapping[str, object]] = None,
              drop: Iterable[str] = ()) -> object
def encode(value: object, *, defaults=None, drop=()) -> bytes            # compact separators, UTF-8, allow_nan=False
def digest(value: object, *, defaults=None, drop=(), algorithm: str = "sha256") -> str   # "sha256:<hex>"
def bytes_digest(data: bytes, *, algorithm: str = "sha256") -> str       # replaces deterministic_archive.digest,
                                                                          # immutable_archive.digest_of, artifact_evidence hashing
def encode_parts(parts: Sequence[object]) -> bytes
        # each part becomes a type tag (n/b/i/s) + decimal length + ":" + UTF-8 bytes; only None, bool, int and str are allowed.
        # Replaces every "\x1f"/"\x1e"/"|" join (b1 D6, b2 D9, version_lock entry_id, intent_pin S12)
def parts_digest(parts: Sequence[object], *, algorithm: str = "sha256", length: Optional[int] = None) -> str
def escape_join(parts: Sequence[str], *, sep: str, escape: str = "\\") -> str
        # for formats that SQL has to reproduce (rowset_fingerprint): escape `escape` first, then `sep` (b3 4)
```

Changes from canonical_json:
- **b1 D3, key collision.** Two keys that stringify alike raise `NotCanonical`.
- **b1 D3, defaults.** A default is omitted only when `type(item) is type(default) and item == default`. A bool is never equal to an int.
- **Set ordering.** Sets sort by each element's `encode()` bytes, not by `repr`. The order then depends on the bytes alone, not on the interpreter.
- **`drop`.** Removes cosmetic keys at any depth. This comes from review_hash.
- **Text normalisation.** review_hash collapses whitespace. That stays in `content_pins.approval` as an option, because it is that lib's policy, not a canonical-form rule.
- **Digest format.** Digests are always algorithm-prefixed.

These change today's canonical_json digests. That costs nothing, because there are no consumers.

### 1.6 The property harness (`ground_rules.contract`)

Specified in section 3.

### 1.7 Defects fixed in ground-rules

- **b1 D3.** Fixed in `canonical`.
- **Classes that become one call each in the other libs:**

  | Class | Defects | Fixed by |
  |---|---|---|
  | NaN | b1 D13, b2 D1, D2, D13, D15, b3 6, 15 | `require_finite` |
  | Repeated names | b1 D18, D19, D21, b2 D4, D10, b3 7, 11 | `require_unique_names` |
  | Lone string | b3 12 | `require_sequence_not_str` |
  | Separators | b1 D6, b2 D9, b3 4 | `encode_parts` and `escape_join` |
  | Hash order | b1 D8, b3 9 | `canonical` |
  | Error types | b2 D28 | the exception bases |

- The fix still lands in each lib's own task, with that lib's failing test first.

---
## 2. Mechanism libs (25)

Conventions for every lib below:
- `depends_on: ["ground-rules"]`.
- "Kept" means the function keeps its current signature, but now goes through the ground-rules `require_*` calls and rebased exceptions.
- Signatures are written out only where they change.
- Every lib declares `VERDICT_OF` and/or `PERMISSIVE` (section 1.4) and has a `tests/test_contract.py` (section 3).
- "Kit duplicate" refers to the five duplicates in NEW-MODULES-ANALYSIS. "Later consumers" are named only where the analysis doc already plans the consumer.

### 2.1 `verdicts` (verdicts): fold per-item results over a declared population; never pass on empty

Members: verdict_rollup (→ `grade`), fail_closed_rollup (→ `fail_closed`), evaluated_scope, attested_verdict, coverage_denominator, checked_population, step_outcome. 7 capabilities, 124 tests.

New shared engine, `verdicts/tally.py`:
```python
class Tally(NamedTuple):
    verdict: str; expected: int; passed: int; failed: int; inconclusive: int; unreadable: int
    missing: Tuple[str, ...]; unexpected: Tuple[str, ...]
def tally(results: Sequence[Tuple[str, str]], *, expected: Sequence[str],
          verdict_of: Mapping[str, str], missing_is: str = INCONCLUSIVE,
          unexpected_is: str = FAIL) -> Tally
```
How `tally` treats its input:
- `results` names go through `require_unique_names`, and `expected` through `require_names`.
- Each name that is missing counts as `missing_is`.

The surviving public functions each become a thin call over `tally`, keeping their names:
- `fail_closed.combine(results, *, expected) -> Verdict` and `require_allowed`. Uses `missing_is=FAIL`.
- `evaluated_scope.rollup(outcomes, *, registered) -> Summary` and `require_clean`. `evaluated_scope.exit_code` is deleted; callers use `ground_rules.exit_code(summary.verdict)`.
- `attested_verdict.attest(*, eligible, judged, unjudgeable, failed, floor=1)`. `floor` goes through `require_count(minimum=1)`.
- `coverage_denominator.measure(...)` is kept, plus `Coverage.verdict(threshold: float) -> str`.
- `checked_population.checked/census/report`. Vacuous and CensusChanged are rebased to Unsatisfied, and `report([], [])` says `INCONCLUSIVE 0 checked`, never `OK`.
- `step_outcome.may_run` and `roll_up` are kept.
- `grade.worst(statuses)`, `grade.band(value, *, pass_within, observation_within, higher_is_better=False)` (with `require_finite`) and `grade.rollup(results)` are kept. `grade.VERDICT_OF` projects the six grades onto the four verdicts.

Defects fixed: b1 D4, b1 D18, b1 D21. Also from the b1 table: `checked_population.report` prints OK on empty.

Kit duplicate: none. Later consumers: every `require_*` gate in the kit.

### 2.2 `evidence` (evidence): weigh independent sources and judges; one failure outranks agreement

Members: evidence_rollup, witness_quorum, refutation, provenance_origin, engine_attestation, prefilter_parity, verdict_tripwire. 7 capabilities, 114 tests.

API:
- **evidence_rollup.** `rollup(evidence, *, declared_keys=(), subject_key=None, bands=(0.85, 0.5), contest_above=0.5)` is kept. It collapses to the maximum weight per `(source, value)` before the noisy-OR (b1 D19), and each weight goes through `require_finite`, which also requires 0 ≤ w ≤ 1.
- **witness_quorum, refutation and provenance_origin.** Kept.
- **engine_attestation.** `audit_engine` and `served_engine` are kept. A stream with no `result` record gives the finding `NO_RESULT` (b1 D16).
- **prefilter_parity.** `check_parity` is kept. An empty sample raises EmptyInput, and zero gate positives give UNDERSAMPLED (b2 D19).
- **verdict_tripwire.** `compare` and `assert_no_loosening` are kept. Zero cases give `Report.verdict == INCONCLUSIVE`, and `safe` is False (b3 13).

Defects fixed: b1 D16, b1 D19, b2 D19, b3 13 (verdict_tripwire).

Kit duplicate: none. Later home of engine_attestation: section 6.

### 2.3 `remote-truth` (remote_truth): what a remote read can and cannot prove (absence, freshness, paging)

Members: absence_verdict, endpoint_proof, stable_paging, freshness_window, vouched_freshness, decay_pin, hook_liveness. 7 capabilities, 122 tests.

API:
- Every timestamp and window goes through `time_fault` and `require_finite`. NaN and future timestamps give UNREADABLE, and none of them reads as fresh or absent.
- **absence_verdict.** `proven_absent(sources, *, key_resolves, now, sla_seconds)` is kept. NaN `sla_seconds` raises NonFinite, and a NaN `read_at` gives COULD_NOT_READ (b1 D13).
- **freshness_window.** `assess(newest, *, now, cutoff=None, window=None, stability=0.0, future_tolerance: timedelta = timedelta(0))`. A newest beyond `now + future_tolerance` is UNREADABLE (b1 D23).
- **hook_liveness.** `check(heartbeat, *, now, max_age_seconds, expect_version=None, name='')` adds an `IDLE` state for `ran_checks == 0` (b2 D2). `check_all(heartbeats, *, expected, now, max_age_seconds, expect_version=None)`:
  - returns one Health per expected name, built with `name=name`;
  - a heartbeat whose own name differs from its key is UNREADABLE (b2 D3);
  - `expect_version` is threaded through (S14).
- **endpoint_proof, stable_paging, vouched_freshness and decay_pin.** Kept.

Defects fixed: b1 D13, b1 D23, b2 D2, b2 D3.

Kit duplicate: none. Later consumers: smoke-probe, env-doctor, git-hooks and api-pull.

### 2.4 `polling` (polling): fold a sequence of observations to a terminal outcome; unreadable never succeeds

Members: settle, deploy_certify, readiness, verified_escalation, stream_reducer. 5 capabilities, 91 tests.

API:
- **deploy_certify.** `certify(...)` keeps its signature with two fixes (b1 D11):
  - the deadline is checked against the observation that completes the settle window;
  - observations after the settle point are still read, so a later terminal-bad one gives FAILED.
- **readiness.** `Readiness(required, forbidden=())`. A forbidden signal that is absent from the observation counts as missing, not as clear (b2 D21).
- **settle, verified_escalation and stream_reducer.** Kept. `stream_reducer.reduce` at end of stream without a terminal frame gives WORKING, whose verdict is I.

Defects fixed: b1 D11, b2 D21.

Kit duplicate: none. Later consumers: deploy-promote, smoke-probe and llm-client streaming.

### 2.5 `effects` (effects): exactly-once side effects (claims, submissions, landing, alert-once)

Members: submission_ledger, may_have_landed, landed_assertion, revision_guard, leased_claim and subject_claim (→ one submodule `claims`), peer_guard, escalate_once. 8 capabilities, 138 tests.

**Merged API, `effects/claims.py`.** subject_claim's pure state API survives. leased_claim survives as the adapter for stores that refuse a conditional put.
```python
GRANTED = "granted"; RENEWED = "renewed"; HELD_BY_OTHER = "held-by-other"; DONE = "done"
PERMISSIVE = frozenset({GRANTED, RENEWED})
def acquire(leases: Mapping[str, Lease], subject: str, holder: str, *, now: float, ttl: float) -> Tuple[Mapping[str, Lease], Claim]
def release(leases: Mapping[str, Lease], subject: str, holder: str) -> Mapping[str, Lease]
def classify_refusal(prior: Optional[Mapping[str, Any]], *, owner: str,
                     state_key: str = "claim_state", owner_key: str = "claim_owner") -> str
        # was leased_claim: ACQUIRED -> GRANTED, DUPLICATE -> DONE, BUSY -> HELD_BY_OTHER.
        # An empty or unreadable prior gives HELD_BY_OTHER, never DONE (S4)
def lease_ttl(remaining_seconds: Optional[float] = None, *, margin: int = 5, default: int = 125,
              redelivery_after: Optional[int] = None) -> int    # was lease_seconds; inf raises NonFinite (b2 D28)
def next_stamp(recorded_max: Optional[int], *, now: float) -> int          # kept
def wait_plan(*, budget: float, reserve: float, poll: float) -> int          # kept
```
Callers map as follows: `leased_claim.ACQUIRED/DUPLICATE/BUSY` become `claims.GRANTED/DONE/HELD_BY_OTHER`, and `lease_seconds` becomes `lease_ttl`.

The rest:
- **submission_ledger.** `Ledger.confirm(key, remote_id)` raises InputError if the key is already confirmed with a different id (b3 14). Tuple keys round-trip through `as_dict`/`from_dict` via `canonical`.
- **peer_guard.** `assess` is kept. On WAIT, see section 7.
- **escalate_once.** Kept, with `occurrences` capped by a `keep: int = 50` parameter (S5).
- **may_have_landed, landed_assertion and revision_guard.** Kept.

Defects fixed: b3 14, b2 D28 (leased_claim).

Kit duplicate: none. Later consumers: webhook-intake, workflow-runner and notify.

### 2.6 `budgets` (budgets): limits on time and quantity; an outer bound must exceed its children

Members: sub_deadline, nested_budget, deadline_read, headroom, threshold_margin, capacity_preflight, run_budget, usage_meter. 8 capabilities, 150 tests.

API:
- **headroom.** `measure(used, ceiling, *, bands, previous_used=None)` passes `used` and `ceiling` through `require_finite` (b2 D1).
- **nested_budget.** `audit(budget, *, margin_seconds=0.0)`:
  - an exactly-equal pair is a `NO_MARGIN` finding, using `<=` when the margin is 0 (b2 D13);
  - NaN and negative `seconds` raise.
- **threshold_margin.** `load(table, *, min_margin: float = 0.0)` (b3 2):
  - the margin must be > `min_margin` and smaller than the value's magnitude;
  - non-finite values and margins raise.

  `evaluate(observed, threshold)` raises NonFinite on a non-finite observation (b3 15).
- **run_budget.** `open_budget(run_id, limit, *, prior: Optional[Sequence[str]])` passes `prior` through `require_sequence_not_str` (b3 12).
- **sub_deadline, deadline_read, capacity_preflight and usage_meter.** Kept.

Defects fixed: b2 D1, b2 D13, b3 2, b3 15, b3 12 (run_budget).

Kit duplicate: none. Later consumers:
- the planned `spend` module (llm-client split) should build on `run_budget`/`usage_meter` rather than re-derive them (section 7, question 5);
- `llmkit/toolbudget.py`.

### 2.7 `destructive-guard` (destructive_guard): preconditions and caps before a destructive or one-way step

Members: destructive_plan, destructive_replace, blast_radius, shrink_gate, held_removal, one_way_verb. 6 capabilities, 106 tests.

API:
- **blast_radius.** `allowance(population, rails, *, already_done=0)` sets `permitted = min(permitted, population - already_done)` (b1 D7).
- **held_removal.** `observe(...)`: an empty `named_sources` raises EmptyInput (b2 D5).
- **destructive_plan.** `review(...)`: zero targets raise EmptyInput.
- The rest are kept.

Defects fixed: b1 D7, b2 D5.

Kit duplicate: none. This is the planned mass-change cap (job-search delist).

### 2.8 `monotonic` (monotonic): values that may only move one way (baselines, ratchets, pointers, watermarks)

Members: accepted_baseline, shrink_ratchet, loosening_audit, pointer_publish and published_pointer (→ one submodule `pointer`), watermark_advance. 6 capabilities, 113 tests.

**Merged API, `monotonic/pointer.py`.** pointer_publish's API survives. published_pointer's reader functions move over, keyed by `order_key`.
```python
def plan_publish(revision: str, members: Sequence[str], *, prefix_for: Callable[[str], str], order_key: int) -> Plan
def verify_complete(plan: Plan, *, present: Sequence[str]) -> Report
def advance(current: Optional[Pointer], plan: Plan) -> Pointer
        # same revision and same prefix: returns current unchanged (idempotent retry, b2 D18c);
        # a different revision reusing the live prefix raises BackwardsPointer (b2 D18b);
        # a lower order_key raises BackwardsPointer
def publish(current: Optional[Pointer], plan: Plan, *, present: Sequence[str]) -> Tuple[Optional[Pointer], Optional[Refusal]]
def retained_prefixes(history: Sequence[Pointer], *, keep: int = 2) -> Tuple[str, ...]     # de-duplicated (b2 D18a)
def visible(pointer: Optional[Pointer], order_key: int) -> bool                             # from published_pointer
def newest_visible(pointer: Optional[Pointer], available: Iterable[int]) -> Optional[int]    # from published_pointer
```
Callers map `published_pointer.advance(Pointer(v), to)` to `pointer.advance(current, plan_publish(...))`.

`published_pointer.test_republishing_the_same_version_is_refused` is **inverted**: retrying the same move becomes a no-op, and the ledger records it (section 4).

The rest:
- **watermark_advance.** Stays separate. Its backward rule is KEPT_NEWER, not an error, because data cursors legitimately see late reads. It shares a private `_forward(old, new)` comparator with `pointer`.
- **shrink_ratchet.** `check(...)`: when exactly one of `parsed`/`runtime` is None, the result is an UNREADABLE defect (b3 8).
- **loosening_audit.** `audit(changes, knobs)` (b2 D10):
  - name lookarounds exclude `-` and `.`;
  - numbers keep their sign;
  - knob names go through `require_unique_names(fold=str.casefold)`.
- **accepted_baseline.** Kept.

Defects fixed: b2 D10, b2 D18, b3 8.

Kit duplicate: none. Later consumers: deploy-promote and load-patterns.

### 2.9 `content-pins` (content_pins): a digest that binds an approval, lock or record to its content

Members: approval_digest and review_hash (→ one submodule `approval`), config_cache_key, descriptor_identity, intent_pin, version_lock, chain_verify. 7 capabilities, 136 tests.

**Merged API, `content_pins/approval.py`.** approval_digest's Mark/state_of survives. review_hash contributes the mandatory scope and `drop`.
```python
class Mark(NamedTuple): digest: str; by: str; at: str; scope: str; upstream: Mapping[str, str]
def digest_of(item: Any, *, scope: str, defaults: Optional[Mapping[str, Any]] = None,
              drop: Iterable[str] = (), collapse_whitespace: bool = False) -> str
def state_of(mark: Optional[Mark], item: Any, *, scope: str, defaults=None, drop=(),
             collapse_whitespace: bool = False, upstream: Optional[Mapping[str, str]] = None,
             upstream_unapproved: Iterable[str] = ()) -> State
        # a mark that recorded upstream digests, with upstream=None, gives STALE_UPSTREAM (b1 D5)
def unresolved(states: Mapping[str, State]) -> Sequence[str]           # added to __all__
```
review_hash callers map as follows:
- `review_digest(c, scope=s, drop=d)` becomes `digest_of(c, scope=s, drop=d, collapse_whitespace=True)`.
- `unchanged(dg, c, scope=s, drop=d)` becomes `state_of(Mark(dg, ...), c, scope=s, drop=d, collapse_whitespace=True).state == APPROVED`.
- The canonicalisation is `ground_rules.canonical`. That fixes b3 9 (sets).

The rest:
- **config_cache_key.** `key/explain/differs` keep their signatures. `_canonical` is deleted in favour of `ground_rules.canonical`, which fixes b1 D8. `identifying` goes through `require_names` (the b1 table: a bare string split into characters).
- **descriptor_identity.** `digest/compare/require_identical` are kept, and `_canonical` is replaced. On S3, non-secret differences report the key path and both digests, never the values.
- **intent_pin.** `shape/shape_hash/differences/assert_same_shape` are kept. Path keys are built with `encode_parts`, so int `1` and `"1"`, and `"a.b"` and `a → b`, no longer collide (S12).
- **version_lock.** `check(current, locked)`: an empty `current` with a non-empty `locked` is INCONCLUSIVE, not ok (b3 13). `Item.entry_id` uses `encode_parts`, closing the `a@1`/`1@2` collision. `lock_entries(items, *, digest_of=ground_rules.digest)`.
- **chain_verify.** One signature changes and one check is added (b1 D1):
  ```python
  def verify(records: Sequence[Record], *, digest_of: Callable[[int, str, Optional[str]], str],
             from_checkpoint: Optional[int] = None) -> Report
  ```
  - every record's digest is recomputed;
  - a `from_checkpoint` past the last index raises InputError;
  - an empty chain is EMPTY (verdict I).

Defects fixed: b1 D1, b1 D5, b1 D8, b3 9, b3 13 (version_lock).

Kit duplicates, all absorbed by this lib:
- **chain_verify** absorbs deploy-evidence `chain_problems` and llm-audit `verify`. The kit's recompute is the stronger form, so the lib adopts its digest layout. Golden vectors come from those modules' committed chains, so existing chains still verify. Both modules later declare `depends_on: content-pins`.
- **version_lock** absorbs the prompt-registry lock verification. prompt-registry keeps its lockfile I/O and calls `check`.

The switch-over of the three kit modules is a fold task (section 5, F-tasks).

### 2.10 `decisions` (decisions): human decisions that machine output must not overwrite (decision queue, review gate)

Members: decision_merge, gap_register, decide_number, carry_forward. 4 capabilities, 74 tests.

API:
- **decision_merge.** `merge(existing, proposals, *, reviewed, decided=DECIDED)` keeps rows by `(key, version)` and compares each proposal with the highest version only (b1 D2). `fingerprint_of` uses `ground_rules.digest`.
- **gap_register.** `open_item` keeps prefix and width (`register._replace`, b1 D24).
- **decide_number.** `supersede` refuses a cycle and writes both directions, and `land` refuses a branch that has already landed (b1 D10). `churn(state, *, days=14.0, now: float)` makes `now` required, since it was unused.
- **carry_forward.** Kept.

Defects fixed: b1 D2, b1 D10, b1 D24.

Kit duplicate: none. Later consumers: the planned decision queue and review gate, and adr-log `next_number`/`supersede` (partial overlap).

### 2.11 `temporaries` (temporaries): things meant to expire (flags, waivers, deferrals, plan items, temp dirs)

Members: temporary_lifecycle, suppression_hygiene, exception_register, deferral_markers, plan_status, owner_sweep. 6 capabilities, 116 tests.

API:
- **suppression_hygiene.** `apply(findings, rules, *, today)` tracks the rules it used by index, so a dead rule that shares a key with a live one is reported (b3 11). It builds its expiry and owner findings with `temporary_lifecycle.audit` (same submodule family, no lateral import).
- **plan_status.** `check(files, *, resolves, today: date, ...)` (b2 D17):
  - `today` and `date:` are parsed with `date.fromisoformat`;
  - vague-word hints are word-bounded;
  - an empty `files` raises EmptyInput;
  - `**Status:**` is read.
- **deferral_markers.** `unreferenced` is added to `__all__`.
- **temporary_lifecycle, exception_register and owner_sweep.** Kept. exception_register on empty gives I (b1 table).

Defects fixed: b2 D17, b3 11.

Kit duplicate: **temporary_lifecycle** absorbs feature-flags `flags_lint.py`, which has the same finding kinds. flags_lint keeps its CLI and calls `audit`. This is a fold task. credential-rotation `rotation_check.py` is a later consumer.

### 2.12 `reconcile` (reconcile): declared against present (registries, graphs, catalogs, references)

Members: link_graph, reciprocity, parent_forest, catalog_parity, router_reachability, dead_definition, dead_flag, propagation_diff. 8 capabilities, 131 tests.

API:
- New private `_sets.py`: `diff(declared, present) -> (missing, extra, both)` with `require_unique_names`, used by catalog_parity, router_reachability, dead_flag and link_graph.
- **reciprocity.** `audit(edges, *, symmetric=(), directed=())` raises EmptyInput when neither relation is declared (b2 D25).
- **propagation_diff.** `inspect([])` raises EmptyInput (b2 D25).
- **router_reachability.** `check([])` raises EmptyInput (b3 13).
- **catalog_parity, dead_definition and dead_flag.** Empty gives I (b1 table).
- **link_graph and parent_forest.** Kept.

Defects fixed: b2 D25, b3 13 (router_reachability).

Kit duplicate: none. Later consumers: markdown-checks `check-body-links.py` (dangling only today) and kb-id.

### 2.13 `doc-facts` (doc_facts): hand-kept facts in documents, rechecked now

Members: doc_claims, hand_count, enumeration_anchor, clause_sync, stale_comment, supersession_sweep, unfilled_slot. 7 capabilities, 125 tests.

API:
- **Shared tokenizer.** New private `_counts.py` holds one integer-near-a-population-word tokenizer.
  - `doc_claims.counts_claimed` (explicit `count:` claims, high confidence) and `hand_count.suspect_counts` (low confidence) both use it. Both stay public, because they answer different questions at different confidence.
  - This removes the duplicated detector without merging the functions.
- **stale_comment.** `audit(files, *, window=2, ignore=...)` compares an inline trailing comment with its own line first (b3 1).
- **supersession_sweep.** `sweep(...)` (b3 10):
  - uses `(?<!\w)`/`(?!\w)` lookarounds;
  - calls `validate_terms` itself;
  - rejects an empty `exempt_paths` fragment.
- **unfilled_slot.** `sweep({})` gives I (b3 13). Template markers match by suffix (`endswith`), and the angle-slot pattern excludes known HTML tag names (b3 17).
- **enumeration_anchor.** `recount(..., 'id:X')` strips trailing `.:-` (b1 D17).
- **clause_sync.** No clauses raise EmptyInput (b1 table).

Defects fixed: b1 D17, b3 1, b3 10, b3 13 (unfilled_slot), b3 17.

Kit duplicate: none. Later consumers: markdown-checks, adr-log, and the planned citation engine's presence checks.

### 2.14 `static-scan` (static_scan): rules over source text (Python AST, shell, SQL); an unparseable input is a finding, never a skip

Members: experiment_quarantine, oracle_independence, monolith_pin, unfalsifiable_test, effect_adjudication, gate_command, merge_lint. 7 capabilities, 132 tests.

API:
- **Shared parser.** New private `_parse.py`: `parse_python(source, *, filename) -> ast.Module`, which raises InputError wrapping SyntaxError (b2 D12d). Scanners over many files turn that into an `UNPARSEABLE` finding (b3 16, b1 D25).
- **monolith_pin.** `pin(source, *, filename)` (b2 D12a, b, c):
  - digests a normalised AST walk over an explicit field allowlist per node type, dropping empty-default fields such as `type_params=[]` and `type_comment=None`;
  - the `Pin` records `normaliser: str`;
  - duplicate definitions are keyed `name#n`;
  - tuple targets and augmented assignments are included.
- **unfalsifiable_test.** `audit(files, *, assertion_names=...)` adds `assertIsInstance`, `assertRegex`, `assertLessEqual`, `assertGreaterEqual`, `assertSequenceEqual` and `raises` (b3 16).
- **experiment_quarantine.** `check(files, *, quarantined)` compares the full dotted name and its prefixes (b1 D20). An empty file set gives I.
- **oracle_independence.** `faults(...)` flags `from sys import path/modules/meta_path/path_hooks`, aliased `sys`, and `subprocess`/`ctypes`/`os` spawn imports (b2 D14).
- **effect_adjudication.** `adjudicate(...)` skips an inspector head only when the segment has no `$(`, backtick, `<(` or lone `&`, and an empty command raises EmptyInput (b1 D15).
- **gate_command.** `check_registration_tree(...)` reports an unreadable or malformed file as a finding (b1 D25).
- **merge_lint.** `strip_noise` tokenises comments and string literals in one pass. It allows `partition (...)` before the column list, word-bounds the authority words, and `lint({})` raises EmptyInput (b2 D11).

Defects fixed: b1 D15, b1 D20, b1 D25, b2 D11, b2 D12, b2 D14, b3 16.

Kit duplicate: none. experiment_quarantine **is** the planned import-confinement check (`scan_confinement`). Later homes: section 6.

### 2.15 `repo-hygiene` (repo_hygiene): what a clone actually gets (tracked against ignored, history, fixtures)

Members: ignore_contract and harness_reachability (→ one submodule `tracked_index`), history_sweep, fixture_provenance. 4 capabilities, 68 tests.

**Merged API, `repo_hygiene/tracked_index.py`.** There is one gitignore matcher; the two copied `_matches` functions are deleted.
```python
class IgnoreRules(NamedTuple): patterns: Tuple[Tuple[str, bool], ...]     # (pattern, negated), in file order
def parse_ignore(text: str) -> IgnoreRules
def rules_from(patterns: Sequence[str]) -> IgnoreRules                      # "!x" inline negations
def is_ignored(path: str, rules: IgnoreRules) -> bool
        # a leading "/" anchors, a trailing "/" means a directory, "**" works, and the last match wins (b2 D7a, b)
def scan(tracked: Iterable[str], *, rules: IgnoreRules,
         exempt_suffixes: Sequence[str] = (".example", ".sample", ".template")) -> Report    # b2 D7c
def check_required(required: Sequence[str], *, tracked: Iterable[str], rules: IgnoreRules,
                   contents: Optional[Mapping[str, str]] = None) -> Report
def assert_contract(...) -> Report; def assert_reachable(...) -> Report     # raise Unsatisfied
```
Callers map as follows:
- `ignore_contract.scan(p, ignore_patterns=a, negations=n)` becomes `scan(p, rules=rules_from(a + ["!" + x for x in n]))`. Order now matters, and the tests pass ordered lists.
- `harness_reachability.check(req, tracked=t, ignore_patterns=a, contents=c)` becomes `check_required(req, tracked=t, rules=rules_from(a), contents=c)`.

The rest:
- **history_sweep.** `adjudicate(...)` passes declared revisions through `require_unique_names`, and a finding outside the declared set raises InputError (b2 D4).
- **fixture_provenance.** Kept. On S2, see section 7.

Defects fixed: b2 D4, b2 D7.

Kit duplicate: none. Later consumers: git-hooks, secrets-scan and repo-bootstrap.

### 2.16 `names` (names): identifiers and generated strings that survive a constrained consumer

Members: qualified_name, segment_prefix, single_root, path_budget, secret_alphabet. 5 capabilities, 110 tests.

API:
- **path_budget.** `shorten(name, *, budget, keep=12, digest_length=12, extension='')` appends the digest whenever sanitising changed the name (b2 D16). A name that fits and is already safe is returned unchanged.
- **single_root.** `check(mapping, *, exists, retired_markers=...)` and `resolve(...)` pass each mapping value through `require_sequence_not_str` (b3 12). Retired markers match whole path segments (suspected `old`/`folder`), and `resolve` applies the retired check.
- **qualified_name.** `UnknownPrefix` is rebased to InputError (b2 D28). A full IRI with a scheme is returned as-is (S10).
- **segment_prefix and secret_alphabet.** Kept. The segment_prefix `"."` prefix raises InputError (suspected).

Defects fixed: b2 D16, b2 D28 (qualified_name), b3 12 (single_root).

Kit duplicate: none. Later consumers: naming-tagging (shortening), access-policy-test, tenant-isolation and credential-rotation.

### 2.17 `untrusted-input` (untrusted_input): a value from outside reaching an interpreter, the network or an identity

Members: remote_command, sql_identifier, address_guard, field_allowlist. 4 capabilities, 91 tests.

API:
- **address_guard.** `address_problem(addresses, policy=Policy())` unwraps IPv4-mapped, 6to4, NAT64 `64:ff9b::/96` and IPv4-compatible `::/96` addresses, and judges the embedded v4 address (b1 D9).
- **sql_identifier.** `Query(dialect=ANSI, identifiers=())` and `bind_many(values)` pass their arguments through `require_sequence_not_str` (b3 12 and the suspected bind_many issue).
- **field_allowlist.** `screen(body, *, honoured, tolerated=())` compares identity fields after casefold and after stripping `_` and `-` (b1 D22).
- **remote_command.** Kept.

Defects fixed: b1 D9, b1 D22, b3 12 (sql_identifier).

Kit duplicate: none. Later consumers: api-pull, llmkit/fetch.py, webhook-intake, mcp-stdio, agent-loop, dag-spec exporters and load-patterns `ident()`.

### 2.18 `disclosure` (disclosure): nothing identifying leaves; project by allowlist, then rescan the output

Members: privacy_scan, public_projection, redact_or_fail, secret_sink, opaque_failure. 5 capabilities, 93 tests.

API:
- **secret_sink.** `check_outbound(value: Union[str, bytes, Mapping, Sequence], *, vault, sink)` decodes bytes and walks mappings and sequences. Any other type raises InputError (b3 3). `Vault.record` keeps earlier values under a key, so a rotated secret is still tracked (suspected).
- **redact_or_fail.** `redact(text, tokens, placeholder='[redacted]')` replaces with `lambda m: placeholder`, and no usable tokens raise EmptyInput (b2 D22).
- **opaque_failure.** `free_of(text, values, *, labels=None)`: no usable values raise EmptyInput (b2 D24). `tests/test_opaque_failure.py` uses the 3-argument `traceback.format_exception` (b2 D31).
- **public_projection.** `project(record, fields, *, scrub=())`: a non-scalar value under `True` raises InputError (b2 D26).
- **privacy_scan.** `rescan`'s short-value floor becomes a parameter, `min_length: int = 4`, and is documented under Deliberately not (S9).

Defects fixed: b2 D22, b2 D24, b2 D26, b2 D31, b3 3.

Kit duplicate: none. This is the "rescan the result" step that the masking fold's four action vocabularies lack. It joins the privacy pack and the planned message gate (section 7, question 6).

### 2.19 `artifacts` (artifacts): the bytes that shipped (built reproducibly, never republished, sealed, verified as a set)

Members: artifact_evidence, deterministic_archive, immutable_archive, set_manifest, generated_artifact, step_binding. 6 capabilities, 106 tests.

API:
- **artifact_evidence.** `verify(record, *, root)` resolves each path and requires `relative_to(root)`. A non-dict entry is a problem, not an AttributeError (b1 D14).
- **deterministic_archive.** `build(entries, *, executable=(), text: Iterable[str] = ())` normalises newlines only in the names listed in `text`. The old boolean `normalise_newlines` is removed (b1 D12). `test_crlf_sources_give_the_same_bytes_as_lf` is rewritten to name its text entries.
- **set_manifest.** `verify(record, observed)` (b3 7):
  - passes observed names through `require_unique_names`;
  - compares `source_path`;
  - recomputes `set_digest`;
  - uses COLLIDING.
- **generated_artifact.** `compare(rendered, present, *, normalise_newlines=True)`: non-bytes raise InputError (b2 D28).
- **immutable_archive.** `check(...)` and `digest_of` raise InputError on non-bytes (b2 D28). `digest_of` is replaced by `ground_rules.bytes_digest`.
- **step_binding.** Kept.

Defects fixed: b1 D12, b1 D14, b2 D28 (generated_artifact, immutable_archive), b3 7.

Kit duplicate: **generated_artifact** absorbs knowledge-pack `cmd_verify` and handover-pack `stale_generated`, and is the core of migration Task 14's contribution test. This is a fold task. Later consumers: artifact-attest (`write_zip` uses deterministic_archive, SHA256SUMS uses set_manifest), deploy-promote and deploy-evidence.

### 2.20 `compat` (compat): old and new code coexisting (cutover, deployed-revision skew, pinned schemas, optional imports)

Members: three_stage_ladder, version_skew, tool_schema, lazy_dependency. 4 capabilities, 63 tests.

API:
- **tool_schema.** `VersionedSchemas(tool_version, *, fetch: Callable[[str], Tuple[str, Mapping]])`. The fetch returns `(served_version, schema)`, so StaleSchema can actually fire (suspected: the branch is unreachable today). The alternative is deletion (section 6).
- **lazy_dependency.** `Requirement.load()` treats only `ImportError` as a missing dependency. Other import-time exceptions re-raise with their cause (S3).
- **three_stage_ladder and version_skew.** Kept.

Defects fixed: none verified. Suspected items only.

Kit duplicate: none. Later consumers: feature-flags (the ladder), structured-output and deploy-promote.

### 2.21 `rows` (rows): row identity, keys, fingerprints, batches and units for data movement

Members: rowset_fingerprint, key_fitness, batch_envelope, keyed_random, quantity. 5 capabilities, 113 tests.

API:
- **rowset_fingerprint.** `row_digest(values, *, digest=md5_hex)` joins with `escape_join(sep='|', escape='\\')`, so `|`, `~` and `\` inside values are escaped (b3 4).
  - `fingerprint(rows, *, metric=None, width=2, places: int = 6, digest=md5_hex)` sums `Decimal(fixed(v, places))`. That sum is exact and order-independent (b3 5).
  - A non-finite metric raises NonFinite naming the row (b3 6).
  - The escape must be mirrored in recon's SQL (`REPLACE` chain).
- **batch_envelope.** `row_id(batch_id, identity)` uses `parts_digest` (b1 D6). `pack(...)` keeps a running byte total and serialises each row once (b1 D6, quadratic).
- **keyed_random.** `stream_for(seed, *, key, purpose='')` seeds from `encode_parts([seed, key, purpose])`, and a non-str key raises InputError (b2 D9). `ALGORITHM` becomes `"sha256-parts-mt19937"`, because the change alters streams.
- **quantity.** Becomes a frozen dataclass `Quantity(value, unit)` with explicit `__eq__`, `__lt__`, `__le__`, `__gt__`, `__ge__`, `__mul__` and `__rmul__`. A mixed-unit compare raises InputError, and so does equality with a tuple (b2 D20). `IncompatibleUnits` and `NoConversion` are rebased to InputError (b2 D28).
- **key_fitness.** `check(rows, *, key_columns, declared_by, sample_limit=10)`. Empty rows give I. Key parts go through `encode_parts`, so `1` and `True` differ and an unhashable part is handled (b2 D23).

Defects fixed: b1 D6, b2 D9, b2 D20, b2 D23, b2 D28 (quantity), b3 4, b3 5, b3 6.

Kit duplicate: **rowset_fingerprint** absorbs recon's Python-side normalise, row digest and bucket logic. recon keeps the SQL compile and mirrors the escaping. This is a fold task; recon later declares `depends_on: rows`. Other later consumers: synth-data `rng_for` (would use keyed_random), dq-assert and load-patterns.

### 2.22 `params` (params): externalised parameters and specs, checked at the boundary before any write

Members: parameter_contract, template_params, parameter_registry, spec_loader. 4 capabilities, 91 tests.

API:
- **parameter_registry.** `resolve(rows, *, required, scope=(), as_of: date)` (b2 D15):
  - `as_of` is required (the contract forbids reading a clock);
  - a `None` value raises InputError;
  - a float goes through `require_finite`.
- **spec_loader.** `parse_strict(text)` uses `object_pairs_hook` to reject duplicate keys (suspected; this is the repeated-names rule).
- **template_params.** `check(...)` validates defaults against type and allowed values (suspected).
- **parameter_contract.** Kept. Sentinels compare after `casefold().strip()` (S6).

Defects fixed: b2 D15.

Kit duplicate: none. Later consumers: the report-registry fold (report-contract and param-template), config-contract, dag-spec and the worklist-contract validator.

### 2.23 `ledgers` (ledgers): every unit accounted for (done, failed, blocked or never attempted)

Members: result_envelope, partial_batch, fitness_envelope, fidelity_ledger, translation_ledger, scope_stamp, precondition_ledger. 7 capabilities, 132 tests.

API:
- **result_envelope.** `gather(keys, run)`: zero keys give an Envelope whose `complete` is False and `empty` is True (b3 13). The docstring Shape is corrected to the real fields.
- **translation_ledger.** `require_emittable(ledger, *, signed_off=())` raises Unsatisfied on an empty ledger (b3 13).
- **scope_stamp.** `Scope(dimensions)` passes each value through `require_sequence_not_str` (b3 12) and gains a `__hash__` (suspected).
- **partial_batch.** `reconcile(planned, performed, *, blocks)`: a `blocks` key that is not planned raises InputError (S7).
- **fitness_envelope.** `coverage([])` gives `honest == False` (b1 table).
- **fidelity_ledger.** An empty ledger gives I.
- **precondition_ledger.** Kept. On S15, a partial `establish` failure records `identity=None, established='unknown'`.

Defects fixed: b3 12 (scope_stamp), b3 13 (result_envelope, translation_ledger).

Kit duplicate: none. Later consumers: backfill-plan, workflow-runner, env-doctor and the lineage sttm-extract.

### 2.24 `testgate` (testgate): judge a test run by what ran, and prove a check can fail

Members: junit_gate (→ `junit`), test_report_gate (→ `report_gate`), suite_floor, check_executed, gate_harness, refusal_registry, blind_scanner. 7 capabilities, 128 tests.

**Merged API.** One judge, `report_gate.Gate`. `junit` becomes a parser into its `Counts`.
```python
# testgate/report_gate.py
class Counts(NamedTuple): passed: int; failed: int; errors: int; skipped: int; collected: int
class Gate:
    def __init__(self, *, minimum: int = 1, allow_skipped: int = 0, allow_skip_ratio: float = 0.0,
                 require_declared_skips: bool = False) -> None
    def judge(self, counts: Counts) -> Verdict
def parse_summary(text: str) -> Counts            # pytest-style summary line; kept

# testgate/junit.py
def read_reports(root: Path, *, read_text: Optional[Callable[[Path], str]] = None, pattern: str = "*.xml") -> Mapping[str, str]
def counts_of(report_texts: Mapping[str, str]) -> Counts
        # counts leaf <testcase> and its <skipped>, <failure> and <error> children, not suite attributes (b2 D6a, b);
        # a DOCTYPE or ENTITY is refused (S1); "inf" raises NonFinite (b2 D6c)
def audit(report_texts: Mapping[str, str], *, gate: Gate = Gate()) -> Result
def require_pass(report_texts: Mapping[str, str], *, gate: Gate = Gate()) -> Result
```
Callers map `junit_gate.audit(t, min_executed=m, allow_skip_ratio=r)` to `audit(t, gate=Gate(minimum=m, allow_skip_ratio=r))`.

The rest:
- **suite_floor.** `check({}, {})` gives I (b3 13).
- **check_executed.** `audit(...)`. On S1, see section 7.
- **gate_harness, refusal_registry and blind_scanner.** Kept, with exceptions rebased. The `refusal_registry` docstring Shape is corrected.

Defects fixed: b2 D6, b2 D28 (junit_gate), b3 13 (suite_floor).

Kit duplicate: none. `junit` replaces `deploy_evidence.junit_summary`, which is a fold task. Later consumers: devtools `run_tests.py`, ci-entrypoint and golden-run. devtools/testkit may `depends_on: testgate`.

### 2.25 `issue-codes` (issue_codes): closed code registries; a finding or refusal is a code plus facts, rendered per surface

Members: issue_catalogue, refusal. 2 capabilities, 46 tests.

API:
- **issue_catalogue.** `Catalogue(declarations)` requires `http_status` for every ERROR (b2 D8a). `Issue.detail` defaults to a fresh `{}` (b2 D8b), and `UndeclaredCode` is rebased to InputError (b2 D28).
- **refusal.** `Refused` keeps `reason` and `facts`, rebased to Unsatisfied. `Reasons(codes).refuse(...)` and `render(refusal, templates)` are kept.

Defects fixed: b2 D8, b2 D28 (issue_catalogue).

Kit duplicate: none. Later consumers: webhook-intake, mcp-stdio and the report-registry server error surface.

### 2.Y Defect coverage check

All 70 verified defects are assigned, each to one lib:

| Batch | Assigned | How |
|---|---|---|
| b1 | 25 | D1–D25, once each |
| b2 | 28 | D1–D26, D28, D31. D7 and D25 each cover two capabilities in one lib. D28 is spread across artifacts, testgate, issue-codes, names, rows and effects |
| b3 | 17 | 1–17. Item 12 is fixed in ledgers, untrusted-input, budgets and names. Item 13 in ledgers (×2), reconcile, testgate, doc-facts, evidence and content-pins |

### 2.Z Full table: capability → lib (count check)

| # | capability | lib | module after | tests | verified defects fixed |
|---|---|---|---|---|---|
| 1 | absence_verdict | remote-truth | `remote_truth.absence_verdict` | 13 | b1 D13 |
| 2 | accepted_baseline | monotonic | `monotonic.accepted_baseline` | 17 |  |
| 3 | address_guard | untrusted-input | `untrusted_input.address_guard` | 26 | b1 D9 |
| 4 | approval_digest | content-pins | `content_pins.approval` | 17 | b1 D5 |
| 5 | artifact_evidence | artifacts | `artifacts.artifact_evidence` | 12 | b1 D14 |
| 6 | attested_verdict | verdicts | `verdicts.attested_verdict` | 18 | b1 D4 |
| 7 | batch_envelope | rows | `rows.batch_envelope` | 25 | b1 D6 |
| 8 | blast_radius | destructive-guard | `destructive_guard.blast_radius` | 17 | b1 D7 |
| 9 | blind_scanner | testgate | `testgate.blind_scanner` | 15 |  |
| 10 | canonical_json | ground-rules | `ground_rules.canonical` | 22 | b1 D3 |
| 11 | capacity_preflight | budgets | `budgets.capacity_preflight` | 20 |  |
| 12 | carry_forward | decisions | `decisions.carry_forward` | 16 |  |
| 13 | catalog_parity | reconcile | `reconcile.catalog_parity` | 14 |  |
| 14 | chain_verify | content-pins | `content_pins.chain_verify` | 19 | b1 D1 |
| 15 | check_executed | testgate | `testgate.check_executed` | 16 |  |
| 16 | checked_population | verdicts | `verdicts.checked_population` | 24 |  |
| 17 | clause_sync | doc-facts | `doc_facts.clause_sync` | 13 |  |
| 18 | config_cache_key | content-pins | `content_pins.config_cache_key` | 18 | b1 D8 |
| 19 | coverage_denominator | verdicts | `verdicts.coverage_denominator` | 16 |  |
| 20 | dead_definition | reconcile | `reconcile.dead_definition` | 15 |  |
| 21 | dead_flag | reconcile | `reconcile.dead_flag` | 12 |  |
| 22 | deadline_read | budgets | `budgets.deadline_read` | 11 |  |
| 23 | decay_pin | remote-truth | `remote_truth.decay_pin` | 21 |  |
| 24 | decide_number | decisions | `decisions.decide_number` | 18 | b1 D10 |
| 25 | decision_merge | decisions | `decisions.decision_merge` | 18 | b1 D2 |
| 26 | deferral_markers | temporaries | `temporaries.deferral_markers` | 23 |  |
| 27 | deploy_certify | polling | `polling.deploy_certify` | 16 | b1 D11 |
| 28 | descriptor_identity | content-pins | `content_pins.descriptor_identity` | 18 |  |
| 29 | destructive_plan | destructive-guard | `destructive_guard.destructive_plan` | 22 |  |
| 30 | destructive_replace | destructive-guard | `destructive_guard.destructive_replace` | 15 |  |
| 31 | deterministic_archive | artifacts | `artifacts.deterministic_archive` | 25 | b1 D12 |
| 32 | doc_claims | doc-facts | `doc_facts.doc_claims` | 19 |  |
| 33 | effect_adjudication | static-scan | `static_scan.effect_adjudication` | 20 | b1 D15 |
| 34 | endpoint_proof | remote-truth | `remote_truth.endpoint_proof` | 14 |  |
| 35 | engine_attestation | evidence | `evidence.engine_attestation` | 14 | b1 D16 |
| 36 | enumeration_anchor | doc-facts | `doc_facts.enumeration_anchor` | 21 | b1 D17 |
| 37 | escalate_once | effects | `effects.escalate_once` | 19 |  |
| 38 | evaluated_scope | verdicts | `verdicts.evaluated_scope` | 19 | b1 D18 |
| 39 | evidence_rollup | evidence | `evidence.evidence_rollup` | 18 | b1 D19 |
| 40 | exception_register | temporaries | `temporaries.exception_register` | 16 |  |
| 41 | experiment_quarantine | static-scan | `static_scan.experiment_quarantine` | 17 | b1 D20 |
| 42 | fail_closed_rollup | verdicts | `verdicts.fail_closed` | 15 | b1 D21 |
| 43 | fidelity_ledger | ledgers | `ledgers.fidelity_ledger` | 17 |  |
| 44 | field_allowlist | untrusted-input | `untrusted_input.field_allowlist` | 19 | b1 D22 |
| 45 | fitness_envelope | ledgers | `ledgers.fitness_envelope` | 18 |  |
| 46 | fixture_provenance | repo-hygiene | `repo_hygiene.fixture_provenance` | 15 |  |
| 47 | freshness_window | remote-truth | `remote_truth.freshness_window` | 24 | b1 D23 |
| 48 | gap_register | decisions | `decisions.gap_register` | 22 | b1 D24 |
| 49 | gate_command | static-scan | `static_scan.gate_command` | 19 | b1 D25 |
| 50 | gate_harness | testgate | `testgate.gate_harness` | 15 |  |
| 51 | generated_artifact | artifacts | `artifacts.generated_artifact` | 17 | b2 D28 |
| 52 | hand_count | doc-facts | `doc_facts.hand_count` | 16 |  |
| 53 | harness_reachability | repo-hygiene | `repo_hygiene.tracked_index` | 16 | b2 D7 |
| 54 | headroom | budgets | `budgets.headroom` | 23 | b2 D1 |
| 55 | held_removal | destructive-guard | `destructive_guard.held_removal` | 14 | b2 D5 |
| 56 | history_sweep | repo-hygiene | `repo_hygiene.history_sweep` | 17 | b2 D4 |
| 57 | hook_liveness | remote-truth | `remote_truth.hook_liveness` | 18 | b2 D2, D3 |
| 58 | ignore_contract | repo-hygiene | `repo_hygiene.tracked_index` | 20 | b2 D7 |
| 59 | immutable_archive | artifacts | `artifacts.immutable_archive` | 17 | b2 D28 |
| 60 | intent_pin | content-pins | `content_pins.intent_pin` | 25 |  |
| 61 | issue_catalogue | issue-codes | `issue_codes.issue_catalogue` | 27 | b2 D8, D28 |
| 62 | junit_gate | testgate | `testgate.junit` | 24 | b2 D6, D28 |
| 63 | key_fitness | rows | `rows.key_fitness` | 16 | b2 D23 |
| 64 | keyed_random | rows | `rows.keyed_random` | 19 | b2 D9 |
| 65 | landed_assertion | effects | `effects.landed_assertion` | 16 |  |
| 66 | lazy_dependency | compat | `compat.lazy_dependency` | 18 |  |
| 67 | leased_claim | effects | `effects.claims` | 17 | b2 D28 |
| 68 | link_graph | reconcile | `reconcile.link_graph` | 22 |  |
| 69 | loosening_audit | monotonic | `monotonic.loosening_audit` | 25 | b2 D10 |
| 70 | may_have_landed | effects | `effects.may_have_landed` | 11 |  |
| 71 | merge_lint | static-scan | `static_scan.merge_lint` | 20 | b2 D11 |
| 72 | monolith_pin | static-scan | `static_scan.monolith_pin` | 19 | b2 D12 |
| 73 | nested_budget | budgets | `budgets.nested_budget` | 19 | b2 D13 |
| 74 | one_way_verb | destructive-guard | `destructive_guard.one_way_verb` | 20 |  |
| 75 | opaque_failure | disclosure | `disclosure.opaque_failure` | 15 | b2 D24, D31 |
| 76 | oracle_independence | static-scan | `static_scan.oracle_independence` | 20 | b2 D14 |
| 77 | owner_sweep | temporaries | `temporaries.owner_sweep` | 14 |  |
| 78 | parameter_contract | params | `params.parameter_contract` | 21 |  |
| 79 | parameter_registry | params | `params.parameter_registry` | 21 | b2 D15 |
| 80 | parent_forest | reconcile | `reconcile.parent_forest` | 21 |  |
| 81 | partial_batch | ledgers | `ledgers.partial_batch` | 15 |  |
| 82 | path_budget | names | `names.path_budget` | 22 | b2 D16 |
| 83 | peer_guard | effects | `effects.peer_guard` | 14 |  |
| 84 | plan_status | temporaries | `temporaries.plan_status` | 20 | b2 D17 |
| 85 | pointer_publish | monotonic | `monotonic.pointer` | 22 | b2 D18 |
| 86 | precondition_ledger | ledgers | `ledgers.precondition_ledger` | 20 |  |
| 87 | prefilter_parity | evidence | `evidence.prefilter_parity` | 12 | b2 D19 |
| 88 | privacy_scan | disclosure | `disclosure.privacy_scan` | 19 |  |
| 89 | propagation_diff | reconcile | `reconcile.propagation_diff` | 17 | b2 D25 |
| 90 | provenance_origin | evidence | `evidence.provenance_origin` | 22 |  |
| 91 | public_projection | disclosure | `disclosure.public_projection` | 22 | b2 D26 |
| 92 | published_pointer | monotonic | `monotonic.pointer` | 17 | b2 D18 |
| 93 | qualified_name | names | `names.qualified_name` | 23 | b2 D28 |
| 94 | quantity | rows | `rows.quantity` | 25 | b2 D20, D28 |
| 95 | readiness | polling | `polling.readiness` | 24 | b2 D21 |
| 96 | reciprocity | reconcile | `reconcile.reciprocity` | 12 | b2 D25 |
| 97 | redact_or_fail | disclosure | `disclosure.redact_or_fail` | 18 | b2 D22 |
| 98 | refusal | issue-codes | `issue_codes.refusal` | 19 |  |
| 99 | refusal_registry | testgate | `testgate.refusal_registry` | 21 |  |
| 100 | refutation | evidence | `evidence.refutation` | 13 |  |
| 101 | remote_command | untrusted-input | `untrusted_input.remote_command` | 25 |  |
| 102 | result_envelope | ledgers | `ledgers.result_envelope` | 19 | b3 13 |
| 103 | review_hash | content-pins | `content_pins.approval` | 23 | b3 9 |
| 104 | revision_guard | effects | `effects.revision_guard` | 16 |  |
| 105 | router_reachability | reconcile | `reconcile.router_reachability` | 18 | b3 13 |
| 106 | rowset_fingerprint | rows | `rows.rowset_fingerprint` | 28 | b3 4, 5, 6 |
| 107 | run_budget | budgets | `budgets.run_budget` | 14 | b3 12 |
| 108 | scope_stamp | ledgers | `ledgers.scope_stamp` | 20 | b3 12 |
| 109 | secret_alphabet | names | `names.secret_alphabet` | 18 |  |
| 110 | secret_sink | disclosure | `disclosure.secret_sink` | 19 | b3 3 |
| 111 | segment_prefix | names | `names.segment_prefix` | 25 |  |
| 112 | set_manifest | artifacts | `artifacts.set_manifest` | 19 | b3 7 |
| 113 | settle | polling | `polling.settle` | 17 |  |
| 114 | shrink_gate | destructive-guard | `destructive_guard.shrink_gate` | 18 |  |
| 115 | shrink_ratchet | monotonic | `monotonic.shrink_ratchet` | 16 | b3 8 |
| 116 | single_root | names | `names.single_root` | 22 | b3 12 |
| 117 | spec_loader | params | `params.spec_loader` | 22 |  |
| 118 | sql_identifier | untrusted-input | `untrusted_input.sql_identifier` | 21 | b3 12 |
| 119 | stable_paging | remote-truth | `remote_truth.stable_paging` | 13 |  |
| 120 | stale_comment | doc-facts | `doc_facts.stale_comment` | 20 | b3 1 |
| 121 | step_binding | artifacts | `artifacts.step_binding` | 16 |  |
| 122 | step_outcome | verdicts | `verdicts.step_outcome` | 23 |  |
| 123 | stream_reducer | polling | `polling.stream_reducer` | 17 |  |
| 124 | sub_deadline | budgets | `budgets.sub_deadline` | 22 |  |
| 125 | subject_claim | effects | `effects.claims` | 21 |  |
| 126 | submission_ledger | effects | `effects.submission_ledger` | 24 | b3 14 |
| 127 | suite_floor | testgate | `testgate.suite_floor` | 13 | b3 13 |
| 128 | supersession_sweep | doc-facts | `doc_facts.supersession_sweep` | 16 | b3 10 |
| 129 | suppression_hygiene | temporaries | `temporaries.suppression_hygiene` | 20 | b3 11 |
| 130 | template_params | params | `params.template_params` | 27 |  |
| 131 | temporary_lifecycle | temporaries | `temporaries.temporary_lifecycle` | 23 |  |
| 132 | test_report_gate | testgate | `testgate.report_gate` | 24 |  |
| 133 | three_stage_ladder | compat | `compat.three_stage_ladder` | 19 |  |
| 134 | threshold_margin | budgets | `budgets.threshold_margin` | 21 | b3 2, 15 |
| 135 | tool_schema | compat | `compat.tool_schema` | 12 |  |
| 136 | translation_ledger | ledgers | `ledgers.translation_ledger` | 23 | b3 13 |
| 137 | unfalsifiable_test | static-scan | `static_scan.unfalsifiable_test` | 17 | b3 16 |
| 138 | unfilled_slot | doc-facts | `doc_facts.unfilled_slot` | 20 | b3 13, 17 |
| 139 | usage_meter | budgets | `budgets.usage_meter` | 20 |  |
| 140 | verdict_rollup | verdicts | `verdicts.grade` | 9 |  |
| 141 | verdict_tripwire | evidence | `evidence.verdict_tripwire` | 17 | b3 13 |
| 142 | verified_escalation | polling | `polling.verified_escalation` | 17 |  |
| 143 | version_lock | content-pins | `content_pins.version_lock` | 16 | b3 13 |
| 144 | version_skew | compat | `compat.version_skew` | 14 |  |
| 145 | vouched_freshness | remote-truth | `remote_truth.vouched_freshness` | 19 |  |
| 146 | watermark_advance | monotonic | `monotonic.watermark_advance` | 16 |  |
| 147 | witness_quorum | evidence | `evidence.witness_quorum` | 18 |  |

Rows: 147. Distinct capabilities: 147. Capability files in `new-v3/capabilities/`: 147. Tests: 2735.


The check, from a one-off mapping script run against `new-v3/capabilities/`:
- **147 rows.** 147 distinct capabilities, 147 capability files, no duplicates and nothing unassigned. The sum of the per-lib counts in 2.1–2.25 plus ground-rules (1) is 147.
- **2,735 tests**, equal to the suite's own count.

| Lib | Capabilities | Tests | Lib | Capabilities | Tests |
|---|---|---|---|---|---|
| ground-rules | 1 | 22 | names | 5 | 110 |
| verdicts | 7 | 124 | untrusted-input | 4 | 91 |
| evidence | 7 | 114 | disclosure | 5 | 93 |
| remote-truth | 7 | 122 | artifacts | 6 | 106 |
| polling | 5 | 91 | compat | 4 | 63 |
| effects | 8 | 138 | rows | 5 | 113 |
| budgets | 8 | 150 | params | 4 | 91 |
| destructive-guard | 6 | 106 | ledgers | 7 | 132 |
| monotonic | 6 | 113 | testgate | 7 | 128 |
| content-pins | 7 | 136 | issue-codes | 2 | 46 |
| decisions | 4 | 74 | | | |
| temporaries | 6 | 116 | | | |
| reconcile | 8 | 131 | | | |
| doc-facts | 7 | 125 | | | |
| static-scan | 7 | 132 | | | |
| repo-hygiene | 4 | 68 | **Total** | **147** | **2735** |

---

## 3. Shared property suite

### 3.1 Where it lives

- **The harness** is `libs/ground-rules/ground_rules/contract.py`: stdlib `unittest`, no I/O except subprocesses for the hash-seed check.
- **Its own tests** are in `libs/ground-rules/tests/test_contract.py`. They prove the harness can fail: each property is run against a deliberately broken fake (one that passes on empty, compares NaN as within, lets the last duplicate win, iterates a string, or hashes a set in iteration order), and the harness must report each one. This is gate_harness's `prove_suite_can_fail` idea applied to the harness itself.
- **One contract module per lib**, `libs/<lib>/tests/test_contract.py`. It holds only registrations.

### 3.2 Registration API

```python
# ground_rules/contract.py
class Param(NamedTuple):
    role: str                                    # see ROLES
    make_item: Optional[Callable[[str], object]] = None   # role "named": build an item called <name>
    name_of: Optional[Callable[[object], str]] = None
ROLES = ("population", "names", "named", "number", "timestamp", "parts")

class Subject(NamedTuple):
    name: str                                    # "<submodule>.<function>"
    call: Callable[..., object]                  # takes keyword arguments
    valid: Mapping[str, object]                  # one known-good call; it must judge PASS or return a permissive action
    params: Mapping[str, Param]                  # which arguments carry which role
    judge: Optional[Callable[[object], str]] = None        # result -> one of VERDICTS (judgements)
    permissive: Optional[Callable[[object], bool]] = None  # result -> bool (decisions)
    golden: Sequence[Tuple[object, str]] = ()    # digest subjects: (input, expected literal)

def contract_tests(subjects: Sequence[Subject], *, package: types.ModuleType,
                   exempt: Mapping[str, str] = {}) -> Callable[..., unittest.TestSuite]   # returns a load_tests hook
def seed_digests(subject: Subject, value: object, *,
                 seeds: Sequence[str] = ("0", "1", "2", "4294967295")) -> FrozenSet[str]
```

A lib's contract module looks like this:
```python
from ground_rules.contract import Subject, Param, contract_tests
import verdicts
from verdicts import fail_closed as fc
SUBJECTS = [
    Subject("fail_closed.combine",
            call=lambda results, expected: fc.combine(results, expected=expected),
            valid=dict(results=[fc.Result("r", "allow", "")], expected=["r"]),
            params={"results": Param("named", make_item=lambda n: fc.Result(n, "allow", ""), name_of=lambda r: r.rule),
                    "expected": Param("names")},
            judge=lambda v: v.verdict),
]
load_tests = contract_tests(SUBJECTS, package=verdicts,
                            exempt={"grade.band": "one number in, one band out; covered by P2 through grade.rollup"})
```

### 3.3 Properties

Each property is generated per subject × parameter. The harness replaces one argument of `valid` at a time.

"Not PASS" below means one of: the call raises `InputError`; it returns a judgement other than PASS; or it returns a decision that is not permissive.

| # | Property | Applies to role | Adversarial input | Required outcome |
|---|---|---|---|---|
| P1 | Empty never passes | population, names, named | `[]`, `{}`, `()` | Not PASS |
| P2 | Non-finite is refused or unreadable | number | NaN, +inf, -inf, True, "5" | `NonFinite`/`InputError`, or the verdict is UNREADABLE |
| P3 | Clock faults are unreadable | timestamp | NaN, `now + 30 days`, None | `InputError`, or UNREADABLE, or not permissive |
| P4 | Repeated names are refused | names, named | the valid list with its first item repeated; also the repeat with an opposite outcome (allow then deny, pass then fail) | `DuplicateName` |
| P5 | A lone string is not a list | names | `"abc"`, `b"abc"`, and a dict `{"a": 1}` | `LoneString` or `InputError` |
| P6 | Digests ignore the hash seed | subjects with `golden` | each golden input, plus a built-in sample with sets, frozensets, mixed key types and nested sets | `seed_digests` returns a single value (a subprocess per seed: `sys.executable -I -c`, with `PYTHONPATH` set from the parent's `sys.path`) |
| P7 | Digests ignore the Python version | subjects with `golden` | the golden inputs | Equal to the committed literals. The literals are the cross-version proof, since they were made on one interpreter and are checked on whichever interpreter runs the suite |
| P8 | Separators are escaped | parts, and every `golden` subject | the built-in collision pairs `("a\|b","c")`/`("a","b\|c")`, `("a\x1fb","c")`/`("a","b\x1fc")`, `(None,)`/`("",)`, `(1,)`/`("1",)`, `(True,)`/`(1,)`, `("a@1","2")`/`("a","1@2")` | Distinct outputs per pair |
| P9 | Only InputError escapes on bad input | every subject, every role above | all of the above | Never TypeError, KeyError, OverflowError or AttributeError (b2 D28) |
| P10 | Vocabulary is closed | the package | its `VERDICT_OF` and `PERMISSIVE` | `check_vocabulary`/`check_permissive` pass. Every exported state constant is mapped |
| P11 | Every public function is registered | the package | each name in every submodule's `__all__` | It is a Subject or in `exempt` with a non-empty reason. A newly added function fails the suite until it is registered |

There are no skips. A subject whose role does not apply simply generates no case for that role. Property P11 is what stops a lib from escaping the suite by not registering.

Cross-interpreter run: `python3 -m ground_rules.contract --interpreters python3.9 python3.14 --lib <name>` reruns P6 and P7 under each named interpreter.
- It is an optional step in `check_all.py` and runs only when interpreters are named.
- A named interpreter that is missing is a failure, not a skip. That follows migration Review Focus 1.
- Python 3.9 is worth naming, because of b2 D31.

### 3.4 What it catches

Counted by defect id, P1–P9 would have caught 32 of the 70:

| Class | Ids | Defects |
|---|---|---|
| Empty | 9 | b1 D4, b2 D5, D19, D21, D22, D23, D24, D25, b3 13 (b3 13 alone covers 7 sites) |
| NaN | 7 | b1 D13, b2 D1, D2, D13, D15, b3 6, b3 15 |
| Duplicate | 7 | b1 D18, D19, D21, b2 D4, D10, b3 7, b3 11 |
| Lone string | 1 | b3 12 (4 sites) |
| Seed | 2 | b1 D8, b3 9 |
| Version | 1 | b2 D12 |
| Separators | 3 | b1 D6, b2 D9, b3 4 |
| Error types | 1 | b2 D28 |
| Future timestamps | 1 | b1 D23 |

The rest are mechanism-specific (for example D1, D2, D9, D11 and D15). They keep a named failing test in their own `test_<capability>.py`, written before the fix.

---

## 4. Migration of tests

### 4.1 Where each test goes

- `new-v3/capabilities/tests/test_<cap>.py` moves with `git mv` to `libs/<lib>/tests/test_<cap>.py`, in the same commit that moves `<cap>.py` to `libs/<lib>/<pkg>/<sub>.py`.
- Test file names keep the capability name, so blame and the ledger stay readable. That holds even when the capability merged into another submodule; `test_leased_claim.py` tests `effects.claims`.
- `tests/test_capabilities.py` splits by class. `TestWorst`, `TestBand` and `TestRollup` (9 tests) go to `libs/verdicts/tests/test_verdict_rollup.py`. `TestArtifactEvidence` (12) goes to `libs/artifacts/tests/test_artifact_evidence.py`.
- The import header changes from `sys.path.insert(0, parents[1]); import canonical_json as cj` to `import _libpath` plus `from ground_rules import canonical as cj`.
  - `_libpath.py` sits in each lib's `tests/`. It is a three-line bootstrap: it uses `_kitpath.resolve` to put the lib and its `depends_on` on `sys.path`.
  - It is a copied helper with one drift group, like `_kitpath.py`.
- Each lib's tests run as `python3 -B -m unittest discover -s libs/<lib>/tests -t libs/<lib>`. That is wired into `check_all.py` through the registry (migration Task 4 already runs every registered module with a `tests/`).

### 4.2 The ledger: proof that no test is lost

T1 generates `docs/superpowers/plans/v3-test-ledger.tsv` from the loader, not from grep: `unittest.defaultTestLoader.discover("new-v3/capabilities/tests")`, every `test.id()`. It must hold exactly 2,735 rows.

Columns: `old_id`, `capability`, `lib`, `new_id`, `status`, `note`.

| Status | Meaning |
|---|---|
| `pending` | Not moved yet |
| `moved` | Same body; only the import changed |
| `rewritten` | Same assertion, re-pointed at the surviving API (for example leased_claim to claims) |
| `inverted` | The test pinned defective behaviour and now asserts the fix. `note` names the defect. Known cases: `test_published_pointer.test_republishing_the_same_version_is_refused` (b2 D18c) and `test_deterministic_archive.test_crlf_sources_give_the_same_bytes_as_lf` (b1 D12) |
| `deleted` | Allowed only for a capability that Malik deletes (section 7, question 2). `note` cites the decision |

Checker: `new-v3/v3_ledger.py`. It lives outside `capabilities/` and is deleted in the close-out task, after its final output is recorded.
- `check` loads every registered lib's tests and the remaining `new-v3/capabilities/tests`, and asserts the following:
  1. Every `old_id` is either still present in new-v3 (`pending`) or its `new_id` is present in a lib suite (`moved`, `rewritten` or `inverted`), or it is `deleted`.
  2. pending + moved + rewritten + inverted + deleted == 2735, and no `new_id` appears twice.
  3. Every `new_id` passes. The checker reads one unittest run's result.
  4. `deleted` == 0 unless a row cites an approved decision.
- Exit codes: 0 when all hold, 1 on any violation, 2 on a malformed ledger.

When it runs:
- Every lib task ends with `v3_ledger.py check` exiting 0, together with green suites.
- The close-out asserts `pending == 0`.

New tests (contract cases and named defect tests) are not in the ledger. They are counted separately, per lib, in the task's commit message, so the migrated count stays exactly 2,735.

---

## 5. Order and tasks

Prerequisite: migration Parts A and B are done, so `registry.json`, `build_registry.py`, `_kitpath.resolve` and `check_all.py` exist. The consolidation runs alongside the folds, before Part C, and creates libs directly in `libs/`.

### 5.1 Dependency order

```
ground-rules
   └── all 25 mechanism libs (no edges between them)
          └── folds: deploy-evidence, llm-audit, prompt-registry → content-pins;
                     feature-flags → temporaries; recon → rows;
                     knowledge-pack, handover-pack, contribution test → artifacts; deploy-evidence → testgate
```

After T1, all 25 mechanism libs are independent and could run in parallel. The order below follows the analysis doc's recommendation: security and state-destroying defects first, then by defect count.

### 5.2 Steps in every lib task

Every lib task has the same steps. Each step ends green or with a deliberate red state.

1. Create `libs/<lib>/module.json` (`name`, `exports`, `depends_on: ["ground-rules"]`) and `<pkg>/__init__.py`.
2. `git mv` each capability and its tests. Fix the imports and rebase the exceptions. Run the suite (green) and update the ledger to `moved`.
3. Merge the APIs where the section says so. Re-point tests (`rewritten`) or invert them (`inverted`). Run the suite (green).
4. Write `tests/test_contract.py` and one named failing test per verified defect. Run them (red; record the red count).
5. Fix. Run the suite and the contract suite (green), then `v3_ledger.py check` (exit 0), then `build_registry.py --write`.
6. Commit: `libs/<lib>: consolidate <n> capabilities; fix <defect ids>`.

### 5.3 Tasks

| Task | Lib(s) | Capabilities | Moved tests | Defects fixed | Why here |
|---|---|---|---|---|---|
| T1 | ground-rules (+ contract harness, ledger, `v3_ledger.py`, `_libpath.py`) | 1 | 22 | b1 D3 | Everything depends on it |
| T2 | untrusted-input | 4 | 91 | b1 D9, D22; b3 12 | Security |
| T3 | disclosure | 5 | 93 | b2 D22, D24, D26, D31; b3 3 | Security |
| T4 | artifacts | 6 | 106 | b1 D12, D14; b2 D28; b3 7 | Security (`../`) and state (binary corruption) |
| T5 | static-scan | 7 | 132 | b1 D15, D20, D25; b2 D11, D12, D14; b3 16 | Security (D15, D14) |
| T6 | decisions | 4 | 74 | b1 D2, D10, D24 | Destroys state |
| T7 | effects | 8 | 138 | b2 D28; b3 14 | Destroys state |
| T8 | content-pins | 7 | 136 | b1 D1, D5, D8; b3 9, 13 | Integrity |
| T9 | verdicts | 7 | 124 | b1 D4, D18, D21 | Fail-open |
| T10 | evidence | 7 | 114 | b1 D16, D19; b2 D19; b3 13 | |
| T11 | remote-truth | 7 | 122 | b1 D13, D23; b2 D2, D3 | |
| T12 | polling | 5 | 91 | b1 D11; b2 D21 | |
| T13 | budgets | 8 | 150 | b2 D1, D13; b3 2, 12, 15 | |
| T14 | destructive-guard | 6 | 106 | b1 D7; b2 D5 | |
| T15 | monotonic | 6 | 113 | b2 D10, D18; b3 8 | |
| T16 | repo-hygiene | 4 | 68 | b2 D4, D7 | |
| T17 | temporaries | 6 | 116 | b2 D17; b3 11 | |
| T18 | reconcile | 8 | 131 | b2 D25; b3 13 | |
| T19 | doc-facts | 7 | 125 | b1 D17; b3 1, 10, 13, 17 | |
| T20 | rows | 5 | 113 | b1 D6; b2 D9, D20, D23, D28; b3 4, 5, 6 | |
| T21 | names | 5 | 110 | b2 D16, D28; b3 12 | |
| T22 | params | 4 | 91 | b2 D15 | |
| T23 | ledgers | 7 | 132 | b3 12, 13 | |
| T24 | testgate | 7 | 128 | b2 D6, D28; b3 13 | |
| T25 | compat + issue-codes (two small libs) | 6 | 109 | b2 D8, D28 | |
| T26 | Close-out (see below) | — | 2735 total | — | |

T26, close-out:
- `v3_ledger.py check` reports pending == 0. Record its output in NEW-MODULES-ANALYSIS ("new-v3/capabilities": done, at commit).
- Move the README's contract text into `standards/CAPABILITY-CONTRACT.md`, or keep it in `libs/ground-rules/README.md` until Part C creates `standards/`.
- Delete `new-v3/capabilities/` and `new-v3/v3_ledger.py`.
- Run `build_registry.py --write` and `check_all.py --fail-on-skip`.
- Add `packs/<name>.json` entries (section 7, question 6).
- Ask a librarian to record the anti-patterns and the adoptions, and to commit and push:
  - one anti-pattern entry per defect class: verdict passes on empty input; NaN compares false and passes; repeated name, last or first wins; set hashed in iteration order; separator not escaped; lone string iterated as characters; digest of `ast.dump` differs by Python version;
  - adoption rows, marked countered only for classes whose contract property is green. Nothing is marked adopted or countered before it is verified.

Fold tasks. These belong to the folds plan, written against the same libs. Each module switches to `depends_on` and deletes its copy, with golden vectors proving byte compatibility:

| Fold | Module | Switches to |
|---|---|---|
| F1 | deploy-evidence `chain_problems` and llm-audit `verify` | content-pins `chain_verify` |
| F2 | prompt-registry lock | content-pins `version_lock` |
| F3 | feature-flags `flags_lint` | temporaries `temporary_lifecycle` |
| F4 | recon | rows `rowset_fingerprint`. SQL `REPLACE` escaping is added on the recon side |
| F5 | knowledge-pack `cmd_verify` and handover-pack `stale_generated` | artifacts `generated_artifact`, and migration Task 14 uses it |
| F6 | `deploy_evidence.junit_summary` | testgate `junit` |

---

## 6. What stays out, and what is deleted

**No capability is itself a tool or guardrail.** None has a CLI, a `main` or a hook entry, and all 147 are pure functions plus a few explicit-root readers. The tool or guardrail is the runner that applies a lib to a repo. Runners are written in the consuming module, not here. So all 147 are built as libs.

Two capabilities fail the README's own test ("if it only makes sense in one domain, it is not a capability"). They are fixed in their lib now, and should later move into their only consumer, as a fold:

| Capability | Lib now | Later home | Argument |
|---|---|---|---|
| engine_attestation | evidence | `tools/ai/llm-eval/` (or agent-loop), module code | Its vocabulary (`init`/`result` records, plugins, model, `claude -p` stream-json) belongs to one runner. No second runner exists |
| merge_lint | static-scan | `guardrails/ci/sql-lint/databricks/rules.py`, as a rule | The `WHEN NOT MATCHED BY SOURCE` arm exists only in SQL Server and Databricks dialects. The review notes it is permanently noisy for Snowflake, Postgres and Oracle. sql-lint already has the per-dialect rule home |

These are consumers, not moves. The lib keeps the function, and a guardrail calls it:
- effect_adjudication: `guardrails/claude` side_effect_gate.
- gate_command: `guardrails/git` and pipeline-lint.
- experiment_quarantine: the planned `scan_confinement`.
- stale_comment, supersession_sweep, unfilled_slot, unfalsifiable_test, suite_floor and shrink_ratchet: a later `guardrails/ci` runner.

Files deleted by merging. The behaviour is kept and the tests are re-pointed (`rewritten`):

| Deleted file | Merged into |
|---|---|
| `published_pointer.py` | `monotonic.pointer` |
| `review_hash.py` | `content_pins.approval` |
| `harness_reachability.py` and `ignore_contract.py` | `repo_hygiene.tracked_index` |
| `leased_claim.py` and `subject_claim.py` | `effects.claims` |
| `canonical_json.py` | `ground_rules.canonical` |

Renamed only: `verdict_rollup` → `grade`, `fail_closed_rollup` → `fail_closed`, `junit_gate` → `junit`, `test_report_gate` → `report_gate`.

Deletion candidate, **tool_schema** (12 tests):
- Its one guarantee (StaleSchema) is unreachable by construction, the review says it only caches, and nothing consumes it.
- Keeping it means the fix in 2.20: the fetch reports the version it served. That is roughly a 10-line change.
- Deleting it is defensible, because structured-output can do the same check in one `if`.
- **Recommendation: keep and fix.** It is the only capability that guards a cached schema against version drift, and the fix is small. Deletion is listed as question 2 only because it is the one real candidate.

Nothing else should be deleted:
- `fitness_envelope` and `result_envelope` overlap, but they record different things. One is per-response coverage with error excerpts; the other is per-key failed against never-attempted. They share the empty rule, not an API.
- `escalate_once` and `verified_escalation` share a word, not a mechanism.

---

## 7. Open questions for Malik

1. **Package layout and import bootstrap.**
   - Options:
     - (a) `libs/<kebab>/<pkg>/`, with each lib's tests finding dependencies through `_libpath.py` (via `_kitpath.resolve`), and `<pkg>/__init__.py` doing the same for `depends_on`.
     - (b) snake_case folders directly under `libs/`, as `llmkit` is today, with `PYTHONPATH=libs` and no bootstrap.
   - Option (b) is simpler, but breaks the kebab-case folder convention and makes the folder and package the same thing.
   - **Recommendation: (a).** It matches the registry design (lookup by module name), keeps kebab folders, and survives `forge pack` flattening to `modules/<name>/`.
2. **tool_schema: delete or fix?** **Recommendation: fix** (section 6). If deleted, its 12 ledger rows become `deleted` and cite the decision.
3. **check_executed (b1 S1): is any success on the commit enough?** `Run` has no timestamp, so "latest wins" cannot be computed. **Recommendation:** add `started_at: float` to `Run`. The latest run per check name decides, and an in-progress rerun gives NOT_COMPLETED.
4. **fixture_provenance (b1 S2): should `synthetic=False` require a voucher?** Today the flag is never read. **Recommendation:** yes. A non-synthetic fixture needs `vouched_by`, whatever its shape.
5. **Does the planned `spend` module (llm-client split) build on `budgets.run_budget` and `usage_meter`, or stay separate?** Both latch on breach and de-duplicate by record or effect id. **Recommendation:** spend depends on budgets for the identity-counted cap and keeps the reserve-then-settle and decimal-cost logic itself.
6. **Packs.** Which packs export these libs? **Recommendation:**
   - add `disclosure` and `untrusted-input` to `packs/privacy.json`, and `testgate` to the scaffolding pack (contribution tests);
   - add a new `packs/delivery.json` (artifacts, polling, effects, monotonic, content-pins, testgate);
   - add a new `packs/review.json` (decisions, content-pins, temporaries, doc-facts) for the decision queue.
7. **peer_guard (b2 S8): add a WAIT decision?** Today both "still waiting" and "gave up" return SKIP. **Recommendation:** add `WAIT` (not permissive). Callers then branch on the action, not on reason text.
