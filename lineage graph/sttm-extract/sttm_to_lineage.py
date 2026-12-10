"""Convert extract_sttm.py output into the nodes.csv / edges.csv / column_lineage.csv / columns.csv inputs of build_lineage.py.

Answers: "which tables does each report read, which report columns trace to which table columns, and which
tables does the mapping workbook say each report package is built on?"

Usage:
    python sttm_to_lineage.py --sttm <extract folder> [--sttm <another>] --out <lineage input folder> [--default-schema NAME]
    python "../build_lineage.py" build --in <catalog folder> --in <lineage input folder> --out <graph folder> --config <lineage config>.json

Chain: extract_sttm.py -> this script -> build_lineage.py. Pass the catalog folder first to the builder: it wins on node type
and edge certainty, and this feeder never knows whether a table is a view.

Nodes : tables (type table), reports (report, id report:<tab>:<name>; " #<report_seq>" is added when the name repeats
        on the tab) and report packages (report_package, id pkg:<package>, or the tab name when no package is set).
Edges : table -> report   report_uses   certainty "report SQL" when the report's sql_status is ok, otherwise
                                        "report SQL (partial, not verified)"
        table -> package  package_uses  certainty "mapping workbook (not verified)"
Column rows: report columns (via "report SQL") only from reports whose SQL parsed in full; mapping-workbook rows
        (via "mapping workbook (not verified)") from the business-name / source-field cells.
Report nodes carry sql_status, report_seq and, when the extract has it, not_analysed (why the statement was only partly
        traced); the summary counts reports by reason. Tables that only the mapping workbook vouches for carry known_from =
        "mapping workbook (not verified)".
Not guessed: refs that start with "?" or "(pseudo-column)", refs with no table, and table or field cells in the mapping
        tabs that are not plain identifiers are dropped and counted in the printed summary.
Table ids are lower case schema.table (a three-part name keeps its last two parts). A bare name gets --default-schema
        when given; otherwise it stays bare and the summary says how many.
Needs an extract made after report_seq was added to the per-report CSVs; older ones exit with a message.
Standard library only.
"""
import argparse, csv, json, os, re, sys
from collections import Counter, OrderedDict

MAPPING_CERT = 'mapping workbook (not verified)'  # edge certainty and column via
SQL_OK = 'report SQL'
SQL_PARTIAL = 'report SQL (partial, not verified)'
PER_REPORT = ('sttm_report_columns.csv', 'sttm_report_tables.csv', 'sttm_report_joins.csv', 'sttm_report_filters.csv')

IDENT = r'(?:"[^".]+"|[A-Za-z_][\w$]*)'
TABLE_CELL_RE = re.compile(rf'^{IDENT}(?:\s*\.\s*{IDENT}){{0,2}}$')
FIELD_CELL_RE = re.compile(rf'^{IDENT}$')
WIDE_FIELD_RE = re.compile(r'^[A-Za-z0-9_$#]+$')
PLACEHOLDERS = {'tbd', 'n/a', 'na', 'none', 'unknown'}
WB_LABEL = 'mapping workbook (not verified)'
FIELD_SPLIT_RE = re.compile(r'[,;\n\r]+')


def fail(msg):
    sys.exit(f'sttm_to_lineage: {msg}')


def read(folder, name, required_cols=()):
    """Rows of one CSV, or None when the file is missing."""
    p = os.path.join(folder, name)
    if not os.path.exists(p):
        return None
    with open(p, encoding='utf-8-sig', newline='') as f:
        rd = csv.DictReader(f)
        header = rd.fieldnames or []
        missing = [c for c in required_cols if c not in header]
        if missing:
            fail(f'{p} has no {", ".join(missing)} column: it was made by an older extract_sttm.py; re-run the extractor')
        return list(rd)


def workbook_name(folder):
    """File name only; the summary holds the full path the extractor was given."""
    p = os.path.join(folder, 'sttm_extract_summary.json')
    try:
        with open(p, encoding='utf-8') as f:
            wb = json.load(f).get('workbook') or ''
    except (OSError, ValueError):
        wb = ''
    name = re.split(r'[\\/]', str(wb))[-1]
    return name or f'extract {os.path.basename(os.path.normpath(folder))}'


def norm(s):
    """Names that go into ids: trimmed, inner whitespace collapsed, the same wherever the name is used."""
    return ' '.join(str(s).split())


def evidence(*parts):
    # the builder splits evidence on " | "; any "|" is replaced so no cell can produce the separator
    return ', '.join(str(p) for p in parts if p != '').replace('|', '/')


class Feed:
    def __init__(self, default_schema):
        self.schema = default_schema.strip().strip('.').lower() if default_schema else ''
        self.nodes, self.edges, self.cols, self.inv = OrderedDict(), OrderedDict(), [], OrderedDict()
        self.bare = set()
        self.skipped = Counter()
        self.owner = {}                      # report id -> index of the --sttm folder that made it
        self.sql_tables, self.wb_tables = set(), set()
        self.inv_seen = {}                   # table id -> lower-case field names already listed
        self.notes = []
        self.dupes = []
        self.reasons = Counter()

    def table_id(self, raw):
        """lower case schema.table, or None for an empty name."""
        parts = [p.strip().strip('"`').strip() for p in str(raw).split('.')]
        parts = [p for p in parts if p][-2:]
        if not parts:
            return None
        name = '.'.join(parts).lower()
        if len(parts) == 1:
            if self.schema:
                return f'{self.schema}.{name}'
            self.bare.add(name)
        return name

    def node(self, i, typ, label, **attrs):
        n = self.nodes.setdefault(i, dict(id=i, type=typ, label=label))
        for k, v in attrs.items():
            if v not in (None, '') and not n.get(k):
                n[k] = v

    def table(self, tid):
        self.node(tid, 'table', tid.split('.', 1)[-1])

    def edge(self, s, t, typ, cert, ev):
        e = self.edges.setdefault((s, t, typ), dict(source=s, target=t, type=typ, certainty=cert, evidence=[]))
        if ev not in e['evidence']:
            e['evidence'].append(ev)

    def column(self, target, col, refs, expr, via, ev):
        self.cols.append(dict(target_table=target, target_column=col, expression=expr,
                              source_refs=';'.join(refs), via=via, evidence=ev))


def ref_list(feed, cell):
    """Resolved table.column refs of one report column; counts what it drops."""
    out = []
    for raw in (cell or '').split('; '):
        raw = raw.strip()
        if not raw:
            continue
        if raw.startswith('?') or raw.startswith('(pseudo-column)'):
            feed.skipped['unresolved or pseudo-column refs dropped'] += 1
            continue
        table, dot, col = raw.rpartition('.')
        tid = feed.table_id(table) if dot else None
        if not tid or not col.strip():
            feed.skipped['refs with no table dropped'] += 1
            continue
        ref = f'{tid}.{col.strip().strip(chr(34)).lower()}'
        if ref not in out:
            out.append(ref)
    return out


def do_reports(feed, fi, folder, wb):
    reports = read(folder, 'sttm_reports.csv', ('report_seq',))
    if reports is None:
        return
    if reports and 'not_analysed' not in reports[0]:
        feed.notes.append('sttm_reports.csv has no not_analysed column (older extract): whether reports were fully analysed is unknown')
    per_tab = Counter((norm(r['tab']), norm(r['report_name']).lower()) for r in reports)
    by_key = {}
    for r in reports:
        tab, name = norm(r['tab']), norm(r['report_name'])
        rid = f"report:{tab}:{name}"
        if per_tab[(tab, name.lower())] > 1:
            rid += f" #{r['report_seq']}"
        while rid in feed.nodes and feed.owner.get(rid) == fi:   # a name that itself ends in " #1" can collide
            rid += f" #{r['report_seq']}"
        if rid in feed.nodes:
            feed.skipped['reports skipped: the same tab and report name came from another --sttm folder'] += 1
            feed.dupes.append(rid)
            by_key[(r['tab'], r['report_seq'])] = None
            continue
        feed.owner[rid] = fi
        na = (r.get('not_analysed') or '').strip()
        feed.node(rid, 'report', rid.split(':', 2)[-1], tab=tab, sql_status=r['sql_status'], report_seq=r['report_seq'],
                  not_analysed=na)
        if 'not_analysed' in r:
            for reason in [x.strip() for x in na.split(';') if x.strip()]:
                feed.reasons[reason] += 1
        by_key[(r['tab'], r['report_seq'])] = dict(id=rid, name=name, ok=r['sql_status'] == 'ok')

    def find(row):
        key = (row['tab'], row['report_seq'])
        if key not in by_key:
            feed.skipped['per-report rows whose report is missing from sttm_reports.csv'] += 1
            return None
        rep = by_key[key]
        if rep is not None and rep['name'] != norm(row['report_name']):
            feed.skipped['per-report rows whose name does not match report_seq (stale extract)'] += 1
            return None
        return rep

    for r in read(folder, 'sttm_report_tables.csv', ('report_seq',)) or []:
        rep = find(r)
        tid = feed.table_id(r['table']) if rep else None
        if not tid:
            continue
        feed.table(tid)
        feed.sql_tables.add(tid)
        feed.edge(tid, rep['id'], 'report_uses', SQL_OK if rep['ok'] else SQL_PARTIAL,
                  evidence(wb, f"tab {norm(r['tab'])}", f"report {r['report_seq']}"))
    for r in read(folder, 'sttm_report_columns.csv', ('report_seq',)) or []:
        rep = find(r)
        if rep is None:
            continue
        if not rep['ok']:
            feed.skipped['report columns skipped: report SQL not fully parsed'] += 1
            continue
        refs = ref_list(feed, r['source_columns'])
        if not refs:
            feed.skipped['report columns skipped: no resolved refs left'] += 1
            continue
        feed.column(rep['id'], r['report_label'], refs, r['expression'], SQL_OK,
                    evidence(wb, f"tab {norm(r['tab'])}", f"report {r['report_seq']}", f"column {r['ordinal']}"))
    # joins and filters are not used here, but a stale one still means a stale extract
    for name in PER_REPORT[2:]:
        read(folder, name, ('report_seq',))


def package_node(feed, package, tab):
    name = norm(package) or norm(tab)
    pid = f'pkg:{name}'
    feed.node(pid, 'report_package', name, tab=norm(tab))
    return pid


def table_cell(feed, cell, what):
    """Table id for a typed cell, or None (counted) when it is empty, a placeholder or not a plain identifier."""
    cell = cell.strip()
    if not cell:
        feed.skipped[f'{what} with no table name'] += 1
    elif cell.lower() in PLACEHOLDERS:
        feed.skipped[f'{what} whose table name is a placeholder'] += 1
    elif not TABLE_CELL_RE.match(cell):
        feed.skipped[f'{what} whose table name is not a plain identifier'] += 1
    else:
        tid = feed.table_id(cell)
        feed.table(tid)
        feed.wb_tables.add(tid)
        return tid
    return None


def do_mappings(feed, folder, wb):
    for r in read(folder, 'sttm_field_mappings.csv') or []:
        pid = package_node(feed, r['package'], r['tab'])
        where = evidence(wb, f"tab {norm(r['tab'])}", f"row {r['excel_row']}")
        tid = table_cell(feed, r['table_name'], 'mapping rows')
        if tid is None:
            continue
        feed.edge(tid, pid, 'package_uses', MAPPING_CERT, where)
        fields = [f.strip() for f in FIELD_SPLIT_RE.split(r['source_field'])]
        fields = [f for f in fields if f]
        if not fields:
            feed.skipped['mapping rows with no source field (edge kept)'] += 1
            continue
        if any(f.lower() in PLACEHOLDERS for f in fields):
            feed.skipped['source_field cells that are placeholders (no refs, edge kept)'] += 1
            continue
        if not all(FIELD_CELL_RE.match(f) for f in fields):
            feed.skipped['source_field cells with a piece that is not a plain identifier (no refs, edge kept)'] += 1
            continue
        if not r['business_name'].strip():
            feed.skipped['mapping rows with no business name (edge kept)'] += 1
            continue
        refs = list(dict.fromkeys(f'{tid}.{f.strip(chr(34)).lower()}' for f in fields))
        feed.column(pid, norm(r['business_name']), refs, r['transformation'].strip(), MAPPING_CERT, where)


def do_table_fields(feed, folder, wb):
    tabs = OrderedDict()
    for r in read(folder, 'sttm_table_fields.csv') or []:
        tabs.setdefault(r['tab'], []).append(r)
    for tab, rows in tabs.items():
        bad = sum(1 for r in rows if not WIDE_FIELD_RE.match(r['field_name'].strip()))
        # a package means the tab was named in the extractor's config, so it is a table list whatever its cells look like
        if bad * 2 > len(rows) and not any(r['package'].strip() for r in rows):
            feed.skipped[f'wide tabs skipped as not a table list ("{norm(tab)}": {bad} of {len(rows)} cells are not identifiers)'] += 1
            continue
        for r in rows:
            field = r['field_name'].strip()
            if not WIDE_FIELD_RE.match(field):
                feed.skipped['wide-tab field names that are not plain identifiers'] += 1
                if not r['package'].strip():
                    continue
                field = ''  # the table and its package edge still stand
            tid = table_cell(feed, r['table_name'], 'wide-tab cells')
            if tid is None:
                continue
            names = feed.inv_seen.setdefault(tid, set())
            if field and field.lower() not in names:
                names.add(field.lower())
                feed.inv.setdefault(tid, []).append(dict(table_id=tid, name=field, type='', comment='', known_from=WB_LABEL))
            if r['package'].strip():
                feed.edge(tid, package_node(feed, r['package'], r['tab']), 'package_uses', MAPPING_CERT,
                          evidence(wb, f"tab {norm(tab)}", f"column {r['table_name'].strip()}"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--sttm', action='append', required=True, help='an extract_sttm.py output folder (repeatable)')
    ap.add_argument('--out', required=True, help='folder for nodes.csv, edges.csv, column_lineage.csv, columns.csv')
    ap.add_argument('--default-schema', default='', help='schema to put in front of bare table names')
    a = ap.parse_args(argv)

    feed = Feed(a.default_schema)
    for fi, folder in enumerate(a.sttm):
        if not os.path.isdir(folder):
            fail(f'{folder} is not a folder')
        main_files = ('sttm_reports.csv', 'sttm_field_mappings.csv', 'sttm_table_fields.csv')
        if not any(os.path.exists(os.path.join(folder, n)) for n in main_files):
            fail(f'{folder} has none of {", ".join(main_files)}; is it an extract_sttm.py output folder?')
        wb = workbook_name(folder)
        for r in read(folder, 'sttm_issues.csv') or []:
            if r['issue'] == 'tab_error':
                print(f"tab not read by the extractor: {norm(r['tab'])} ({r['detail']})", file=sys.stderr)
        do_reports(feed, fi, folder, wb)
        do_mappings(feed, folder, wb)
        do_table_fields(feed, folder, wb)

    for t in sorted(feed.wb_tables - feed.sql_tables):
        feed.nodes[t]['known_from'] = WB_LABEL
    os.makedirs(a.out, exist_ok=True)

    def write(name, fields, rows):
        with open(os.path.join(a.out, name), 'w', encoding='utf-8-sig', newline='') as f:
            w = csv.DictWriter(f, fieldnames=fields); w.writeheader(); w.writerows(rows)

    write('nodes.csv', list(OrderedDict.fromkeys(k for n in feed.nodes.values() for k in n)), feed.nodes.values())
    write('edges.csv', ['source', 'target', 'type', 'certainty', 'n_columns', 'evidence'],
          [dict(e, n_columns='', evidence=' | '.join(e['evidence'])) for e in feed.edges.values()])
    write('column_lineage.csv', ['target_table', 'target_column', 'expression', 'source_refs', 'via', 'evidence'], feed.cols)
    inv = [c for cols in feed.inv.values() for c in cols]
    write('columns.csv', ['table_id', 'name', 'type', 'comment', 'known_from'], inv)

    kinds = Counter(n['type'] for n in feed.nodes.values())
    print(f'{len(feed.nodes)} nodes ({kinds["table"]} tables, {kinds["report"]} reports, {kinds["report_package"]} packages), '
          f'{len(feed.edges)} edges, {len(feed.cols)} column rows, {len(inv)} inventory columns -> {a.out}')
    if feed.bare:
        print(f'{len(feed.bare)} bare table name(s) kept without a schema (use --default-schema): {", ".join(sorted(feed.bare)[:5])}')
    for note in dict.fromkeys(feed.notes):
        print(f'note: {note}')
    if feed.reasons:
        print('reports not fully analysed, by reason: ' + ', '.join(f'{k}: {v}' for k, v in sorted(feed.reasons.items())))
    if feed.dupes:
        more = f' and {len(feed.dupes) - 3} more' if len(feed.dupes) > 3 else ''
        print(f'skipped reports (same tab and name in two --sttm folders; the first folder wins): {", ".join(feed.dupes[:3])}{more}')
    for k, v in sorted(feed.skipped.items()):
        print(f'skipped: {v} {k}')


if __name__ == '__main__':
    sys.exit(main())
