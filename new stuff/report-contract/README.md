# Report Contract

A report definition that states its own allowed inputs — and the validator that enforces it.

**Technology:** Python 3.9+ (standard library only)

## Why

A registry that lists only a report's name and its view can't refuse anything. It can't refuse a
filter value that was never approved, can't refuse a report that isn't fit to run, and can't tell a
certified answer from an ad-hoc one that merely looks like the report.

This adds the missing half. Every parameter carries its **allowed values**; every filter is
**approved in advance** with the operators it permits; every column carries its **business label**;
every report carries a **status** and a **runnable** flag with a reason when it's blocked.

It extends the shape in `Reports/report-registry/server/reports.example.json`
(`id` / `name` / `output` / `source_views` / `notes`), and is designed to drop in alongside
`report_core.py` — which already passes filters as statement parameters but never checks a value
against a declared list.

## Two jobs

### `validate` — the registry is self-consistent

Catches, as **errors**: a parameter pointing at a column the report doesn't return, an allowed value
that isn't the declared type, a default outside its own allowed list, a duplicate `id` / column /
`filter_id`, a filter whose `data_type` contradicts its column, an unknown operator, a blocked report
that's also runnable, a runnable report with no object, and a **certified report with missing columns**.
As **warnings**: no label, no `source_views`, no `allowed` list (meaning any value passes), a required
parameter with a default that can never apply.

### `resolve` — a request is admissible, and labelled

```
certified        status certified, using only parameters and approved filters
governed         status draft, using only parameters and approved filters
ad hoc: variant  the same report, fewer columns than it declares
```

Anything outside that is **refused, not relabelled** — an unapproved filter column, a value off the
allowed list, a wrong type, a missing required parameter, a blocked report.

Values are validated, never interpolated. `resolve()` hands them back for the driver to bind.

## Usage

```bash
python report_contract.py validate --registry reports.json
python report_contract.py describe --registry reports.json RPT-001
python report_contract.py check    --registry reports.json RPT-001 \
                                   --params '{"p_order_status":"Shipped"}' \
                                   --filters '{"order_status":"Open"}'
python report_contract.py check    --registry reports.json RPT-001 --columns order_number,ship_date
```

```python
from report_contract import load, ContractError

registry = load("reports.json")
problems = registry.validate()                 # [] when clean

try:
    binding = registry.get("RPT-001").resolve(params={"p_order_status": "Shipped"})
except ContractError as e:
    return str(e)                              # safe to show the caller

binding.basis       # "governed"
binding.named       # {"p_order_status": "Shipped"} -> bind these, never paste them
binding.filters     # (("order_status", "=", "Open"),)
binding.columns     # the columns the answer will contain
```

`--filters` takes either shorthand `{"column": value}` (operator `=`) or the long form
`[{"column": "ship_date", "op": ">=", "value": "2026-01-01"}]`.

Exit codes: 0 clean, 1 problems found / request refused, 2 bad input.

## Registry shape

Copy `report-contract.example.json`. Per report:

| Field | Meaning |
|---|---|
| `id`, `name` | `RPT-001`; look reports up by id, names are not unique |
| `status` | `draft` \| `certified` \| `blocked` |
| `runnable` | false blocks the run; pair with `blocked_reason` |
| `object` | the view the report reads |
| `source_views` | what that view is built from (lineage) |
| `columns[]` | `name`, `type`, `label` |
| `parameters[]` | `name`, `type`, `column`, `required`, `default`, `description`, `allowed[]` |
| `approved_filters[]` | `filter_id`, `column`, `operators[]`, `data_type`, `allowed[]`, `source` |
| `missing_columns[]` | declared-but-unsourced; blocks `certified` |

`"allowed": []` means *any value of the right type*. Omitting `allowed` means the same but warns —
so "we checked and anything goes" is distinguishable from "nobody filled this in".

Types understood: `STRING`/`VARCHAR`/`CHAR`/`TEXT`, `INT`/`BIGINT`/`SMALLINT`/`TINYINT`/`LONG`,
`DECIMAL`/`NUMERIC`/`DOUBLE`/`FLOAT`/`REAL`, `DATE`, `TIMESTAMP`/`DATETIME`, `BOOLEAN`.
Parameterised types (`DECIMAL(18,2)`) compare on the base name.

## Notes

- `resolve()` applies a parameter's `default` when the caller omits it, and refuses when a `required`
  parameter is absent.
- Dropping columns makes an answer a *variant*, because a report's basis is its full output. Adding a
  filter the report never approved doesn't make a variant — it makes a different query, so it's refused.
- Pair with `../report-pin/` to bind `certified` to the definitions it was tested against: this tool
  says a report *claims* to be certified, that one says the claim still holds.
