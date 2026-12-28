"""databricks/generator.py - tenant isolation as Unity Catalog row filters, column masks and
dynamic views.

Identity is account-group membership (is_account_group_member). Groups are created by your
identity provider / SCIM, not by SQL - this file assumes they exist with the names below.
The row filter is generated inline from the spec, so it needs no lookup table at query time.
Only text is produced.
"""
from __future__ import annotations

import tenant_isolation as ti

# Keyed by tenant_isolation.mask_key: (action, keep_last, keep_domain). The masks fail closed: a
# value of 4 characters or fewer, an empty value, NULL, or an address with no @ is all stars, and
# keep_domain keeps only what follows the LAST @.
MASK = {
    ("redact", None, None): "'****'",
    ("null", None, None): "CAST(NULL AS STRING)",
    ("mask", 4, None): "CASE WHEN length(val) > 4 THEN concat('****', right(val, 4)) ELSE '****' END",
    ("mask", None, True): "CASE WHEN instr(val, '@') > 0 THEN concat('****@', substring_index(val, '@', -1)) "
                          "ELSE '****' END",
}


def _predicate(spec, arg: str) -> str:
    bgr = spec["break_glass"]["role"]
    parts = [f"is_account_group_member('{bgr}')"]
    for t in spec["tenants"]:
        parts.append(f"({arg} = '{t}' AND (is_account_group_member('{ti.reader_role(spec, t)}') "
                     f"OR is_account_group_member('{ti.writer_role(spec, t)}')))")
    return "\n    OR ".join(parts)


def generate(spec: dict) -> str:
    sec = spec["security_schema"]
    bgr = spec["break_glass"]["role"]
    out = [ti.header(spec, "databricks")]
    out.append("-- 1. Groups (account level, provisioned by SCIM): one reader and one writer group per tenant,\n"
               f"--    plus `{bgr}` and the unmask groups. Each principal belongs to ONE tenant group.\n")
    for tenant, role, kind in ti.tenant_roles(spec):
        out.append(f"--    {role:40} {kind} of {tenant}\n")
    out.append(f"\nCREATE SCHEMA IF NOT EXISTS {sec};\n\n"
               f"-- 2. Row filter: true only for the caller's own tenant (or break-glass).\n"
               f"CREATE OR REPLACE FUNCTION {sec}.tenant_row_filter(tenant_val STRING)\nRETURN\n    "
               f"{_predicate(spec, 'tenant_val')};\n")
    for t in spec["tables"]:
        name = t["name"]
        out.append(f"\n-- {name}\nALTER TABLE {name} SET ROW FILTER {sec}.tenant_row_filter ON ({t['tenant_key']});\n")
        for m in t["masks"]:
            fn = f"{sec}.mask_{t['table']}_{m['column']}"
            masked = MASK[ti.mask_key(m["action"])]
            if m["unmask_roles"]:
                test = " OR ".join(f"is_account_group_member('{r}')" for r in m["unmask_roles"])
                body = f"CASE WHEN {test} THEN val ELSE {masked} END"
            else:
                body = masked
            out.append(f"CREATE OR REPLACE FUNCTION {fn}(val STRING) RETURN {body};\n"
                       f"ALTER TABLE {name} ALTER COLUMN {m['column']} SET MASK {fn};\n")
        for x in spec["tenants"]:
            out.append(f"GRANT SELECT ON TABLE {name} TO `{ti.reader_role(spec, x)}`;\n"
                       f"GRANT SELECT, MODIFY ON TABLE {name} TO `{ti.writer_role(spec, x)}`;\n")
        out.append(f"GRANT SELECT ON TABLE {name} TO `{bgr}`;\n")
        if t["columns"]:
            out.append(_dynamic_view(spec, t))
    out.append(f"""
-- 4. Break-glass audit (system tables must be enabled):
-- SELECT event_time, user_identity.email, action_name, request_params
--   FROM system.access.audit
--  WHERE user_identity.email IN (<members of {bgr}>) AND event_date >= current_date() - 30
--  ORDER BY event_time;
-- Keep {bgr} empty by default; add a member through a ticketed change and remove it after.
""")
    return "".join(out)


def _dynamic_view(spec, t) -> str:
    """For compute that cannot apply row filters / masks (or for a curated share)."""
    by_col = {m["column"]: m for m in t["masks"]}
    cols = []
    for c in t["columns"]:
        m = by_col.get(c)
        if not m:
            cols.append(f"  {c}")
            continue
        masked = MASK[ti.mask_key(m["action"])].replace("val", c)
        if m["unmask_roles"]:
            test = " OR ".join(f"is_account_group_member('{r}')" for r in m["unmask_roles"])
            cols.append(f"  CASE WHEN {test} THEN {c} ELSE {masked} END AS {c}")
        else:
            cols.append(f"  {masked} AS {c}")
    view = ti.view_name(t, "dv")
    return (f"-- 3. Dynamic view: same rules in the view body, for consumers of the view only. Grant the\n"
            f"--    view, not the table, to anyone who should only ever see it.\n"
            f"CREATE OR REPLACE VIEW {view} AS\nSELECT\n" + ",\n".join(cols)
            + f"\nFROM {t['name']}\nWHERE {_predicate(spec, t['tenant_key'])};\n")
