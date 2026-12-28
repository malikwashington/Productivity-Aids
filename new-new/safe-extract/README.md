# Safe Extract

Make a query result fit to share, with a manifest that shows what was done to it. If it can't be made fit, refuse and write nothing.

**Technology:** Python 3.9+ (standard library only; DB-API, `sqlite3` as the reference adapter). Needs the `column-actions`, `data-classes` and `column-classify` modules, found by name through `_kitpath`.

## Why

Answers *"can this file leave the governed environment, and can I show exactly what was done to it?"*

An extract is the point where data stops being protected by the platform. Once it is a CSV in an inbox,
no row policy or column mask applies any more. So every rule is checked **before** anything is
written, and one failure means no file and no manifest. A half-safe extract is never left behind.

| Rule | Behaviour |
|---|---|
| trim | NFC, strip control and zero-width characters, collapse whitespace (counted) |
| allowlist | each column must be listed by a report-registry reports.json entry (`--registry --report`) or by config `allowed_columns`. Any other column fails unless its action is `drop`. A `blocked` or non-runnable report fails |
| classified | a column classified sensitive (column-classify's `column_classes.csv`, plus config `classified`) gets its classes' `release` rule from the client policy (`--policy`), or the override column-classify recorded for it. A class with no `release` rule fails |
| row cap | more than `max_rows` rows fails |
| group size | aggregate columns from a group smaller than `min_group_size.k` are blanked, or the run fails when `action` is `fail` |
| small cell | a count below `k` is written as `<k`, and complementary suppression is applied (below) |

### Complementary suppression

Hiding `3` is pointless if the row shows `40`, `50` and a total of `93`: `93 − 40 − 50 = 3`. So every
**total relationship** must hide either zero cells or at least two. When exactly one is hidden, the
smallest visible non-zero detail is hidden as well. If there is no detail left to hide, the total is
hidden. This repeats until stable, because a cell hidden in one relationship can expose another.

Two shapes of relationship are supported, and they can be combined:

- `group_totals` are total **rows**: rows that share `group_by` values, plus one row whose `label_column`
  equals `total_label`. Give two specs, one per dimension, for a two-way table with margins, as the
  example config does.
- `row_totals` is a total **column** (`total_column`) that sums `parts` in the same row.

## Usage

```bash
export SAFE_EXTRACT_KEY=...     # only needed for hmac / preserve actions; missing -> exit 2

python safe_extract.py --config safe-extract.json --policy client-policy.json --input result.csv \
                       --query query.sql --out share.csv --source-env prod --target-env partner
python safe_extract.py --config safe-extract.json --policy client-policy.json --db data.sqlite \
                       --query query.sql --out share.csv --registry reports.json --report RPT-001 \
                       --classes column_classes.csv --source-env prod --target-env partner
```

### Inputs

| Flag | Meaning |
|---|---|
| `--config` | copy `safe-extract.example.json` |
| `--policy` | the client policy (see `libs/data-classes`). A classified column gets its classes' `release` rule; the strictest class wins; an unknown class exits 2 |
| `--input` | a CSV result (UTF-8, BOM tolerated); or `--db` + `--query` to run it (`--driver`, default `sqlite3`, imported lazily) |
| `--query` | the SQL behind the extract. Its sha256 goes into the manifest |
| `--registry`, `--report` | report-registry reports.json and report id. The report's `columns[].name` are the allowlist |
| `--classes` | column-classify's `column_classes.csv`, written under `--policy` (another policy's file exits 2 naming both hashes). Matched on column name; config `classes_object` limits it to one object (no row for that object exits 2). Without `classes_object`, a column name under several objects must resolve to the same action and label, or the run exits 2 naming them |
| `--out`, `--manifest` | the shareable CSV; manifest defaults to `<out>.manifest.json` |
| `--by` | who is producing it (default: the OS user) |
| `--source-env`, `--target-env` | required. Recorded as the manifest's `flow`, which segregation-check compares with a declared flow |

A token's label is the column's first class, config `classified` before the column_classes.csv
classes (as before the move, so existing tokens are unchanged), or the column name.

Actions are column-actions' action objects: `keep`, `drop`, `null`, `redact`, `hmac` (typed token
`PERSON_IDENTIFIER_3f9a…`), `preserve` (format-preserving; `keep_last`), `mask` (`keep_last`:
`****0101`; `keep_domain`), and `generalize` (`how`: year, month, zip3, prefix, bucket; `n`).
safe-extract refuses `fake` and `date_shift` (exit 2, naming the column, the class and the tool).

A classified column's action is the policy's. A column nothing classified gets the policy's optional
`unclassified` release rule (keep without one). Config `column_actions` gives an action to a column
nothing classified, for example `{"action": "mask", "keep_last": 4}` or `"drop"`; where the policy
also sets an `unclassified` rule the stricter of the two applies, and two different actions of the
same strictness exit 2. A `column_actions`
entry for a classified column exits 2: record an override in column-classify instead. The old string
forms (`mask:4`, `generalize:year`) exit 2 with the action object to write.

## Output

- `share.csv`, written atomically and only on a full pass.
- `share.csv.manifest.json`, written by column-actions' manifest writer (a segregation-check
  redaction manifest):
  - `kind: redaction-manifest`, `destination: release`, the policy version and hash, `created_at`, `who`;
  - `inputs` (the input CSV and its sha256, or the query and its sha256), `outputs` (the extract and its sha256), `flow`;
  - `query_sha256`, `config_sha256`, `classes_sha256`;
  - the allowlist source, plus the registry sha256 and report status;
  - `row_count`, `columns`, `classes`, `actions` and `sources` (`class:<name>`, `override:<by>`,
    `config:column_actions` or `unclassified`) per column;
  - the rule settings and counts (cells trimmed, primary and complementary suppressions, group-size
    blanks), masked cells per column, dropped columns, and the key fingerprint, never the key.
- stdout: one `FAIL` line per failed rule, or a single `PASS` summary.

Exit codes: 0 written, 1 a rule failed (nothing written), 2 bad input or config, a missing key, a
classification made under another policy, an unknown class, or an action safe-extract cannot apply.

## Notes

- Complementary suppression is the standard single-pass heuristic for additive tables. It stops
  recovery **by subtraction**. It does not stop an attacker who knows that two hidden cells sum to X
  from bounding each one, and it does not account for other releases of overlapping tables. When the
  same population is published several ways, review the set together.
- `suppress_zero` defaults to false, because a zero usually isn't disclosive. Turn it on when a zero
  reveals something, for example "nobody in this group has the condition".
- Group size is judged on the raw count, before suppression. The size column is usually also a count
  column, so it is suppressed as well.
- The trim pass changes values, so the input sha256 will not equal a hash of the output even with no
  masking. That is expected.
- `generalize` year/month finds the date anywhere in the value (`born 2024-03-01` → `2024`); a value
  with no date becomes empty.
- `--input` and `--db` are the trust boundary. This tool vets what it is given; it does not prove the
  query was the approved one. Pair `query_sha256` with `../../new stuff/report-pin/`, or a
  report_contract `resolve` (in report-registry), to show that.

## Copied files

`_kitpath.py` is a copy of `guardrails/registry/_kitpath.py` (drift group `kitpath`), the registry
bootstrap that finds `column-actions`, `data-classes` and `column-classify` by name.
