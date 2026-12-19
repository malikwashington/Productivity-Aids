# SQL Scope Guard (tenant)

Parse-tree checks that a read query **states its own scope, including whose rows it wants**. An
extended copy of `new stuff/sql-scope-guard/`: rules 1-3 are unchanged, and rule 4 (`tenant_key`) is
new. Companion to `Gates and Hooks/sql-and-write-gates/sql_guardrail.py`, which decides *what may be
queried* (statement type, schema allowlist, blocked functions, `MEASURE()`, `LIMIT`). This guard
decides whether the query *says what it wants*.

**Technology:** Python 3.9+, [sqlglot](https://pypi.org/project/sqlglot/)

## Why

A query can pass every allowlist check and still be wrong to run. `SELECT *` over a governed view
quietly widens an export every time someone adds an upstream column. A row list with no `WHERE`
returns the whole table. And a gate that merely demands "a `WHERE`" is satisfied by `WHERE 1=1`, so
the narrowing check and the always-true check only work as a pair.

In a shared-table tenant model, one more thing can go wrong. A query that is perfectly narrow can
still read **every tenant's rows**. Row-level security in the database is the real control (see
`../tenant-isolation/`). This guard is the second layer: it catches the query that would rely on
that control being right before the query reaches it. That matters for an LLM tool, for ad-hoc
SQL, and for any connection that runs as a role which bypasses RLS.

## Rules

| # | Rule | Rejects |
|---|---|---|
| 1 | No star in the select list | `SELECT *`, `SELECT t.*` |
| 2 | A row list needs a real narrowing `WHERE` | `SELECT a, b FROM v` with no predicate |
| 3 | No always-true predicate | `1=1`, `'a'='a'`, `TRUE`, `x = x`, `1 > 0`, `... OR 'a'='a'`, `ON 1=1` |
| 4 | **tenant_key**: every governed table reference is pinned to one tenant | see below |

Allowed through rule 1: `COUNT(*)` (`allowCountStar`, default true) and a star inside `EXISTS (...)`,
since neither selects columns.

Rule 2 applies only to a **row list**. A query is a *summary*, and exempt, when it has a `GROUP BY`
or when every select expression is an aggregate. A predicate counts as *narrowing* when it mentions a
column and is not always-true. It may sit in any `WHERE` or `HAVING` in the statement, including
inside a CTE. Rule 3 holds even with `requireNarrowingWhere` off.

### Rule 4: tenant_key

Config `governedTables` maps a table to its tenant column. A reference to that table passes only
when the reference's tenant column carries an `=` or `IN` predicate that is a **top-level AND
conjunct** of the `WHERE` of the `SELECT` that reads the table:

| Query | Result | Why |
|---|---|---|
| `... FROM sales.orders WHERE tenant_id = :t AND status = 'open'` | pass | bind parameter, top-level AND |
| `... WHERE tenant_id = current_setting('app.tenant_id')::int` | pass | session function |
| `... WHERE tenant_id IN (:a, :b)` | pass | every IN element is a bind |
| `... o JOIN sales.order_lines l ON l.tenant_id = o.tenant_id WHERE o.tenant_id = :t` | pass | the pin carries across a tenant-key equality |
| `... WHERE tenant_id = :t OR status = 'open'` | **fail** | inside an OR branch, so it pins nothing |
| `... o WHERE o.tenant_id = tenant_id` | **fail** | the column compared with itself |
| `... WHERE tenant_id = 'tenant-a'` | **fail** (unless `tenantValue: any`) | a literal is a hard-coded tenant |
| `... WHERE tenant_id IN (SELECT ...)` | **fail** (unless `any`) | the value set is not a bind or session value |
| `... WHERE NOT tenant_id = :t`, `tenant_id <> :t`, `>=` | **fail** | not equality |
| `... UNION ALL SELECT a FROM sales.order_lines WHERE b = 1` | **fail** | each branch is checked |
| `WITH x AS (SELECT ... FROM sales.orders) SELECT ... FROM x WHERE tenant_id = :t` | **fail** | the pin must be in the SELECT that reads the table |
| `COUNT(a) FROM sales.orders` | **fail** | summaries are not exempt from rule 4 |

The details:

- **Every SELECT** in the statement is checked: joins, CTE bodies, derived tables, `WHERE`
  subqueries and each `UNION` branch. Each *reference* counts separately, so a self-join needs both
  sides pinned.
- **Join `ON`.** An inner or comma join's `ON` conjuncts count like `WHERE`. A `LEFT JOIN`'s `ON`
  pins **only the joined table**, because the left side keeps all its rows whatever the `ON` says.
  A `RIGHT` or `FULL` join's `ON` pins nothing.
- **Propagation.** `a.tenant_id = b.tenant_id` (or `c.org_id = o.tenant_id`) as a counting conjunct
  carries a pin from one reference to the other. A correlated subquery inherits the outer query's
  pins, so `EXISTS (... WHERE l.tenant_id = o.tenant_id)` is enough when `o` is pinned.
- **Resolution.** A qualified column resolves by alias, or by table name when there is no alias. An
  unqualified tenant column resolves only when the SELECT has exactly one FROM/JOIN item, or exactly
  one governed table whose tenant column has that name. Anything ambiguous does not count, so the
  guard fails closed.
- **Table matching.** A config name matches a reference when either is a suffix of the other, so
  `sales.orders` also governs an unqualified `orders`. Ambiguity is treated as governed, again
  failing closed.
- **`tenantValue`** sets what the value may be:

  | Mode | Accepts |
  |---|---|
  | `bind_or_session` (default) | bind parameters, or calls to a `sessionFunctions` entry |
  | `bind` | `:name`, `?`, `%(name)s`, `%s`, `$1`, `@p` (whatever the dialect parses as a placeholder) |
  | `session` | `current_setting(...)`, `session_context(...)`, `sys_context(...)` or any name you list. A `CAST` or `::type` around the value is fine |
  | `any` | anything except a column, literals included. Use it only for trusted batch code |

  "Never take the tenant from a query parameter" sounds like it contradicts `bind`, but it does not.
  The bind is filled by your service from the authenticated identity, not by the caller. Choose
  `session` when the tenant is set once per connection (the pattern `../tenant-isolation/`
  generates).

## Usage

### Library

```python
from sql_scope_guard_tenant import check, ScopeError, load_config

cfg = load_config("sql-scope-guard-tenant.json")   # ConfigError if unusable
cfg.pop("sql_fields")                              # hook-only setting
try:
    scope = check(sql, **cfg)
except ScopeError as e:
    return str(e)          # safe to show the caller
print(scope.shape)         # "row list" or "summary"
print(scope.narrowing)     # the predicates that counted
print(scope.tenant_pins)   # ("sales.orders AS o: = bind", "sales.order_lines AS l: = a pinned tenant column")
```

`check(sql, governed_tables={"sales.orders": "tenant_id"}, tenant_value="bind")` works directly too.
An unknown keyword is a `TypeError`, never silently ignored, so a misspelt `governed_tables` cannot
switch rule 4 off.

### PreToolUse hook

Copy `sql-scope-guard-tenant.example.json` to `sql-scope-guard-tenant.json` beside the script (or
point env `SQL_SCOPE_GUARD_TENANT_CONFIG` at it). Then, in `settings.json` → `hooks.PreToolUse`,
set the matcher to your SQL tool names exactly:

```
python "$CLAUDE_PROJECT_DIR/.claude/hooks/kit/sql-scope-guard-tenant/sql_scope_guard_tenant.py"   (timeout 10)
```

A deny is a `permissionDecision` JSON on stdout with exit 0 and the reason prefixed
`[sql-scope-guard-tenant]`. The hook **fails closed** (exit 2) on any of: missing sqlglot, a
missing config, an invalid config (bad `tenantValue`, bad table name), an unreadable payload, or no
SQL. An unchecked statement never passes.

Run it alongside `sql_guardrail.py`. It replaces the original `sql_scope_guard.py` (it is a strict
superset), so do not run both.

### Command line

```bash
python sql_scope_guard_tenant.py --sql "SELECT a FROM sales.orders WHERE tenant_id = :t" \
                                 --governed sales.orders=tenant_id
python sql_scope_guard_tenant.py --file query.sql --config sql-scope-guard-tenant.json --dialect postgres
```

| Flag | Effect |
|---|---|
| `--config` | load a config file. The flags below override it |
| `--governed TABLE=COL` | add a governed table (repeatable) |
| `--tenant-value` | `bind` \| `session` \| `bind_or_session` \| `any` |
| `--dialect` | sqlglot read dialect (default `databricks`) |
| `--allow-select-star` | skip rule 1 |
| `--no-count-star` | reject `COUNT(*)` too |
| `--allow-row-list` | skip rule 2 |
| `--allow-always-true` | skip rule 3 |

There is no flag to skip rule 4. To turn it off, leave `governedTables` empty.

### Inputs

| Config key | Meaning |
|---|---|
| `governedTables` | `{"[catalog.][schema.]table": "tenant_column"}`, or a list of `{"table", "tenant_column"}`. `governed_tables` is accepted as an alias (not both) |
| `tenantValue` | see the table above |
| `sessionFunctions` | function names that count as a session value |
| `dialect`, `sqlFields`, `allowSelectStar`, `allowCountStar`, `requireNarrowingWhere`, `rejectAlwaysTrue` | as in the original |

## Output

CLI: `OK    row list; narrowing predicates: ...` plus one `tenant pin  <table> AS <alias>: <how>`
line per governed reference, or `FAIL  <reason>`. The reason names the table, the alias, the
column, and why the predicate did not count. Exit codes: 0 all rules pass, 1 a rule failed, 2 bad
input or config.

## Differences from the original `sql-scope-guard`

| | Original | This copy |
|---|---|---|
| Rules | 1-3 | 1-3 unchanged, plus 4 `tenant_key` |
| Entry | `sql_scope_guard.py` | `sql_scope_guard_tenant.py` (same `check` / `ScopeError` API) |
| Config file | `sql-scope-guard.json` | `sql-scope-guard-tenant.json`, or env `SQL_SCOPE_GUARD_TENANT_CONFIG` |
| Config validation | read as-is | `load_config` validates and fails closed on bad values (`ConfigError`) |
| `Scope` result | shape, narrowing, stars | adds `tenant_pins` |
| CLI | flags only | adds `--config`, `--governed`, `--tenant-value` |
| Deny prefix | `[sql-scope-guard]` | `[sql-scope-guard-tenant]` |

The original is untouched in `new stuff/sql-scope-guard/`.

## Notes

### Known limits

- Rule 2 accepts a narrowing predicate **anywhere** in the statement. In a `UNION` where only one
  branch is filtered, the statement passes rule 2. Rule 4 is per branch, so a governed table in the
  unfiltered branch still fails.
- Always-true detection is literal-level. It catches the shapes people actually write to defeat a
  `WHERE` check, not every tautology a solver could prove (`WHERE a > 0 OR a <= 0` passes).
- A predicate on a column with one distinct value narrows nothing in practice, but it cannot be told
  apart from a real filter without reading data. This guard never reads data.
- **Rule 4 is strict about placement.** A filter applied *outside* a derived table or CTE
  (`SELECT ... FROM (SELECT ... FROM orders) s WHERE s.tenant_id = :t`) is rejected even though
  the database would push it down. Put the predicate in the SELECT that reads the table.
- Rule 4 sees **table names, not views**. A view over a governed table has to be listed itself, or
  enforced inside the view (`../tenant-isolation/` generates such views).
- A bind value is trusted to be the caller's own tenant. The guard proves the query is *pinned*,
  not that it is pinned to the *right* tenant. That half is RLS plus `../access-policy-test/`.
- `USING (tenant_id)` and `NATURAL` joins do not count as a pin or as propagation. Write an explicit
  `ON`.
