# Access Policy Test

Prove segregation by querying as each role: every role sees exactly its own tenant's rows, masked
columns stay masked, and any table that was not granted is refused. Any leak fails the run.

**Technology:** Python 3.9+ (standard library only; sqlite built in). Optional drivers, used only
inside vendor folders: psycopg/psycopg2, snowflake-connector-python, pyodbc, databricks-sql-connector.

## Why

Answers *"does each role see exactly what it should, and nothing of anyone else's?"*

A policy can look right in review and still leak. Common causes:

- a view that runs as its owner;
- a grant on the base table that nobody revoked;
- a mask on one of two views;
- an aggregate that shows a group of one;
- an owner that skips RLS.

Reading DDL catches none of these. Only a query run *as the role* does. This tool runs that query
for every role and object in a matrix. It compares the result with ground truth read by an owner
role, and writes JUnit for CI plus a Markdown evidence pack you can hand to an auditor.

It is the runtime half of `../tenant-isolation/`: that module generates the policies, and this one
proves they hold.

## Usage

```bash
# self-contained: seeds fake tenants into in-memory sqlite and runs the whole matrix
python access_policy_test.py run --matrix access-policy-test.example.json

# against a real database (postgres here), with reports where CI collects them
export APT_PG_DSN='postgresql://<test-login>@<host>/<test-db>'
python access_policy_test.py run --matrix matrix.pg.json \
       --junit out/access-policy.xml --evidence out/access-policy-evidence.md

python access_policy_test.py list     --matrix matrix.json   # expanded checks, no queries
python access_policy_test.py seed-sql --matrix matrix.json   # fake-tenant DDL + INSERTs for a CI database
```

### Inputs

The matrix: copy `access-policy-test.example.json`.

| Key | Meaning |
|---|---|
| `adapter` | `{"type": "sqlite"}` or `postgres` / `snowflake` / `sqlserver` / `databricks`. Credentials come from **env vars named here**, never from values in the file. Shapes are in `_vendor_examples` |
| `tenant_key`, `tenants` | the tenant column, and at least two tenants |
| `owner_role` | ground truth. It must see **all** tenants; a preflight check fails the run if it cannot |
| `objects` | `kind` is `table`, `view` or `aggregate`. `base` is the table a view reads (for ground truth). `masked` maps each column to a regex the masked value must fully match. Aggregates take `count_column` and `min_group_size` |
| `roles` | `tenant` (optional) and `grants` (the objects it may read). For sqlserver, also `principal`: the test user to `EXECUTE AS` |
| `auto` | default `true`: adds the standard checks for every role (below) |
| `tests` | explicit checks: `role`, `object`, `expect`, and optionally `session` (keys set before the query, to try a spoofed tenant) and `owner_object` |
| `sqlite` | simulation only: `seed` (tables with fake columns, rows per tenant) and `views` (SQL per object, where `:tenant` is the querying role's tenant) |

Expectations:

| `expect` | Passes when |
|---|---|
| `rows_only_tenant: X` | zero visible rows belong to any tenant but X |
| `row_count_equals_owner_view_for_tenant: X` | the role's count equals the owner's count for X. More is a leak; fewer is a failure |
| `column_masked: col` | no visible value equals **any** raw value of `col`, and each one matches the mask pattern |
| `denied: true` | the read raises a permission error. Any other error is an **error**, not a pass |
| `min_group_size: k` | every group count is `>= k`, or is suppressed (`NULL` / `<k`) |

With `auto`, every tenant role checks each granted object for zero foreign rows, a count equal to
ground truth, and every masked column masked. It is also checked as **denied** on every object it
was not granted, which is how a direct base-table read is caught when only the view was granted.

### Adapters

| Adapter | How it becomes the role | Notes |
|---|---|---|
| sqlite (built in) | serves each granted object from a per-role TEMP view with `:tenant` bound to the role's tenant; anything not granted raises `Denied` | a faithful simulation for testing matrix logic and the tool itself, offline |
| `postgres/` | `RESET ROLE; SET ROLE r;` optional `set_config` (session tests), optional identity function, then query; **rolled back** after every check | the login must be able to `SET ROLE` to each role. As owner it needs BYPASSRLS **in the test database** |
| `snowflake/` | `USE ROLE r; USE SECONDARY ROLES NONE` | without the second statement, secondary roles widen what the session sees |
| `sqlserver/` | a fresh connection per check, `EXECUTE AS USER = principal`, optional identity procedure | fresh, because a read-only `SESSION_CONTEXT` cannot be reset |
| `databricks/` | a **separate authenticated connection per role** (one service principal each) | Unity Catalog has no `SET ROLE`. Session keys are refused |

## Output

- **JUnit XML** (`--junit`, default `access-policy-junit.xml`): one testcase per check. A `failure`
  is a broken expectation; an `error` is a check that could not be judged (a broken query, or an
  owner that cannot see every tenant).
- **Evidence pack** (`--evidence`, default `access-policy-evidence.md`): the verdict, the UTC
  timestamp, the matrix sha256, the adapter, and the tenants. Then a results table (test, role,
  object, expectation, result, detail) and every query that was run, each tagged with the role it
  ran as.
- **No values are ever written.** Reports hold counts and verdicts only, so a report of a leak is
  not itself a leak.

Exit codes: 0 every check passed, 1 any leak / failed check / error, 2 bad matrix or adapter config
(including a missing driver or credential env var).

## Notes

- **Fail closed.** A query error, a missing column or an unexpected permission error is an `error`,
  and an error fails the run. Only an explicit permission refusal satisfies `denied`.
- A `rows_only_tenant` pass on zero rows is marked *vacuous* in the detail. The paired count check
  is what catches a role that sees nothing.
- **Spoof test:** with Postgres and `../tenant-isolation/`, add a test that sets another tenant's
  id via `session` and expects `rows_only_tenant` for the role's own tenant. The generated backstop
  should return zero rows, not the other tenant's rows.
- Snowflake reports a missing grant and a mistyped name with the same error (`002003`). Use `list`
  to check object names before you trust a `denied` pass there.
- Use `seed-sql` with your migration tool to load fake tenants into a CI database, so the run never
  touches real data. Seeded values are fake (`@example.com`, `555-01xx`, test card
  `4111111111111111`).
