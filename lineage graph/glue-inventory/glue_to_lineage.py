"""Convert a Glue master_dependency_graph.json (from main.py) into nodes.csv / edges.csv for build_lineage.py.

Usage:
    python glue_to_lineage.py --dag <scripts>/<env>/master_dependency_graph.json [--dag ...] --out <lineage input folder>
    python "../build_lineage.py" build --in <lineage input folder> --out <graph folder> --config <config>.json

Nodes : wf:<workflow> (workflow), job:<job> (job), tables as named in the scripts (table),
        called procedures (procedure), refreshed materialized views (materialized_view).
        Standalone jobs (in no workflow) get no workflow node.
Edges : workflow -> job contains   (certainty "workflow definition")
        table -> job    reads      (certainty "script", or "job argument" with evidence --key=value when the
        job -> table    writes      name comes only from the last run's arguments, not from the script)
        job -> proc     calls      (certainty "script")
        job -> mview    refreshes  (certainty "script")
Table names are kept exactly as the scripts reference them (often unqualified). Jobs that call procedures are
flagged has_unresolved_writes: what the procedure writes is not visible from the Glue script; the procedure
bodies come from the database catalog (../catalog-harvest).
"""
import argparse, csv, json, os
from collections import OrderedDict


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--dag', action='append', required=True, help='master_dependency_graph.json (repeatable)')
    ap.add_argument('--out', required=True, help='folder for nodes.csv and edges.csv')
    a = ap.parse_args(argv)

    nodes, edges = OrderedDict(), OrderedDict()

    def node(i, typ, **attrs):
        n = nodes.setdefault(i, dict(id=i, type=typ, label=i.split(':', 1)[-1]))
        for k, v in attrs.items():
            if v not in (None, '', False) and not n.get(k):
                n[k] = v

    def edge(s, t, typ, cert, ev):
        e = edges.setdefault((s, t, typ), dict(source=s, target=t, type=typ, certainty=cert, evidence=[]))
        if ev not in e['evidence']:
            e['evidence'].append(ev)

    for path in a.dag:
        with open(path, encoding='utf-8') as fh:
            dag = json.load(fh)
        env = (dag.get('environment') or '').lower()
        # workflow_list leaves out the standalone-jobs folder; a DAG without the key is read as before
        workflows = dag.get('workflow_list')
        for job in dag.get('all_jobs', []):
            j, wf = f"job:{job['name']}", job.get('workflow') or ''
            node(j, 'job', workflow=wf, environment=env, job_type=job.get('job_type'),
                 last_state=job.get('last_state'), has_unresolved_writes=job.get('has_unresolved_writes'),
                 note=job.get('lineage_note'))
            script = f"{env}/{wf}/{job['name']}.py"
            if wf and (workflows is None or wf in workflows):
                node(f'wf:{wf}', 'workflow', environment=env)
                edge(f'wf:{wf}', j, 'contains', 'workflow definition', f'{env}/{wf}/dependency_graph.json')
            from_args = {(x['role'], x['table']): x['argument'] for x in job.get('argument_tables', [])}
            for t in job.get('source_tables', []):
                arg = from_args.get(('sources', t))
                node(t, 'table'); edge(t, j, 'reads', 'job argument' if arg else 'script', arg or script)
            for t in job.get('target_tables', []):
                arg = from_args.get(('targets', t))
                node(t, 'table'); edge(j, t, 'writes', 'job argument' if arg else 'script', arg or script)
            for p in job.get('procedures_called', []):
                node(p, 'procedure'); edge(j, p, 'calls', 'script', script)
            for v in job.get('refreshed_views', []):
                node(v, 'materialized_view'); edge(j, v, 'refreshes', 'script', script)

    os.makedirs(a.out, exist_ok=True)
    keys = list(OrderedDict.fromkeys(k for n in nodes.values() for k in n))
    with open(os.path.join(a.out, 'nodes.csv'), 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=keys); w.writeheader(); w.writerows(nodes.values())
    with open(os.path.join(a.out, 'edges.csv'), 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=['source', 'target', 'type', 'certainty', 'n_columns', 'evidence']); w.writeheader()
        for e in edges.values():
            w.writerow(dict(e, n_columns='', evidence=' | '.join(e['evidence'])))
    print(f'{len(nodes)} nodes, {len(edges)} edges -> {a.out}')


if __name__ == '__main__':
    main()
