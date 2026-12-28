# budgets

Limits on time and quantity, where an outer bound must exceed what it contains. Package `budgets`; depends on `ground-rules`, found by name. A lib never prints or exits: bad input raises an `InputError`, and a requirement that failed raises an `Unsatisfied` subclass (`ReadDeadlineExceeded`, `OverCapacity`, `NotNested`, `UnreadableLedger`).

| Submodule | What it does |
|---|---|
| `sub_deadline` | `Deadline(seconds, clock=)`: `budget`/`child` give a sub-step a strictly smaller budget, or None meaning do not start it. `capped(want, server_cap=)`. |
| `nested_budget` | `audit(budget, margin_seconds=)` finds every level whose bound does not bind: unbounded, overrun, per-child budget, no margin (an equal pair is a finding). `assert_nested` raises `NotNested`. |
| `deadline_read` | `read_within(read, deadline=, now=)` reads a stream under a total deadline and keeps an answer that finished late. |
| `headroom` | `measure(used, ceiling, bands=, previous_used=)` gives a banded reading with projected exhaustion; `.verdict` is FAIL only past the ceiling. |
| `threshold_margin` | `load(table, min_margin=0.0)` refuses an empty table, a non-finite value or margin, a margin not above `min_margin`, and a margin as large as its value. `evaluate` refuses a non-finite observation. |
| `capacity_preflight` | `preflight`, `ensure` and `verdict` check summed demands against declared pool limits. No demands is INCONCLUSIVE in `verdict`. |
| `run_budget` | `open_budget(run_id, limit, prior=)` and `charge(state, effect_id)`: a side-effect cap counted by effect identity, latching on breach. An empty run id, a limit below 1, an empty effect id and a lone-string `prior` raise. |
| `usage_meter` | `Meter(counters)` totals metered usage once per provider record id and counts duplicates and unattributed records. |

Each judgement submodule declares `VERDICT_OF` (`headroom`, `nested_budget`, `threshold_margin`) and `run_budget` declares `PERMISSIVE`; `usage_meter` opts out with `STATES = ()` because `UNATTRIBUTED` is an owner key.

`capacity_preflight.ensure` still returns None for no demands, as it did before. The empty case is judged by `capacity_preflight.verdict`.

Copied files:

- `_kitpath.py` is a copy of `guardrails/registry/_kitpath.py` (drift group `kitpath`), the registry bootstrap that finds `ground-rules` by name.
- `tests/_libpath.py` is a copy of `libs/ground-rules/tests/_libpath.py` (drift group `libpath`), the registry bootstrap for the tests.
