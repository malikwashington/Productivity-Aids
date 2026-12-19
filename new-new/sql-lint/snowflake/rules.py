"""Snowflake rule pack for sql_lint.py (--pack snowflake). Loaded by file path; not imported directly.

ddl-in-transaction        CREATE / ALTER / DROP / TRUNCATE between BEGIN and COMMIT: Snowflake DDL commits
                          the open transaction implicitly, so the "transaction" is two transactions.
create-or-replace-table   CREATE OR REPLACE TABLE drops the table (data, grants, Time Travel lineage of
                          the old object) and builds a new one; CREATE OR REPLACE VIEW without COPY
                          GRANTS drops the grants on the view.
copy-on-error-continue    COPY INTO ... ON_ERROR = CONTINUE / SKIP_FILE loads what parses and drops the
                          rest silently; capture the rejects (VALIDATE / RETURN_ERRORS) if you use it.
"""

OPEN, CLOSE = {"BEGIN", "START"}, {"COMMIT", "ROLLBACK"}
DDL = {"CREATE", "ALTER", "DROP", "TRUNCATE"}


def ddl_in_txn(ctx, stmts):
    open_at = None
    for s in stmts:
        first = s.up(0)
        if first in OPEN:
            open_at = s.t[0]
        elif first in CLOSE:
            open_at = None
        elif first in DDL and open_at is not None:
            yield ("ddl-in-transaction", s.t[0],
                   f"{first} inside the transaction opened on line {open_at.line}: Snowflake DDL commits implicitly; "
                   "run DDL before BEGIN")


def create_or_replace(ctx, s):
    if not (s.up(0) == "CREATE" and s.up(1) == "OR" and s.up(2) == "REPLACE"):
        return
    words = {tk.up for tk in s.t if tk.kind == "word"}
    head = [s.up(i) for i in range(3, min(6, len(s.t)))]
    if "TABLE" in head and not ({"TEMP", "TEMPORARY"} & set(head)):
        yield ("create-or-replace-table", s.t[0],
               "CREATE OR REPLACE TABLE drops and recreates the table (data and grants); use CREATE TABLE IF NOT EXISTS + DML")
    elif "VIEW" in head and not ("COPY" in words and "GRANTS" in words):
        yield ("create-or-replace-table", s.t[0], "CREATE OR REPLACE VIEW without COPY GRANTS drops the view's grants")


def copy_on_error(ctx, s):
    if s.up(0) != "COPY":
        return
    for i in range(len(s.t) - 2):
        if s.up(i) == "ON_ERROR" and s.t[i + 1].value == "=":
            v = s.t[i + 2].value.strip("'").upper()
            if v in ("CONTINUE", "SKIP_FILE") or v.startswith("SKIP_FILE_"):
                yield ("copy-on-error-continue", s.t[i],
                       f"ON_ERROR = {v} drops bad rows/files silently; capture them (RETURN_ERRORS / VALIDATE)")


FILE_RULES = {"ddl-in-transaction": ("DDL inside BEGIN...COMMIT (implicit commit)", ddl_in_txn)}
RULES = {
    "create-or-replace-table": ("CREATE OR REPLACE TABLE / VIEW without COPY GRANTS", create_or_replace),
    "copy-on-error-continue": ("COPY INTO with ON_ERROR = CONTINUE / SKIP_FILE", copy_on_error),
}
