#!/usr/bin/env python3
"""sql_guardrail.py - parse-tree SQL guardrail (sqlglot). Library AND PreToolUse hook.

Rules
  1. One statement; SELECT / set operation only (CTEs allowed). No DDL, DML, SET, USE, SELECT INTO, ...
  2. Every table is <catalog>.<schema>.* from the allowlist, or a CTE defined in the statement.
     Unqualified non-CTE names are rejected (no reliance on the session's default schema).
  3. Table-valued functions only from functionSchemas; dangerous functions blocked everywhere
     (file/stream readers, http_request, reflect, secret, ai_*, ...).
  4. Optional: no hand-written aggregate over a governed measure column; use MEASURE(<name>).
  5. A row LIMIT is always present and never above maxRows; LIMIT must be a literal.
  6. No bind parameters; comments stripped; the statement is regenerated from the parsed tree and
     must itself re-parse to one SELECT.

Library use:   from sql_guardrail import check, GuardrailError
               checked = check(sql, allowed_schemas={("cat", "sch")}, measures=set(), max_rows=1000)
               run(checked.sql)                                  # the regenerated, LIMITed statement
Hook use (settings.json -> hooks.PreToolUse, matcher = your SQL tool names exactly):
               python "$CLAUDE_PROJECT_DIR/.claude/hooks/kit/sql-and-write-gates/sql_guardrail.py"   (timeout 10)
  Config: sql-guardrail.json beside this file (copy sql-guardrail.example.json). A hook cannot
  rewrite the call, so in hook mode a missing or over-cap LIMIT is DENIED with the fix rather than
  appended. Deny = permissionDecision JSON on stdout, exit 0. Missing sqlglot, missing config or an
  unreadable payload fails CLOSED (exit 2).
Requires: pip install sqlglot
"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass

MAX_SQL_CHARS = 20_000

try:
    import sqlglot
    from sqlglot import exp
except ImportError:  # handled in hook mode; library callers get the ImportError on use
    sqlglot = None
    exp = None

BLOCKED_FUNCTIONS = {
    "read_files", "read_kafka", "read_kinesis", "read_pubsub", "read_pulsar", "read_statestore", "read_csv",
    "read_json", "read_parquet", "cloud_files_state", "event_log", "http_request", "java_method", "reflect",
    "secret", "try_secret", "list_secrets", "vector_search", "url_fetch", "stream", "table_changes",
    "pg_read_file", "pg_read_binary_file", "pg_ls_dir", "pg_sleep", "dblink", "lo_import", "lo_export",
}
BLOCKED_PREFIXES = ("ai_",)
_FORBIDDEN_NAMES = ("Insert", "Update", "Delete", "Merge", "Create", "Drop", "Alter", "Command", "Set", "Use",
                    "Copy", "Into", "TruncateTable", "Grant", "Revoke", "Cache", "Uncache", "Refresh", "LoadData",
                    "Analyze", "Describe", "Show", "Lock", "Transaction", "Commit", "Rollback", "Pragma")


class GuardrailError(Exception):
    """Raised with a message that is safe to return to the model."""


@dataclass(frozen=True)
class Checked:
    sql: str
    objects: tuple
    limit: int
    had_limit: bool


def _forbidden():
    return tuple(getattr(exp, n) for n in _FORBIDDEN_NAMES if hasattr(exp, n))


def _func_name(node) -> str:
    if isinstance(node, exp.Anonymous):
        return str(node.name).lower()
    return (node.sql_name() if hasattr(node, "sql_name") else node.key).lower()


def check(sql: str, *, allowed_schemas: set, measures: set, max_rows: int,
          dialect: str = "databricks", function_schemas: set | None = None,
          max_chars: int = MAX_SQL_CHARS) -> Checked:
    if sqlglot is None:
        raise GuardrailError("sqlglot is not installed; the guardrail cannot judge this statement.")
    if not isinstance(sql, str) or not sql.strip():
        raise GuardrailError("Provide one SELECT statement.")
    if len(sql) > max_chars:
        raise GuardrailError(f"The statement is longer than {max_chars} characters; simplify it.")
    try:
        stmts = [s for s in sqlglot.parse(sql, read=dialect) if s is not None]
    except sqlglot.errors.SqlglotError as e:
        first = str(e).splitlines()[0][:200] if str(e) else "syntax error"
        raise GuardrailError(f"The SQL could not be parsed ({first}). Use {dialect} SQL syntax.")
    if len(stmts) != 1:
        raise GuardrailError("Exactly one SELECT statement is allowed.")
    tree = stmts[0]
    if not isinstance(tree, (exp.Select, exp.SetOperation)):
        raise GuardrailError("Only SELECT queries are allowed.")
    if any(True for _ in tree.find_all(*_forbidden())):
        raise GuardrailError("The statement contains a non-read operation; only SELECT is allowed.")
    if any(True for _ in tree.find_all(exp.Placeholder, exp.Parameter)):
        raise GuardrailError("Bind parameters are not supported; write literal values.")
    if any(lat.args.get("view") for lat in tree.find_all(exp.Lateral)):
        raise GuardrailError("LATERAL VIEW is not supported; use explode() in the SELECT list instead.")

    for fn in tree.find_all(exp.Func):
        name = _func_name(fn)
        if name in BLOCKED_FUNCTIONS or name.startswith(BLOCKED_PREFIXES):
            raise GuardrailError(f"The function {name}() is not allowed.")

    fn_schemas = {s.lower() for s in (function_schemas or set())}
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    allowed = {(c.lower(), s.lower()) for c, s in allowed_schemas}
    objects = set()
    for t in tree.find_all(exp.Table):
        is_function = not isinstance(t.this, exp.Identifier)
        catalog, db = t.catalog.lower(), t.db.lower()
        name = (t.this.name if is_function else t.name).lower()
        if not catalog and not db and not is_function and name in ctes:
            continue
        if not catalog or not db:
            raise GuardrailError(f"Use fully qualified names (catalog.schema.object); "
                                 f"'{t.sql(dialect=dialect)}' is not.")
        if (catalog, db) not in allowed:
            raise GuardrailError(f"{catalog}.{db}.{name} is outside the allowed schemas.")
        if is_function and db not in fn_schemas:
            raise GuardrailError("Table functions are only allowed from the configured function schemas.")
        objects.add(f"{catalog}.{db}.{name}")

    governed = {m.lower() for m in measures}
    if governed:
        for agg in tree.find_all(exp.AggFunc):
            cols = {c.name.lower() for c in agg.find_all(exp.Column)}
            hit = sorted(cols & governed)
            if hit:
                raise GuardrailError(f"Use MEASURE({', '.join(hit)}) instead of {agg.sql(dialect=dialect)[:80]}.")

    for node in tree.walk():
        if getattr(node, "comments", None):
            node.comments = None

    had_limit = False
    if isinstance(tree, exp.SetOperation):
        tree = exp.select("*").from_(tree.subquery("q")).limit(max_rows)
        limit = max_rows
    else:
        lim = tree.args.get("limit")
        if lim is None:
            tree = tree.limit(max_rows)
            limit = max_rows
        else:
            expr = lim.expression if isinstance(lim, exp.Limit) else lim
            if not isinstance(expr, exp.Literal) or not expr.is_int:
                raise GuardrailError("LIMIT must be a whole number.")
            had_limit = int(expr.this) <= max_rows
            limit = min(int(expr.this), max_rows)
            tree = tree.limit(limit)
    out = tree.sql(dialect=dialect)
    try:
        again = [x for x in sqlglot.parse(out, read=dialect) if x is not None]
    except sqlglot.errors.SqlglotError:
        again = []
    if len(again) != 1 or not isinstance(again[0], (exp.Select, exp.SetOperation)):
        raise GuardrailError("This SQL construct is not supported; rewrite it more simply.")
    return Checked(sql=out, objects=tuple(sorted(objects)), limit=limit, had_limit=had_limit)


def _deny(reason: str) -> None:
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": f"[sql-guardrail] {reason}",
    }}))
    sys.exit(0)


def _fail_closed(reason: str) -> None:
    sys.stderr.write(f"sql-guardrail: BLOCKED. {reason}\n")
    sys.exit(2)


def hook_main() -> None:
    if sqlglot is None:
        _fail_closed("sqlglot is not installed (pip install sqlglot); refusing to pass an unchecked statement.")
    cfg_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sql-guardrail.json")
    try:
        with open(cfg_path, encoding="utf-8") as fh:
            cfg = json.load(fh)
    except (OSError, ValueError) as e:
        _fail_closed(f"config {cfg_path} could not be read ({e}); copy sql-guardrail.example.json.")
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        _fail_closed("hook payload is not valid JSON.")
    ti = payload.get("tool_input") or {}
    sql = None
    for f in cfg.get("sqlFields", ["sql", "query", "statement"]):
        v = ti.get(f)
        if isinstance(v, str) and v.strip():
            sql = v
            break
    if sql is None:
        _fail_closed("no SQL found in tool_input.")
    schemas = set()
    for entry in cfg.get("allowedSchemas", []):
        parts = str(entry).split(".")
        if len(parts) == 2 and not entry.startswith("<"):
            schemas.add((parts[0], parts[1]))
    if not schemas:
        _fail_closed("allowedSchemas is empty; nothing is queryable.")
    max_rows = int(cfg.get("maxRows", 1000))
    try:
        checked = check(sql, allowed_schemas=schemas, measures=set(cfg.get("measures", [])), max_rows=max_rows,
                        dialect=cfg.get("dialect", "databricks"),
                        function_schemas=set(cfg.get("functionSchemas", [])))
    except GuardrailError as e:
        _deny(str(e))
    if not checked.had_limit:
        _deny(f"Add a literal LIMIT of at most {max_rows} rows, e.g.: {checked.sql}")
    sys.exit(0)


if __name__ == "__main__":
    try:
        hook_main()
    except SystemExit:
        raise
    except Exception as e:
        _fail_closed(f"internal error ({e}); failing closed.")
