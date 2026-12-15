"""Read-only metadata harvest of an Amazon Redshift catalog. No row data is read - catalog tables only.

Answers: "what tables, columns, views, procedures and external tables exist in these schemas, and what is their DDL?"

Usage:
    python harvest_redshift_catalog.py --config catalog.json [--env-file path/to/.env] [--label dev] --out <folder>

Connection (environment variables, or a dotenv file passed with --env-file):
    REDSHIFT_SECRET_ARN (+ optional AWS_PROFILE, AWS_REGION)  credentials fetched from Secrets Manager at run time (preferred)
    REDSHIFT_HOST, REDSHIFT_PORT, REDSHIFT_DATABASE, REDSHIFT_USER, REDSHIFT_PASSWORD
    REDSHIFT_JDBC_URL                                         may replace host / port / database

Config (see catalog.example.json): {"schemas": ["<schema>", ...]}

Writes <out>/redshift_<label>_catalog/: tables.csv, columns.csv, views.csv (with DDL), procedures.csv (deployed bodies),
external_tables.csv, external_schemas.csv, table_comments.csv, summary.json.
Next step: python catalog_to_lineage.py --catalog <that folder> --out <lineage input folder>

Requires: redshift_connector (python-dotenv for --env-file, boto3 for REDSHIFT_SECRET_ARN).
"""
import argparse, csv, datetime, json, os, re, sys

import redshift_connector

SCHEMA_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_$]*$')


def load_connection(env_file):
    e = dict(os.environ)
    if env_file:
        from dotenv import dotenv_values
        e.update({k: v for k, v in dotenv_values(env_file).items() if v is not None})
    if e.get('REDSHIFT_SECRET_ARN'):
        import boto3
        sm = boto3.Session(profile_name=e.get('AWS_PROFILE') or None).client('secretsmanager', region_name=e.get('AWS_REGION', 'us-east-1'))
        sec = json.loads(sm.get_secret_value(SecretId=e['REDSHIFT_SECRET_ARN'])['SecretString'])
        e.setdefault('REDSHIFT_HOST', sec.get('host')); e.setdefault('REDSHIFT_PORT', str(sec.get('port', 5439)))
        e.setdefault('REDSHIFT_DATABASE', sec.get('dbname') or sec.get('database'))
        e.setdefault('REDSHIFT_USER', sec.get('username') or sec.get('user')); e['REDSHIFT_PASSWORD'] = sec.get('password')
    if e.get('REDSHIFT_JDBC_URL'):
        m = re.search(r'jdbc:redshift://([^:/]+):(\d+)/([A-Za-z0-9_]+)', e['REDSHIFT_JDBC_URL'])
        if not m:
            sys.exit('REDSHIFT_JDBC_URL is not of the form jdbc:redshift://<host>:<port>/<database>')
        e.setdefault('REDSHIFT_HOST', m.group(1)); e.setdefault('REDSHIFT_PORT', m.group(2)); e.setdefault('REDSHIFT_DATABASE', m.group(3))
    missing = [k for k in ('REDSHIFT_HOST', 'REDSHIFT_DATABASE', 'REDSHIFT_USER', 'REDSHIFT_PASSWORD') if not e.get(k)]
    if missing:
        sys.exit(f'missing connection settings: {", ".join(missing)}')
    return e


def guess_env(host):
    """dev / uat / prod when a part of the host name starts with it ("acme-dev.x", "uat2.x"), else unknown."""
    return next((env for env in ('dev', 'uat', 'prod') if re.search(r'(?:^|[^a-z0-9])' + env, host.lower())), 'unknown')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--config', required=True, help='JSON with "schemas": [...]')
    ap.add_argument('--env-file', help='optional dotenv file with the connection settings')
    ap.add_argument('--label', help='environment label for the output folder (default: guessed from the host name)')
    ap.add_argument('--out', required=True, help='parent output folder (keep it outside the repo)')
    a = ap.parse_args(argv)

    schemas = tuple(json.load(open(a.config, encoding='utf-8'))['schemas'])
    bad = [s for s in schemas if not SCHEMA_RE.match(s)]
    if bad or not schemas:
        sys.exit(f'invalid or empty schema list: {bad}')
    IN = "(" + ",".join(f"'{s}'" for s in schemas) + ")"

    e = load_connection(a.env_file)
    host, db = e['REDSHIFT_HOST'], e['REDSHIFT_DATABASE']
    env = a.label or guess_env(host)
    OUT = os.path.join(a.out, f'redshift_{env}_catalog'); os.makedirs(OUT, exist_ok=True)

    c = redshift_connector.connect(host=host, port=int(e.get('REDSHIFT_PORT') or 5439), database=db,
                                   user=e['REDSHIFT_USER'], password=e['REDSHIFT_PASSWORD'], timeout=30)
    c.autocommit = True
    cur = c.cursor()

    def q(sql):
        cur.execute(sql); cols = [d[0] for d in cur.description]; return [dict(zip(cols, r)) for r in cur.fetchall()]

    def w(name, rows):
        with open(os.path.join(OUT, name), 'w', encoding='utf-8-sig', newline='') as f:
            if rows:
                wr = csv.DictWriter(f, fieldnames=list(rows[0].keys())); wr.writeheader(); wr.writerows(rows)
            else:
                f.write('note\nno rows\n')
        print(f'  {name:22s} {len(rows):6d} rows')

    summary = dict(kind='redshift', host=host, database=db, env=env, user=e['REDSHIFT_USER'],
                   harvested=datetime.datetime.now().isoformat(timespec='seconds'), schemas=schemas)
    print(f'connected to {host} / {db} as {e["REDSHIFT_USER"]} (env={env})')
    tables = q(f"select table_schema, table_name, table_type from information_schema.tables where table_schema in {IN} order by 1,2")
    w('tables.csv', tables); summary['tables'] = len(tables)
    cols = q(f"select table_schema, table_name, column_name, ordinal_position, data_type, character_maximum_length, numeric_precision, numeric_scale, is_nullable from information_schema.columns where table_schema in {IN} order by 1,2,4")
    w('columns.csv', cols); summary['columns'] = len(cols)
    views = q(f"select schemaname as table_schema, viewname as table_name, definition from pg_views where schemaname in {IN} order by 1,2")
    w('views.csv', views); summary['views'] = len(views)
    try:
        procs = q(f"select n.nspname as schema_name, p.proname as procedure_name, pg_get_functiondef(p.oid) as definition, p.prokind as kind from pg_proc p join pg_namespace n on n.oid = p.pronamespace where n.nspname in {IN} order by 1,2")
    except Exception as ex:
        print('  pg_get_functiondef not available:', str(ex)[:120])
        procs = q(f"select n.nspname as schema_name, p.proname as procedure_name, p.prosrc as definition from pg_proc p join pg_namespace n on n.oid = p.pronamespace where n.nspname in {IN} order by 1,2")
    w('procedures.csv', procs); summary['procedures'] = len(procs)
    try:
        ext = q(f"select schemaname as table_schema, tablename as table_name, location, input_format from svv_external_tables where schemaname in {IN} order by 1,2")
    except Exception as ex:
        print('  svv_external_tables:', str(ex)[:120]); ext = []
    w('external_tables.csv', ext); summary['external_tables'] = len(ext)
    try:
        ext_schemas = q("select schemaname, eskind, databasename, esoptions from svv_external_schemas order by 1")
    except Exception:
        ext_schemas = []
    w('external_schemas.csv', ext_schemas)
    try:
        comments = q(f"select n.nspname as table_schema, c.relname as table_name, d.description from pg_description d join pg_class c on c.oid = d.objoid and d.objsubid = 0 join pg_namespace n on n.oid = c.relnamespace where n.nspname in {IN}")
    except Exception:
        comments = []
    w('table_comments.csv', comments); summary['table_comments'] = len(comments)
    json.dump(summary, open(os.path.join(OUT, 'summary.json'), 'w', encoding='utf-8'), indent=1)
    c.close()
    print('summary:', {k: v for k, v in summary.items() if k != 'schemas'})


if __name__ == '__main__':
    main()
