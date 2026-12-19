"""PostgreSQL rule pack for sql_lint.py (--pack postgres). Loaded by file path; not imported directly.

create-index-blocking     CREATE INDEX without CONCURRENTLY blocks writes to the table for the whole build.
                          (CONCURRENTLY cannot run inside a transaction block; run it on its own.)
alter-column-type         ALTER TABLE ... ALTER COLUMN ... TYPE usually rewrites the table under an ACCESS
                          EXCLUSIVE lock: reads and writes wait for the whole rewrite.
"""


def create_index(ctx, s):
    if s.up(0) != "CREATE":
        return
    i = 2 if s.up(1) == "UNIQUE" else 1
    if s.up(i) == "INDEX" and s.up(i + 1) != "CONCURRENTLY":
        yield ("create-index-blocking", s.t[0], "CREATE INDEX without CONCURRENTLY blocks writes during the build")


def alter_type(ctx, s):
    if s.up(0) != "ALTER" or s.up(1) != "TABLE":
        return
    for i in range(len(s.t) - 1):
        if s.up(i) == "TYPE" and (s.up(i - 1) not in ("", "DATA") or s.up(i - 2) == "COLUMN") and \
                any(s.up(k) == "ALTER" for k in range(2, i)):
            yield ("alter-column-type", s.t[i], "ALTER COLUMN TYPE can rewrite the table under ACCESS EXCLUSIVE lock")
            return


RULES = {
    "create-index-blocking": ("CREATE INDEX without CONCURRENTLY", create_index),
    "alter-column-type": ("ALTER COLUMN ... TYPE (table rewrite)", alter_type),
}
