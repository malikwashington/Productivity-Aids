# Tenant Isolation

Choose the tenant model, generate the row policies, masks and roles that enforce it on five engines,
then audit the catalog for tenant tables that slipped through.

**Technology:** Python 3.9+ (standard library only). Output: SQL for PostgreSQL 15+, Snowflake,
Databricks Unity Catalog, Amazon Redshift, SQL Server 2022. Needs the `column-actions`,
`data-classes` and `column-classify` modules, found by name through `_kitpath`.

## Why

Answers *"can one tenant ever see, or write, another tenant's rows, and how would we know?"*

Most cross-tenant leaks are not clever attacks. They come from omissions: a new table with no policy,
a view that runs as its owner, an owner that skips RLS because nobody added `FORCE`, or a tenant id
taken from a request parameter that a caller can change. This tool turns the tenant model into a
spec and generates the same enforcement on every engine, so no table depends on someone
remembering. `audit` then checks the catalog, because a generator only shows what it *would* have
created.

## Decision matrix: pick the model first

| Concern | Shared table + tenant key (RLS) | Schema per tenant | Database / account per tenant |
|---|---|---|---|
| **Blast radius** of one bad grant or query | All tenants. One policy guards everyone | One tenant, if grants are per schema | One tenant. A hard boundary |
| **Cost** | Lowest: one set of objects, pooled compute | Medium: N times the objects, shared compute | Highest: N times compute, storage minimums and admin |
| **Migrations** | Once | N times, and they drift unless automated | N times across N deployments, plus orchestration |
| **Noisy neighbours** | Real: one tenant's load hits all | Real on shared compute | Isolated (per-tenant compute) |
| **Per-tenant backup / restore** | Hard: you restore a slice into a live table | Moderate: restore one schema | Easy: restore one database |
| **Regulatory deletion** (erase a tenant) | `DELETE ... WHERE tenant_id = x`, then prove it, including backups | `DROP SCHEMA`, a clean proof | Drop the database or account, the cleanest proof |
| **Operational load** | Low: one place to monitor | Medium: N schemas, N grant sets | High: N everything; needs automation from day one |
| **Cross-tenant analytics** | Trivial (and that is the risk) | `UNION` over schemas | A separate pipeline |
| **What this tool generates** | Everything (row policies, masks, roles, session context) | Roles and masks; set per-schema grants yourself | Roles and masks per database; isolation comes from the boundary |

### Recommendation rule

1. **Default to a shared table plus tenant key, with RLS.** It has the lowest cost and load, and
   one migration path. It is only safe with this tool's controls: a policy on every table, `FORCE`,
   the tenant taken from identity, the audit run in CI, and `../access-policy-test/` passing.
2. **Move a tenant to its own schema** when it needs its own backup and restore cadence, its own
   retention, or a schema extension. You get these without paying for per-tenant compute.
3. **Give a tenant its own database or account** when any one of these is true: a contract or
   regulator requires a physical boundary or per-tenant encryption keys; the tenant must be erasable
   with a clean proof (including backups) on demand; its load would starve the others; or a breach
   of one tenant must be impossible to widen to another by a single mistaken grant.
4. **Mixing models is normal.** Pool the long tail and isolate the few that meet rule 3. Keep the
   spec as the one place where each tenant's model is recorded.

## Usage

```bash
# generate (prints SQL; review it, then apply it with your migration tool, e.g. ../sql-migrate/)
python tenant_isolation.py generate --spec tenants.json                     # postgres
python tenant_isolation.py generate --spec tenants.json --vendor snowflake --out sf.sql
python tenant_isolation.py generate --spec tenants.json --vendor all --out ./tenant-sql/
# masks derived from column-classify's classes, by each class's release rule in the client policy
python tenant_isolation.py generate --spec tenants.json --classes column_classes.csv --policy client-policy.json

# audit what the catalog actually has (exit 1 on any finding)
python tenant_isolation.py audit --columns columns.csv --policies policies.csv --spec tenants.json --strict
```

### Inputs

| Flag | Meaning |
|---|---|
| `--spec` | copy `tenant-isolation.example.json`: `app` (role prefix), `tenant_key_type` (`text`/`uuid`/`integer`/`bigint`), `session_key`, `tenants`, `tables[]` (`name`, `tenant_key`, `columns`, `masks[]`), `unmask_roles`, `exempt_tables`, `break_glass` |
| `--vendor` | `postgres` (default), `snowflake`, `databricks`, `redshift`, `sqlserver`, or `all` |
| `--out` | a file, or a directory (required for `all`) receiving `<vendor>.sql` |
| `--classes` | `column_classes.csv` from `new stuff/column-classify/`, read through its `load_classes`. Each classified column of a spec table whose `release` action is not `keep` gets that action as a mask. A derived mask takes the spec's top-level `unmask_roles`, as a hand-written mask without its own `unmask_roles` does: the policy decides how a column is masked, the spec decides who may read it unmasked. Where the spec already masks the column, the stricter action wins and the spec's unmask roles stay; two different actions of the same strictness (mask `keep_last` against mask `keep_domain`) exit 2, naming both, since either would show what the other hides. A class with no `release` rule is a gap: the gaps are printed, nothing is written, exit 1. A class the policy does not define, an action the engines cannot render, a classified column missing from the table's `columns`, or two objects matching one table that resolve differently, exit 2. Objects that match no spec table are ignored. A row no pattern matched, and any listed column with no row in the file, gets the policy's optional `unclassified` release rule, masked the same way (`drop` as NULL; one the engines cannot render exits 2). With such a rule a spec table needs its full `columns` list (exit 2 without it), and its tenant key needs a class or override that keeps it, since a tenant key cannot be masked. |
| `--policy` | the client policy (`data-classes`) the classes were written under. Required with `--classes`; a file classified under another policy exits 2, naming both hashes. |
| `--columns` | catalog CSV with `table` (or `object`) and `column` headers. Same shape as `column-classify` and the catalog-harvest module's output |
| `--policies` | CSV with `table`, `policy`, and optional `rls_enabled` / `rls_forced`. For Postgres, export `pg_policies` joined to `pg_class.relrowsecurity` / `relforcerowsecurity` |
| `--tenant-key` | the default tenant column name for audit (default `tenant_id`) |
| `--strict` | every table must carry the tenant column or be in `exempt_tables` |

A mask is `{"column": c, "action": <action>}`, the action in `column-actions`' vocabulary. The
engines render exactly these:

| Action | Renders as |
|---|---|
| `"keep"` | no mask |
| `"redact"` | `****` |
| `"null"` | NULL |
| `"drop"` | NULL (a column cannot be dropped from a tenant table) |
| `{"action": "mask", "keep_last": 4}` | `****` and the last four characters; `****` when the value has 4 characters or fewer, is empty or is NULL |
| `{"action": "mask", "keep_domain": true}` | `****@` and what follows the **last** `@` (`a@b@example.org` gives `****@example.org`); `****` when there is no `@`, or the value is empty or NULL |

These are the Postgres, Snowflake, Databricks and Redshift forms. SQL Server uses its built-in
dynamic data masking functions: `partial(0,"****",4)` for `keep_last`, and `partial(0,"****",0)`
(`****`, fully masked) for `keep_domain`. DDM's `email()` would show the first character of the
local part, and SQL Server has no mask that keeps only the domain, so it shows less there.

Any other action or param exits 2 (a `redact` with its own `text`, too: every engine renders
`****`). The old `"mask": "last4"` / `"email"` / `"redact"` / `"null"` key is no longer read and
exits 2, naming the action that replaces it. A mask with `"unmask_roles": []` is never unmasked. Every identifier and tenant id is validated against a strict
pattern before it reaches SQL, so a spec cannot inject.

## Output

**generate**, per engine:

| | PostgreSQL | Snowflake | Databricks UC | Redshift | SQL Server |
|---|---|---|---|---|---|
| Row policy | `ENABLE` + `FORCE ROW LEVEL SECURITY`, `CREATE POLICY ... USING ... WITH CHECK` | row access policy | row filter function | RLS policy per tenant, attached to roles | security policy with FILTER and BLOCK predicates |
| Column masks | security-barrier view, owned by a dedicated role | masking policies | column masks | DDM with priority unmask | DDM + `GRANT UNMASK` |
| Roles | reader / writer per tenant, `NOLOGIN NOBYPASSRLS` | roles | account groups (SCIM) | roles | database roles |
| Tenant from identity | `set_tenant_from_identity()` + `tenant_permitted()` backstop | `IS_ROLE_IN_SESSION` | `is_account_group_member` | role attachment | `SESSION_CONTEXT`, `@read_only = 1` |
| Break-glass | read-only policy, opened by a function that writes the audit row | role + `QUERY_HISTORY` query | group + `system.access.audit` | `IGNORE RLS` + `sys_query_history` | FILTER only (never BLOCK) + database audit spec |

The Postgres output explains why `FORCE` is there: without it the table owner (usually the role that
runs migrations and jobs) bypasses every policy. The tenant setting is read with
`NULLIF(current_setting('app.tenant_id', true), '')`, so an unset or expired context gives zero
rows, not an error and not everything.

**audit** writes `tenant_audit.csv` (`table, finding, detail`). The findings are
`missing_tenant_column`, `missing_policy`, `rls_not_enabled`, `rls_not_forced`, `table_not_found`
(listed in the spec but absent from the catalog) and `unscoped_table` (with `--strict`).

Exit codes: 0 clean, 1 audit findings, 2 bad spec or input.

## Notes

- **The tenant never comes from a request.** In Postgres a session can call `set_config()` itself,
  so the setting alone is only a claim. Every policy also requires membership of a role registered
  for that tenant, so a spoofed setting returns zero rows. Prove it with `../access-policy-test/`,
  using a test that sets the wrong tenant on purpose.
- Use one tenant role per login. `set_tenant_from_identity()` refuses a login that belongs to zero
  tenant roles, or to more than one.
- **Writes:** Postgres (`WITH CHECK`) and SQL Server (BLOCK predicates) refuse cross-tenant writes.
  Snowflake, Redshift and Databricks row policies do not check INSERTs. Write through a job or
  procedure that stamps the tenant itself.
- The Snowflake and Databricks masks assume string columns. For a numeric masked column, add a
  typed policy.
- Generators only emit text. Nothing connects, and nothing is applied.
- After applying, run `audit` in CI against a fresh catalog harvest, and run
  `../access-policy-test/` against the real roles. The generator, the audit and the role tests each
  catch a different failure.

## Copied files

`_kitpath.py` is a copy of `guardrails/registry/_kitpath.py` (drift group `kitpath`), the registry
bootstrap that finds `column-actions`, `data-classes` and `column-classify` by name.
