"""Generic data-lineage builder: nodes / edges / column mappings -> CSVs, JSON, interactive HTML, agent-navigable sharded graph.

Two ways to use it:
  1. CSV inputs:   python build_lineage.py build --in <dir> [--in <dir> ...] --out <dir> [--config lineage.json] [--template lineage_template.html]
  2. As a library: from build_lineage import Graph, load_config, write_outputs
                   G = Graph(); G.node(...); G.edge(...); G.column(...); G.inventory(...); write_outputs(G, out_dir, cfg, template)
The parsers that read your sources (job scripts, SQL repos, report exports, catalogs) are project-specific and live outside this file.
"""
import argparse, csv, datetime, hashlib, json, os, re, shutil, sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
TODAY = datetime.date.today().isoformat()

DEFAULT_CONFIG = {
    "title": "Data lineage",
    "howto": "",
    "scope_label": "",
    "types": [["source_file", "Source file", "c3", "rect"], ["catalog_table", "Catalog table", "c3", "circle"],
              ["workflow", "Workflow", "c1", "circle"], ["job", "Job", "c1", "rect"],
              ["table", "Table", "c2", "rect"], ["procedure", "Stored procedure", "c4", "poly"],
              ["view", "View", "c4", "rect"], ["materialized_view", "Materialized view", "c4", "circle"],
              ["report_package", "Report package", "c5", "circle"], ["report", "Report", "c5", "rect"],
              ["app_module", "Application module", "c7", "rect"], ["target_table", "Target table", "c6", "rect"],
              ["target_upstream", "Target upstream / other catalog", "c6", "circle"]],
    "lanes": [[0, "Sources"], [1, "Ingestion"], [2, "Landing / staging"], [2.5, "Curated"], [3, "Procedures / publish"],
              [4, "Views"], [5, "Consumers"], [6, "Target platform"]],
    "layers": {"source_file": 0, "catalog_table": 0, "workflow": 1, "job": 1, "table": 2, "procedure": 3, "view": 4,
               "materialized_view": 4, "report_package": 5, "report": 5, "app_module": 5, "target_table": 6, "target_upstream": 6},
    "target_types": ["target_table", "target_upstream"],
    "report_type": "report",
    "source_file_type": "source_file",
    "default_schema": "",
    "job_prefix": "",
    "via_job_prefix": "job:",
    "via_verified": "strict name verification",
    "via_report_sql": "report SQL",
    "scope_flag_label": "in scope list",
    "source_name": "source",
    "target_name": "target",
    "scope_hops": 4,
    "writer_edge_types": ["writes", "writes_dynamic", "feeds_view"],
    "consumer_edge_types": ["report_uses", "app_uses", "package_uses"],
    "entry_point_types": ["target_table", "workflow", "app_module"],
    "edge_meaning": {},
    "certainty_meaning": {},
    "certainty_classes": {"mapping": [], "fact": [], "lead": []},
}


def load_config(path=None):
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if path:
        with open(path, encoding="utf-8") as f:
            cfg.update(json.load(f))
    return cfg


# ----------------------------------------------------------------------------- graph store
class Graph:
    def __init__(self):
        self.nodes, self.edges, self.column_lineage, self.columns, self.log = {}, {}, [], {}, []

    def say(self, msg):
        self.log.append(msg); print(msg, file=sys.stderr)

    def node(self, nid, ntype, label=None, **attrs):
        nid = nid.strip()
        n = self.nodes.get(nid)
        if n is None:
            n = dict(id=nid, type=ntype, label=label or nid.split("/")[-1], **attrs)
            self.nodes[nid] = n
        else:
            for k, v in attrs.items():
                if v not in (None, "", [], 0) and not n.get(k):
                    n[k] = v
            if label and n["label"] == nid.split("/")[-1]:
                n["label"] = label
        return n

    def edge(self, src, dst, etype, evidence, **attrs):
        src, dst = src.strip(), dst.strip()  # ids are trimmed everywhere, or an edge misses its node
        key = (src, dst, etype)
        e = self.edges.get(key)
        if e is None:
            e = dict(source=src, target=dst, type=etype, evidence=[], **attrs)
            self.edges[key] = e
        if evidence and evidence not in e["evidence"]:
            e["evidence"].append(evidence)
        for k, v in attrs.items():
            if v not in (None, "") and not e.get(k):
                e[k] = v
        return e

    def column(self, target_table, target_column, source_refs, expression, via, evidence):
        """One column-level mapping. source_refs = 'a.b.c;d.e.f' (semicolon separated)."""
        target_table = target_table.strip()
        source_refs = ";".join(x.strip() for x in source_refs.split(";"))
        self.column_lineage.append(dict(target_table=target_table, target_column=target_column, expression=expression,
                                        source_refs=source_refs, via=via, evidence=evidence))

    def inventory(self, table_id, columns):
        """Column inventory for a table node: list of {name, type?, comment?, known_from?[]}."""
        self.columns[table_id.strip()] = columns

    def merge_inventory(self, table_id, columns):
        """Add a later folder's columns to an existing inventory. Matches by name, ignoring case; first spelling and order stay."""
        table_id = table_id.strip()
        have = self.columns.get(table_id)
        if have is None:
            self.columns[table_id] = columns
            return
        by_name = {}
        for c in have:
            by_name.setdefault(c["name"].lower(), c)
        for c in columns:
            mine = by_name.get(c["name"].lower())
            if mine is None:
                have.append(c); by_name[c["name"].lower()] = c
                continue
            for k in ("type", "comment"):
                if c.get(k) and not mine.get(k):
                    mine[k] = c[k]
            for src in c.get("known_from", []):
                if src not in mine.setdefault("known_from", []):
                    mine["known_from"].append(src)


# ----------------------------------------------------------------------------- derived attributes
def finalize(G, cfg):
    lanes, off_lane = sorted(float(l[0]) for l in cfg["lanes"]), []
    for n in G.nodes.values():
        if n.get("layer") in (None, ""):
            n["layer"] = cfg["layers"].get(n["type"], 5)
        n["layer"] = float(n["layer"])
        if lanes and n["layer"] not in lanes:  # the viewer only draws nodes that sit on a lane
            off_lane.append(f"{n['id']} ({n['layer']:g})")
            n["layer"] = min(lanes, key=lambda x: (abs(x - n["layer"]), x))
        if str(n.get("scope_anchor", "")).lower() in ("true", "1", "yes", "y"):
            n["scope_anchor"] = True
        elif n.get("scope_anchor") is not True:
            n.pop("scope_anchor", None)
    scoped = {nid for nid, n in G.nodes.items() if n.get("scope_anchor")}
    scoped |= {nid for nid, n in G.nodes.items() if n["type"] == cfg["report_type"] and str(n.get("scope", "")).lower().startswith(("keep", "in"))}
    adj = defaultdict(set)
    for (s, t, _) in G.edges:
        adj[s].add(t); adj[t].add(s)
    reach, frontier = set(scoped), set(scoped)
    for _ in range(int(cfg["scope_hops"])):
        nxt = set()
        for x in frontier:
            nxt |= adj[x]
        nxt -= reach; reach |= nxt; frontier = nxt
    for nid in reach:
        G.nodes[nid]["in_scope_reach"] = True
    if not scoped:  # no anchors: show everything
        for n in G.nodes.values():
            n["in_scope_reach"] = True
    writers = {t for (s, t, et) in G.edges if et in cfg["writer_edge_types"]}
    consumed = {s for (s, t, et) in G.edges if et in cfg["consumer_edge_types"]}
    no_writer = sorted(nid for nid in consumed - writers if G.nodes.get(nid, {}).get("type") == "table")
    for nid in no_writer:
        G.nodes[nid]["no_writer_found"] = True
    deg = Counter()
    for (s, t, _) in G.edges:
        deg[s] += 1; deg[t] += 1
    for nid, n in G.nodes.items():
        n["degree"] = deg[nid]
    verified = defaultdict(lambda: defaultdict(list))
    for r in G.column_lineage:
        if r["via"] == cfg["via_verified"] and "." in r["source_refs"]:
            t, c = r["source_refs"].rsplit(".", 1)
            verified[t][c].append(f"{r['target_table']}.{r['target_column']}")
    for tid, cols in G.columns.items():
        for c in cols:
            v = verified.get(tid, {}).get(c["name"])
            if v and not c.get("verified_to"):
                c["verified_to"] = sorted(set(v))
    G.say(f"[graph] {len(G.nodes)} nodes, {len(G.edges)} edges; {len(scoped)} scope anchors, {len(reach)} nodes within {cfg['scope_hops']} hops; {len(no_writer)} consumed tables with no writer")
    G.say("[graph] nodes by type: " + ", ".join(f"{k}={v}" for k, v in sorted(Counter(n["type"] for n in G.nodes.values()).items())))
    G.say("[graph] edges by type: " + ", ".join(f"{k}={v}" for k, v in sorted(Counter(e["type"] for e in G.edges.values()).items())))
    if off_lane:
        G.say(f"[warn] {len(off_lane)} node(s) have a layer that is not one of the lanes; moved to the nearest lane (first: {off_lane[:5]})")
    missing = sorted({x for (s, t, _) in G.edges for x in (s, t) if x not in G.nodes})
    if missing:
        G.say(f"[warn] {len(missing)} edge endpoints have no node row (first: {missing[:5]})")


# ----------------------------------------------------------------------------- outputs
def _slug(nid):
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", nid).strip("_")
    h = hashlib.sha1(nid.encode("utf-8")).hexdigest()[:8]
    # a hash also when the id has capitals: ids that differ only in case are one file on macOS and Windows
    return (s[:90] + "_" + h) if (len(s) > 90 or s != nid or s != s.lower()) else s


def write_outputs(G, out_dir, cfg, template_path):
    finalize(G, cfg)
    os.makedirs(out_dir, exist_ok=True)
    nodes = sorted(G.nodes.values(), key=lambda n: (n["layer"], n["type"], n["id"]))
    keys = sorted({k for n in nodes for k in n}, key=lambda k: (k not in ("id", "type", "label", "layer"), k))
    with open(os.path.join(out_dir, "lineage_nodes.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys + ["date_observed"]); w.writeheader()
        for n in nodes:
            w.writerow({**{k: n.get(k, "") for k in keys}, "date_observed": TODAY})
    with open(os.path.join(out_dir, "lineage_edges.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f); w.writerow(["source", "target", "type", "certainty", "n_columns", "evidence", "date_observed"])
        cut = 0
        for e in sorted(G.edges.values(), key=lambda e: (e["type"], e["source"], e["target"])):
            ev = " | ".join(e["evidence"])
            cut += len(ev) > 2000
            w.writerow([e["source"], e["target"], e["type"], e.get("certainty", ""), e.get("n_columns", ""), ev[:2000], TODAY])
        if cut:
            G.say(f"[warn] {cut} edge(s) have more than 2,000 characters of evidence; lineage_edges.csv keeps the first 2,000")
    seen, rows = set(), []
    for r in G.column_lineage:
        k = (r["target_table"], r["target_column"], r["source_refs"], r["via"], r["expression"])
        if k not in seen:
            seen.add(k); rows.append(r)
    with open(os.path.join(out_dir, "column_lineage.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["target_table", "target_column", "expression", "source_refs", "via", "evidence", "date_observed"]); w.writeheader()
        for r in rows:
            w.writerow({**r, "date_observed": TODAY})
    html_cfg = {k: cfg[k] for k in ("types", "lanes", "default_schema", "job_prefix", "via_job_prefix", "via_verified", "via_report_sql",
                                    "target_types", "report_type", "source_file_type", "scope_flag_label", "source_name", "target_name",
                                    "certainty_classes")}
    data = dict(generated=TODAY, title=cfg["title"], howto=cfg["howto"], scope_label=cfg["scope_label"], config=html_cfg,
                nodes=nodes, edges=list(G.edges.values()), column_lineage=rows, columns=G.columns, log=G.log)
    with open(os.path.join(out_dir, "lineage_graph.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    with open(template_path, encoding="utf-8") as f:
        tpl = f.read()
    if "/*__DATA__*/" not in tpl:
        raise SystemExit(f"template {template_path} has no /*__DATA__*/ placeholder")
    # Every "<" is escaped, not just "</": "<!--" followed by "<script" inside a script
    # element also changes how the HTML parser reads it. "<" only occurs inside JSON strings,
    # where < means the same character.
    html = tpl.replace("/*__DATA__*/", "const DATA = " + json.dumps(data, ensure_ascii=False).replace("<", "\\u003c") + ";")
    with open(os.path.join(out_dir, "lineage_graph.html"), "w", encoding="utf-8") as f:
        f.write(html)
    _write_sharded(G, nodes, rows, out_dir, cfg)
    with open(os.path.join(out_dir, "BUILD_LOG.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(G.log))
    G.say(f"[out] {out_dir}: lineage_nodes.csv, lineage_edges.csv, column_lineage.csv ({len(rows)} rows), lineage_graph.json, lineage_graph.html, graph/, BUILD_LOG.txt")


def _write_sharded(G, nodes, rows, out_dir, cfg):
    root = os.path.join(out_dir, "graph"); ndir = os.path.join(root, "nodes")
    if os.path.isdir(ndir):
        shutil.rmtree(ndir, ignore_errors=True)
    path_of = {n["id"]: f"nodes/{n['type']}/{_slug(n['id'])}.json" for n in nodes}
    up, down = defaultdict(list), defaultdict(list)
    for e in G.edges.values():
        rec = dict(type=e["type"], certainty=e.get("certainty", ""), evidence=e["evidence"])
        if e.get("n_columns"):
            rec["n_columns"] = e["n_columns"]
        for side, other, bag in (("source", "target", down), ("target", "source", up)):
            o = G.nodes.get(e[other])
            bag[e[side]].append(dict(id=e[other], path=path_of.get(e[other], ""), node_type=o["type"] if o else "", label=o["label"] if o else e[other], **rec))
    sch = (cfg["default_schema"] or "").lower()
    col_by_target, col_by_source = defaultdict(list), defaultdict(list)
    for r in rows:
        col_by_target[r["target_table"]].append(r)
        for s in filter(None, r["source_refs"].split(";")):
            t = s.rsplit(".", 1)[0]
            col_by_source[t].append(r)
            if sch and not t.lower().startswith(sch):
                col_by_source[sch + t].append(r)
    for n in nodes:
        attrs = {k: v for k, v in n.items() if k not in ("x", "y", "_b")}
        doc = dict(id=n["id"], type=n["type"], label=n["label"], path=path_of[n["id"]], attributes=attrs,
                   upstream=sorted(up[n["id"]], key=lambda r: (r["type"], r["id"])), downstream=sorted(down[n["id"]], key=lambda r: (r["type"], r["id"])),
                   column_lineage=dict(this_table_columns=col_by_target.get(n["id"], [])[:500], feeds_columns_of=col_by_source.get(n["id"], [])[:500]),
                   counts=dict(upstream=len(up[n["id"]]), downstream=len(down[n["id"]]), columns_traced=len(col_by_target.get(n["id"], []))))
        if n["id"] in G.columns:
            doc["columns"] = G.columns[n["id"]]
            doc["counts"]["columns"] = len(doc["columns"])
            doc["counts"]["columns_verified"] = sum(1 for c in doc["columns"] if c.get("verified_to"))
        p = os.path.join(root, path_of[n["id"]]); os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1)
    entry = {"scope_anchors": sorted([dict(id=n["id"], label=n["label"], path=path_of[n["id"]]) for n in nodes if n.get("scope_anchor")], key=lambda d: d["id"]),
             "in_scope_reports": sorted([dict(id=n["id"], label=n["label"], path=path_of[n["id"]]) for n in nodes
                                         if n["type"] == cfg["report_type"] and str(n.get("scope", "")).lower().startswith(("keep", "in"))], key=lambda d: d["id"])}
    for t in cfg["entry_point_types"]:
        entry[t] = sorted([dict(id=n["id"], label=n["label"], path=path_of[n["id"]]) for n in nodes if n["type"] == t], key=lambda d: d["id"])
    entry = {k: v for k, v in entry.items() if v}
    by_type = Counter(n["type"] for n in nodes)
    index = dict(
        name=f"{cfg['title']} (sharded, agent-navigable)", generated=TODAY, builder="build_lineage.py", protocol="GRAPH.md", schema="schema.json",
        how_to_navigate=["Start here. Pick an entry point below (or resolve any node id through paths.json).",
                         "Read nodes/<type>/<slug>.json. Follow upstream[] toward sources and downstream[] toward consumers and targets.",
                         "Each hop carries type, certainty and evidence. Only the certainties listed under certainty_classes.mapping are mappings; everything else is provenance or an unconfirmed lead.",
                         "Stop at a target or a source node. Never infer an edge that is not in a file."],
        layers={str(l[0]): l[1] + " (" + ", ".join(t for t, lv in cfg["layers"].items() if float(lv) == float(l[0])) + ")" for l in cfg["lanes"]},
        node_types=dict(sorted(by_type.items())),
        edge_types={k: dict(count=v, meaning=cfg["edge_meaning"].get(k, "")) for k, v in sorted(Counter(e["type"] for e in G.edges.values()).items())},
        certainty_vocabulary={k: dict(count=v, meaning=cfg["certainty_meaning"].get(k, "")) for k, v in sorted(Counter(e.get("certainty", "") for e in G.edges.values()).items())},
        certainty_classes=cfg["certainty_classes"],
        counts=dict(nodes=len(nodes), edges=len(G.edges), column_lineage_rows=len(rows), no_writer_found=sum(1 for n in nodes if n.get("no_writer_found")),
                    tables_with_columns=len(G.columns), columns=sum(len(v) for v in G.columns.values())),
        entry_points=entry, id_to_path="paths.json")
    with open(os.path.join(root, "index.json"), "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=1)
    with open(os.path.join(root, "paths.json"), "w", encoding="utf-8") as f:
        json.dump(path_of, f, ensure_ascii=False, indent=0)
    with open(os.path.join(root, "schema.json"), "w", encoding="utf-8") as f:
        json.dump(SCHEMA, f, indent=1)
    with open(os.path.join(root, "GRAPH.md"), "w", encoding="utf-8") as f:
        f.write(_graph_md(cfg, index))
    G.say(f"[graph/] {len(nodes)} node files, index.json with {sum(len(v) for v in entry.values())} entry points, paths.json, schema.json, GRAPH.md")


SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "lineage sharded graph",
    "$defs": {
        "neighbour": {"type": "object", "required": ["id", "path", "type", "certainty", "evidence"],
                      "properties": {"id": {"type": "string"}, "path": {"type": "string"}, "node_type": {"type": "string"}, "label": {"type": "string"},
                                     "type": {"type": "string"}, "certainty": {"type": "string"}, "evidence": {"type": "array", "items": {"type": "string"}}, "n_columns": {"type": ["integer", "string"]}}},
        "column_row": {"type": "object", "required": ["target_table", "target_column", "source_refs", "via"],
                       "properties": {"target_table": {"type": "string"}, "target_column": {"type": "string"}, "expression": {"type": "string"},
                                      "source_refs": {"type": "string", "description": "semicolon-separated table.column refs"}, "via": {"type": "string"}, "evidence": {"type": "string"}}},
        "node_file": {"type": "object", "required": ["id", "type", "label", "path", "attributes", "upstream", "downstream", "counts"],
                      "properties": {"id": {"type": "string"}, "type": {"type": "string"}, "label": {"type": "string"}, "path": {"type": "string"}, "attributes": {"type": "object"},
                                     "upstream": {"type": "array", "items": {"$ref": "#/$defs/neighbour"}}, "downstream": {"type": "array", "items": {"$ref": "#/$defs/neighbour"}},
                                     "column_lineage": {"type": "object", "properties": {"this_table_columns": {"type": "array", "items": {"$ref": "#/$defs/column_row"}}, "feeds_columns_of": {"type": "array", "items": {"$ref": "#/$defs/column_row"}}}},
                                     "columns": {"type": "array", "items": {"type": "object", "required": ["name"], "properties": {"name": {"type": "string"}, "type": {"type": "string"}, "comment": {"type": "string"}, "known_from": {"type": "array"}, "verified_to": {"type": ["array", "null"]}}}},
                                     "counts": {"type": "object"}}},
        "index": {"type": "object", "required": ["name", "generated", "layers", "node_types", "edge_types", "certainty_vocabulary", "counts", "entry_points", "id_to_path"]}},
}


def _graph_md(cfg, index):
    cls = cfg["certainty_classes"]
    row = lambda k, v: f"| `{k}` | {v.get('count', '')} | {v.get('meaning', '')} |"
    return f"""# GRAPH.md - how an agent traverses this lineage graph

Generated by `build_lineage.py` on {TODAY}; do not edit files under `graph/` by hand (they are overwritten on every build).

## Files

| File | Purpose |
|---|---|
| `index.json` | **Root map. Always read first.** Layers, node types, edge types, certainty vocabulary, counts and *entry points* (scope anchors, in-scope reports, {', '.join(cfg['entry_point_types'])}), each with the path of its node file. |
| `paths.json` | `node id -> node file path` for every node, when you already know an id. |
| `nodes/<type>/<slug>.json` | One file per node. `upstream[]` / `downstream[]` list the neighbours with the edge `type`, `certainty`, `evidence[]` and the neighbour's `path`, so a hop is one file read. `column_lineage.this_table_columns` = how this table's columns are built; `column_lineage.feeds_columns_of` = which downstream columns this table feeds. `columns[]` = the table's column inventory (`name`, `type`, `comment`, `known_from[]`, `verified_to[]` = the {cfg['target_name']} column(s) verified by the `{cfg['via_verified']}` rule, or null). |
| `schema.json` | JSON Schema for `index.json` and the node files. |

File names are slugs of the node id (plus a short hash when the id has unsafe characters); resolve them through `paths.json` or the `path` field of any neighbour.

## Traversal protocol

1. **Enter at `index.json`.** Choose the entry point that matches the question. Do not grep `nodes/`.
2. **Read the node file.** Its `attributes` tell you what it is (`scope_anchor`, `no_writer_found`, and whatever the builder recorded).
3. **Go upstream for provenance** (`upstream[]`): table -> job (`writes`) -> source file (`reads`). A procedure's upstream are the tables its body reads.
4. **Go downstream for consumers and targets** (`downstream[]`): reports, packages, application modules, and {cfg['target_name']} tables.
5. **Use `column_lineage`** when the question is about one column: `this_table_columns` gives `target_column <- source_refs` with the expression and the evidence.
6. **Stop** at a {cfg['target_name']} node or a source node. Nodes flagged `no_writer_found` have no known producer; say so rather than guessing.

## Reading certainty - the rule that matters

| Class | Certainty values | What you may say |
|---|---|---|
| **Mapping** | {', '.join(f'`{c}`' for c in cls.get('mapping', [])) or '(none declared in config)'} | "source X.c is {cfg['target_name']} Y.c" |
| **Provenance (fact)** | {', '.join(f'`{c}`' for c in cls.get('fact', [])) or '(none declared in config)'} | "X is written by job J from extract E"; "report R reads X" |
| **Lead (unconfirmed)** | {', '.join(f'`{c}`' for c in cls.get('lead', [])) or '(none declared in config)'} | "X probably corresponds to Y; confirm with the owner". Never present as a mapping. |

### Edge types in this build

| Edge | Count | Meaning |
|---|---|---|
{chr(10).join(row(k, v) for k, v in index['edge_types'].items())}

### Certainty values in this build

| Certainty | Count | Meaning |
|---|---|---|
{chr(10).join(row(k, v) for k, v in index['certainty_vocabulary'].items())}

Every node and edge was observed on the `generated` date in `index.json`.
"""


# ----------------------------------------------------------------------------- CSV inputs
def _rows(path):
    csv.field_size_limit(min(sys.maxsize, 2 ** 31 - 1))  # long evidence cells; the default limit is 128 KB
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        return [{k: v for k, v in r.items() if k is not None} for r in csv.DictReader(f)]


def load_csv_inputs(in_dir, G):
    earlier = {nid: n["type"] for nid, n in G.nodes.items()}  # nodes from folders loaded before this one
    clashes = []
    for r in _rows(os.path.join(in_dir, "nodes.csv")):
        if r["id"].strip() in earlier and earlier[r["id"].strip()] != r["type"]:
            clashes.append((r["id"].strip(), earlier[r["id"].strip()], r["type"]))
        attrs = {k: v for k, v in r.items() if k not in ("id", "type", "label") and v not in (None, "")}
        if r["id"].strip() in earlier:
            # a node's known_from means "only these sources vouch for it": it survives only if every folder that has the node says the same
            have = G.nodes[r["id"].strip()].get("known_from")
            if have and have != attrs.get("known_from"):
                del G.nodes[r["id"].strip()]["known_from"]
            attrs.pop("known_from", None)
        G.node(r["id"], r["type"], r.get("label") or None, **attrs)
    for r in _rows(os.path.join(in_dir, "edges.csv")):
        extra = {k: v for k, v in r.items() if k not in ("source", "target", "type", "evidence") and v not in (None, "")}
        for ev in (r.get("evidence") or "").split(" | "):
            G.edge(r["source"], r["target"], r["type"], ev.strip(), **extra)
    for r in _rows(os.path.join(in_dir, "column_lineage.csv")):
        G.column(r["target_table"], r["target_column"], r.get("source_refs", ""), r.get("expression", ""), r.get("via", ""), r.get("evidence", ""))
    inv = defaultdict(list)
    for r in _rows(os.path.join(in_dir, "columns.csv")):
        c = dict(name=r["name"])
        for k in ("type", "comment"):
            if r.get(k):
                c[k] = r[k]
        if r.get("known_from"):
            c["known_from"] = [x for x in r["known_from"].split(";") if x]
        inv[r["table_id"].strip()].append(c)
    for tid, cols in inv.items():
        if tid in G.columns:
            G.merge_inventory(tid, cols)
        else:
            G.inventory(tid, cols)
    if clashes:
        shown = "; ".join(f"{i} ({a} kept, {b} ignored)" for i, a, b in clashes[:5])
        G.say(f"[warn] {in_dir}: {len(clashes)} node(s) already loaded with another type; the earlier folder wins (first: {shown})")
    G.say(f"[in] {in_dir}: {len(G.nodes)} nodes, {len(G.edges)} edges, {len(G.column_lineage)} column rows, {len(G.columns)} column inventories")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="build all outputs from CSV inputs")
    b.add_argument("--in", dest="in_dirs", action="append", required=True, metavar="DIR",
                   help="folder with nodes.csv, edges.csv [, column_lineage.csv, columns.csv]. Repeat to merge several folders; "
                        "pass the most authoritative folder first (a catalog harvest before a report workbook), because it wins on node type and edge certainty")
    b.add_argument("--out", dest="out_dir", required=True)
    b.add_argument("--config", default=None, help="JSON overriding DEFAULT_CONFIG (see lineage.json)")
    b.add_argument("--template", default=os.path.join(HERE, "lineage_template.html"))
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    G = Graph()
    G.say(f"build_lineage.py {datetime.datetime.now().isoformat(timespec='seconds')} in={','.join(a.in_dirs)} out={a.out_dir} config={a.config or 'defaults'}")
    for d in a.in_dirs:
        if not os.path.isfile(os.path.join(d, "nodes.csv")):
            raise SystemExit(f"build_lineage.py: --in folder {d} does not exist or has no nodes.csv")
    for d in a.in_dirs:
        load_csv_inputs(d, G)
    write_outputs(G, a.out_dir, cfg, a.template)


if __name__ == "__main__":
    main()
