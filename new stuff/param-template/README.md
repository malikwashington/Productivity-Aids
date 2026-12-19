# Param Template

Render a SQL template whose optional filters are self-cancelling groups.

**Technology:** Python 3.9+ (standard library only)

## Why

A report migrated from a prompt-driven BI tool carries one parenthesised group per prompt:

```sql
SELECT g.customer_name, g.order_number, g.ship_date
FROM c.s.g_rpt_001 g
WHERE ( :p_channel IS NULL OR g.channel = :p_channel )
  AND ( :p_order_status IS NULL OR g.order_status = :p_order_status )
  AND ( :p_region IS NULL OR g.region = :p_region )
ORDER BY g.ship_date
```

Rendering it is purely mechanical, which is exactly why it should be done mechanically:

1. **parameter given** → the group becomes its own predicate, `g.channel = :p_channel`
2. **parameter not given** → the group goes, *and so does the `AND` that joined it*
3. **no groups left** → the `WHERE` goes too

Step 2 is where a hand edit leaves a stray `AND` or an orphaned `WHERE`; a model asked to do it
re-derives the rules each time and drifts. Neither is worth risking on a report that is supposed to
return the same numbers every month.

## Usage

```bash
# what does this template take?
python param_template.py --template rpt-001.sql --list

# render with values to bind (nothing interpolated)
python param_template.py --template rpt-001.sql --values '{"p_order_status":"Shipped"}'

# render with the values written in
python param_template.py --template rpt-001.sql --values @values.json --mode literal \
                         --types '{"p_ship_date":"DATE"}'
```

```python
from param_template import render, groups, TemplateError

out = render(template, {"p_order_status": "Shipped"})
out.sql        # the rendered statement
out.bound      # {"p_order_status": "Shipped"} -> pass as statement parameters
out.kept       # ("p_order_status",)
out.dropped    # ("p_channel", "p_region")
```

Exit codes: 0 rendered, 1 refused, 2 bad input.

## Modes

| Mode | What it does | Use when |
|---|---|---|
| `named` (default) | keeps the `:p_name` markers, returns the values in `.bound` | always, if the driver binds parameters — nothing is interpolated, so nothing can be injected |
| `literal` | writes values into the SQL | the driver cannot bind, or the exact text must be hashed, shown or pinned |

In `literal` mode, values are written per declared type: strings quoted with `''` doubling, `DATE`
as `DATE 'YYYY-MM-DD'`, `TIMESTAMP` as `TIMESTAMP '...'`, ints and decimals bare, booleans as
`TRUE`/`FALSE`. A value that isn't its declared type is **refused**, as is a string containing a
newline or null byte. That makes the output well-formed — it does **not** make an arbitrary value
safe. Only render literals for values already checked against an allowed list; `../report-contract/`
does that check, and this is its natural downstream step.

## What it handles

- Groups spanning several lines.
- Groups in `WHERE`, `HAVING` and `QUALIFY`, including inside a CTE or subquery — an emptied
  `HAVING` is removed just like an emptied `WHERE`.
- Predicates other than `=` (`>=`, `IN`, `LIKE`, …) — whatever follows `OR` is what gets kept.
- `AND` / `OR` inside string literals and comments: these are masked before scanning, so
  `note <> 'keep AND drop'` is never mistaken for a connector.
- Two dropped groups in a row, where a naive implementation deletes the same `AND` twice.
- A value with no matching group is **refused** by default (`--allow-unknown` to ignore instead),
  so a renamed parameter surfaces as an error rather than a silently unfiltered report.

During development every parameter combination of two sample templates (16 renders in total) was
checked to re-parse under sqlglot. Re-check with your own templates if they use unusual clause shapes.

## Known limits

- A group is recognised by the shape `( :p_name IS NULL OR <predicate> )`. Other conventions
  (`COALESCE(:p, col) = col`, `col = NVL(:p, col)`) are not detected — `--list` shows nothing, which
  is the signal to render that template another way.
- A group nested *inside* another group is not processed separately; the outer group wins.
- Output formatting is tidied (blank lines a dropped group left behind are closed up), not preserved
  byte-for-byte. `../report-pin/`'s default `text` normalization ignores whitespace, so this does not
  move a pin.
