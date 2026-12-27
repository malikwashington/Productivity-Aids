# evidence

Weigh independent sources, judges and records. Package `evidence`; depends on `ground-rules`, found by name. A lib never prints or exits: a bad input raises an `InputError`, and a requirement that failed raises an `Unsatisfied` subclass (`NotSettled`, `BelowRequired`, `NotProven`, `Loosened`, `TooExpensive`). One failure outranks any amount of agreement, and nothing empty reads as a pass.

| Submodule | What it does |
|---|---|
| `evidence_rollup` | `rollup(evidence, declared_keys=, subject_key=, bands=, contest_above=)` combines weighted sources by noisy-OR, marks a strong dissenter as contested, and derives `needs_review`. |
| `witness_quorum` | `settle(witnesses, subject=, required_kinds=)` needs every required kind present, every witness naming the subject, and none failing or unknown; `require_settled` raises `NotSettled`; `exit_code_witness` turns a process code into a witness. |
| `refutation` | `adjudicate(claim, refute=)` and `adjudicate_all` rule on a claim by an attempt to disprove it; a refuter that cannot run applies the claim's declared default and the ruling says `basis=defaulted`. |
| `provenance_origin` | `most_authoritative` and `resolve(candidates, require=)` order `absent < default < inferred < declared < attested`; equal authority disagreeing is a `Conflict`. |
| `engine_attestation` | `audit_engine(event_lines, ...)` proves a run was served by the engine asked for from the runner's own records; `served_engine`; `verdict(code, problems)` maps the result. |
| `prefilter_parity` | `check_parity(items, prefilter=, gate=, min_sample=)` runs the gate on what the pre-filter rejected, to show the pre-filter is a superset; `assert_superset` raises `NotProven`. |
| `verdict_tripwire` | `compare(cases, reference=, candidate=, order=)` classifies each disagreement as a hole, a tightening or an error; `assert_no_loosening` raises `Loosened`; `Counter` counts expensive operations. |

## Verdicts

- `evidence_rollup.Verdict.verdict`: PASS only for a confident result that is not contested and not a declared key. Probable, weak, absent, contested and declared are INCONCLUSIVE.
- `witness_quorum.Settlement.verdict`: settled is PASS, disputed is FAIL, unwitnessed is INCONCLUSIVE.
- `refutation.Ruling.judgement` (`Ruling.verdict` already holds `stands` or `falls`): a fallen claim is FAIL, a claim that survived a refutation is PASS, and a claim that stands only by its declared default is INCONCLUSIVE. `Summary.judgement` is FAIL on any fall and PASS only when every claim was tested.
- `engine_attestation.verdict(code, problems)`: proven is PASS, no metadata is INCONCLUSIVE, a finding is FAIL unless the only finding is the missing result record, which is INCONCLUSIVE.
- `prefilter_parity.Report.verdict`: proven is PASS, leaking is FAIL, undersampled is INCONCLUSIVE.
- `verdict_tripwire.Report.verdict`: a hole is FAIL, a crash is UNREADABLE, zero cases is INCONCLUSIVE; a tightening is reported and still PASS.
- `provenance_origin` is a rank of authority, not a verdict: a result is a claim only from `inferred` up, and an empty candidate list is `absent`.

## Defects fixed in the move

- b1 D16: `engine_attestation` answered PROVEN for a stream with an `init` record and no `result` record. That is now the finding `NO_RESULT` (a problem starting `no-result:`), and `verdict` reads it as INCONCLUSIVE when it is the only finding.
- b1 D19: `evidence_rollup` counted one source repeating a value as several sources. The evidence is collapsed to the heaviest weight per `(source, value)` before the noisy-OR.
- b2 D19: `prefilter_parity` proved parity on an empty sample, and on a sample in which the gate flagged nothing. An empty sample raises `EmptyInput`, and zero gate positives are UNDERSAMPLED.
- b3 13: `verdict_tripwire` called a comparison over zero cases safe. A report with no case is INCONCLUSIVE and `safe` is False, so `assert_no_loosening` refuses it.

## Other changes

- Exceptions rebased: `witness_quorum.require_settled`, `provenance_origin.resolve(require=)`, `prefilter_parity.assert_superset`, `verdict_tripwire.assert_no_loosening` and `Counter.assert_at_most` raised ValueError or AssertionError and now raise an `Unsatisfied` subclass; `provenance_origin.Conflict` is an `InputError`. A bad input of any kind is an `InputError`: a lone string where a list belongs, a duplicate name, NaN, a record of the wrong type.
- Values are compared by canonical bytes, so `1`, `1.0` and `True` are three values (`evidence_rollup`, `provenance_origin`). A value with no canonical form (NaN, bytes) is an `InputError`.
- `engine_attestation` reads its lines one at a time, from a file or a generator, and never holds them. A served engine matches the wanted one exactly, or followed by one of `- @ : . _ [` (a date, tag or variant), so `engine-a` no longer matches `engine-ab`. An init record whose `plugins` is not a list is a finding (malformed record).
- `evidence_rollup` refuses a NaN `contest_above` and NaN bands (a NaN threshold would never contest), and matches `declared_keys` by value instead of splitting a lone string into characters.
- `witness_quorum.exit_code_witness` refuses a code that is not a whole number; NaN used to read as a failure.

## Not covered

- `witness_quorum.settle`: a witness naming another subject or reporting failure is DISPUTED even when a kind is missing; an unknown or unrecognised outcome with a kind missing is still UNWITNESSED.
- A weight of 0 is accepted (weights satisfy `0 <= w <= 1`, spec 2.2) and adds nothing, so a lone zero-weight source is INCONCLUSIVE.
- `engine_attestation` moves to llm-eval in folds Task 32; its vocabulary (`init` and `result` records) belongs to one runner.
