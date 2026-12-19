# Synth Data

Seeded, deterministic fake data with consistent foreign keys and optional tenants, generated from a
schema spec.

**Technology:** Python 3.9+ (standard library only, including `sqlite3`)

## Why

Answers *"how do I get realistically shaped data for a demo, a test or a pipeline dry run without
touching a single real record?"*

In a locked-down environment you cannot copy production data to a laptop, and you often cannot
install a faker library either. You still need rows that join correctly, have a skew, contain
nulls, and stay the same from run to run so a test can assert on them. This tool gives you:

- **Determinism.** Each column has its own `random.Random`, seeded from
  `sha256(seed, table, column)`. The same spec and seed give byte-identical CSV, SQL and sqlite
  output on any machine, and the tests prove it. Adding a column does not change the values of the
  other columns.
- **FK consistency.** Tables are generated in dependency order, and an FK value is always drawn
  from rows that exist. A cycle is reported as a spec error.
- **Tenants.** With `tenants` set, each tenant-scoped table is generated once per tenant with a
  `tenant_key` column. A tenant-scoped FK only points at parent rows of the **same** tenant. That
  gives row-level-security, access-policy and data-segregation tests isolated tenants to prove
  against. A table marked `"tenant_scoped": false` (reference data) is shared.
- **Obviously fake values.** Emails use only reserved example domains, and any other domain is
  refused. Phone numbers use the reserved `555-01xx` range, and names come from a built-in list
  such as `Testy McTest` and `Sample Datapoint`.

## Usage

```bash
python synth_data.py validate --spec synth-data.example.json
python synth_data.py generate --spec synth-data.example.json --format csv    --out out/
python synth_data.py generate --spec synth-data.example.json --format sql    --out out/seed.sql --dialect postgres --ddl
python synth_data.py generate --spec synth-data.example.json --format sqlite --out out/demo.db

# start a spec from a catalog-harvest columns.csv (and an optional data profile), then edit it
python synth_data.py derive --columns harvest/columns.csv --profile profile.json --rows 500 --tenants 3 --out spec.json
# or straight from a profile of a CSV extract (types, nulls and code lists from data-profile)
python synth_data.py derive --profile profile.json --rows 500 --out spec.json
```

### Inputs

Spec (`synth-data.example.json`):

```json
{"seed": 42,
 "tenants": {"count": 2, "column": "tenant_key", "prefix": "tenant_"},
 "tables": [{"name": "orders", "rows": 12, "tenant_scoped": true,
             "columns": [{"name": "customer_id", "type": "int", "fk": "customer.customer_id",
                          "null_rate": 0.0, "unique": false}]}]}
```

`rows` is per tenant for tenant-scoped tables. `type` is one of `int`, `float`, `text`, `date`,
`timestamp`, `bool` or `uuid`.

| Generator | Options |
|---|---|
| `sequence` | `start` (1), `step` (1). Global across tenants, so it stays unique. |
| `choice` | `values`, `weights` |
| `zipf` | `values` (most frequent first), `s` (1.1) |
| `int_range` / `float_range` | `min`, `max`, `decimals` |
| `date_range` / `timestamp_range` | `start`, `end` (ISO) |
| `uuid` | none. A version-4 UUID drawn from the seed. |
| `pattern` | regex-lite: literals, `\d \w \l \u`, `[A-Z0-9_]`, `{n}`, `{n,m}`, `?`, `\` to escape |
| `email` | `domain` (`example.com`, `*.example.com`, `example.org` or `example.net` only) |
| `phone` | none. `555-555-01NN`. |
| `name` / `first_name` / `last_name` | none |
| `lorem` | `words` `[min, max]`, `max_length` |
| `bool` / `constant` | `true_rate` / `value` |
| `fk` | implied by `"fk": "table.column"` |

Every column also accepts `null_rate` (0 to 1) and `unique`. A unique column retries up to 1000
times per value, then fails.

`derive` options:

| Flag | Meaning |
|---|---|
| `--columns` | a catalog-harvest `columns.csv`. The generator is guessed from `data_type`, `is_nullable` and the column name (`*email*` becomes `email`, `*phone*` becomes `phone`). An integer `*id` in position 1 becomes a unique `sequence`. Varchar length becomes `max_length`. |
| `--profile` | the JSON written by `data-profile` (`data_profile.py profile --out-json`): `{"tables": [{"table": "schema.table", "columns": [{"name", "inferred_type", "nulls", "null_pct", "distinct", "min", "max", "top_values": [[value, count], ...]}]}]}`. A dict keyed by table and `{"value", "count"}` top values are also accepted. `null_pct` is a percentage (`null_rate`, 0..1, wins if present). `top_values` becomes a weighted `choice` only for a text/int/bool code list (its top values cover every distinct value, and values repeat). All-unique columns, columns detected as personal by name (email, phone, name, uuid) and float/date/timestamp columns keep their generator, with a range bounded by `min` / `max`, so real values are not replayed. `"suppressed"` values (sensitive columns) are ignored, so those columns fall back to name-based generators. With no `--columns`, tables, column order and types come from the profile. |
| `--rows`, `--tenants`, `--seed` | defaults for the derived spec |

## Output

| `--format` | Writes |
|---|---|
| `csv` | `<out>/<table>.csv`, UTF-8, `\n` line endings, an empty cell for NULL, `true`/`false` for booleans |
| `sql` | one file of `INSERT` statements with identifiers quoted for `--dialect` (`""`, backticks or `[]`) and string literals escaped for it. `--ddl` adds `CREATE TABLE`. |
| `sqlite` | a database file with typed tables. It replaces the file if one exists. |

Exit codes: 0 ok; 2 bad spec (an unknown generator, type or FK target, an FK cycle, unique values
exhausted, a non-example email domain).

## Notes

- Determinism holds for the same Python `random` implementation. It has been stable across CPython
  3.x for `Random(int)`, `randint`, `choices` and `getrandbits`. Pin the Python version in CI if
  byte equality across versions matters to you.
- A derived spec is a starting point. FKs are not inferred, because the harvest has no constraint
  data, so add `"fk"` entries by hand.
- Distributions are only as real as the profile you give it. Without one, the shapes are plausible
  but generic.
- The sqlite output is byte-identical between runs with the same sqlite library. A different sqlite
  version may lay out pages differently, while the rows stay identical.
