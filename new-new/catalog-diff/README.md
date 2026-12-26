# Catalog Diff

Diff two catalog-harvest folders, either env A against env B or the same env at two points in time. It covers structure, definitions and privileges.

**Technology:** Python 3.9+ (standard library only)

## Why

Answers *"what is actually different between these two environments?"*. Nobody believes "prod matches dev" until it is checked. When the check is done by eye, two things get missed. One is a column that is nullable on one side only. The other is a grant that exists in one environment and not the other.

Three kinds of difference are reported:

- **structure**: objects on one side only, added or dropped columns, type, nullability and column-order changes.
- **definition**: view, materialized view and function/procedure bodies. Bodies are compared after report-pin `text` normalisation, which strips comments (respecting string literals), collapses whitespace and drops the trailing `;`. A reformat is not drift. A changed literal, join or column is.
- **privilege**: the same object is reachable by a different set of principals. This is **segregation drift**. Fix it before you promote, not after an access review finds it.

The expected naming difference between environments (`sales_dev` vs `sales_prod`) is removed by a rewrite map. The map is applied to names and to definition bodies on both sides, so what remains is real.

## Usage

```bash
# dev vs prod, with the env suffix rewritten away
python catalog_diff.py --a out/postgres_dev_catalog --b out/postgres_prod_catalog --rewrite _dev=_prod

# the same, from a config, plus a draft migration for columns prod is missing
python catalog_diff.py --a <A> --b <B> --config catalog-diff.json --draft-migration migrations/
python ../sql-migrate/sql_migrate.py verify --migrations migrations/
```

### Inputs

| Flag | Meaning |
|---|---|
| `--a` / `--b` | catalog folders from the catalog-harvest module's `harvest_*_catalog.py`. A is the source or desired side, B the target. |
| `--rewrite FROM=TO` | name rewrite on both sides, case-insensitive. Repeatable. |
| `--config` | `{"rewrite": {...}, "ignore": [...]}`. Copy `catalog-diff.example.json`. |
| `--ignore KIND` | leave a difference kind out, e.g. `column_order`. Repeatable. |
| `--out-csv` / `--out-md` | outputs (default `catalog_diff.csv` / `catalog_diff.md`) |
| `--draft-migration` | file or folder. A folder gets `V<next>__catalog_diff_added_columns.sql`. |

These files are read when present: `tables.csv`, `columns.csv`, `views.csv`, `functions.csv`, `select_privileges.csv`, and `grants.csv`. `grants.csv` has the columns `grantee, table_schema, table_name, privilege_type`, the `information_schema.table_privileges` shape. You can export it with any read-only query.

## Output

The CSV has the columns `kind, category, object, column, a, b, note`. The difference kinds are:

- `object_only_in_a|b`, `object_type_changed`
- `column_only_in_a|b`, `column_type_changed`, `column_nullability_changed`, `column_order`
- `definition_changed`, which shows short hashes and the first differing text
- `definition_only_in_a|b`
- `privilege_only_in_a|b`

The Markdown report has a count per category and then one table per category, with privilege first.

Exit codes: 0 no differences, 1 differences found, 2 bad input.

## Notes

- Object names in the output appear **after** rewriting, so a dev-only table shows up under its would-be prod name.
- Privileges are only compared when both sides have `select_privileges.csv` or `grants.csv`. Otherwise a warning is printed. `select_privileges.csv` only says what the *harvesting* user could SELECT. Use `grants.csv` for the real grantee matrix.
- The draft migration only adds columns. It never drops anything. A NOT NULL column is added as NULL, with a note telling you to backfill and then tighten it in a later migration. The draft is marked `-- risk: low`. Review the types before running it on a different dialect.
- Comment stripping comes from the `sql-text` lib (`depends_on`), found by name through `_kitpath.py`. That file is a copy of `guardrails/registry/_kitpath.py` (drift group `kitpath`): it is the registry bootstrap, so it cannot be loaded by name itself.
