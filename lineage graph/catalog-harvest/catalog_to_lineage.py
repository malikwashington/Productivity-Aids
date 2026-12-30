"""Convert catalog harvest folders into the nodes.csv / edges.csv / columns.csv inputs of build_lineage.py.

Answers: "which tables feed which views and procedures, read from the deployed DDL?"

Usage:
    python catalog_to_lineage.py --catalog <harvest folder> [--catalog <another>] --out <lineage input folder>
    python "<lineage folder>/build_lineage.py" build --in <lineage input folder> --out <graph folder> --config <lineage config>.json

Chain: harvest_redshift_catalog.py / harvest_pg_catalog.py -> this script -> build_lineage.py.

Nodes : every table (type table), view (view), materialized view (materialized_view), procedure / function (procedure),
        and external-table location (source_file). Ids are schema.object, lower case.
Edges : table -> view            feeds_view   (object referenced in the view DDL)
        table -> procedure       reads        (object referenced in the body)
        procedure -> table       writes       (INSERT INTO / UPDATE / MERGE INTO / DELETE FROM / TRUNCATE / COPY target)
        location -> external tbl reads        (external table location)
        certainty is "catalog DDL (deployed)" or "catalog metadata"; add both to certainty_classes.fact in your config.
Only references to objects present in the harvested catalogs become edges, so names in comments or strings that are
not catalog objects are ignored; references across harvests resolve when several --catalog folders are given.
"""
import argparse, csv, json, os, re, sys
from collections import OrderedDict

NAME = r'"?([A-Za-z_][\w$]*)"?'
REF_RE = re.compile(NAME + r'\s*\.\s*' + NAME + r'(?:\s*\.\s*' + NAME + ')?')  # schema.object or db.schema.object
WRITE_RE = re.compile(r'\b(?:insert\s+into|update|merge\s+into|delete\s+from|truncate(?:\s+table)?|copy)\s+', re.I)
DDL = 'catalog DDL (deployed)'
META = 'catalog metadata'


def read(folder, name):
    p = os.path.join(folder, name)
    if not os.path.exists(p):
        return []
    with open(p, encoding='utf-8-sig', newline='') as f:
        rows = list(csv.DictReader(f))
    return [] if rows and list(rows[0].keys()) == ['note'] else rows


def oid(schema, name):
    return f'{schema}.{name}'.lower()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--catalog', action='append', required=True, help='a harvest output folder (repeatable)')
    ap.add_argument('--out', required=True, help='folder for nodes.csv, edges.csv, columns.csv')
    a = ap.parse_args(argv)

    nodes, columns, bodies = OrderedDict(), OrderedDict(), []
    edges = OrderedDict()

    def node(i, typ, **attrs):
        n = nodes.setdefault(i, dict(id=i, type=typ, label=i.split('.', 1)[-1]))
        for k, v in attrs.items():
            if v not in (None, '') and not n.get(k):
                n[k] = v

    def edge(s, t, typ, cert, ev):
        if s == t:
            return
        e = edges.setdefault((s, t, typ), dict(source=s, target=t, type=typ, certainty=cert, evidence=[]))
        if ev not in e['evidence']:
            e['evidence'].append(ev)

    for folder in a.catalog:
        summ = {}
        if os.path.exists(os.path.join(folder, 'summary.json')):
            with open(os.path.join(folder, 'summary.json'), encoding='utf-8') as fh:
                summ = json.load(fh)
        src = f"{summ.get('kind', 'catalog')}:{summ.get('database', '')}:{summ.get('env', os.path.basename(folder))}"
        for r in read(folder, 'tables.csv'):
            typ = 'view' if 'VIEW' in (r.get('table_type') or '').upper() else 'table'
            node(oid(r['table_schema'], r['table_name']), typ, schema=r['table_schema'], system=src)
        for r in read(folder, 'views.csv'):
            typ = 'materialized_view' if 'MATERIALIZED' in (r.get('kind') or '').upper() else 'view'
            i = oid(r['table_schema'], r['table_name'])
            node(i, typ, schema=r['table_schema'], system=src)
            nodes[i]['type'] = typ
            bodies.append((i, 'view', r.get('definition') or '', f'{src} {r.get("kind") or "view"} definition {i}'))
        for fname, col in (('procedures.csv', 'procedure_name'), ('functions.csv', 'function_name')):
            for r in read(folder, fname):
                i = oid(r['schema_name'], r[col])
                node(i, 'procedure', schema=r['schema_name'], system=src)
                bodies.append((i, 'procedure', r.get('definition') or '', f'{src} {fname[:-5]} body {i}'))
        for r in read(folder, 'external_tables.csv'):
            i = oid(r['table_schema'], r['table_name'])
            node(i, 'table', schema=r['table_schema'], system=src, location=r.get('location'))
            if r.get('location'):
                node(r['location'], 'source_file', label=r['location'].rstrip('/').rsplit('/', 1)[-1])
                edge(r['location'], i, 'reads', META, f'{src} svv_external_tables {i}')
        for r in read(folder, 'columns.csv'):
            key = (oid(r['table_schema'], r['table_name']), r['column_name'].lower())
            c = columns.setdefault(key, dict(table_id=key[0], name=r['column_name'], type=r.get('data_type', ''),
                                             comment='', known_from=src))
            if src not in c['known_from'].split(';'):  # the same column in another catalog: listed once
                c['known_from'] += ';' + src
        for r in read(folder, 'table_comments.csv'):
            i = oid(r['table_schema'], r['table_name'])
            if i in nodes:
                nodes[i].setdefault('comment', r.get('description') or '')

    for i, kind, body, ev in bodies:
        write_at = {m.end() for m in WRITE_RE.finditer(body)}  # where a written name starts
        for m in REF_RE.finditer(body):
            a_, b_, c_ = m.group(1, 2, 3)
            # three parts: db.schema.object when that is a known object, else schema.object.column
            ref = oid(b_, c_) if c_ and oid(b_, c_) in nodes else oid(a_, b_)
            if ref not in nodes or ref == i:
                continue
            if kind == 'view':
                edge(ref, i, 'feeds_view', DDL, ev)
            elif m.start() in write_at:
                edge(i, ref, 'writes', DDL, ev)
            else:  # a procedure that also reads a table it writes gets both edges
                edge(ref, i, 'reads', DDL, ev)

    os.makedirs(a.out, exist_ok=True)
    keys = list(OrderedDict.fromkeys(k for n in nodes.values() for k in n))
    with open(os.path.join(a.out, 'nodes.csv'), 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=keys); w.writeheader(); w.writerows(nodes.values())
    with open(os.path.join(a.out, 'edges.csv'), 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=['source', 'target', 'type', 'certainty', 'n_columns', 'evidence']); w.writeheader()
        for e in edges.values():
            w.writerow(dict(e, n_columns='', evidence=' | '.join(e['evidence'])))
    with open(os.path.join(a.out, 'columns.csv'), 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=['table_id', 'name', 'type', 'comment', 'known_from']); w.writeheader(); w.writerows(columns.values())
    print(f'{len(nodes)} nodes, {len(edges)} edges, {len(columns)} columns -> {a.out}')


if __name__ == '__main__':
    sys.exit(main())
