# Lineage graph template

A reusable kit for showing and searching end-to-end data lineage: sources -> jobs -> tables -> procedures / views -> consumers (reports, applications) -> target platform. Every edge carries its evidence (file and line, job argument, query receipt) and a certainty label, and nothing is inferred beyond what the evidence says. Project-specific names live in a config file and in the input CSVs, never in the template or the builder.

## Files

| File | What it is |
|---|---|
| `lineage_template.html` | The self-contained interactive viewer shell. One placeholder line, `/*__DATA__*/`, is replaced by `const DATA = {...};` at build time. Search, type-filter chips, "in-scope only" toggle, click = highlight upstream + downstream with the evidence of every edge, double-click = centre, per-column mapping panel, table view for export / accessibility, light and dark. Node types, lane names, schema prefix and vocabulary come from `DATA.config`; you should not need to edit the HTML per project. |
| `build_lineage.py` | Generic builder (standard library only, Python 3.9+). Reads `nodes.csv`, `edges.csv`, optionally `column_lineage.csv` and `columns.csv`; derives layers, scope reach, `no_writer_found`, degree and column verification; writes the outputs listed below. Also importable as a library when a project-specific parser produces the graph directly. |
| `lineage.json` | Example config. Copy and edit per project: title, "How to read" text, node types (id, label, colour, shape), lanes, type -> lane, which types are the *target* platform, which type is a *report*, the schema prefix for bare table names, the `via` vocabulary for column mappings, edge / certainty meanings and the three certainty classes (mapping / fact / lead). Every key is optional; missing keys fall back to `DEFAULT_CONFIG` in the script. |
| `example/` | A 16-node toy graph (CRM + ERP extracts -> two jobs -> a warehouse -> a view -> a report package, two reports, an app module -> two lakehouse tables). Run it first to see every feature working. `example/out/` is generated and can be deleted. |

## Feeders

These produce the input CSVs from real systems. Each script's header gives its options.

| Folder | Reads | Then |
|---|---|---|
| `catalog-harvest/` | Postgres or Redshift catalog tables, never row data | `catalog_to_lineage.py` writes `nodes.csv`, `edges.csv` and `columns.csv` |
| `glue-inventory/` | AWS Glue workflows, jobs, triggers and crawlers | `glue_to_lineage.py` writes `nodes.csv` and `edges.csv` |
| `sttm-extract/` | A source-to-target mapping workbook | `extract_sttm.py` writes flat CSVs, then `sttm_to_lineage.py` writes `nodes.csv`, `edges.csv`, `column_lineage.csv` and `columns.csv`. Report SQL that parsed in full is a fact; partial report SQL and the workbook's own mapping rows are leads (`report SQL (partial, not verified)`, `mapping workbook (not verified)`) |

To combine feeders, repeat `--in` with the most authoritative folder first. It wins on node type and edge certainty, and a type conflict is logged as `[warn]`:

```bash
python sttm-extract/sttm_to_lineage.py --sttm sttm_out --out lineage_in/sttm --default-schema warehouse
python build_lineage.py build --in lineage_in/catalog --in lineage_in/sttm --out graph --config lineage.json
```

If two workbooks have a tab and a report with the same name, put both extract folders through one converter run (`--sttm a --sttm b`), not two runs merged by `--in`: the report ids would be the same and the reports would merge. Within one run the first folder wins: the later same-named reports, and their tables, columns and edges, are left out, and the output names the first few.

Set the SQL dialect of each query tab in the `sttm-extract` config. The default is Redshift, and SQL Server queries read as Redshift can name a column that does not exist.

## Run

```bash
python build_lineage.py build --in example --out example/out --config lineage.json
# then open example/out/lineage_graph.html in a browser
```

`--template` defaults to the `lineage_template.html` next to the script.

## Outputs (in `--out`)

| File | Contents |
|---|---|
| `lineage_graph.html` | The interactive graph, self-contained (template + data). |
| `lineage_nodes.csv` | One row per node: every input attribute plus the derived `layer`, `scope_anchor`, `in_scope_reach`, `no_writer_found`, `degree`, `date_observed`. UTF-8 with BOM so Excel opens it. |
| `lineage_edges.csv` | One row per edge: source, target, type, certainty, n_columns, evidence (`\|`-joined), date_observed. |
| `column_lineage.csv` | Column-level rows, de-duplicated. |
| `lineage_graph.json` | Everything in one JSON (what the HTML embeds). |
| `graph/` | **Agent-navigable sharded graph**: `index.json` (root map: layers, vocabularies, counts, entry points), `paths.json` (id -> file), `nodes/<type>/<slug>.json` (one file per node with upstream / downstream neighbours, evidence, column lineage and column inventory), `schema.json`, `GRAPH.md` (traversal protocol, generated from the config). An agent answers a provenance question in ~3 small reads instead of loading the whole JSON. |
| `BUILD_LOG.txt` | Counts and warnings from the build (also inside the JSON as `log`). |

## Input CSVs

All files are UTF-8 (BOM tolerated). Quote any cell that contains a comma.

### `nodes.csv` (required)

| Column | Meaning |
|---|---|
| `id` | Stable, unique business name, e.g. `warehouse.dim_account`, `job:acme-load-dim-account`, `report:Sales:R010 Sales by account`, `s3://bucket/path`. Edges and column refs point at these ids. Table ids should be `schema.table` (or `catalog.schema.table`) so column refs resolve. |
| `type` | One of the type ids in the config `types` list. |
| `label` | Display name (defaults to the last `/` segment of the id). |
| `layer` | Optional lane override (a number from the `lanes` list, e.g. `2` for landing vs `2.5` for curated). Otherwise `layers[type]`. |
| `scope_anchor` | `true` for the objects the analysis is about (e.g. the tables on a scope list). Anchors and in-scope reports seed the scope reach. |
| `scope` | For report nodes: a value starting with `Keep` or `In` marks the report in scope; anything else (e.g. `Retired`) is out. |
| any other column | Kept as a node attribute and shown in the side panel (e.g. `schema`, `workflow`, `system`, `data_product`, `owner`, `note`). Empty cells are dropped. |

### `edges.csv` (required)

| Column | Meaning |
|---|---|
| `source`, `target` | Node ids. Direction = data flow: source file -> job -> table -> view -> report / app -> target table. |
| `type` | Edge vocabulary, free but consistent; the config `edge_meaning` documents each value. Types matching `candidate`, `row_shape` or `dynamic` are drawn dashed, and so are edges whose certainty is in the config's `certainty_classes.lead`. The config `writer_edge_types` / `consumer_edge_types` drive the `no_writer_found` flag. |
| `certainty` | Where the edge was read from. Edges whose certainty matches `job argument` can be hidden with the toggle. Classify every value in the config `certainty_classes` as *mapping*, *fact* or *lead*. |
| `n_columns` | Optional, for table -> target mappings. |
| `evidence` | File:line, argument, receipt... Several items separated by ` \| ` become separate evidence entries. Repeated (source, target, type) rows merge their evidence. |

### `column_lineage.csv` (optional)

| Column | Meaning |
|---|---|
| `target_table`, `target_column` | The column being built (a table node id, or a report node id when the "column" is a report attribute). |
| `source_refs` | `table.column` refs separated by `;`. Bare `table.column` (no schema) is also tried with the config `default_schema` prefix, and against the source files the producing job reads. |
| `expression` | The SELECT-list expression, if known. |
| `via` | How the row was obtained. Three values are special: rows whose `via` starts with `via_job_prefix` (default `job:`) are job SELECT-list parses and show as *traced*; `via_verified` (default `strict name verification`) marks source -> target column pairs verified both ways and fills `verified_to` on the source column; `via_report_sql` (default `report SQL`) marks report attribute <- column rows and powers "used by N report(s)". |
| `evidence` | File:line or workbook cell. |

### `columns.csv` (optional)

| Column | Meaning |
|---|---|
| `table_id` | Node id of the table. |
| `name` | Column name. |
| `type`, `comment` | Optional; shown for target-platform tables. |
| `known_from` | Optional `;`-separated list of the files that list the column. |

## Using it from a parser instead of CSVs

```python
import sys; sys.path.insert(0, r"C:\path\to\lineage graph")
from build_lineage import Graph, load_config, write_outputs

cfg = load_config("my_project.json")
G = Graph()
G.node("warehouse.dim_account", "table", schema="warehouse", scope_anchor=True)
G.node("job:acme-load-dim-account", "job", workflow="acme-nightly")
G.edge("job:acme-load-dim-account", "warehouse.dim_account", "writes", "scripts/load_dim_account.py:120", certainty="script")
G.column("warehouse.dim_account", "account_id", "accounts.id", "acct.id", "job:acme-load-dim-account", "scripts/load_dim_account.py:95")
G.inventory("warehouse.dim_account", [dict(name="account_id", known_from=["field list"])])
write_outputs(G, "out", cfg, r"C:\path\to\lineage graph\lineage_template.html")
```

`Graph.node` merges attributes on repeat calls (first non-empty value wins); `Graph.edge` merges evidence per (source, target, type).

## Conventions worth keeping

* **Evidence on every edge.** If you cannot name the file / line / receipt, the edge is a *lead* and its certainty must say so.
* **Only one certainty class is a mapping.** Agents and readers may say "X is Y" only for edges / column rows in the `mapping` class; everything else is provenance or a lead.
* **Ids are business names, not surrogates**, so a node file in `graph/` can be found from any document that mentions the object.
* **Nothing under the output folder is hand-edited**; change the inputs or the config and rebuild.
* Keep per-project inputs and config in the project folder, and this kit unchanged; when you improve the template or the builder here, every future project gets it.
