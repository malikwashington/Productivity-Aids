#!/usr/bin/env python3
"""sql_scope_guard.py - parse-tree checks that a read query states its own scope (sqlglot).
Library AND PreToolUse hook. Companion to sql-and-write-gates/sql_guardrail.py, which decides
WHAT may be queried (statement type, schema allowlist, functions, MEASURE, LIMIT); this decides
whether the query SAYS WHAT IT WANTS.

Rules
  1. No star in the select list. `SELECT *` and `t.*` are rejected: name the columns, so a new
     upstream column never silently joins an answer or an export. COUNT(*) is allowed
     (allowCountStar), and so is a star inside an EXISTS subquery.
  2. A row list needs a real narrowing WHERE. A query that returns rows (not an aggregate or a
     GROUP BY summary) must carry at least one predicate that mentions a column and is not
     always-true, in a WHERE or HAVING anywhere in the statement.
  3. No always-true predicate. `1=1`, `'a'='a'`, `TRUE`, `x = x`, `1 > 0`, an OR branch that is
     always true, or `ON 1=1` - the shapes used to satisfy a WHERE check without narrowing
     anything. Rule 3 holds even when rule 2 is switched off.

Rules 2 and 3 together are the point: rule 2 alone is satisfied by `WHERE 1=1`.

Library use:   from sql_scope_guard import check, ScopeError
               check(sql, dialect="databricks")            # raises ScopeError, else returns a Scope
Hook use (settings.json -> hooks.PreToolUse, matcher = your SQL tool names exactly):
               python "$CLAUDE_PROJECT_DIR/.claude/hooks/kit/sql-scope-guard/sql_scope_guard.py"  (timeout 10)
  Config: sql-scope-guard.json beside this file (copy sql-scope-guard.example.json). Deny =
  permissionDecision JSON on stdout, exit 0. Missing sqlglot, missing config or an unreadable
  payload fails CLOSED (exit 2).
Check mode:    python sql_scope_guard.py --sql "SELECT ..."        exit 1 if a rule fails
               python sql_scope_guard.py --file q.sql [--dialect databricks] [--allow-row-list]
Requires: pip install sqlglot
"""
from __future__ import annotations

import argparse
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


class ScopeError(Exception):
    """Raised with a message that is safe to return to the model."""


@dataclass(frozen=True)
class Scope:
    shape: str              # "row list" or "summary"
    narrowing: tuple        # the predicates that count as narrowing
    stars: int              # stars allowed through (COUNT(*), EXISTS)


def _unwrap(node):
    while isinstance(node, (exp.Paren, exp.Subquery)) and node.this is not None:
        node = node.this
    return node


def _conjuncts(node):
    node = _unwrap(node)
    if isinstance(node, exp.And):
        return _conjuncts(node.left) + _conjuncts(node.right)
    return [node]


def _as_number(lit):
    try:
        return float(lit.name)
    except (TypeError, ValueError):
        return None


def _cmp_literals(op, left, right) -> bool:
    """Is this literal-vs-literal comparison true? Unknown shapes are reported as not-true."""
    ln, rn = _as_number(left), _as_number(right)
    if ln is not None and rn is not None:
        a, b = ln, rn
    elif left.is_string and right.is_string:
        a, b = left.name, right.name
    else:
        return False
    if isinstance(op, exp.EQ):
        return a == b
    if isinstance(op, exp.NEQ):
        return a != b
    if isinstance(op, exp.GT):
        return a > b
    if isinstance(op, exp.LT):
        return a < b
    if isinstance(op, exp.GTE):
        return a >= b
    if isinstance(op, exp.LTE):
        return a <= b
    return False


def _always_true(node) -> bool:
    node = _unwrap(node)
    if isinstance(node, exp.Boolean):
        return bool(node.this)
    if isinstance(node, exp.Or):
        return _always_true(node.left) or _always_true(node.right)
    if isinstance(node, exp.And):
        return _always_true(node.left) and _always_true(node.right)
    if isinstance(node, (exp.EQ, exp.NEQ, exp.GT, exp.LT, exp.GTE, exp.LTE)):
        left, right = _unwrap(node.left), _unwrap(node.right)
        if isinstance(left, exp.Literal) and isinstance(right, exp.Literal):
            return _cmp_literals(node, left, right)
        if isinstance(node, exp.EQ) and isinstance(left, exp.Column) and isinstance(right, exp.Column):
            return left.sql() == right.sql()
    return False


def _is_narrowing(node) -> bool:
    """A predicate narrows when it mentions a column and is not always-true."""
    if _always_true(node):
        return False
    return any(True for _ in _unwrap(node).find_all(exp.Column))


def _star_allowed(star) -> bool:
    """COUNT(*) and a star inside EXISTS(...) select nothing, so they are not a column list."""
    parent = star.parent
    if isinstance(parent, exp.Column):          # t.*
        parent = parent.parent
    if isinstance(parent, exp.Count):
        return True
    node = star
    while node is not None:
        if isinstance(node, exp.Exists):
            return True
        node = node.parent
    return False


def _branches(tree):
    """Top-level selects whose rows reach the caller (a set operation has several)."""
    if isinstance(tree, exp.SetOperation):
        out = []
        for side in (tree.left, tree.right):
            out.extend(_branches(_unwrap(side)))
        return out
    return [tree] if isinstance(tree, exp.Select) else []


def _is_summary(select) -> bool:
    if select.args.get("group") is not None:
        return True
    picks = [e for e in select.expressions if not isinstance(e, exp.Star)]
    if not picks:
        return False
    return all(any(True for _ in e.find_all(exp.AggFunc)) for e in picks)


def check(sql: str, *, dialect: str = "databricks", allow_select_star: bool = False,
          allow_count_star: bool = True, require_narrowing_where: bool = True,
          reject_always_true: bool = True, max_chars: int = MAX_SQL_CHARS) -> Scope:
    if sqlglot is None:
        raise ScopeError("sqlglot is not installed; the scope guard cannot judge this statement.")
    if not isinstance(sql, str) or not sql.strip():
        raise ScopeError("Provide one SELECT statement.")
    if len(sql) > max_chars:
        raise ScopeError(f"The statement is longer than {max_chars} characters; simplify it.")
    try:
        stmts = [s for s in sqlglot.parse(sql, read=dialect) if s is not None]
    except sqlglot.errors.SqlglotError as e:
        first = str(e).splitlines()[0][:200] if str(e) else "syntax error"
        raise ScopeError(f"The SQL could not be parsed ({first}). Use {dialect} SQL syntax.")
    if len(stmts) != 1:
        raise ScopeError("Exactly one SELECT statement is allowed.")
    tree = stmts[0]
    if not isinstance(tree, (exp.Select, exp.SetOperation)):
        raise ScopeError("Only SELECT queries are allowed.")

    # Rule 1 - no star in a select list.
    stars = 0
    if not allow_select_star:
        for star in tree.find_all(exp.Star):
            if _star_allowed(star) and allow_count_star:
                stars += 1
                continue
            if _star_allowed(star) and not allow_count_star:
                raise ScopeError("COUNT(*) is not allowed; count a named column.")
            raise ScopeError("SELECT * is not allowed; name the columns you need, so a new "
                             "upstream column never joins the answer unasked.")

    # Rule 3 - no always-true predicate, wherever it sits.
    if reject_always_true:
        conditions = [(w, "WHERE") for w in tree.find_all(exp.Where)]
        conditions += [(h, "HAVING") for h in tree.find_all(exp.Having)]
        for node, label in conditions:
            if node.this is None:
                continue
            for part in _conjuncts(node.this):
                if _always_true(part):
                    raise ScopeError(
                        f"The {label} predicate `{part.sql(dialect=dialect)[:80]}` is always true, so it "
                        f"narrows nothing. Filter on a real value instead of working around the check.")
        for join in tree.find_all(exp.Join):
            on = join.args.get("on")
            if on is not None and _always_true(on):
                raise ScopeError(f"The join condition `{on.sql(dialect=dialect)[:80]}` is always true; "
                                 f"join on the keys, or say CROSS JOIN if that is the intent.")

    # Rule 2 - a row list needs a narrowing predicate.
    narrowing = []
    for node in list(tree.find_all(exp.Where)) + list(tree.find_all(exp.Having)):
        if node.this is None:
            continue
        narrowing.extend(p.sql(dialect=dialect) for p in _conjuncts(node.this) if _is_narrowing(p))
    branches = _branches(tree)
    shape = "summary" if branches and all(_is_summary(b) for b in branches) else "row list"
    if require_narrowing_where and shape == "row list" and not narrowing:
        raise ScopeError("A row list needs at least one narrowing WHERE predicate (a column compared "
                         "with a real value). Add the filter the question implies, or return a summary "
                         "(an aggregate or a GROUP BY) instead.")
    return Scope(shape=shape, narrowing=tuple(narrowing), stars=stars)


def _deny(reason: str) -> None:
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": f"[sql-scope-guard] {reason}",
    }}))
    sys.exit(0)


def _fail_closed(reason: str) -> None:
    sys.stderr.write(f"sql-scope-guard: BLOCKED. {reason}\n")
    sys.exit(2)


def hook_main() -> None:
    if sqlglot is None:
        _fail_closed("sqlglot is not installed (pip install sqlglot); refusing to pass an unchecked statement.")
    cfg_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sql-scope-guard.json")
    try:
        with open(cfg_path, encoding="utf-8") as fh:
            cfg = json.load(fh)
    except (OSError, ValueError) as e:
        _fail_closed(f"config {cfg_path} could not be read ({e}); copy sql-scope-guard.example.json.")
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        _fail_closed("hook payload is not valid JSON.")
    ti = payload.get("tool_input") or {}
    sql = None
    for field in cfg.get("sqlFields", ["sql", "query", "statement"]):
        value = ti.get(field)
        if isinstance(value, str) and value.strip():
            sql = value
            break
    if sql is None:
        _fail_closed("no SQL found in tool_input.")
    try:
        check(sql,
              dialect=cfg.get("dialect", "databricks"),
              allow_select_star=bool(cfg.get("allowSelectStar", False)),
              allow_count_star=bool(cfg.get("allowCountStar", True)),
              require_narrowing_where=bool(cfg.get("requireNarrowingWhere", True)),
              reject_always_true=bool(cfg.get("rejectAlwaysTrue", True)))
    except ScopeError as e:
        _deny(str(e))
    sys.exit(0)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Check that a read query states its own scope.")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--sql")
    src.add_argument("--file")
    ap.add_argument("--dialect", default="databricks")
    ap.add_argument("--allow-select-star", action="store_true")
    ap.add_argument("--no-count-star", action="store_true", help="reject COUNT(*) as well")
    ap.add_argument("--allow-row-list", action="store_true", help="skip rule 2 (narrowing WHERE)")
    ap.add_argument("--allow-always-true", action="store_true", help="skip rule 3")
    args = ap.parse_args(argv)
    sql = args.sql
    if args.file:
        try:
            with open(args.file, encoding="utf-8") as fh:
                sql = fh.read()
        except OSError as e:
            sys.stderr.write(f"{args.file}: {e}\n")
            return 2
    try:
        scope = check(sql, dialect=args.dialect,
                      allow_select_star=args.allow_select_star,
                      allow_count_star=not args.no_count_star,
                      require_narrowing_where=not args.allow_row_list,
                      reject_always_true=not args.allow_always_true)
    except ScopeError as e:
        print(f"FAIL  {e}")
        return 1
    print(f"OK    {scope.shape}; narrowing predicates: {', '.join(scope.narrowing) or 'none (summary)'}")
    return 0


if __name__ == "__main__":
    if sys.stdin is not None and not sys.stdin.isatty() and len(sys.argv) == 1:
        try:
            hook_main()
        except SystemExit:
            raise
        except Exception as e:  # noqa: BLE001 - a hook must never crash open
            _fail_closed(f"internal error ({e}); failing closed.")
    sys.exit(main())
