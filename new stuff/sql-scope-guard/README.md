# SQL Scope Guard

Parse-tree checks that a read query **states its own scope**. Companion to
`Gates and Hooks/sql-and-write-gates/sql_guardrail.py`: that gate decides *what may be queried*
(statement type, schema allowlist, blocked functions, `MEASURE()`, `LIMIT`); this one decides
whether the query *says what it wants*.

**Technology:** Python 3.9+, [sqlglot](https://pypi.org/project/sqlglot/)

## Why

A query can pass every allowlist check and still be wrong to run. `SELECT *` over a governed view
quietly widens an export every time someone adds an upstream column. A row list with no `WHERE`
returns the whole table. And a gate that merely demands "a `WHERE`" is satisfied by `WHERE 1=1` —
so the narrowing check and the always-true check only work as a pair.

## Rules

| # | Rule | Rejects |
|---|---|---|
| 1 | No star in the select list | `SELECT *`, `SELECT t.*` |
| 2 | A row list needs a real narrowing `WHERE` | `SELECT a, b FROM v` with no predicate |
| 3 | No always-true predicate | `1=1`, `'a'='a'`, `TRUE`, `x = x`, `1 > 0`, `... OR 'a'='a'`, `ON 1=1` |

Allowed through rule 1: `COUNT(*)` (`allowCountStar`, default true) and a star inside `EXISTS (...)`,
since neither selects columns.

Rule 2 applies only to a **row list**. A query is a *summary* — and exempt — when it has a `GROUP BY`
or when every select expression is an aggregate. A predicate counts as *narrowing* when it mentions a
column and is not always-true; it may sit in any `WHERE` or `HAVING` in the statement, including
inside a CTE. Rule 3 holds even with `requireNarrowingWhere` off.

## Usage

### Library

```python
from sql_scope_guard import check, ScopeError

try:
    scope = check(sql, dialect="databricks")
except ScopeError as e:
    return str(e)          # safe to show the caller
print(scope.shape)         # "row list" or "summary"
print(scope.narrowing)     # the predicates that counted
```

### PreToolUse hook

Copy `sql-scope-guard.example.json` to `sql-scope-guard.json` beside the script, then in
`settings.json` → `hooks.PreToolUse`, with the matcher set to your SQL tool names exactly:

```
python "$CLAUDE_PROJECT_DIR/.claude/hooks/kit/sql-scope-guard/sql_scope_guard.py"   (timeout 10)
```

Deny is a `permissionDecision` JSON on stdout with exit 0. Missing sqlglot, missing config or an
unreadable payload **fails closed** (exit 2) — an unchecked statement never passes.

Run it alongside `sql_guardrail.py`, not instead of it: order does not matter, as each denies on its
own grounds.

### Command line

```bash
python sql_scope_guard.py --sql "SELECT a, b FROM c.s.v WHERE id = '123'"
python sql_scope_guard.py --file query.sql --dialect redshift
```

Exit 0 when every rule passes, 1 on a failed rule, 2 on bad input.

| Flag | Effect |
|---|---|
| `--dialect` | sqlglot read dialect (default `databricks`) |
| `--allow-select-star` | skip rule 1 |
| `--no-count-star` | reject `COUNT(*)` too |
| `--allow-row-list` | skip rule 2 |
| `--allow-always-true` | skip rule 3 |

## Known limits

- Rule 2 accepts a narrowing predicate **anywhere** in the statement. In a `UNION` where only one
  branch is filtered, the statement passes. Tightening this to per-branch would reject legitimate
  "one filtered branch plus a small reference branch" queries, so it is deliberately loose.
- Always-true detection is literal-level: it catches the shapes people actually write to defeat a
  `WHERE` check, not every tautology a solver could prove (`WHERE a > 0 OR a <= 0` passes).
- A predicate on a column with one distinct value narrows nothing in practice, but is indistinguishable
  from a real filter without reading data. This guard never reads data.
