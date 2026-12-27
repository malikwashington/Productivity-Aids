# SQL Lint

A standard-library SQL linter for the mistakes that pass review, run without error, and return the wrong rows.

**Technology:** Python 3.9+ (standard library only)

## Why

Answers *"does this SQL contain one of the bugs that look fine, run fine, and are wrong?"*

None of these is a syntax error, so no engine will stop you. `NOT IN (SELECT ...)` returns nothing
the day the subquery yields a NULL. `BETWEEN` on a timestamp counts midnight in two windows. A
`TRUNCATE` inside a Redshift transaction commits on the spot. `SELECT *` in a view changes shape
when someone adds a column. A query on a multi-tenant table without the tenant predicate is a data
segregation incident. A rule is cheap; finding it in production is not. Locked-down environments
rarely allow a third-party linter, so this one is a single file you can read end to end.

The tokenizer knows string literals (`'it''s'`, `$$...$$`, and backslash escapes in the databricks
pack), quoted identifiers (`"x"`, `` `x` ``), and `--` / `/* */` comments, so a keyword in a string
or comment never fires a rule.

| Rule | Catches |
|---|---|
| `delete-without-where` / `update-without-where` | a statement that touches every row |
| `not-in-subquery` | `NOT IN (SELECT ...)`: empty result when the subquery has a NULL; use `NOT EXISTS` |
| `comma-join` | `FROM a, b WHERE ...`: the join condition lives in WHERE and is easy to lose |
| `implicit-cross-join` | `FROM a, b` with no WHERE, or `JOIN` with no `ON`/`USING` |
| `select-star-in-view` | `SELECT *` / `t.*` in `CREATE VIEW` (`COUNT(*)` and `EXISTS (SELECT *)` are fine) |
| `between-timestamp` | `BETWEEN` on a column ending `_ts` / `_at` (configurable): use `>= start AND < end` |
| `hardcoded-env` | identifiers or literals with an environment segment (`sales_prod`, `bucket-dev`) |
| `missing-tenant-predicate` | a table listed in `governed_tables` read, updated or deleted with no tenant column in WHERE/ON |
| `order-by-without-limit` | `ORDER BY` in a view or subquery without LIMIT/TOP/FETCH (window `ORDER BY` is fine) |
| `eq-null` | `= NULL`, `<> NULL` (assignments in `SET` are fine) |

Vendor packs (`--pack`):

| Pack | Rules |
|---|---|
| `redshift/` | `truncate-in-transaction` (TRUNCATE commits implicitly), `is-distinct-from` (unsupported) |
| `snowflake/` | `ddl-in-transaction` (DDL commits implicitly), `create-or-replace-table`, `copy-on-error-continue` |
| `databricks/` | `insert-overwrite-all`, `vacuum-short-retention`, `transaction-statement`, `missing-by-source-arm` (opt-in), `merge-authority-without-by-source`, `overwrite-without-column-list`; backslash string escapes |
| `postgres/` | `create-index-blocking` (no CONCURRENTLY), `alter-column-type` (table rewrite) |

## Usage

```bash
python sql_lint.py sql/                                  # every *.sql below sql/
python sql_lint.py load.sql --pack redshift --format json
python sql_lint.py sql/ --config sql-lint.json           # governed tables, suffixes, packs
python sql_lint.py --list-rules --pack snowflake
```

Suppress a finding on the same or the next line, with a reason that a reviewer can judge:

```sql
-- sql-lint: disable=delete-without-where reason="scratch table rebuilt each run"
DELETE FROM scratch.work_items;
```

A suppression without `reason="..."`, or naming an unknown rule, is itself a finding
(`bad-suppression`) and suppresses nothing.

### Inputs

| Flag | Meaning |
|---|---|
| paths | `.sql` files, or folders searched recursively |
| `--config` | JSON, copy `sql-lint.example.json`: `disable`, `packs`, `timestamp_suffixes`, `env_markers`, `governed_tables`, `tenant_column`, `backslash_escapes`, `enable`. Unknown keys are an error. |
| `--pack` | `redshift` \| `snowflake` \| `databricks` \| `postgres`, repeatable |
| `--enable` | turn on a rule its pack ships off by default (`missing-by-source-arm`), repeatable; also config key `enable`; an unknown or non-opt-in id exits 2 |
| `--format` | `text` (default) or `json` |

## Output

Text: one line per finding, `path:line rule message`, then a summary line on stderr. JSON:
`{"files", "findings": [{"path", "line", "rule", "message"}], "suppressed", "packs"}`.

Exit codes: 0 clean, 1 findings, 2 bad input or config. In CI, run it on every changed `.sql` file.

## Notes

- It is a token-level linter, not a parser: rules look at keyword shapes inside each statement and
  each parenthesised block. Templated SQL (`{{ }}`, `${}`) is tokenized as-is and usually lints fine;
  render it first if a rule misfires.
- `missing-tenant-predicate` is statement-level: the tenant column must appear somewhere in a
  WHERE/ON/HAVING/QUALIFY predicate of the statement. It proves the predicate exists, not that it is
  correct; pair it with row-level security, not instead of it. Governed names match on their trailing
  parts (`sales.orders` matches `db.sales.orders`, not `orders` alone).
- `comma-join` versus `implicit-cross-join` depends only on whether the block has a WHERE; a WHERE
  that never relates the two tables is still a cross join.
- `hardcoded-env` matches marker segments delimited by `_ . - / :` or digits, so `product` and
  `developer` are fine while `sales_prod` and `bucket-dev` are not. Comments are never checked.
- BEGIN/COMMIT tracking (redshift, snowflake) follows statement order within one file.
- Add a rule: write `fn(ctx, stmt)` yielding `(rule_id, token, message)` in a pack's `rules.py`
  (`RULES`), or `fn(ctx, statements)` in `FILE_RULES` for rules that need state across statements.
