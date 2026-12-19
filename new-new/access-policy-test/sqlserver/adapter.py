"""sqlserver/adapter.py - run access-policy checks as each role on SQL Server.

EXECUTE AS impersonates a database USER, not a role: give each matrix role a `principal` (a test
user that is a member of exactly that role). A FRESH connection is opened per check, because the
tenant SESSION_CONTEXT is set with @read_only = 1 and cannot be changed on a used connection.
Per check:

    EXECUTE AS USER = N'<principal>';
    EXEC <identity_procedure>;                              -- optional: the app's own call
    EXEC sp_set_session_context @key = ?, @value = ?;       -- only for a test's explicit `session`
    <the check query>
    REVERT;

Config: {"type": "sqlserver", "connection_string_env": "APT_MSSQL_CONN",
         "identity_procedure": "app_security.set_tenant_from_identity"}
Driver: pyodbc, imported only when used. The owner role connects as the login itself.
"""
from __future__ import annotations

import os
import re

import access_policy_test as apt

QUALIFIED = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}(\.[A-Za-z_][A-Za-z0-9_]{0,62}){0,2}$")


def is_denied(exc) -> bool:
    msg = str(exc).lower()
    return "(229)" in msg or "(230)" in msg or "permission was denied" in msg


class SqlServerAdapter:
    name = "sqlserver"

    def __init__(self, matrix, connect=None):
        self.m = matrix
        cfg = matrix["adapter"]
        proc = cfg.get("identity_procedure")
        if proc and not QUALIFIED.match(proc):
            raise apt.MatrixError(f"identity_procedure {proc!r} is not a qualified identifier")
        self.identity_procedure = proc
        if connect is None:
            import pyodbc  # ImportError -> exit 2
            env = cfg.get("connection_string_env", "")
            cs = os.environ.get(env, "") if env else ""
            if not cs:
                raise apt.MatrixError(f"set the env var named by adapter.connection_string_env ({env or 'unset'})")
            connect = lambda: pyodbc.connect(cs, autocommit=True)  # noqa: E731
        self.connect = connect

    def describe(self):
        return "sqlserver (EXECUTE AS USER per check, fresh connection each)"

    def query(self, role, obj, sql, params=(), session=None):
        conn = self.connect()
        cur = conn.cursor()
        try:
            owner = role == self.m["owner_role"]
            if not owner:
                principal = (self.m["roles"].get(role) or {}).get("principal")
                if not principal:
                    raise apt.MatrixError(f"role {role}: sqlserver needs a `principal` (a test user in that role)")
                cur.execute(f"EXECUTE AS USER = N'{principal}'")   # validated identifier
                if self.identity_procedure and not session:
                    cur.execute(f"EXEC {self.identity_procedure}")
            for key, value in (session or {}).items():
                cur.execute("EXEC sp_set_session_context @key = ?, @value = ?", (key, str(value)))
            cur.execute(sql.format(obj=obj), tuple(params))
            cols = [d[0] for d in cur.description or ()]
            rows = [tuple(r) for r in cur.fetchall()]
            return cols, rows
        except apt.MatrixError:
            raise
        except Exception as e:  # noqa: BLE001
            if is_denied(e):
                raise apt.Denied(str(e).splitlines()[0])
            raise
        finally:
            cur.close()
            conn.close()

    def close(self):
        pass


def make(matrix):
    return SqlServerAdapter(matrix)
