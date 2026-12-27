"""sqlserver/generator.py - tenant isolation as a SQL Server security policy (row-level security)
with an inline predicate function, FILTER and BLOCK predicates, SESSION_CONTEXT, and dynamic data
masking.

The tenant is put into SESSION_CONTEXT once, by a procedure that derives it from role membership,
with @read_only = 1 - so nothing later in the session (including injected SQL) can change it.
Only text is produced. Batches are separated with GO for sqlcmd / SSMS.
"""
from __future__ import annotations

import tenant_isolation as ti

TYPES = {"text": "nvarchar(64)", "uuid": "uniqueidentifier", "integer": "int", "bigint": "bigint"}
# Keyed by tenant_isolation.mask_key: (action, keep_last, keep_domain).
MASK = {
    ("redact", None, None): "default()",
    ("null", None, None): "default()",
    ("mask", 4, None): 'partial(0,"****",4)',
    # DDM's email() shows the first character of the local part; SQL Server has no domain-only
    # mask, so keep_domain is fully masked here (shows less, never more, than the other engines).
    ("mask", None, True): 'partial(0,"****",0)',
}


def _q(name: str) -> str:
    return ".".join(f"[{p}]" for p in name.split("."))


def generate(spec: dict) -> str:
    typ = TYPES[spec["tenant_key_type"]]
    sec = spec["security_schema"]
    bgr = spec["break_glass"]["role"]
    skey = spec["session_key"]
    out = [ti.header(spec, "sqlserver")]
    out.append("-- 1. Roles. Add each user to exactly one tenant role.\n")
    for r in [r for _, r, _ in ti.tenant_roles(spec)] + [bgr] + list(spec["unmask_roles"]):
        out.append(f"IF DATABASE_PRINCIPAL_ID(N'{r}') IS NULL CREATE ROLE [{r}];\n")
    out.append(f"GO\nIF SCHEMA_ID(N'{sec}') IS NULL EXEC(N'CREATE SCHEMA [{sec}]');\nGO\n")
    out.append(f"IF OBJECT_ID(N'{sec}.tenant_roles') IS NULL\n"
               f"  CREATE TABLE [{sec}].[tenant_roles] (tenant_id {typ} NOT NULL, role_name sysname NOT NULL PRIMARY KEY);\n"
               f"DELETE FROM [{sec}].[tenant_roles];\n")
    for tenant, role, _ in ti.tenant_roles(spec):
        out.append(f"INSERT INTO [{sec}].[tenant_roles] (tenant_id, role_name) VALUES (N'{tenant}', N'{role}');\n")
    out.append(f"""GO

-- 2. Session context, set ONCE per connection from identity. @read_only = 1 means no later
--    statement in the session can overwrite it. The application calls this after it opens the
--    connection and never passes a tenant id itself.
CREATE OR ALTER PROCEDURE [{sec}].[set_tenant_from_identity]
AS
BEGIN
  SET NOCOUNT ON;
  DECLARE @n int, @tenant {typ};
  SELECT @n = COUNT(DISTINCT tenant_id), @tenant = MIN(tenant_id)
    FROM [{sec}].[tenant_roles] WHERE IS_ROLEMEMBER(role_name) = 1;
  IF @n <> 1 THROW 51000, N'login must belong to exactly one tenant role', 1;
  EXEC sp_set_session_context @key = N'{skey}', @value = @tenant, @read_only = 1;
END;
GO

-- 3. Inline predicate functions (SCHEMABINDING is required by a security policy).
--    The FILTER function lets break-glass read; the BLOCK function never lets anyone write
--    another tenant's rows - break-glass included.
CREATE OR ALTER FUNCTION [{sec}].[fn_tenant_filter](@tenant_id {typ})
RETURNS TABLE WITH SCHEMABINDING
AS RETURN
  SELECT 1 AS allowed
   WHERE @tenant_id = CAST(SESSION_CONTEXT(N'{skey}') AS {typ})
      OR IS_ROLEMEMBER(N'{bgr}') = 1;
GO
CREATE OR ALTER FUNCTION [{sec}].[fn_tenant_block](@tenant_id {typ})
RETURNS TABLE WITH SCHEMABINDING
AS RETURN
  SELECT 1 AS allowed
   WHERE @tenant_id = CAST(SESSION_CONTEXT(N'{skey}') AS {typ});
GO

-- 4. One security policy over every tenant table.
--    FILTER hides other tenants' rows from SELECT, UPDATE and DELETE.
--    BLOCK AFTER INSERT / AFTER UPDATE refuses writing a row into another tenant;
--    BLOCK BEFORE UPDATE / BEFORE DELETE refuses touching a row that is not yours.
""")
    preds = []
    for t in spec["tables"]:
        name, key = _q(t["name"]), t["tenant_key"]
        preds.append(f"  ADD FILTER PREDICATE [{sec}].[fn_tenant_filter]({key}) ON {name}")
        for when in ("AFTER INSERT", "AFTER UPDATE", "BEFORE UPDATE", "BEFORE DELETE"):
            preds.append(f"  ADD BLOCK PREDICATE [{sec}].[fn_tenant_block]({key}) ON {name} {when}")
    out.append(f"IF EXISTS (SELECT 1 FROM sys.security_policies WHERE name = N'tenant_isolation')\n"
               f"  DROP SECURITY POLICY [{sec}].[tenant_isolation];\nGO\n"
               f"CREATE SECURITY POLICY [{sec}].[tenant_isolation]\n" + ",\n".join(preds)
               + "\nWITH (STATE = ON, SCHEMABINDING = ON);\nGO\n")

    out.append("\n-- 5. Dynamic data masking and grants.\n")
    for t in spec["tables"]:
        name = _q(t["name"])
        for m in t["masks"]:
            out.append(f"ALTER TABLE {name} ALTER COLUMN [{m['column']}] ADD MASKED WITH (FUNCTION = '{MASK[ti.mask_key(m['action'])]}');\n")
            for r in m["unmask_roles"]:
                out.append(f"GRANT UNMASK ON {name}([{m['column']}]) TO [{r}];   -- SQL Server 2022+ granular UNMASK\n")
        for tenant in spec["tenants"]:
            out.append(f"GRANT SELECT ON {name} TO [{ti.reader_role(spec, tenant)}];\n"
                       f"GRANT SELECT, INSERT, UPDATE, DELETE ON {name} TO [{ti.writer_role(spec, tenant)}];\n")
        out.append(f"GRANT SELECT ON {name} TO [{bgr}];\n")
    out.append(f"""GO

-- 6. Break-glass audit. Needs a server audit (CREATE SERVER AUDIT, in master) named
--    tenant_break_glass_audit, enabled, before this specification can be created.
CREATE DATABASE AUDIT SPECIFICATION [tenant_break_glass_reads]
  FOR SERVER AUDIT [tenant_break_glass_audit]
""" + ",\n".join(f"  ADD (SELECT ON OBJECT::{_q(t['name'])} BY [{bgr}])" for t in spec["tables"])
               + "\n  WITH (STATE = ON);\nGO\n"
               "-- NOTE: dynamic data masking is a presentation control; a user with ad-hoc query rights can\n"
               "-- infer masked values with WHERE clauses. Pair it with column permissions for real secrets.\n")
    return "".join(out)
