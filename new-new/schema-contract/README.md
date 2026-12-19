# Schema Contract

Infer a file contract from a sample, verify new files against it, and check that a landing zone is
complete before anything loads.

**Technology:** Python 3.9+ standard library (the vendor converters read JSON from the `aws` CLI or from a Delta log; no SDK)

## Why

Answers *"is this file the file we agreed on, and did every file we expect actually land?"*. Most
feed breaks are not bad data. They are things like:

- a renamed column;
- a date that switched to `dd/mm/yyyy`;
- a delimiter that became `;`;
- a decimal that grew a digit;
- a cp1252 file pretending to be UTF-8;
- a file that never arrived, while the load ran anyway on yesterday's.

Each of these is cheap to detect before a load and expensive to unpick after it.

The contract is the agreement, written down: columns, order, types, nullability, encoding, BOM,
delimiter and an expected row-count band. A policy decides what each kind of change means:
**breaking** stops the pipeline (exit 1) and **additive** warns and carries on. A new column is
usually fine. A renamed one is not.

## Usage

```bash
# 1. write the contract from a known-good sample, then review and edit it
python schema_contract.py infer --csv sample_orders.csv --out orders.contract.json

# 2. before every load
python schema_contract.py verify --contract orders.contract.json --csv orders_20261218.csv --md check.md

# 3. is the landing zone complete for the day? (preview; --apply quarantines bad files)
python schema_contract.py manifest --config manifest.json --date 2026-12-18
python schema_contract.py manifest --config manifest.json --date 2026-12-18 --apply

# or start from the catalog instead of a sample
aws glue get-table --database-name <database> --name <table> > table.json
python aws/glue_to_contract.py --table-json table.json --out orders.contract.json
python databricks/delta_to_contract.py --schema-json <table>/_delta_log/00000000000000000000.json --out orders.contract.json
```

### Inputs

| Flag | Meaning |
|---|---|
| `--csv` | delimited text with a header row. The encoding is detected as UTF-8, UTF-8 BOM, UTF-16 BOM, or else cp1252. The delimiter is the most frequent of `, ; \| TAB` in the header line. |
| `--contract` | written by `infer` or by a vendor converter. Edit it: set `nullable: false`, `max_length`, the row band, and the policy. |
| `--policy` | JSON `{"<kind>": "breaking" \| "additive" \| "ignore"}`. It wins over the contract's `policy`, which wins over the defaults. |
| `--row-band-pct` | `infer` sets the row band to the sample count ±50% by default |
| `--config` | manifest config; copy `schema-contract.example.json` |
| `--date` | the day being checked (default: today, UTC). Fills the `{date}` / `{date:%Y-%m-%d}` tokens in globs. |
| `--apply` | actually move bad files to `<landing>/quarantine/<date>/` |

**Inferred types:** `bool`, `int`, `decimal` (precision / scale), `date` (with its `format`),
`timestamp` (`iso8601` or an explicit format) and `str`. A value with a leading zero such as `00123`
makes the column a `str`, because it is an identifier and casting it would destroy it. When a date
format is ambiguous (`01/02/2026`), the first candidate is chosen and the others are listed in
`format_ambiguous`. Check it by hand.

**Manifest entry fields:**

- `name` and `glob`;
- `min_count` / `max_count`;
- `checksum`: `none`, `sha256_sidecar` (`<file>.sha256` beside the file), or `sums_file` (one
  `sha256sum`-format file named by the top-level `sums_file`);
- `trailer_regex`, whose group 1 is the data-row count, together with `header_rows`;
- `contract`: verify the file, with the trailer row excluded.

## Output

`verify` prints one line per change, and writes `--out` (JSON) and `--md` (Markdown) if given.

| Kind | Meaning | Default |
|---|---|---|
| `missing` | contract column not in the file | breaking |
| `renamed` | a missing and a new column paired by name similarity (≥ 0.6) or by same position and same type; the hint shows the similarity | breaking |
| `new` | file column not in the contract | additive |
| `widened` | values no longer fit the contract type: int→decimal, any→str, more digits or scale, longer than `max_length` | breaking |
| `narrowed` | every value fits a narrower type (decimal arriving as ints, timestamp as dates) | additive |
| `type_changed` | incompatible types (int vs date) | breaking |
| `format_changed` | date / timestamp format differs | breaking |
| `null_in_required` | nulls in a `nullable: false` column | breaking |
| `row_count_out_of_band` | rows outside `row_count.min..max` | breaking |
| `delimiter_changed`, `encoding_changed` | file format | breaking |
| `bom_changed` | BOM appeared or disappeared | additive |
| `reordered` | same columns, different order | additive |

`manifest` prints `OK` / `MISSING` / `BAD` per expected feed, the problems for each file, any
`UNEXPECTED` files, and the moves it made or would make. `--out` writes the JSON report.

Exit codes: 0 clean or additive-only, 1 breaking change or missing / bad file, 2 bad input.

## Notes

- **Quarantine moves files and never deletes them.** A bad file's `.sha256` sidecar moves with it.
  An existing name in quarantine gets a numeric suffix instead of being overwritten. Without
  `--apply`, the run only previews.
- **A zero-byte file** is always bad, whatever else is configured. It is the most common symptom of
  a failed upstream export that still "succeeded".
- **Null tokens** are empty, `null`, `none`, `nan` and `n/a`.
- **The Glue converter** carries no nullability (Glue has none), so every column comes out nullable.
  `float` / `double` become `decimal` with no precision, so integer-valued files report `narrowed`
  as a warning. Partition keys are listed separately, because they live in the path, not the file.
- **The Delta converter** keeps nullability. Complex types (array / map / struct) become `str`,
  flagged `complex`.
- To profile a feed before writing its contract, pair this with `../data-profile`. To check data
  values once the file is loaded, pair it with `../dq-assert`.
