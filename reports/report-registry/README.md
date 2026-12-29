# report-registry

List, describe, run and export the reports in `reports.json` from Databricks, as the signed-in user. It is a Claude
Desktop extension (`server/`, packaged with `manifest.json`) and a command line (`cli.py`). Python 3.9+, standard
library only; the extension needs `server/requirements.txt`.

## Admission control

Every `run_report` and `export_report` call goes through `ReportRegistry._admit` before any SQL is built.
`_admit` hands the request to `server/report_contract.py`, and a refusal comes back as a `ReportError` with the
contract's own message (the CLI exits 2). Nothing is sent to the warehouse for a refused request.

A request is refused when:

- the report is `blocked` or not `runnable`;
- the report has no contract fields (`status` and `columns`). A `reports.json` in the old shape, with only
  `id`, `name`, `output`, `source_views` and `notes`, fails this way, and the message names the missing keys;
- a filter column is not in `approved_filters`, an operator is not allowed for it, or a value is the wrong type or
  outside its `allowed` list;
- a parameter is unknown, outside its `allowed` list, or required and absent;
- a requested column is not one the report declares, or is named twice.
- the report declares one column name twice (exactly equal names; `id` and `ID` are two columns, each looked up
  by its exact name).

`run_report` returns the contract's `basis`: `certified`, `governed` (the report is still a draft) or
`ad hoc: variant of <id>` (fewer columns than declared).

The registry's filter shape maps onto the contract's operators:

| filter | contract triple |
|---|---|
| `v` | `(col, "=", v)` |
| `[v1, v2]` | `(col, "IN", [...])` |
| `{"from": a}` / `{"to": b}` | `(col, ">=", a)` / `(col, "<=", b)` |
| `{"contains": t}` | `(col, "LIKE", t)` |
| `null` | `(col, "IS NULL", null)` |

So a report that allows `{"contains": ...}` must list `LIKE` in that filter's `operators`, and one that allows
`null` must list `IS NULL`.

Filter values and parameter values are always statement parameters, never pasted into SQL. A report entry may name a
`template`, a `.sql` file relative to `reports.json`, written with `( :p_x IS NULL OR ... )` groups. Its groups are
rendered by `server/param_template.py` (a group whose parameter is absent is dropped, with its `AND`) and the result
is selected from as `(<sql>) q`. Without a template, each bound parameter adds ``<column> = :<name>``.

## reports.json

Copy `server/reports.example.json`. Each report has `id`, `name`, `output` (the view; the contract reads it as
`object` unless `object` is set), `source_views`, `notes`, and the contract fields:

| Field | Meaning |
|---|---|
| `status` | `draft`, `certified` or `blocked` |
| `runnable` | false blocks the run; pair with `blocked_reason` |
| `columns[]` | `name`, `type`, `label` |
| `parameters[]` | `name`, `type`, `column`, `required`, `default`, `description`, `allowed[]` |
| `approved_filters[]` | `filter_id`, `column`, `operators[]`, `data_type`, `allowed[]`, `source` |
| `missing_columns[]` | declared but unsourced; a certified report must have none |
| `template` | optional `.sql` path |

`"allowed": []` means any value of the right type. Check a registry without Databricks:

```
python3 -B server/report_contract.py validate --registry server/reports.json
python3 -B server/report_contract.py check --registry server/reports.json RPT-001 --filters '{"order_status":"Open"}'
python3 -B server/param_template.py --template rpt-001.sql --list
```

`report_contract.py` exit codes: 0 clean, 1 problems or refused, 2 bad input (including `--columns a,a`).
`param_template.py`: 0 rendered, 1 refused, 2 bad input.

## Command line

```
python3 cli.py list [--search TEXT]
python3 cli.py describe REPORT
python3 cli.py run REPORT [--filters JSON] [--params JSON] [--columns a,b] [--limit N]
python3 cli.py export REPORT [--filters JSON] [--params JSON] [--columns a,b] [--format xlsx|csv]
```

## Limits

- `report_contract` checks a value against the filter's `data_type`, so `{"contains": ...}` on a DATE column is
  refused; give such a column a text filter or none.
- A group nested inside another template group is not rendered separately (the outer wins). `param_template`
  recognises only the `( :p_x IS NULL OR <predicate> )` shape.
- Filter keys must be column names; a `filter_id` as the key passes the contract but fails the column check.
- `describe` (and the MCP tool `describe_report`) runs `DESCRIBE TABLE` without admission control, so it works on a `blocked`, draft or not-runnable report too. It returns column names, types and comments, never rows.

## Exports

`module.json` exports `report_core`, `report_contract` and `param_template` for other modules to load by name.
