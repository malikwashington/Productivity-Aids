# Mask Clone

Plan, run and verify a masked, tenant-subset copy of a dataset for a lower environment.

**Technology:** Python 3.9+ (standard library only; DB-API, `sqlite3` as the reference adapter). Vendor folders emit SQL for Postgres, Snowflake, Databricks and Redshift and never connect. Needs the `column-actions`, `data-classes` and `column-classify` modules, found by name through `_kitpath`.

## Why

Answers *"can this copy go to dev/test, and can I prove nothing real leaked into it?"*

A lower environment is where production data goes to be forgotten: wider access, weaker monitoring,
longer retention. "We ran the masking script" isn't evidence. This makes the copy a three-step job,
and each step can fail on its own:

| Step | Fails (exit 1) when |
|---|---|
| `plan` | a class of a classified column has no `dev_copy` rule in the client policy. column-classify's `unmasked` finding becomes a checklist |
| `run` | the plan has gaps, the plan names a table the source lacks or a column a copied table lacks (refused before anything is written), or a tenant filter would copy a table that has no tenant column and isn't declared reference data |
| `verify` | the plan names a table or column the source lacks, a sampled classified value equals its source value, rows are missing, a non-approved tenant got through, or a join that matched in the source no longer matches |

The non-approved-tenant check reads the target's tenant column, so it is skipped for a table whose
tenant column the plan masks (a tokenised tenant value cannot be compared with the filter). The
filter is still applied when `run` reads the source.

Each classified column gets its classes' `dev_copy` rule from the client policy (`--policy`, see
`libs/data-classes`), or the override column-classify recorded for that column. The strictest class
wins, and a class with no `dev_copy` rule is a gap. Tables and columns are matched to the classes
file case-insensitively (column-classify's `fold`): `CUSTOMER.Email` there is `customer.email` here. The actions and the keyed tokenizer are
column-actions' (HMAC-SHA256). The same key and label always give the same token, so
`orders.customer_id` still joins to `customer.customer_id`. Nobody without the key can reverse a
token or recompute one.

## Usage

```bash
export MASK_CLONE_KEY=...        # from the vault; never in a file. Missing -> exit 2

# 1. every class of every classified column needs a dev_copy rule (exit 1 lists the gaps)
python mask_clone.py plan --classes column_classes.csv --policy client-policy.json --config mask-clone.json --out plan.json

# 2. preview, then copy (CSV folder -> CSV folder, or DB-API -> DB-API)
python mask_clone.py run --classes column_classes.csv --policy client-policy.json --config mask-clone.json \
    --source-db prod_extract.sqlite --target-db dev.sqlite --tenant-filter T-SYNTH-01
python mask_clone.py run ... --apply --source-env prod --target-env dev

# 3. prove it
python mask_clone.py verify --classes column_classes.csv --policy client-policy.json --config mask-clone.json \
    --source-db prod_extract.sqlite --target-db dev.sqlite --tenant-filter T-SYNTH-01 --sample 500

# or do it inside the warehouse: generate SQL from the same plan, review, run with the approved client
python postgres/postgres_mask_clone.py   --plan plan.json --source-schema prod --target-schema dev --tenant-filter T-SYNTH-01
python snowflake/snowflake_mask_clone.py --plan plan.json --source-db PROD_DB --target-db DEV_DB --unmask-role <role>
python databricks/databricks_mask_clone.py --plan plan.json --source cat.prod --target cat.dev --unmask-group <group>
python redshift/redshift_mask_clone.py   --plan plan.json --source-schema prod --target-schema dev
```

### Inputs

| Flag | Meaning |
|---|---|
| `--classes` | column-classify's `column_classes.csv`, written under `--policy`. A file written under another policy exits 2 naming both hashes. The object's last dotted part is the table; two objects that end in the same `table.column` must resolve to the same action and token label, or the run exits 2 naming both |
| `--policy` | the client policy (data-classes). Each class's `dev_copy` rule is its action; an unknown class exits 2 |
| `--config` | copy `mask-clone.example.json` |
| `--source-dir` / `--target-dir` | CSV mode: one `<table>.csv` per table |
| `--source-db` / `--target-db` | DB-API mode. `--driver` defaults to `sqlite3` (a file path). Other drivers are imported lazily and get the connect string as-is (qmark/format paramstyles) |
| `--tenant-filter` | comma list of tenant values to keep |
| `--apply` | `run` previews without it |
| `--source-env` / `--target-env` | environment names recorded in the manifest as the flow (`prod`, `dev`, ...). Required with `--apply`, else exit 2. segregation-check compares them with the declared flow |
| `--replace` | overwrite existing target tables or files |
| `--sample`, `--seed` | `verify` sample size (default 200) and RNG seed |

Config keys:

| Key | Meaning |
|---|---|
| `key_env` | NAME of the env var that holds the key |
| `tenant_column`, `reference_tables`, `require_tenant_filter` | tenant subsetting |
| `primary_keys` | table → key column, so `verify` can align rows after masking |
| `joins` | `["child.col", "parent.col"]` pairs `verify` re-checks |

The old `strategies_by_class`, `strategies_by_column` and `date_shift` keys are refused (exit 2) with
the new place named: a class's action is its `dev_copy` rule in the policy, a column's own action is
an override in column-classify's config, and `date_shift` carries `key_column` and `span_days` itself.

### Actions

mask-clone applies column-actions' actions. It refuses `drop` and `mask` (exit 2 at `plan`, naming the
column, the class and the tool): a copy keeps every column, and a `****` display form is not a copy.

| Action | Result | Params |
|---|---|---|
| `hmac` | `LABEL_3f9a0c1d2b4e` | `label` (default: the column's first class). **Join keys must share a label** |
| `preserve` | digits stay digits, the length and punctuation are kept (one-way, not reversible FPE) | `keep_last`, `letters`, `label` |
| `redact` | constant | `text` (default `[REDACTED]`) |
| `null` | empty | |
| `date_shift` | the date moves by an offset in ±`span_days` (never 0). The offset is the same for every row of that entity, so intervals survive | `key_column`, `span_days` |
| `generalize` | `year`, `month` (found anywhere in the value), `zip3`, `prefix` (`n`), `bucket` (`n`; `42` → `40-49`) | `how`, `n` |
| `fake` | fake but well-formed: `user.ab12cd34@example.com`, `555-01xx`, `Casey Dummy`, `label_ab12…` | `kind` = text/email/phone/name/digits, `label` |
| `keep` | unchanged (a recorded decision); not checked by `verify` | |

## Output

- `plan.json`: the resolved action per classified column, its source (`class:<name>` or
  `override:<by>`), the policy version and hash, plus the gaps. The vendor generators read it.
- The target tables or files. In DB mode every target column is created as `TEXT`.
- `mask-clone-manifest.json` (CSV mode: in the target folder; DB mode: `<target>.manifest.json`), written
  by column-actions' manifest writer. It holds the policy version and hash, `destination: dev_copy`,
  config and classes sha256, `key_env` and a key **fingerprint** (never the key), the tenant filter,
  rows read and written per table, the action per column, counts per action, and the sha256 of each
  output. It is also a segregation-check redaction manifest: `kind` is `redaction-manifest`, `flow` holds
  `source_env`/`target_env`, and `outputs` lists `{table, sha256}` per table. A run that copies no
  table writes no manifest (exit 2).
- `verify` prints a `PASS`/`FAIL` line per table and join.

Exit codes: 0 clean, 1 gaps / refused / verify failure, 2 bad input or config, missing key, a
classification made under another policy, an unknown class, or an action mask-clone cannot apply.

## Notes

- **Vendor SQL is a different token space.** Only Postgres has a real HMAC in SQL (pgcrypto). Its
  expressions reproduce the Python tokens exactly, using the key from `current_setting('mask.key')`.
  Snowflake, Databricks and Redshift use `SHA2(salt || label || value)` with the salt behind a secure
  function or secret scope. That is keyed and one-way, but the tokens differ from the Python ones, so
  don't mix the two paths in one dataset. Every other rule is the same formula as the Python one
  (`fake` with the same name tables, `generalize` year/month searched anywhere in the value), and NULL
  and `''` stay as they are; `tests/test_mask_clone.py` pins this by running the shared SQL in SQLite
  against the Python results. Where SQL cannot match Python it fails closed or refuses:
  `preserve` and `fake` kind `digits` (format-preserving) have no SQL form, so the generators refuse
  them (exit 2, naming the column); `generalize` year/month gives NULL for any value with a non-ASCII
  character; `date_shift` shifts only a `YYYY-MM-DD` date and gives NULL for anything else,
  timestamps included (Python keeps a timestamp's time).
- **Dynamic masking is not de-identification.** A Snowflake masking policy, a Databricks column mask or
  Redshift DDM leaves the real value stored. A privileged role, or anyone with access to the files
  under a Databricks shallow clone, sees it. Use `--physical` (or the Postgres generator, which is always
  physical) when the copy must not hold real values. The generated SQL also purges old row versions:
  `VACUUM FULL`, Time Travel retention 0, Delta `VACUUM RETAIN 0 HOURS`, `VACUUM DELETE ONLY`.
- Policies and functions are declared over `STRING`/`VARCHAR`. A DATE or NUMBER column needs the
  signature changed to its type, and a tokenized numeric key column must become text first.
- `verify` compares sampled rows aligned by `primary_keys`, or by position when no key is configured
  (and then only when the counts match). A `generalize` result that happens to equal its source value
  (a source that is already only a year) is reported as a leak. Review it; don't suppress it.
- An unparseable date under `date_shift` or `generalize` becomes empty rather than passing through.
- Unclassified columns are copied unchanged, unless the policy's optional `unclassified` sets a
  `dev_copy` rule: a column no pattern matched, and any column with no row in `column_classes.csv`,
  then gets it in `run` and `verify` (a rule mask-clone cannot apply, such as `drop`, exits 2 naming
  it). The vendor SQL generators only see the plan's columns and copy the rest as they are, so they
  refuse such a plan (exit 2); use `run`, which reads each table's columns. (Classifying every
  column does not help: a column whose row has no class still takes the `unclassified` rule.)
  A sensitive column with an opaque name is only as safe
  as column-classify's coverage. Review `column_classes.csv` before trusting the plan.

## Copied files

`_kitpath.py` is a copy of `guardrails/registry/_kitpath.py` (drift group `kitpath`), the registry
bootstrap that finds `column-actions`, `data-classes` and `column-classify` by name.
