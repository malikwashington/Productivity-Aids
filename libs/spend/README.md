# spend

Reserve a call's cost before it is made and settle it after, under one lock, so calls in flight cannot together overshoot a budget. Package `spend`; depends on `budgets`, `holder-lock` and `pricing`, found by name.

| Name | What it does |
|---|---|
| `memory.Bounds(rounds, calls, cost_usd, seconds)` | Limits for one task. `calls=None` is no cap. |
| `memory.Spend(bounds, clock=, run_id=, prior_calls=)` | Calls, dollars and seconds for one task's threads. `reserve(estimate, stop=, call_id=)` before a call, `settle(held, actual)` after, `charge(amount, call_id=)` for an unreserved call, `check()`, `summary()`. |
| `ledger.LedgerSpend(path, limit_usd, lock_timeout=)` | A dollar budget shared between processes through a JSONL ledger and the holder lock. `reserve(estimate, request_sha256=)` returns a reserve id, or raises `BudgetRefused`; `settle(reserve_id, row)` or `release(reserve_id)` after. |
| `ledger.budget_estimate(price, prompt_bytes=, max_tokens=, cache=)` | The amount to reserve: `pricing.cost.estimate_max`, an upper bound. An unpriced model raises `BudgetRefused`. |
| `ledger.ledger_committed`, `ledger_total`, `open_reserves`, `release_reserve`, `ledger_lock` | Read the ledger, list reserves a crashed process left open, and close one (preview unless `apply`). |

The call cap in `Spend` counts distinct call ids through `budgets.run_budget` (consolidation Ruling 5): a repeated `call_id`, here or in `prior_calls`, is one call; a reservation without a `call_id` always counts. A budget is opened only when `calls` is set, and `calls=0` refuses every reservation. `prior_calls=None` (earlier calls could not be read) raises `run_budget.UnreadableLedger`, an `Unsatisfied` (exit 1), left unconverted.

The ledger format is the one llm-client writes: canonical JSON lines, `kind: reserve` / `kind: release` lines, and call rows without `kind` that carry `reserve_id` when budgeted. `tests/test_ledger.py` pins it with bytes recorded from llm-client. `release` refuses a reserve already settled or released, and `settle` one already released (either would let a call settled at unknown cost count as free). A reserve whose `reserve_usd` cannot be read raises `run_budget.UnreadableLedger` rather than counting as 0. llm-client keeps its own copy of these functions until folds Task 23 switches it to this lib.

`memory._money` and `memory._usd` are the money helpers; llmkit's `agentloop` imports them with `Bounds` and `Spend`.

Copied files:

- `_kitpath.py` is a copy of `guardrails/registry/_kitpath.py` (drift group `kitpath`), the registry bootstrap that finds the dependencies by name.
- `tests/_libpath.py` is a copy of `libs/ground-rules/tests/_libpath.py` (drift group `libpath`), the registry bootstrap for the tests.
