"""postgres/generator.py - tenant isolation as PostgreSQL row-level security (PostgreSQL 15+).

Emits, for a normalized spec (see ../tenant_isolation.py):
    roles          NOLOGIN reader / writer per tenant, a break-glass role, unmask roles
    registry       <sec>.tenant_roles: which role belongs to which tenant
    session        <sec>.set_tenant_from_identity(): sets the tenant ONCE from role membership
    backstop       <sec>.tenant_permitted(t): a spoofed set_config() still cannot reach another tenant
    break-glass    <sec>.open_break_glass(reason, minutes) writes the audit row that unlocks reads
    per table      ENABLE + FORCE ROW LEVEL SECURITY, a USING + WITH CHECK policy, grants
    masks          a security_barrier view, owned by a dedicated role, with CASE-masked columns

Only text is produced; nothing connects to a database.
"""
from __future__ import annotations

import tenant_isolation as ti

# Keyed by tenant_isolation.mask_key: (action, keep_last, keep_domain). The masks fail closed: a
# value of 4 characters or fewer, an empty value, NULL, or an address with no @ is all stars, and
# keep_domain keeps only what follows the LAST @.
MASK = {
    ("redact", None, None): "'****'",
    ("null", None, None): "NULL",
    ("mask", 4, None): "CASE WHEN length({col}::text) > 4 THEN '****' || right({col}::text, 4) ELSE '****' END",
    ("mask", None, True): "CASE WHEN strpos({col}::text, '@') > 0 THEN '****@' || reverse(split_part(reverse({col}::text), '@', 1)) "
                          "ELSE '****' END",
}


def _create_role(name: str, comment: str) -> str:
    return (f"DO $$ BEGIN\n  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{name}') THEN\n"
            f"    CREATE ROLE {name} NOLOGIN NOBYPASSRLS;\n  END IF;\nEND $$;\n"
            f"COMMENT ON ROLE {name} IS '{comment}';\n")


def _predicate(spec, table) -> str:
    key, typ, sk = table["tenant_key"], spec["tenant_key_type"], spec["session_key"]
    return (f"{key} = NULLIF(current_setting('{sk}', true), '')::{typ}\n"
            f"         AND {spec['security_schema']}.tenant_permitted({key})")


def generate(spec: dict) -> str:
    sec, typ, sk = spec["security_schema"], spec["tenant_key_type"], spec["session_key"]
    bg = spec["break_glass"]
    bgr, log = bg["role"], bg["audit_table"]
    out = [ti.header(spec, "postgres")]

    out.append("-- 1. Roles. Every role is NOLOGIN and NOBYPASSRLS. A login (human or service) is granted\n"
               "--    membership in exactly ONE tenant role; that membership IS its tenant identity.\n"
               "--    Never grant BYPASSRLS or superuser to an application login: both skip every policy.\n")
    for tenant, role, kind in ti.tenant_roles(spec):
        out.append(_create_role(role, f"{kind} for tenant {tenant}"))
    out.append(_create_role(bgr, "break-glass: cross-tenant READ, only while an audited window is open"))
    for r in spec["unmask_roles"]:
        out.append(_create_role(r, "may read unmasked values of masked columns"))
    has_masks = any(t["masks"] for t in spec["tables"])
    if has_masks:
        out.append(_create_role(view_owner(spec), "owns masked views; member of no tenant role"))

    out.append(f"\n-- 2. Security schema and the tenant registry. Nothing here is readable by PUBLIC.\n"
               f"CREATE SCHEMA IF NOT EXISTS {sec};\nREVOKE ALL ON SCHEMA {sec} FROM PUBLIC;\n"
               f"CREATE TABLE IF NOT EXISTS {sec}.tenant_roles (\n"
               f"  tenant_id {typ} NOT NULL,\n  role_name name NOT NULL PRIMARY KEY\n);\n"
               f"REVOKE ALL ON {sec}.tenant_roles FROM PUBLIC;\n")
    for tenant, role, _ in ti.tenant_roles(spec):
        out.append(f"INSERT INTO {sec}.tenant_roles (tenant_id, role_name) VALUES ('{tenant}', '{role}') "
                   f"ON CONFLICT (role_name) DO NOTHING;\n")
    all_tenant_roles = [r for _, r, _ in ti.tenant_roles(spec)]
    grantees = ", ".join(all_tenant_roles + [bgr] + ([view_owner(spec)] if has_masks else []))
    out.append(f"GRANT USAGE ON SCHEMA {sec} TO {grantees};\n"
               f"-- Tenant roles may read the registry so the backstop below can run as the CALLER\n"
               f"-- (SECURITY INVOKER, so current_user is the effective role after SET ROLE).\n"
               f"GRANT SELECT ON {sec}.tenant_roles TO {grantees};\n")

    out.append(f"""
-- 3. Session context. The application calls this once per transaction, right after it
--    authenticates the login - it NEVER passes a tenant id taken from a request, a URL or a
--    query parameter. The tenant comes from role membership; zero or several matches is an error.
--    is_local = true scopes the setting to the transaction, so a pooled connection cannot
--    carry one tenant's context into the next borrower's work.
CREATE OR REPLACE FUNCTION {sec}.set_tenant_from_identity() RETURNS {typ}
LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog, {sec} AS $fn$
DECLARE v_tenant {typ};
BEGIN
  SELECT DISTINCT r.tenant_id INTO STRICT v_tenant
    FROM {sec}.tenant_roles r
   WHERE pg_has_role(current_user, r.role_name, 'MEMBER');
  PERFORM set_config('{sk}', v_tenant::text, true);
  RETURN v_tenant;
EXCEPTION
  WHEN no_data_found THEN RAISE EXCEPTION 'login % belongs to no tenant role', current_user;
  WHEN too_many_rows THEN RAISE EXCEPTION 'login % belongs to more than one tenant role', current_user;
END $fn$;

-- 4. Backstop. Any session can call set_config('{sk}', ...) itself, so the setting alone is
--    a claim, not a proof. Every policy ALSO requires membership of a role registered for that
--    tenant: a spoofed setting yields zero rows, not another tenant's rows.
CREATE OR REPLACE FUNCTION {sec}.tenant_permitted(p_tenant {typ}) RETURNS boolean
LANGUAGE sql STABLE SECURITY INVOKER SET search_path = pg_catalog, {sec} AS $fn$
  SELECT EXISTS (SELECT 1 FROM {sec}.tenant_roles r
                  WHERE r.tenant_id = p_tenant
                    AND pg_has_role(current_user, r.role_name, 'MEMBER'))
$fn$;
GRANT EXECUTE ON FUNCTION {sec}.set_tenant_from_identity(), {sec}.tenant_permitted({typ}) TO {grantees};

-- 5. Break-glass. Membership of {bgr} alone unlocks nothing: reads open only while a window,
--    opened through open_break_glass() with a written reason, is active - and opening it is the
--    audit record. The log is insert-only through the function; nobody is granted UPDATE/DELETE.
--    Pair with pgaudit (session logging for {bgr}) to record WHAT was read, not only that it was.
CREATE TABLE IF NOT EXISTS {log} (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  opened_by   name        NOT NULL,
  reason      text        NOT NULL,
  opened_at   timestamptz NOT NULL DEFAULT now(),
  expires_at  timestamptz NOT NULL
);
REVOKE ALL ON {log} FROM PUBLIC;

CREATE OR REPLACE FUNCTION {sec}.open_break_glass(p_reason text, p_minutes integer) RETURNS timestamptz
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, {sec} AS $fn$
DECLARE v_expires timestamptz;
BEGIN
  IF NOT pg_has_role(session_user, '{bgr}', 'MEMBER') THEN
    RAISE EXCEPTION 'login % is not a member of {bgr}', session_user;
  END IF;
  IF length(coalesce(trim(p_reason), '')) < {bg['min_reason_chars']} THEN
    RAISE EXCEPTION 'a break-glass reason of at least {bg['min_reason_chars']} characters is required';
  END IF;
  IF p_minutes IS NULL OR p_minutes < 1 OR p_minutes > {bg['max_minutes']} THEN
    RAISE EXCEPTION 'break-glass window must be 1..{bg['max_minutes']} minutes';
  END IF;
  v_expires := now() + make_interval(mins => p_minutes);
  INSERT INTO {log} (opened_by, reason, expires_at) VALUES (session_user, p_reason, v_expires);
  RETURN v_expires;
END $fn$;

CREATE OR REPLACE FUNCTION {sec}.break_glass_active() RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, {sec} AS $fn$
  SELECT EXISTS (SELECT 1 FROM {log}
                  WHERE opened_by = session_user AND expires_at > now())
$fn$;
REVOKE ALL ON FUNCTION {sec}.open_break_glass(text, integer), {sec}.break_glass_active() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION {sec}.open_break_glass(text, integer), {sec}.break_glass_active() TO {bgr};
""")

    out.append("\n-- 6. Tenant tables.\n")
    for t in spec["tables"]:
        name, pred = t["name"], _predicate(spec, t)
        readers = [ti.reader_role(spec, x) for x in spec["tenants"]]
        writers = [ti.writer_role(spec, x) for x in spec["tenants"]]
        masked = {m["column"] for m in t["masks"]}
        out.append(f"""
-- {name}  (tenant key: {t['tenant_key']})
ALTER TABLE {name} ENABLE ROW LEVEL SECURITY;
-- FORCE matters: without it the table OWNER (and any role that owns it through membership)
-- bypasses every policy below and silently reads all tenants. Migrations and jobs usually run as
-- the owner, so without FORCE the one identity that touches everything is the one never checked.
ALTER TABLE {name} FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON {name};
CREATE POLICY tenant_isolation ON {name}
  AS PERMISSIVE FOR ALL TO PUBLIC
  USING ({pred})
  WITH CHECK ({pred});
-- No tenant set (or a pooled connection after the transaction ended, when the setting reads
-- back as '') -> NULL -> the predicate is never true -> zero rows. Unset context fails CLOSED.
-- USING filters what is read, updated and deleted; WITH CHECK refuses an INSERT or an UPDATE that
-- would write a row into another tenant. Without WITH CHECK a writer could move a row out of reach.
DROP POLICY IF EXISTS break_glass_read ON {name};
CREATE POLICY break_glass_read ON {name}
  AS PERMISSIVE FOR SELECT TO {bgr}
  USING ({sec}.break_glass_active());
REVOKE ALL ON {name} FROM PUBLIC;
""")
        if masked:
            plain = [c for c in t["columns"] if c not in masked]
            out.append(f"GRANT SELECT ON {name} TO {view_owner(spec)}, {bgr};  "
                       f"-- break-glass reads raw values, inside its audited window only\n")
            out.append(f"-- Writers get DML, but SELECT only on unmasked columns; masked values are read "
                       f"through {ti.view_name(t)}.\n"
                       f"GRANT SELECT ({', '.join(plain)}) ON {name} TO {', '.join(writers)};\n"
                       f"GRANT INSERT, UPDATE, DELETE ON {name} TO {', '.join(writers)};\n"
                       f"-- Readers get NO grant on the table itself: only the masked view.\n")
            out.append(_masked_view(spec, t, readers + writers + [bgr]))
        else:
            out.append(f"GRANT SELECT ON {name} TO {', '.join(readers + [bgr])};\n"
                       f"GRANT SELECT, INSERT, UPDATE, DELETE ON {name} TO {', '.join(writers)};\n")
    out.append("\n-- Verify after applying: ../access-policy-test/ runs as each role and fails on any leak.\n")
    return "".join(out)


def _masked_view(spec, table, grantees) -> str:
    view = ti.view_name(table)
    by_col = {m["column"]: m for m in table["masks"]}
    lines = []
    for c in table["columns"]:
        m = by_col.get(c)
        if not m:
            lines.append(f"  {c}")
            continue
        masked = MASK[ti.mask_key(m["action"])].format(col=c)
        if m["unmask_roles"]:
            test = " OR ".join(f"pg_has_role(current_user, '{r}', 'MEMBER')" for r in m["unmask_roles"])
            lines.append(f"  CASE WHEN {test} THEN {c}::text ELSE {masked} END AS {c}")
        else:
            lines.append(f"  {masked} AS {c}")
    owner = view_owner(spec)
    return (f"-- The masked view runs with its OWNER's table rights (a plain view), so readers need no\n"
            f"-- grant on {table['name']} and can never select the raw column. The owner is a dedicated\n"
            f"-- NOLOGIN, NOBYPASSRLS role: the tenant policy still applies to it, and current_user inside\n"
            f"-- the view is still the CALLER, so tenant_permitted() checks the caller. Never let a superuser\n"
            f"-- or a BYPASSRLS role own this view - it would read every tenant on the caller's behalf.\n"
            f"-- (security_invoker = true would instead demand the caller hold SELECT on the raw column.)\n"
            f"-- security_barrier stops a caller's cheap function seeing rows before the policy filters them.\n"
            f"CREATE OR REPLACE VIEW {view} WITH (security_barrier = true) AS\nSELECT\n"
            + ",\n".join(lines) + f"\nFROM {table['name']};\n"
            f"ALTER VIEW {view} OWNER TO {owner};\n"
            f"REVOKE ALL ON {view} FROM PUBLIC;\n"
            f"GRANT SELECT ON {view} TO {', '.join(grantees)};\n")


def view_owner(spec) -> str:
    return f"{spec['app']}_view_owner"
