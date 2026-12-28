# Knowledge Pack

Build a browsable markdown knowledge pack from relational CSVs, with a version manifest that counts
what it produced.

**Technology:** Python 3.9+ (standard library only)

## Why

Answers *"what does this semantic layer / catalog / registry contain, in a form a person or an agent
can read without querying anything?"*

Metadata arrives as CSVs — one row per view, one row per column, one row per join. That is
unreadable as CSV and unmaintainable as hand-written markdown. This generates one page per object
with its child rows as tables, an `INDEX.md` that groups them, and a `VERSION.json` whose counts are
an **assertion you can diff build over build**.

It's the relational-CSV counterpart to the report-profile module's `profile_reports.py`, which does the
same job from SQL files, and it keeps that tool's convention: generation is deterministic, and a
hand-written block survives every re-run.

## Usage

```bash
python knowledge_pack.py build  --config pack.json --data-dir data --out-dir out
python knowledge_pack.py verify --config pack.json --data-dir data --out-dir out   # CI: exit 1 on drift
python knowledge_pack.py counts --config pack.json --data-dir data                 # manifest only
python knowledge_pack.py build  --config pack.json --data-dir data --out-dir out --prune
```

| Command | Does |
|---|---|
| `build` | writes the pack; reports pages written, unchanged, and hand-written pages left alone |
| `verify` | rebuilds in memory and compares with disk and with `VERSION.json`; exit 1 on any difference |
| `counts` | prints what the manifest would say and writes nothing |
| `--prune` | on build, deletes *generated* pages whose row is gone from the CSVs (never hand-written ones) |

## Output

```
out/
  INDEX.md            every page, grouped, one-line summary each
  VERSION.json        knowledge_version, generated_at, counts, per-CSV rows + sha256
  views/<slug>.md     one page per row of views.csv
  metrics/<slug>.md   one page per row of metric_views.csv
```

A page carries its facts, then one table per section, then a notes block:

```markdown
# c.s.v_order

**Order** in package Sales, status draft.

- **Status:** draft
- **Grain:** one row per order

## Columns (3)

| Column | Business name | Definition | Type | Source |
|---|---|---|---|---|
| `order_id` | Order ID | Unique identifier for the order. | string | raw.order_master.ord_id |

## Notes

<!-- notes:start -->
Status is unreliable before 2024; the source system backfilled it.
<!-- notes:end -->
```

### VERSION.json

```json
{
  "pack": "Test pack",
  "knowledge_version": "pack-0042ab88df49",
  "generated_at": "2026-12-15T21:13:37Z",
  "counts": {"views": 3, "columns": 7, "joins": 1, "measures": 2, "glossary_terms": 2, "files": 5},
  "sources": {"views.csv": {"rows": 3, "sha256": "05ee84fa…"}}
}
```

`knowledge_version` is content-addressed — a hash over every generated file — so it moves **if and
only if** the content moves. That makes it quotable: an answer can cite the pack version it was read
from, and you can prove which build that was.

## Config

Copy `knowledge-pack.example.json`.

| Key | Meaning |
|---|---|
| `pack`, `description`, `lead` | pack name and the blurb at the top of `INDEX.md` |
| `data_dir` | default CSV folder, relative to the config (overridden by `--data-dir`) |
| `page_sets[]` | one per kind of page |
| `extra_counts` | `{"label": "file.csv"}` — counted in the manifest and listed in the index |

Per page set:

| Key | Meaning |
|---|---|
| `name`, `index_heading`, `dir` | id, index heading, output subfolder |
| `source`, `id_column` | the CSV and the column that identifies a page |
| `title`, `lead`, `summary` | `{field}` templates — title, opening line, index one-liner |
| `group_by` | field to group the index under (e.g. `package`) |
| `facts[]` | `{"label": "Status", "field": "status"}` bullets under the lead |
| `sections[]` | child tables, below |
| `slug` | `{field}` template for the filename (default: the id) |

Per section:

| Key | Meaning |
|---|---|
| `heading`, `source` | table heading and the child CSV |
| `match` | child column(s) matched against the page id — a list means *either side* (joins) |
| `columns[]` | `{"field", "header", "code": true}` in display order |
| `sort` | child column to sort by (numeric when it parses as a number) |
| `count_as` | name this CSV's row count under, in the manifest |
| `hide_when_empty` | default true; false prints the heading with `empty_note` |
| `show_count` | default true; appends `(n)` to the heading |

`{field}` substitution is literal and forgiving: an unknown or empty field becomes `""`.

## Dependencies

`verify` compares each generated page, and finds pages whose row has gone, through `generated_artifact` in the `artifacts` lib, found by name through `_kitpath.py`. A missing lib exits 2. `_kitpath.py` is a copy of the registry's, because this folder is vendored on its own and has to find the registry from where it sits (drift group `kitpath`). A CRLF checkout does not count as stale.

## Safety and re-runs

- A page **without** the generator marker is never overwritten — `build` reports it as *left alone*,
  and `verify` reports it as *not checked* rather than stale. Promoting a page to hand-maintained is
  therefore just deleting its marker line.
- Content between `<!-- notes:start -->` and `<!-- notes:end -->` is carried into the regenerated
  page. The `## Notes` heading sits outside the markers, so it can't be duplicated.
- Table cells are made safe: `|` escaped, embedded newlines folded to `<br>`, runs of whitespace
  collapsed. A definition containing a pipe can't break the table.
- Slugs are lowercased and non-alphanumerics collapsed; a collision or an over-long id gets an
  8-character content hash suffix, so two objects never land in one file.

## Known limits

- `count_as` counts **rows in the CSV**, not rows reachable from a page. Drop an object from
  `views.csv` and `columns` stays where it was until its rows leave `columns.csv` too. That is the
  honest reading of a source row count — but it is not a per-page total.
- A child row matching no page is silently unused. Pair with `../kb-id/` or a join check if you need
  orphaned-row detection.
- `verify` compares rendered text, so changing the config (a new column, a renamed heading) reports
  every page as `STALE`. That is correct — the pack no longer matches its definition — but expect a
  wall of output on the build after a config edit.
