"""snowflake/adapter.py - run access-policy checks as each role on Snowflake.

One connection for a test user granted every role under test (plus the owner role, which must see
all tenants). Per check:

    USE ROLE <role>;
    USE SECONDARY ROLES NONE;     -- otherwise secondary roles widen what the session can see,
                                  -- and the check would test the user's union of roles, not <role>
    <the check query>

Config: {"type": "snowflake", "account_env": "...", "user_env": "...",
         "private_key_path_env": "..." | "authenticator": "externalbrowser", "warehouse": "<wh>"}
All values are read from env vars named in the matrix; secrets never sit in the file.
Driver: snowflake-connector-python, imported only when used.

Caveat: Snowflake reports a missing grant as "does not exist or not authorized" (002003) - the
same error as a typo. Run `list` and check object names before trusting a `denied` pass.
"""
from __future__ import annotations

import os

import access_policy_test as apt

DENIED_CODES = {"002003", "003001"}


def is_denied(exc) -> bool:
    code = str(getattr(exc, "errno", "") or "").zfill(6)
    msg = str(exc).lower()
    return code in DENIED_CODES or "insufficient privileges" in msg or "not authorized" in msg


def _env(cfg, key, required=True):
    name = cfg.get(key, "")
    value = os.environ.get(name, "") if name else ""
    if required and not value:
        raise apt.MatrixError(f"set the env var named by adapter.{key} ({name or 'unset'})")
    return value


class SnowflakeAdapter:
    name = "snowflake"

    def __init__(self, matrix, connect=None):
        self.m = matrix
        cfg = matrix["adapter"]
        if connect is None:
            import snowflake.connector  # ImportError -> exit 2
            kwargs = {"account": _env(cfg, "account_env"), "user": _env(cfg, "user_env")}
            if cfg.get("warehouse"):
                kwargs["warehouse"] = cfg["warehouse"]
            if cfg.get("private_key_path_env"):
                kwargs["private_key_file"] = _env(cfg, "private_key_path_env")
            else:
                kwargs["authenticator"] = cfg.get("authenticator", "externalbrowser")
            connect = lambda: snowflake.connector.connect(**kwargs)  # noqa: E731
        self.conn = connect()

    def describe(self):
        return "snowflake (USE ROLE + USE SECONDARY ROLES NONE per check)"

    def query(self, role, obj, sql, params=(), session=None):
        cur = self.conn.cursor()
        try:
            cur.execute(f'USE ROLE "{role.upper()}"')
            cur.execute("USE SECONDARY ROLES NONE")
            cur.execute(sql.format(obj=obj).replace("?", "%s"), tuple(params))
            cols = [d[0] for d in cur.description or ()]
            return cols, cur.fetchall()
        except Exception as e:  # noqa: BLE001
            if is_denied(e):
                raise apt.Denied(str(e).splitlines()[0])
            raise
        finally:
            cur.close()

    def close(self):
        self.conn.close()


def make(matrix):
    return SnowflakeAdapter(matrix)
