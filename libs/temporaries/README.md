# temporaries

Things meant to expire: flags, waivers, suppressions, deferrals, plan items and scratch directories. Package `temporaries`; depends on `ground-rules`, found by name. A lib never prints or exits: bad input raises an `InputError`, and a requirement that failed raises an `Unsatisfied` (`deferral_markers.ParseTooThin` is one, with verdict INCONCLUSIVE).

| Submodule | What it does |
|---|---|
| `temporary_lifecycle` | `audit(defined, today=, configured=, retired=, tickets_closed=, warn_days=)` finds no owner, no or bad expiry, expired, expiring, a closed ticket with the thing still present, a retired key still set (fatal only when off) and an undefined key. `verdict(findings, checked=)`: a fatal finding is FAIL, `checked=0` is INCONCLUSIVE. |
| `suppression_hygiene` | `apply(findings, rules, today=)` filters findings through suppression rules and reports every rule with no reason or owner, expired, or that matched nothing. Rules are tracked by position, so a dead rule sharing a key with a live one is reported. Expiry and owner come from `temporary_lifecycle.audit`. |
| `exception_register` | `check(entries, subjects, ...)` compares a register of exceptions with what exists, both ways, requiring exactly one entry per subject. `assert_register` raises `Unsatisfied`. |
| `deferral_markers` | `parse_register(rows, floor=)`, `find_markers`, `dangling`, `unreferenced` and `verdict(markers, register)`: a marker must cite an open row, and every open row must be cited. |
| `plan_status` | `check(files, resolves=, today=)` reads `status:` / `**Status:**` and `date:` from each plan file's header and fails an unreadable status, a future date, a deferral that can never retire, and one whose closure condition now holds. `today` is a `datetime.date`; no files is `EmptyInput`. |
| `owner_sweep` | `plan(candidates, max_age_seconds=, is_alive=)` and `apply(plan, remove=)` sweep by owner liveness, not age, and return leaks as a failure. A sweep that looked at nothing is INCONCLUSIVE, never ok. |

Each judgement carries a `.verdict` (or a `verdict()` function), and nothing judged over an empty population is PASS. `temporary_lifecycle`, `exception_register`, `plan_status` and `owner_sweep` declare `VERDICT_OF` for the kinds or reasons they export.

Behaviour changes from the flat modules:

- `plan_status.check` and `assert_plan_current` take `today` as a `datetime.date`, and a file's `date:` must be a real date (`2026-02-30` is a missing-date finding).
- `assert_register`, `assert_plan_current` and `owner_sweep.require_clean` raise `Unsatisfied` (exit 1), not `ValueError`.
- `exception_register.Report.ok`, `suppression_hygiene.Result.ok` and `owner_sweep.Outcome.ok` are False when nothing was examined.
- `owner_sweep.plan` refuses a non-finite window or age and a repeated directory name; before, a NaN age made a directory removable.

Copied files:

- `_kitpath.py` is a copy of `guardrails/registry/_kitpath.py` (drift group `kitpath`), the registry bootstrap that finds `ground-rules` by name.
- `tests/_libpath.py` is a copy of `libs/ground-rules/tests/_libpath.py` (drift group `libpath`), the registry bootstrap for the tests.
