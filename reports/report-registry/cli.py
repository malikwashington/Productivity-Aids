"""Run the registered reports from the command line.

  python cli.py list [--search TEXT]
  python cli.py describe REPORT
  python cli.py run REPORT [--filters JSON] [--params JSON] [--columns a,b] [--limit N]
  python cli.py export REPORT [--filters JSON] [--params JSON] [--columns a,b] [--format xlsx|csv]

REPORT = id (RPT-001), name or object name. Auth: Databricks CLI profile (--profile or REPORTS_PROFILE).
"""
import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'server'))
from report_core import ReportError, ReportRegistry, Settings  # noqa: E402


def main(argv=None):
    sys.stdout.reconfigure(encoding='utf-8')
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--profile', default=os.environ.get('REPORTS_PROFILE', 'DEFAULT'))
    ap.add_argument('--registry', default=None, help='registry JSON (default: REPORTS_REGISTRY or server/reports.json)')
    ap.add_argument('--output', default=None, help='catalog.schema of the report objects (default from the registry)')
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('list'); p.add_argument('--search')
    p = sub.add_parser('describe'); p.add_argument('report')
    for name in ('run', 'export'):
        p = sub.add_parser(name); p.add_argument('report')
        p.add_argument('--filters', default=None, help='JSON, e.g. {"country": "Japan"}')
        p.add_argument('--params', default=None, help='JSON of the report\'s own parameters, e.g. {"p_status": "Open"}')
        p.add_argument('--columns', default=None, help='comma-separated column names')
        if name == 'run':
            p.add_argument('--limit', type=int, default=50)
        else:
            p.add_argument('--format', default='xlsx', choices=['xlsx', 'csv'])
    a = ap.parse_args(argv)
    s = Settings(auth=f'profile:{a.profile}')
    if a.registry:
        s.registry = a.registry
    if a.output:
        s.output = a.output
    try:
        svc = ReportRegistry(s)
        if a.cmd == 'list':
            for r in svc.list_reports(a.search):
                print(f"{r['id']}  {r['name']:62}  {r['object']}" + (f"\n         note: {r['notes']}" if r['notes'] else ''))
        elif a.cmd == 'describe':
            print(json.dumps(svc.describe_report(a.report), indent=1, ensure_ascii=False))
        else:
            try:
                filters = json.loads(a.filters) if a.filters else None
                params = json.loads(a.params) if a.params else None
            except ValueError as e:
                raise ReportError(f'--filters and --params must be JSON ({e}).')
            cols = [c.strip() for c in a.columns.split(',')] if a.columns else None
            if a.cmd == 'run':
                r = svc.run_report(a.report, filters, cols, a.limit, params)
                print(f'{r.report} [{r.basis}]: {len(r.rows)} rows' + (' (more available: use export for all)' if r.truncated else ''))
                print('\t'.join(r.columns))
                for row in r.rows:
                    print('\t'.join('' if v is None else str(v) for v in row))
            else:
                print(json.dumps(svc.export_report(a.report, filters, cols, a.format, params), indent=1))
    except ReportError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
