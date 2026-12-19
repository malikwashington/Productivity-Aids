# Query Profile

Group query history by shape, then rank the shapes by time, bytes scanned, count or estimated cost.

**Technology:** Python 3.9+ (standard library only); vendor `extract.sql` for Redshift, Snowflake,
Databricks and PostgreSQL; the `aws` CLI for Athena

## Why

Answers *"which few query shapes are eating the warehouse, and what do they cost?"*

A raw query history is tens of thousands of rows that differ only in a literal. Once each query is
fingerprinted, the same dashboard tile run 9,000 times becomes one row, and it is usually clear that three
or four shapes account for most of the time or spend. That turns "the warehouse is slow and expensive"
into a short, defensible list of what to fix first, which matters in week one of an engagement.

Fingerprinting is done by a small tokenizer that understands string literals and comments:
- `'...'` (including `''` escapes), numbers and `$1` binds become `?`;
- `--` and `/* */` comments are dropped, but a `'--'` inside a string is not treated as a comment;
- quoted identifiers are kept as written, and everything else is lower-cased;
- whitespace is collapsed;
- `IN (?, ?, ?)` becomes `in ( ?+ )`, and multi-row `VALUES` becomes its first row plus `, ...`.

## Usage

```bash
# 1. export history with the vendor extract (review it, run it with your approved client, save as CSV)
#    redshift/extract.sql  snowflake/extract.sql  databricks/extract.sql  postgres/extract.sql
#    aws/athena_extract.py --work-group primary --out history.csv --apply

# 2. profile it
python query_profile.py profile --in history.csv --cost-per-tb 5 --top 20 --out query_profile.md
python query_profile.py profile --in history.csv --cost-per-hour 4 --rank cost --json profile.json

# 3. fail a scheduled check when estimated spend crosses a budget
python query_profile.py profile --in history.csv --cost-per-tb 5 --max-cost 250

# what shape does this query have?
python query_profile.py fingerprint "select * from t where id in (1,2,3)"
```

Try it: `python query_profile.py profile --in example/query_history.csv --cost-per-tb 5`.

### Inputs

| Flag / key | Meaning |
|---|---|
| `--in` | CSV, JSON array, `{"rows": [...]}`, Athena `{"QueryExecutions": [...]}`, or JSONL. Repeatable. |
| fields | `query_text`, `duration_ms`, `bytes_scanned`, `user`, `role`, `started_at`, optional `calls`. Common vendor names are recognised as aliases (`total_elapsed_time`, `statement_text`, `read_bytes`, `total_exec_time`, ...). `config.columns` overrides them. |
| `--config` | copy `query-profile.example.json`: `columns`, `duration_unit` (`ms`, `us` or `s`), `rank`, `top`, `cost_per_tb` / `cost_per_hour`, `exclude` (regexes for noise such as `show`/`describe`) |
| `--rank` | `time` (default), `bytes`, `count` or `cost` |
| `--cost-per-tb` / `--cost-per-hour` | cost basis: scan-priced engines use $/TB, compute-priced engines use $/hour of duration |
| `--max-cost` | exit 1 if the estimated total exceeds it |

## Output

A Markdown report on stdout (or `--out`) with the totals, the cost basis, and a top-N table: id, count,
total seconds, % of all time, p50 and p95 ms per execution, bytes, estimated $, and the fingerprint.
`--json` writes every fingerprint with its full stats (users, roles, first and last seen, a sample of the
original text, max). The output is deterministic, so the same input gives the same bytes.

Exit codes: 0 ok, 1 over `--max-cost`, 2 bad input.

## Notes

- **The cost is an estimate.** $/TB is exact only for engines that bill per byte scanned. For engines that
  bill warehouse uptime, $/hour of query duration allocates spend by usage. Idle time and concurrency are
  not counted. Say this when you show the number.
- Aggregated sources (pg_stat_statements) supply `calls` and total time per row. Percentiles are then
  weighted nearest-rank over per-row means, not true per-execution percentiles.
- Fingerprinting is lexical, not a parser. `a = 1` and `1 = a` are two shapes, and so are a negative and a
  positive literal (`- ?` and `?`).
- The query text in a history export can itself contain sensitive literals. The Markdown report shows only
  fingerprints, where literals are already `?`. The `--json` `sample` field holds the first 300 characters
  of the original text, so treat that file like the export.
- **Not executed:** the four `extract.sql` files and the live path of `aws/athena_extract.py` have not
  been run against a real engine. They are written from the documented system views and CLI. The tests
  cover the Athena JSON-to-rows conversion with a fixture. Column names in system views change between
  versions, so check them on first use.
