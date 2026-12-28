"""snowflake/generator.py - tenant isolation as Snowflake row access policies, masking policies and
secure views.

Identity is the role: a row is visible when a role registered for its tenant is in the session
(IS_ROLE_IN_SESSION, which honours secondary roles and role hierarchy). There is no tenant
parameter for a caller to supply, so there is nothing to spoof. Only text is produced.
"""
from __future__ import annotations

import tenant_isolation as ti

# Keyed by tenant_isolation.mask_key: (action, keep_last, keep_domain). The masks fail closed: a
# value of 4 characters or fewer, an empty value, NULL, or an address with no @ is all stars, and
# keep_domain keeps only what follows the LAST @.
MASK = {
    ("redact", None, None): "'****'",
    ("null", None, None): "NULL",
    ("mask", 4, None): "CASE WHEN LENGTH(val) > 4 THEN '****' || RIGHT(val, 4) ELSE '****' END",
    ("mask", None, True): "CASE WHEN POSITION('@', val) > 0 THEN '****@' || REVERSE(SPLIT_PART(REVERSE(val), '@', 1)) "
                          "ELSE '****' END",
}


def _u(name: str) -> str:
    return name.upper()


def generate(spec: dict) -> str:
    sec = _u(spec["security_schema"])
    bgr = _u(spec["break_glass"]["role"])
    out = [ti.header(spec, "snowflake")]
    out.append("-- 1. Roles (run as a role with CREATE ROLE, e.g. USERADMIN / SECURITYADMIN).\n"
               "--    Grant each user exactly one tenant role. Roles never take a tenant argument.\n")
    roles = [_u(r) for _, r, _ in ti.tenant_roles(spec)] + [bgr] + [_u(r) for r in spec["unmask_roles"]]
    for r in roles:
        out.append(f"CREATE ROLE IF NOT EXISTS {r};\n")

    out.append(f"\n-- 2. Tenant registry: the only place a tenant is tied to a role.\n"
               f"CREATE SCHEMA IF NOT EXISTS {sec};\n"
               f"CREATE TABLE IF NOT EXISTS {sec}.TENANT_ROLE_MAP (TENANT_ID VARCHAR NOT NULL, "
               f"ROLE_NAME VARCHAR NOT NULL);\n"
               f"DELETE FROM {sec}.TENANT_ROLE_MAP;\n")
    for tenant, role, _ in ti.tenant_roles(spec):
        out.append(f"INSERT INTO {sec}.TENANT_ROLE_MAP (TENANT_ID, ROLE_NAME) VALUES ('{tenant}', '{_u(role)}');\n")

    out.append(f"""
-- 3. Row access policy. The policy body runs with the policy OWNER's rights, so the mapping
--    table needs no grant to tenant roles. Break-glass sees all rows; every query it runs is in
--    ACCOUNT_USAGE.QUERY_HISTORY (see the audit query at the end).
CREATE OR REPLACE ROW ACCESS POLICY {sec}.TENANT_ROW_ACCESS AS (TENANT_VAL VARCHAR) RETURNS BOOLEAN ->
  IS_ROLE_IN_SESSION('{bgr}')
  OR EXISTS (SELECT 1 FROM {sec}.TENANT_ROLE_MAP M
              WHERE M.TENANT_ID = TENANT_VAL AND IS_ROLE_IN_SESSION(M.ROLE_NAME));
""")
    for t in spec["tables"]:
        name = _u(t["name"])
        out.append(f"\n-- {name}\n"
                   f"ALTER TABLE {name} ADD ROW ACCESS POLICY {sec}.TENANT_ROW_ACCESS ON ({_u(t['tenant_key'])});\n")
        for m in t["masks"]:
            pol = f"{sec}.MASK_{_u(t['table'])}_{_u(m['column'])}"
            masked = MASK[ti.mask_key(m["action"])]
            if m["unmask_roles"]:
                test = " OR ".join(f"IS_ROLE_IN_SESSION('{_u(r)}')" for r in m["unmask_roles"])
                body = f"CASE WHEN {test} THEN val ELSE {masked} END"
            else:
                body = masked
            out.append(f"CREATE OR REPLACE MASKING POLICY {pol} AS (val STRING) RETURNS STRING -> {body};\n"
                       f"ALTER TABLE {name} MODIFY COLUMN {_u(m['column'])} SET MASKING POLICY {pol};\n")
        view = _u(ti.view_name(t, "sv"))
        cols = ", ".join(_u(c) for c in t["columns"]) if t["columns"] else "*"
        readers = [_u(ti.reader_role(spec, x)) for x in spec["tenants"]]
        writers = [_u(ti.writer_role(spec, x)) for x in spec["tenants"]]
        out.append(f"-- Secure view: hides its definition and blocks optimizer leaks; the base table's\n"
                   f"-- row access and masking policies still apply to every read through it.\n"
                   f"CREATE OR REPLACE SECURE VIEW {view} AS SELECT {cols} FROM {name};\n")
        for r in readers + [bgr]:
            out.append(f"GRANT SELECT ON VIEW {view} TO ROLE {r};\n")
        for r in writers:
            out.append(f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE {name} TO ROLE {r};\n")
    out.append(f"""
-- NOTE: a row access policy filters reads, UPDATE and DELETE targets; it does NOT stop an INSERT of
-- another tenant's row. Route writes through a procedure or ingest job that stamps the tenant
-- from the session role, and test it with ../access-policy-test/.

-- 4. Break-glass audit: every statement run with the break-glass role in the last 30 days.
-- SELECT START_TIME, USER_NAME, ROLE_NAME, QUERY_TEXT
--   FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_HISTORY
--  WHERE ROLE_NAME = '{bgr}' AND START_TIME > DATEADD(day, -30, CURRENT_TIMESTAMP())
--  ORDER BY START_TIME;
""")
    return "".join(out)
