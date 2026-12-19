"""databricks/adapter.py - run access-policy checks as each principal on Databricks SQL.

Unity Catalog has no SET ROLE: what a query may see is decided by WHO authenticated. So each
matrix role gets its OWN connection, authenticated as a test service principal that belongs to
exactly that role's group:

    "connections": {"<role>": {"server_hostname_env": "...", "http_path_env": "...",
                               "token_env": "..."}}

Tokens are read from the env vars named there; they never sit in the matrix file. A role with no
connection entry is a config error (exit 2), not a silent skip. Session keys are not supported -
Unity Catalog row filters read group membership, not session variables.
Driver: databricks-sql-connector, imported only when used.
"""
from __future__ import annotations

import os

import access_policy_test as apt

DENIED_MARKERS = ("permission_denied", "insufficient_permissions", "does not have", "unauthorized")


def is_denied(exc) -> bool:
    msg = str(exc).lower()
    return any(m in msg for m in DENIED_MARKERS)


def _literal(value) -> str:
    """Bound values in this tool are tenant ids (validated) - render them as quoted literals."""
    if isinstance(value, (int, float)):
        return str(value)
    return "'" + str(value).replace("\\", "\\\\").replace("'", "\\'") + "'"


class DatabricksAdapter:
    name = "databricks"

    def __init__(self, matrix, connect=None):
        self.m = matrix
        cfg = matrix["adapter"]
        self.cfg = cfg.get("connections") or {}
        self.connect = connect or self._connect
        self.conns = {}

    def _connect(self, role):
        from databricks import sql as dbsql  # ImportError -> exit 2
        c = self.cfg.get(role)
        if not c:
            raise apt.MatrixError(f"no databricks connection configured for role {role}")
        vals = {}
        for k in ("server_hostname_env", "http_path_env", "token_env"):
            name = c.get(k, "")
            vals[k] = os.environ.get(name, "") if name else ""
            if not vals[k]:
                raise apt.MatrixError(f"role {role}: set the env var named by {k} ({name or 'unset'})")
        return dbsql.connect(server_hostname=vals["server_hostname_env"], http_path=vals["http_path_env"],
                             access_token=vals["token_env"])

    def describe(self):
        return "databricks (one authenticated connection per role)"

    def query(self, role, obj, sql, params=(), session=None):
        if session:
            raise apt.MatrixError("databricks adapter does not support session keys")
        if role not in self.conns:
            self.conns[role] = self.connect(role)
        text = sql.format(obj=obj)
        for p in params:
            text = text.replace("?", _literal(p), 1)
        cur = self.conns[role].cursor()
        try:
            cur.execute(text)
            cols = [d[0] for d in cur.description or ()]
            return cols, [tuple(r) for r in cur.fetchall()]
        except Exception as e:  # noqa: BLE001
            if is_denied(e):
                raise apt.Denied(str(e).splitlines()[0])
            raise
        finally:
            cur.close()

    def close(self):
        for c in self.conns.values():
            c.close()


def make(matrix):
    return DatabricksAdapter(matrix)
