# Sanitize

Rule-driven cleansing and normalisation of CSV extracts, with a quarantine, flags, and an audit you
can hand to someone. The same rule set also generates warehouse SQL.

**Technology:** Python 3.9+ (standard library only). The `sql/` dialects are text generators for
PostgreSQL 13+, Snowflake and Databricks SQL, and nothing in them connects to a database.
Needs the `column-actions`, `data-classes` and `column-classify` modules, found by name through
`_kitpath`.

## Why

Answers *"is every value in this file in the shape downstream code assumes, and where it was not,
what did we change, what did we refuse, and can we prove it?"*

Dirty input is the normal case, and the failures look like this:

| Symptom | Cause | Rule |
|---|---|---|
| join silently drops rows | trailing space, NBSP, zero-width space | `trim`, `strip_control` |
| `CafÃ©`, `donâ€™t` | UTF-8 bytes decoded as cp1252 somewhere upstream | `mojibake` |
| `Café` ≠ `Café` | composed vs decomposed accent | `nfc` |
| `N/A`, `NULL`, `-` counted as values | each source has its own null | `nulls` |
| wrong month for 12 days of every month | `01/02/2026` read the other way round | `date` (**flags** it) |
| `(1,234)` fails the cast | accounting negative, thousands separator, currency, `%` | `number` |
| account `00123` becomes `123` | a spreadsheet or cast treated the id as a number | `key` |

The rule this tool enforces is simple: **fix what is deterministic, flag what would need a guess,
quarantine what breaks a declared rule.** It never invents an answer. Where `01/02/2026` could be
either date, the value stays unchanged and goes on the flags list until someone declares the
format.

## Usage

```bash
# cleanse; exit 1 if more than 5% of rows are rejected
python sanitize.py run --input extract.csv --rules sanitize.json --out clean.csv \
                       --classes column_classes.csv --policy client-policy.json --max-reject-rate 0.05

# the same rules as an in-warehouse view (preview text; review it, then run it yourself)
python sanitize.py sql --rules sanitize.json --dialect snowflake \
                       --table raw.orders --columns account_id,order_date,amount \
                       --view clean.v_orders --out clean_orders.sql
```

### Inputs

| Flag | Meaning |
|---|---|
| `--input` | CSV with a header row. The encoding is detected in this order: a BOM (`utf-8-sig`, `utf-16`), then strict `utf-8`, then `cp1252`. The audit records which one was used. |
| `--rules` | the rule set. Copy `sanitize.example.json`. |
| `--classes` | `column_classes.csv` from `new stuff/column-classify/`, read through its `load_classes`. A column is classified when its `dev_copy` action under `--policy` is anything but `keep`: a recorded override to `keep` unclassifies it, and a class with no `dev_copy` rule resolves to `drop`, so it counts. A class the policy does not define exits 2. A row no pattern matched, and any input column with no row in the file, counts when the policy's optional `unclassified` sets a `dev_copy` rule other than `keep`. A column name classified under any object in the file counts, whatever the row order. You can also list names under `classified_columns`. |
| `--policy` | the client policy (`data-classes`) the classes were written under. Required with `--classes`. A file classified under another policy exits 2, naming both hashes. |
| `--max-reject-rate` | the share of rejected rows (0–1) above which the run exits 1 |
| `--quarantine` / `--flags` / `--audit` | output paths. By default they are written beside `--out`. |

### Rule set

`global` rules run on every column first, then the column's own rules run, in the order listed.
If you leave out `global`, the default is `mojibake, strip_control, nfc, trim, nulls`. `mojibake`
comes first because `strip_control` would delete the C1 bytes that the repair needs.

| Rule | Options | Fails when |
|---|---|---|
| `mojibake` | none | never. It repairs only if re-decoding is strict-valid UTF-8, so real `Café` is left alone. |
| `strip_control` | none | never |
| `nfc` | none | never |
| `trim` | `collapse` (default true) | never |
| `nulls` | top level: `null_tokens`, `null_output` | never |
| `required` | none | the value is null |
| `date` | `formats` (strptime), `on_ambiguous`: `flag` or `reject` | no listed format parses the value |
| `number` | `thousands`, `decimal`, `percent`: `fraction` or `number`, `currency_symbols`, `currency_codes` | the value is not a number, or it has a malformed grouping such as `1,23,4` |
| `boolean` | `true`, `false`, `output` | the value is not in either vocabulary |
| `case` | `mode`: `upper`, `lower` or `title` | never |
| `key` | `width`, `pad`, `digits_only` | the value looks numeric-coerced (`123.0`, `1.2E+5`), or it is short when `pad` is false |
| `max_length` | `max` | the value is too long. Setting `on_fail: truncate` cuts it instead. |
| `regex` | `pattern` (full match), `message` | the value does not match |

`on_fail` takes one of four values:

- `reject` (the default): the row goes to quarantine.
- `flag`: the value is kept and the issue is listed in flags.
- `null`: the value is replaced with `null_output`.
- `keep`: the failure is counted only.

Columns listed in `key_columns` get a `key` rule automatically. Putting a `number` rule on a key
column is a config error (exit 2), because a number rule would strip the leading zeros.

## Output

- `clean.csv` is UTF-8 with rejected rows removed.
- `quarantine.csv` and `flags.csv` have the columns `row, rule, column, value_hash, value, reason`,
  with one line per issue. `row` is the 1-based data row number in the input. `value` is blank for
  a classified column, so a classified raw value never leaves the input file.
- `sanitize_audit.json` contains:
  - rows in, rows out and rows rejected, plus the reject rate and the threshold;
  - the input encoding, the classified columns and the policy (version and sha256) they were read under;
  - **sha256 of the input, the rule set, the output, the quarantine file and the flags file**;
  - counts per column and rule, split into `changed`, `rejected`, `flagged` and `nulled`.

```
sanitize: 4 rows in, 2 out, 2 rejected (50.00%), 1 flagged; input encoding cp1252
FAIL      reject rate 50.00% is above --max-reject-rate 10.00%
```

Exit codes:

- 0: clean.
- 1: the reject rate is above the threshold. The outputs are still written so you can inspect
  them.
- 2: bad input or config, or a configured `key_env` that is not set. In that case nothing is
  written.

### In-warehouse SQL (`sql/`)

`sanitize.py sql` emits a single `WITH s0 … sN SELECT` statement. Each rule step is one CTE that
reads the step before it. The output adds two columns: `_sanitize_reject` and `_sanitize_flags`.
Each holds `rule:column` tags and never the value. Keep `WHERE _sanitize_reject IS NULL` and send
the remaining rows to a quarantine table.

| Rule | postgres | snowflake | databricks |
|---|---|---|---|
| trim / nulls / case / required / max_length / regex / boolean / key | yes | yes | yes |
| date | `sanitize_try_date` helper (plpgsql, emitted in the preamble) | `TRY_TO_DATE` | `TRY_TO_TIMESTAMP` |
| number | `sanitize_try_numeric` helper | `TRY_TO_DECIMAL(38,10)` | `TRY_CAST(... DECIMAL(38,10))` |
| strip_control | `REGEXP_REPLACE` with `\x`/`\u` class | `TRANSLATE` over `CHR()` | Java regex class |
| nfc | `NORMALIZE(x, NFC)` | **not applied** | **not applied** |
| mojibake | **not applied** | **not applied** | **not applied** |

Rules that are not applied appear as `-- NOT APPLIED in-warehouse:` comments at the top of the
output, so a missing rule is visible and never silent. Each date candidate is guarded by a strict
shape regex derived from its strptime format. That stops a lenient warehouse parser from accepting
a value that Python's parser would refuse.

## Notes

- **Value hashes.** When `key_env` is set, `value_hash` is the first 16 hex digits of a keyed
  HMAC-SHA256 from `column-actions`' tokenizer (`digest`, label `SANITIZE`), the tokenizer every
  tokenizing tool uses. The key is read only from the environment. Without `key_env`, the hash is a
  plain sha256. A plain sha256 of a phone number or a date can be reversed by a dictionary attack,
  and the audit says so. For classified data, always set `key_env`.
- **An ambiguous date stays as the raw text in the CSV.** In SQL it becomes NULL (a DATE column
  cannot hold the text) and is flagged. Declaring one format resolves it: if you list only
  `%m/%d/%Y`, the value is read that way.
- In SQL mode, regex patterns are passed through verbatim. Keep to the subset that Python,
  Postgres ARE, POSIX (Snowflake) and Java (Databricks) share. For example, `\s` inside `[...]`
  is literal in POSIX. Also in SQL mode, the thousands-grouping check and trailing-minus numbers
  are CSV-only. Both appear in the not-applied notes.
- The SQL is a preview and nothing executes it. The Postgres helpers are created in the first
  schema on `search_path`, so check where that is before you run the output.
- Pair it with `new stuff/column-classify/` (which columns are classified) and with `redact`
  (removing PII from free text). This tool normalises values. It does not detect PII inside them.

## Copied files

`_kitpath.py` is a copy of `guardrails/registry/_kitpath.py` (drift group `kitpath`), the registry
bootstrap that finds `column-actions`, `data-classes` and `column-classify` by name.
