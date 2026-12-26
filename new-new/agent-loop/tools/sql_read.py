#!/usr/bin/env python3
"""tools/sql_read.py - example READ-ONLY SQL tool for agent_loop (sqlite), with defence in depth.

handler: run(args, ctx) -> {"columns", "rows", "truncated", "guard"}

Layer 1 - statement check. If the repo's parse-tree guardrail is importable
          (the sql-and-write-gates module's sql_guardrail.py, found by registry name, needs sqlglot) AND the tool
          config gives "allowed_schemas": [["<catalog>", "<schema>"], ...], its check() is used.
          Otherwise a built-in check: one statement, SELECT/WITH only, no write/DDL/attach/pragma
          keywords outside string literals.
Layer 2 - the database is opened read-only (URI mode=ro) with PRAGMA query_only=ON.
Layer 3 - a sqlite authorizer allows only SELECT / READ / FUNCTION / RECURSIVE; everything else is
          denied by the engine itself, whatever the text check missed.
Rows are capped at max_rows (config, default 200).

Make the demo database:  python tools/sql_read.py --make-example out/example.db
"""
import re
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE.parent) not in sys.path:
    sys.path.insert(0, str(HERE.parent))     # the module's own _kitpath.py
from _kitpath import resolve  # noqa: E402
FORBIDDEN = re.compile(r"\b(insert|update|delete|drop|alter|create|attach|detach|pragma|replace|vacuum|"
                       r"reindex|analyze|begin|commit|rollback|savepoint|release|grant|revoke|truncate|"
                       r"merge|upsert|load_extension|writefile|readfile)\b", re.I)
BLOCKED_FUNCS = {"load_extension", "readfile", "writefile", "edit", "fts3_tokenizer"}


class ToolError(Exception):
    pass


def strip_sql(sql: str) -> str:
    """Remove comments and string-literal contents (string-aware), for keyword scanning."""
    out, i, n = [], 0, len(sql)
    while i < n:
        c = sql[i]
        if c in "'\"`":
            q = c
            out.append(q)
            i += 1
            while i < n:
                if sql[i] == q:
                    if i + 1 < n and sql[i + 1] == q:
                        i += 2
                        continue
                    break
                i += 1
            out.append(q)
            i += 1
        elif sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j < 0 else j
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            i = n if j < 0 else j + 2
            out.append(" ")
        else:
            out.append(c)
            i += 1
    return "".join(out)


def builtin_check(sql: str) -> str:
    bare = strip_sql(sql).strip()
    if bare.endswith(";"):
        bare = bare[:-1].rstrip()
    if ";" in bare:
        raise ToolError("exactly one statement is allowed")
    if not re.match(r"(?is)^(select|with)\b", bare):
        raise ToolError("only SELECT (or WITH ... SELECT) is allowed")
    m = FORBIDDEN.search(bare)
    if m:
        raise ToolError(f"keyword {m.group(1).upper()} is not allowed in a read-only query")
    return sql.strip().rstrip(";")


def guard_path():
    """sql_guardrail.py of the sql-and-write-gates module, or None (the built-in check then runs)."""
    return resolve("sql-and-write-gates", "sql_guardrail", start=HERE, optional=True,
                   fallback="using the built-in read-only check")


def guarded(sql: str, cfg: dict):
    guard = guard_path() if cfg.get("allowed_schemas") else None
    if guard is not None:
        try:
            sys.path.insert(0, str(guard.parent))
            import sql_guardrail as g    # noqa: E402
        except ImportError:
            g = None
        finally:
            if sys.path and sys.path[0] == str(guard.parent):
                sys.path.pop(0)
        if g is not None and getattr(g, "sqlglot", None) is not None:
            try:
                checked = g.check(sql, allowed_schemas={tuple(x) for x in cfg["allowed_schemas"]},
                                  measures=set(), max_rows=int(cfg.get("max_rows", 200)),
                                  dialect=cfg.get("dialect", "sqlite"))
            except g.GuardrailError as e:
                raise ToolError(str(e))
            return checked.sql, "sql_guardrail"
    return builtin_check(sql), "builtin"


def _authorizer(action, arg1, arg2, dbname, source):
    allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ}
    if action in allowed:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION:
        return sqlite3.SQLITE_DENY if (arg2 or "").lower() in BLOCKED_FUNCS else sqlite3.SQLITE_OK
    if action == getattr(sqlite3, "SQLITE_RECURSIVE", -1):
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def run(args, ctx):
    sql = args.get("sql", "")
    db = Path(ctx.get("db", "out/example.db"))
    if not db.is_absolute():
        db = Path(ctx.get("_base", ".")) / db
    if not db.is_file():
        raise ToolError(f"database not found: {db.name}")
    stmt, guard = guarded(sql, ctx)
    max_rows = int(ctx.get("max_rows", 200))
    conn = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        conn.execute("PRAGMA query_only=ON")
        conn.set_authorizer(_authorizer)
        try:
            cur = conn.execute(stmt)
        except sqlite3.DatabaseError as e:
            raise ToolError(f"query rejected: {e}")
        rows = cur.fetchmany(max_rows + 1)
        cols = [d[0] for d in cur.description or []]
    finally:
        conn.close()
    return {"columns": cols, "rows": [list(r) for r in rows[:max_rows]],
            "truncated": len(rows) > max_rows, "guard": guard}


def make_example(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    c = sqlite3.connect(str(path))
    c.executescript("""
        CREATE TABLE ticket (id TEXT PRIMARY KEY, opened TEXT, severity TEXT, status TEXT, title TEXT);
        INSERT INTO ticket VALUES
          ('T-1', '2026-01-02', 'high', 'open', 'Disk nearly full on node-3'),
          ('T-2', '2026-01-03', 'low', 'closed', 'Typo on status page'),
          ('T-3', '2026-01-04', 'medium', 'open', 'Nightly job slow'),
          ('T-4', '2026-01-05', 'high', 'open', 'Certificate expires in 5 days');
    """)
    c.commit()
    c.close()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--make-example":
        make_example(Path(sys.argv[2]))
        print(f"wrote {sys.argv[2]}")
    else:
        print(__doc__)
