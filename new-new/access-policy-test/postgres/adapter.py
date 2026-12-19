"""postgres/adapter.py - run access-policy checks as each role on PostgreSQL.

One connection (a login that may SET ROLE to every tested role, and that is itself the owner
role used for ground truth - it needs BYPASSRLS in the test database, or ground truth would be
filtered too; the runner's preflight catches that). Per check, inside its own transaction:

    RESET ROLE; SET ROLE <role>;                     -- become the role under test
    SELECT set_config(<key>, <value>, true)          -- only for a test's explicit `session` (spoof tests)
    SELECT <identity_function>()                     -- optional: the app's own tenant-from-identity call
    <the check query>
    ROLLBACK                                         -- nothing persists between checks

Config (matrix "adapter"):  {"type": "postgres", "dsn_env": "APT_PG_DSN",
                             "identity_function": "app_security.set_tenant_from_identity"}
The DSN comes from the env var named by dsn_env; it is never read from the matrix file.
Driver: psycopg (3), else psycopg2 - imported only when this adapter is used.
"""
from __future__ import annotations

import os
import re

import access_policy_test as apt

QUALIFIED = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}(\.[A-Za-z_][A-Za-z0-9_]{0,62}){0,2}$")


def _driver_connect():
    try:
        import psycopg  # noqa: F401
        return psycopg.connect
    except ImportError:
        import psycopg2  # raises ImportError -> exit 2 with a clear message
        return psycopg2.connect


def is_denied(exc) -> bool:
    code = getattr(exc, "sqlstate", None) or getattr(exc, "pgcode", None)
    return code == "42501" or "permission denied" in str(exc).lower()


class PostgresAdapter:
    name = "postgres"

    def __init__(self, matrix, connect=None):
        self.m = matrix
        cfg = matrix["adapter"]
        fn = cfg.get("identity_function")
        if fn and not QUALIFIED.match(fn):
            raise apt.MatrixError(f"identity_function {fn!r} is not a qualified identifier")
        self.identity_function = fn
        if connect is None:
            env = cfg.get("dsn_env", "")
            dsn = os.environ.get(env, "") if env else ""
            if not dsn:
                raise apt.MatrixError(f"set the env var named by adapter.dsn_env ({env or 'unset'})")
            connect = lambda: _driver_connect()(dsn)  # noqa: E731
        self.conn = connect()

    def describe(self):
        return "postgres (SET ROLE + set_config per check, each in a rolled-back transaction)"

    def query(self, role, obj, sql, params=(), session=None):
        cur = self.conn.cursor()
        try:
            cur.execute("RESET ROLE")
            if role != self.m["owner_role"]:
                cur.execute(f'SET ROLE "{role}"')         # role names are validated identifiers
            for key, value in (session or {}).items():
                cur.execute("SELECT set_config(%s, %s, true)", (key, str(value)))
            if self.identity_function and role != self.m["owner_role"] and not session:
                cur.execute(f"SELECT {self.identity_function}()")
            cur.execute(sql.format(obj=obj).replace("?", "%s"), tuple(params))
            cols = [d[0] for d in cur.description or ()]
            return cols, cur.fetchall()
        except Exception as e:  # noqa: BLE001
            if is_denied(e):
                raise apt.Denied(str(e).splitlines()[0])
            raise
        finally:
            try:
                self.conn.rollback()
            finally:
                cur.close()

    def close(self):
        self.conn.close()


def make(matrix):
    return PostgresAdapter(matrix)
