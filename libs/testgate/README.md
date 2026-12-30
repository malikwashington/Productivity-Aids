# testgate

Judge a test run by what ran, and prove a check can fail. Package `testgate`; depends on `ground-rules`, found by name. A lib never prints or exits: bad input raises an `InputError`, and a requirement that failed raises an `Unsatisfied`. Zero tests run is never a pass.

| Submodule | What it does |
|---|---|
| `report_gate` | The one judge. `Gate(minimum=, allow_skipped=, allow_skip_ratio=, require_declared_skips=).judge(Counts)` returns a `Verdict(ok, reasons, state)` with every reason at once; `.verdict` is one of the four verdicts. `parse_summary(text)` reads a pytest-style summary line into `Counts`. |
| `junit` | A parser into `Counts`, then the gate. `read_reports(root)` collects the XML under one explicit root; `counts_of(report_texts)` totals every `<testcase>` once (a testcase nested in a testcase is an `InputError`); `audit(report_texts, gate=Gate(), declared_totals="reconcile", ignore_root_errors=False)` returns a `Result`; `require_pass` raises. |
| `suite_floor` | `check(observed, floors)` finds a group that shrank, vanished or has no floor; `propose_floors` reports a raise and never a lowering; `assert_floor` raises. |
| `check_executed` | `audit(runs, required=, commit=)` requires each named check's latest run on that commit to have completed with success; `assert_executed` raises. |
| `gate_harness` | `run_cases`, `sweep_garbage` and `prove_suite_can_fail` drive a gate through an injected `invoke`, with the gate's own path overridable. |
| `refusal_registry` | One way to make any fake refuse the next N matching calls, on one shared clock, and `assert_consumed` failing at teardown for a refusal never used. |
| `blind_scanner` | `assert_absent(hits, canary_hits)` raises `Blind` unless the planted canary was found, and `Present` if the forbidden content was. |

## Verdicts

- `Gate.judge`: any failure or error is FAIL; nothing collected or run, or fewer than `minimum`, is INCONCLUSIVE; tests that neither ran nor were skipped are INCONCLUSIVE; a skip that does not fit every budget given (`allow_skipped` count, `allow_skip_ratio`; with neither, no skip) is FAIL, and so are fewer skips than `require_declared_skips` declared. `state` names the leading reason, in that order of precedence: failed, nothing-ran, unaccounted, over-skip-budget, skips-changed.
- `junit.Result.status` maps through `junit.VERDICT_OF`: `pass` P, `fail` F, `nothing-ran` I, `over-skip-budget` F, `contradictory` U (and `unaccounted` I, `skips-changed` F, which a custom `Gate` can reach).
- `suite_floor.Report.verdict` is the worst finding: shrunk and missing are FAIL, unpinned and empty are INCONCLUSIVE. No floors at all is the `empty` finding.
- `check_executed.Report.verdict`: never-ran and not-completed are INCONCLUSIVE, wrong-commit and not-successful are FAIL.
- `gate_harness.Report.verdict` comes from its counts: any failure FAIL, no case run INCONCLUSIVE.
- `Blind` is `Unsatisfied` with verdict INCONCLUSIVE and `Present` with FAIL; `UnconsumedRefusals` is FAIL.

## Callers of the old names

`junit_gate.audit(t, min_executed=m, allow_skip_ratio=r)` is `junit.audit(t, gate=Gate(minimum=m, allow_skip_ratio=r))`. `test_report_gate` is `report_gate`.

## Defects fixed in the move

- b2 D6: a suite nested in another was counted twice, because every suite's own attributes were summed, and a `<skipped/>` on a case was ignored when the suite declared no `skipped`. Cases are counted: every `<testcase>` once, with an `<error>`, `<failure>` or `<skipped/>` child deciding its outcome, in that order. Every suite, and the root `testsuites`, is reconciled against all the cases beneath it, nested suites included; a declared total the cases do not match is `contradictory` (`counts_of` raises `Contradictory`, an `InputError`). `declared_totals="worst"` on `counts_of` and `audit` opts out of the status without ever lowering a failure: failures, errors and skips become the larger of the declared and the counted, and declared tests beyond the cases count as skipped, so they fall under the skip budget. There is no ignore mode. `ignore_root_errors=True` is the gotestsum setting: gotestsum counts stray stderr lines (cgo or linker warnings) as root errors with no testcase behind them, so it leaves only the root `testsuites@errors` attribute out of the check; root failures and every suite's totals stay reconciled. An `inf`, `nan` or overflowing total is `NonFinite`, not an `OverflowError`.
- b2 D28: a bad count, a non-text report or a non-mapping raised `TypeError`, `AttributeError` or `OverflowError`; they are `InputError`. `Blind`, `Present`, `UnconsumedRefusals` and `suite_floor.assert_floor`'s error are `Unsatisfied`; `require_pass`, `assert_executed` and `prove_suite_can_fail` raise `Unsatisfied` too.
- b3 13: `suite_floor.check({}, {})` was clean. No floors is now the `empty` finding (INCONCLUSIVE).
- S1: a report that declares a DOCTYPE or an ENTITY is refused, by the parser itself, so the text `<!DOCTYPE html>` inside a CDATA `system-out` is only text.
- Ruling 3: `check_executed.Run` gains `started_at`; the latest run of a check on the commit decides, so a later failure outranks an earlier success and an in-progress rerun gives `not-completed`. Runs that began together must all succeed. `audit(..., now=)` refuses a run that starts after `now`.
- Also: a floor of 0 is refused (a group pinned at zero holds nothing), and `blind_scanner` refuses a lone string where a list of hits is required (it would have iterated into characters and read as a canary found).

## Streaming

`junit.read_reports` reads each report whole, as the old reader did: the XML is parsed from text either way. Nothing in testgate hashes a file.

## Copied files

`_kitpath.py` and `tests/_libpath.py` are copies of the registry's bootstrap files, kept identical by the drift groups `kitpath` and `libpath` in `kit/system_tests_runner/golden-drift.json`. They are how this lib finds `ground-rules` by name, from the package and from its tests, without a path literal.
