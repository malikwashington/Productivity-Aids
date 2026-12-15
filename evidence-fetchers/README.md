# Evidence fetchers

Read-only scripts that collect the facts for an investigation, so a report can cite what a system returned.

| Script | What it fetches | Needs |
|---|---|---|
| `fetch_jira.py` | A Jira ticket, its linked tickets and attachments | `requests` |
| `extract_msg_evidence.py` | Text and attachments from an Outlook `.msg`; `fetch_jira.py` imports it | `extract-msg`, `beautifulsoup4` |
| `fetch_glue_job_runs.py` | AWS Glue runs back to the last success, with CloudWatch logs | `boto3` |
| `fetch_object_ddl.js` | The definition of a database object, from the catalog | `pg` |
| `snapshot_catalog.js` | One warehouse's whole catalog, as a lookup file | `pg` |
| `validate_metric.js` | One metric, recomputed against the live warehouse | `pg` |

## Set up

```bash
cd evidence-fetchers
npm install
cp evidence-config.json.example evidence-config.json
```

Fill in `evidence-config.json`. It names the environment variables that hold tokens and connection strings; never put the secrets themselves in it. Git ignores the file. Keep the scripts together, because they import one another.

## Check

```bash
python3 fetch_glue_job_runs.py --selftest
node fetch_object_ddl.js --selftest
node validate_metric.js --selftest
node snapshot_catalog.js --selftest
```

These need no connection, though the first needs `boto3` installed. `python3 -m unittest discover -s evidence-fetchers/tests` (from the repo root) covers `fetch_jira.py`, `extract_msg_evidence.py` and the parts of the Glue fetcher its self-test cannot reach; it needs neither `requests` nor JIRA.

The comments mention a `guard-postgres` hook. The nearest one in this repo is `claude-hooks/kit/guards/guard-sql.ps1`. No hook sees the queries these scripts send, so each script enforces read-only itself. `validate_metric.js` is the only one that runs SQL you give it. It refuses anything it cannot read with certainty, such as `$$` strings or a backslash before a quote, and runs the rest in a read-only transaction. Still give it a read-only role: a transaction does not stop functions that act outside the database.
