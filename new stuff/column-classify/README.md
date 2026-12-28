# Column Classify

Tag catalog columns with data classes, then check the DDL actually gates them.

**Technology:** Python 3.9+ (standard library only)

## Why

Answers *"which columns in this catalog hold personal or restricted data, and is each one actually
protected where it is defined?"*

Classifying is the easy half, and on its own it proves nothing. A spreadsheet saying `email` is a
person identifier does not stop `email` being returned to everyone. So this reads the deployed DDL
too and reports, per column, whether a masking or entitlement gate really wraps it.

Two findings matter, and they point in opposite directions:

| Finding | Means |
|---|---|
| `unmasked` | classified sensitive, **no gate found** in the DDL — a hole |
| `gated_not_classified` | gated in the DDL, **no class** in the catalog — over-masking, or a class nobody wrote down |
| `gated` | classified and gated — as intended |
| `no_ddl` | classified, but its object has no DDL to check against — unproven, so it counts toward `--fail-on` like `unmasked` |
| `superseded` | the config overrides the class rules for this column for **every** destination (`columns.<name>.overrides`), each with a reason and a full decision (`by`, `justification` of at least 20 characters, `covers`, checked by data-classes' `validate_decision`); the DDL gate is not judged. An override for only some destinations leaves the DDL finding, so a hole for the others still fails `--fail-on` |

This is about **columns in a catalog**. For keys and tokens in files being written, use
the secrets-scan module's `secrets_scan.py` — different job, different tool.

## Usage

```bash
python column_classify.py --columns columns.csv --ddl-dir ./ddl --config column-classify.json
python column_classify.py --columns columns.csv --ddl-dir ./ddl \
                          --config column-classify.json --fail-on medium
python column_classify.py --columns columns.csv --ddl-dir ./ddl --config column-classify.json \
                          --out /tmp/classes.csv --fail-on never
```

| Flag | Meaning |
|---|---|
| `--columns` | CSV with headers `table`, `column`, `definition` (renameable in the config) |
| `--ddl-dir` | folder of `<object>.sql` files; the file stem is the object id. **With no DDL read the run exits 2 (`no DDL read; cannot check gates`); empty `.sql` files do not count as DDL; an object with no file is `no_ddl`** |
| `--config` | **required**: `policy` (the client policy file, relative to the config), `columns`, and optionally classes, patterns and gates — copy `column-classify.example.json`. Its `columns` key is a `<catalog>.<schema>.<view>.<column ...>` placeholder: a `columns` key that matches no catalogue column exits 2, so the copied example fails until you edit or remove that entry |
| `--out` | output CSV (default `column_classes.csv`) |
| `--fail-on` | `high` (default) \| `medium` \| `any` \| `never` — the severity of an `unmasked` or `no_ddl` column that exits 1 |

Feed it from the catalog-harvest module's `harvest_pg_catalog.py` /
`harvest_redshift_catalog.py` (columns *and* DDL, same object naming), or from
the sttm-extract module's `extract_sttm.py`'s `sttm_table_fields.csv`.

Exit codes: 0 nothing at or above `--fail-on`, 1 findings at that level, 2 bad input.

## Output

`column_classes.csv`: `object, column, data_classes, extends, overrides, severity, matched_on, gated, gate, finding, definition, policy_version, policy_sha256`

```
object,column,data_classes,extends,overrides,severity,matched_on,gated,gate,finding,definition,policy_version,policy_sha256
c.s.v_employee,email,person_identifier,,,high,name:email,true,may_see(,gated,Business email address...,2026-12-25.1,sha256:...
c.s.v_employee,cost_center,,,,,,true,is_account_group_member(,gated_not_classified,Cost center code.,2026-12-25.1,sha256:...
```

`data_classes` and `extends` are `;`-joined; `overrides` is a JSON list. Every row carries the version
and hash of the policy it was written under.

## Reading it

This module owns the file and is its only reader. Load the module through `_kitpath` and call:

- `load_classes(path, object=None)` returns every row, superseded ones included; `object` keeps rows
  whose object equals it or ends with `.<object>`. A file without the policy columns raises
  `ClassifyError` naming them: there is no reader for the older shape.
- `classes.rows_for(column, object=None)` is the one lookup from a column name to its rows. Names
  are matched on `fold`: stripped, one layer of `"..."`, `` `...` `` or `[...]` quoting removed, and
  casefolded, so `Email`, `"EMAIL"` and `email` are one column. With `object`, only rows whose
  object's last dotted part folds to the same name. Two rows for one object and column that differ
  only in case, with different classes or overrides, raise `ClassifyError` (exit 2 in every tool).
  redact, safe-extract, mask-clone, sanitize and dq-assert match columns through it.
- `require_policy(classes, policy)` raises `ClassifyError` naming both hashes when the file was
  written under a different policy.
- `resolve_for(row, policy, destination)` returns the `column_actions` resolution. A class the policy
  does not define raises `PolicyError`; it is never dropped from the call. A row no pattern matched has
  no classes and resolves to the policy's optional `unclassified` rule for the destination, or `keep`
  without one (source `unclassified` either way).
- `resolve_unclassified(policy, destination)` is the same answer for a column with no row in the file;
  every privacy tool that acts on columns uses it, so such a column is treated alike everywhere.

## Copied files

`_kitpath.py` is a copy of `guardrails/registry/_kitpath.py` (drift group `kitpath`), the registry
bootstrap that finds `data-classes` and `column-actions` by name.

`matched_on` records *why* a column was classified (`name:mail_stop`, `definition:email address`),
so a false positive is traceable to the pattern that caused it and fixable in one place.

A `columns.<object.column>` key that matches no column in `--columns` exits 2 naming the key.

## How classification works

- **Name patterns** match on `_`-delimited boundaries of the normalised column name, so `email`
  matches `email_id` and `work_email` but not `emailing_preference_label`.
- **Definition patterns** are case-insensitive substrings of the definition text — for columns whose
  name gives nothing away.
- A column can carry several classes; `severity` is the highest among them.
- Bare `name` is deliberately **not** a pattern. It would classify `product_name`, `report_name` and
  every other label in the catalog. Only qualified forms (`first_name`, `worker_name`, …) are used.

## How gate verification works

For each gate call found in an object's DDL, the text it plausibly guards is taken to be everything
up to the next top-level comma (or the closing paren of the enclosing expression). A column counts as
gated when its name appears in that window — which covers both of the usual shapes:

```sql
CASE WHEN may_see('person_identifier') THEN e.email_id END AS email   -- alias after the gate
CASE WHEN is_account_group_member('finance') THEN e.cost_center END   -- column inside the gate
```

## Known limits

- **A pattern list is a starting point, not a classification policy.** It finds the obvious columns
  so a human can rule on the rest; it will miss a sensitive column with an opaque name
  (`attr_17`, `x_flag`) entirely. Treat a clean run as "no *obvious* holes".
- Gate detection is textual, not semantic. A gate that is present but wrong — the right function
  guarding the wrong column, or checking a group that everyone is in — reads as `gated`.
- A column gated one layer upstream (in a view this one selects from) reads as `unmasked` here. Run
  it over the whole chain of harvested objects, not just the presentation layer.
- `gated_not_classified` is informational and often legitimate (commercially restricted, not
  personal). It is listed so the two lists can be reconciled, not so it can be driven to zero.
