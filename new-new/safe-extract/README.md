# Safe Extract

Make a query result fit to share, with a manifest that shows what was done to it. If it can't be made fit, refuse and write nothing.

**Technology:** Python 3.9+ (standard library only; DB-API, `sqlite3` as the reference adapter)

## Why

Answers *"can this file leave the governed environment, and can I show exactly what was done to it?"*

An extract is the point where data stops being protected by the platform. Once it is a CSV in an inbox,
no row policy or column mask applies any more. So every rule is checked **before** anything is
written, and one failure means no file and no manifest. A half-safe extract is never left behind.

| Rule | Behaviour |
|---|---|
| trim | NFC, strip control and zero-width characters, collapse whitespace (counted) |
| allowlist | each column must be listed by a report-registry reports.json entry (`--registry --report`) or by config `allowed_columns`. Any other column fails unless its action is `drop`. A `blocked` or non-runnable report fails |
| classified | a column classified sensitive (column-classify's `column_classes.csv` and/or config `classified`) must have an action, otherwise it fails |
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

python safe_extract.py --config safe-extract.json --input result.csv --query query.sql --out share.csv
python safe_extract.py --config safe-extract.json --db data.sqlite --query query.sql --out share.csv \
                       --registry reports.json --report RPT-001 --classes column_classes.csv
```

### Inputs

| Flag | Meaning |
|---|---|
| `--config` | copy `safe-extract.example.json` |
| `--input` | a CSV result (UTF-8, BOM tolerated); or `--db` + `--query` to run it (`--driver`, default `sqlite3`, imported lazily) |
| `--query` | the SQL behind the extract. Its sha256 goes into the manifest |
| `--registry`, `--report` | report-registry reports.json and report id. The report's `columns[].name` are the allowlist |
| `--classes` | column-classify output. Matched on column name; config `classes_object` limits it to one object |
| `--out`, `--manifest` | the shareable CSV; manifest defaults to `<out>.manifest.json` |
| `--by` | who is producing it (default: the OS user) |

Column actions: `drop`, `null`, `hmac` (typed token `PERSON_IDENTIFIER_3f9a…`), `preserve[:N]`
(format-preserving, keeps the last N), `mask[:N]` (`****0101`), and
`generalize:year|month|zip3|prefix:N`.

## Output

- `share.csv`, written atomically and only on a full pass.
- `share.csv.manifest.json`:
  - `when`, `who`;
  - `query_sha256`, `input_sha256`, `config_sha256`, `classes_sha256`;
  - the allowlist source, plus the registry sha256 and report status;
  - `row_count`, `file_sha256`, `columns`, `classes`, `actions`;
  - the rule settings and counts (cells trimmed, primary and complementary suppressions, group-size
    blanks, masked cells per column, dropped columns), and the key fingerprint, never the key.
- stdout: one `FAIL` line per failed rule, or a single `PASS` summary.

Exit codes: 0 written, 1 a rule failed (nothing written), 2 bad input or config, or a missing key.

## Notes

- Complementary suppression is the standard single-pass heuristic for additive tables. It stops
  recovery **by subtraction**. It does not stop an attacker who knows that two hidden cells sum to X
  from bounding each one, and it does not account for other releases of overlapping tables. When the
  same population is published several ways, review the set together.
- `suppress_zero` defaults to false, because a zero usually isn't disclosive. Turn it on when a zero
  reveals something, for example "nobody in this group has the condition".
- Group size is judged on the raw count, before suppression. The size column is usually also a count
  column, so it is suppressed as well.
- The trim pass changes values, so `input_sha256` will not equal a hash of the output even with no
  masking. That is expected.
- `--input` and `--db` are the trust boundary. This tool vets what it is given; it does not prove the
  query was the approved one. Pair `query_sha256` with `../../new stuff/report-pin/`, or a
  report_contract `resolve` (in report-registry), to show that.
