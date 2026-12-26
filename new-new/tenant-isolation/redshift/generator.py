"""redshift/generator.py - tenant isolation as Amazon Redshift RLS policies and dynamic data masking.

One RLS policy per tenant (per tenant-key column), attached to that tenant's roles. A role with no
policy attached to a table that has ROW LEVEL SECURITY ON sees no rows, so a forgotten attachment
fails closed. Break-glass uses IGNORE RLS, which Redshift logs as a grant like any other. Only text
is produced.
"""
from __future__ import annotations

import tenant_isolation as ti

TYPES = {"text": "VARCHAR(256)", "uuid": "VARCHAR(36)", "integer": "INTEGER", "bigint": "BIGINT"}
# Keyed by tenant_isolation.mask_key: (action, keep_last, keep_domain). The masks fail closed: a
# value of 4 characters or fewer, an empty value, NULL, or an address with no @ is all stars, and
# keep_domain keeps only what follows the LAST @.
MASK = {
    ("redact", None, None): "'****'::VARCHAR(256)",
    ("null", None, None): "NULL::VARCHAR(256)",
    ("mask", 4, None): "(CASE WHEN LENGTH(val) > 4 THEN '****' || RIGHT(val, 4) ELSE '****' END)::VARCHAR(256)",
    ("mask", None, True): "(CASE WHEN STRPOS(val, '@') > 0 THEN '****@' || REVERSE(SPLIT_PART(REVERSE(val), '@', 1)) "
                          "ELSE '****' END)::VARCHAR(256)",
}


def generate(spec: dict) -> str:
    app, typ = spec["app"], TYPES[spec["tenant_key_type"]]
    bgr = spec["break_glass"]["role"]
    out = [ti.header(spec, "redshift")]
    out.append("-- 1. Roles. Grant each user exactly one tenant role.\n")
    for _, r, _ in ti.tenant_roles(spec):
        out.append(f"CREATE ROLE {r};\n")
    out.append(f"CREATE ROLE {bgr};\n")
    for r in spec["unmask_roles"]:
        out.append(f"CREATE ROLE {r};\n")

    if any(m["unmask_roles"] for t in spec["tables"] for m in t["masks"]):
        out.append(f"\n-- Pass-through policy for unmask roles (higher PRIORITY wins).\n"
                   f"CREATE MASKING POLICY {app}_unmasked\nWITH (val VARCHAR(256))\nUSING (val);\n")
    out.append("\n-- 2. RLS policies, one per tenant and tenant-key column.\n")
    keys = sorted({t["tenant_key"] for t in spec["tables"]})
    for key in keys:
        for tenant in spec["tenants"]:
            out.append(f"CREATE RLS POLICY {app}_rls_{tenant}_{key}\nWITH ({key} {typ})\n"
                       f"USING ({key} = '{tenant}');\n")
    for t in spec["tables"]:
        name, key = t["name"], t["tenant_key"]
        out.append(f"\n-- {name}\n")
        for tenant in spec["tenants"]:
            for role in (ti.reader_role(spec, tenant), ti.writer_role(spec, tenant)):
                out.append(f"ATTACH RLS POLICY {app}_rls_{tenant}_{key} ON {name} TO ROLE {role};\n")
        out.append(f"ALTER TABLE {name} ROW LEVEL SECURITY ON;\n")
        for tenant in spec["tenants"]:
            out.append(f"GRANT SELECT ON {name} TO ROLE {ti.reader_role(spec, tenant)};\n"
                       f"GRANT SELECT, INSERT, UPDATE, DELETE ON {name} TO ROLE {ti.writer_role(spec, tenant)};\n")
        out.append(f"GRANT SELECT ON {name} TO ROLE {bgr};\n")
        for m in t["masks"]:
            pol = f"{app}_mask_{t['table']}_{m['column']}"
            out.append(f"CREATE MASKING POLICY {pol}\nWITH (val VARCHAR(256))\nUSING ({MASK[ti.mask_key(m['action'])]});\n"
                       f"ATTACH MASKING POLICY {pol} ON {name}({m['column']}) TO PUBLIC;\n")
            for r in m["unmask_roles"]:
                out.append(f"ATTACH MASKING POLICY {app}_unmasked ON {name}({m['column']}) "
                           f"TO ROLE {r} PRIORITY 100;\n")
    out.append(f"""
-- 3. Break-glass: bypasses RLS for reads. Keep the role empty; grant it to a user only through a
--    ticketed change, and revoke it afterwards.
GRANT IGNORE RLS TO ROLE {bgr};

-- NOTE: Redshift RLS filters SELECT, UPDATE and DELETE; it does not check the tenant of an INSERTed
-- row. Load through a job that stamps the tenant, and test with ../access-policy-test/.

-- 4. Break-glass audit:
-- SELECT q.start_time, u.usename, q.query_text
--   FROM sys_query_history q JOIN pg_user u ON u.usesysid = q.user_id
--  WHERE u.usename IN (SELECT user_name FROM svv_user_grants WHERE role_name = '{bgr}')
--  ORDER BY q.start_time;
-- SELECT * FROM svv_rls_applied_policy;   -- which policy filtered which query
""")
    return "".join(out)
