"""Read-only metadata harvest of a PostgreSQL database. No row data is read - catalog tables only.

Answers: "what tables, columns, views, functions and foreign tables exist in these schemas, and can I SELECT them?"

Usage:
    python harvest_pg_catalog.py --config catalog.json [--env-file path/to/.env] [--label uat] --out <folder>

Connection (environment variables, or a dotenv file passed with --env-file):
    PG_HOST, PG_PORT, PG_DATABASE, PG_USER, PG_PASSWORD
    or PG_DSN = postgresql://<user>:<password>@<host>:<port>/<db>
    PG_SSL_VERIFY=false   disables TLS certificate verification (default: verify)

Config (see catalog.example.json): {"schemas": ["<schema>", ...]}

Writes <out>/postgres_<label>_catalog/: schemas.csv, tables.csv, columns.csv, views.csv (incl. materialized, with DDL),
functions.csv, foreign_servers.csv, foreign_tables.csv, select_privileges.csv, summary.json.
Next step: python catalog_to_lineage.py --catalog <that folder> --out <lineage input folder>

Requires: pg8000 (python-dotenv for --env-file).
"""
import argparse, csv, datetime, json, os, re, ssl, sys, urllib.parse

import pg8000.dbapi as pg

SCHEMA_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_$]*$')


def load_connection(env_file):
    e = dict(os.environ)
    if env_file:
        from dotenv import dotenv_values
        e.update({k: v for k, v in dotenv_values(env_file).items() if v is not None})
    if e.get('PG_DSN'):
        # the password may contain '@' or '/', so split manually instead of urlsplit
        raw = e['PG_DSN'].split('://', 1)[1]; pre, hostpart = raw.rsplit('@', 1)
        user, password = (urllib.parse.unquote(x) for x in pre.split(':', 1))
        hostport, _, rest = hostpart.partition('/'); host, _, port = hostport.partition(':')
        return host, int(port or 5432), rest.split('?')[0], user, password, e
    missing = [k for k in ('PG_HOST', 'PG_DATABASE', 'PG_USER', 'PG_PASSWORD') if not e.get(k)]
    if missing:
        sys.exit(f'missing connection settings: {", ".join(missing)}')
    return e['PG_HOST'], int(e.get('PG_PORT') or 5432), e['PG_DATABASE'], e['PG_USER'], e['PG_PASSWORD'], e


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--config', required=True, help='JSON with "schemas": [...]')
    ap.add_argument('--env-file', help='optional dotenv file with the connection settings')
    ap.add_argument('--label', default='default', help='environment label for the output folder')
    ap.add_argument('--out', required=True, help='parent output folder (keep it outside the repo)')
    a = ap.parse_args(argv)

    schemas = json.load(open(a.config, encoding='utf-8'))['schemas']
    bad = [s for s in schemas if not SCHEMA_RE.match(s)]
    if bad or not schemas:
        sys.exit(f'invalid or empty schema list: {bad}')
    SCH = "(" + ",".join(f"'{s}'" for s in schemas) + ")"

    host, port, db, user, password, e = load_connection(a.env_file)
    OUT = os.path.join(a.out, f'postgres_{a.label}_catalog'); os.makedirs(OUT, exist_ok=True)
    ctx = ssl.create_default_context()
    if str(e.get('PG_SSL_VERIFY', 'true')).lower() in ('false', '0', 'no'):
        ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE
    c = pg.connect(host=host, port=port, database=db, user=user, password=password, ssl_context=ctx, timeout=30)
    cur = c.cursor()

    def q(sql):
        cur.execute(sql); cols = [d[0] for d in cur.description]; return [dict(zip(cols, r)) for r in cur.fetchall()]

    def w(name, rows):
        with open(os.path.join(OUT, name), 'w', encoding='utf-8-sig', newline='') as f:
            if rows:
                wr = csv.DictWriter(f, fieldnames=list(rows[0].keys())); wr.writeheader(); wr.writerows(rows)
            else:
                f.write('note\nno rows\n')
        print(f'  {name:20s} {len(rows):6d} rows')

    print(f'connected to {host}:{port}/{db} as {user} (label={a.label})')
    summary = dict(kind='postgresql', host=host, database=db, env=a.label, user=user,
                   harvested=datetime.datetime.now().isoformat(timespec='seconds'), schemas=schemas)
    w('schemas.csv', q("select nspname as schema_name from pg_namespace where nspname not like 'pg_%' and nspname <> 'information_schema' order by 1"))
    tables = q(f"select table_schema, table_name, table_type from information_schema.tables where table_schema in {SCH} order by 1,2"); w('tables.csv', tables); summary['tables'] = len(tables)
    cols = q(f"select table_schema, table_name, column_name, ordinal_position, data_type, character_maximum_length, numeric_precision, numeric_scale, is_nullable from information_schema.columns where table_schema in {SCH} order by 1,2,4"); w('columns.csv', cols); summary['columns'] = len(cols)
    views = q(f"select schemaname as table_schema, viewname as table_name, 'VIEW' as kind, definition from pg_views where schemaname in {SCH} union all select schemaname, matviewname, 'MATERIALIZED VIEW', definition from pg_matviews where schemaname in {SCH} order by 1,2"); w('views.csv', views); summary['views'] = len(views)
    funcs = q(f"select n.nspname as schema_name, p.proname as function_name, p.prokind as kind, case when p.prokind in ('f','p') then pg_get_functiondef(p.oid) else null end as definition from pg_proc p join pg_namespace n on n.oid = p.pronamespace where n.nspname in {SCH} order by 1,2"); w('functions.csv', funcs); summary['functions'] = len(funcs)
    try:
        w('foreign_servers.csv', q("select srvname, fdwname, srvoptions from pg_foreign_server s join pg_foreign_data_wrapper f on f.oid = s.srvfdw"))
        ft = q(f"select foreign_table_schema, foreign_table_name, foreign_server_name from information_schema.foreign_tables where foreign_table_schema in {SCH}"); w('foreign_tables.csv', ft); summary['foreign_tables'] = len(ft)
    except Exception as ex:
        print('  foreign objects:', str(ex)[:100])
    priv = q(f"select table_schema, table_name, has_table_privilege(quote_ident(table_schema)||'.'||quote_ident(table_name), 'SELECT') as can_select from information_schema.tables where table_schema in {SCH}"); w('select_privileges.csv', priv)
    summary['tables_selectable'] = sum(1 for r in priv if r['can_select'])
    json.dump(summary, open(os.path.join(OUT, 'summary.json'), 'w', encoding='utf-8'), indent=1)
    c.close(); print('summary:', {k: v for k, v in summary.items() if k != 'schemas'})


if __name__ == '__main__':
    main()
