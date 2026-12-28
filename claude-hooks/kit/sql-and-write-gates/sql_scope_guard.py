#!/usr/bin/env python3
"""sql_scope_guard.py - parse-tree checks that a read query states its own scope, INCLUDING
its tenant (sqlglot). Rules 1-3 say what the query names and narrows; rule 4 pins its tenant.

Answers "does this query say what it wants - and whose rows it wants?". Library AND PreToolUse hook.
Companion to sql-and-write-gates/sql_guardrail.py, which decides WHAT may be queried (statement
type, schema allowlist, functions, MEASURE, LIMIT); this decides whether the query SAYS WHAT IT WANTS.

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
  4. tenant_key. Every reference to a governed table (config governedTables: table -> tenant
     column) must be pinned to one tenant: an `=` or `IN` predicate on that reference's tenant
     column, as a top-level AND conjunct of the WHERE of the SELECT that reads the table (or of an
     inner join's ON; a LEFT JOIN's ON pins only the joined table). It applies to every SELECT in
     the statement - joins, CTEs, subqueries, each UNION branch - and to summaries too.
       - a predicate only inside an OR branch does not count;
       - comparing the column with itself does not count;
       - the value must be what tenantValue allows: "bind" (:p, ?, %(p)s, %s, $1, @p),
         "session" (a call to one of sessionFunctions, e.g. current_setting('app.tenant_id')),
         "bind_or_session" (default) or "any" (literals too);
       - an equality to another reference's tenant column (o.tenant_id = l.tenant_id) carries the
         pin across, so filtering one table and joining on the tenant key is enough;
       - an unqualified tenant column resolves only when the SELECT reads exactly one source, or
         exactly one governed table. Anything that cannot be resolved does not count (fail closed).

Library use:   from sql_scope_guard import check, ScopeError, load_config
               check(sql, dialect="databricks", governed_tables={"sales.orders": "tenant_id"})
Hook use (settings.json -> hooks.PreToolUse, matcher = your SQL tool names exactly):
               python "$CLAUDE_PROJECT_DIR/.claude/hooks/kit/sql-and-write-gates/sql_scope_guard.py"  (timeout 10)
  Config: sql-scope-guard.json beside this file (copy sql-scope-guard.example.json),
  or the path in env SQL_SCOPE_GUARD_CONFIG. Deny = permissionDecision JSON on stdout,
  exit 0. Missing sqlglot, missing or invalid config, or an unreadable payload fails CLOSED (exit 2).
Check mode:    python sql_scope_guard.py --sql "SELECT ..." [--config cfg.json]
                      [--governed sales.orders=tenant_id] [--tenant-value bind|session|bind_or_session|any]
               python sql_scope_guard.py --file q.sql [--dialect databricks] [--allow-row-list]
Exit codes: 0 every rule passes, 1 a rule failed, 2 bad input or config.
Requires: pip install sqlglot
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass

MAX_SQL_CHARS = 20_000
CONFIG_ENV = "SQL_SCOPE_GUARD_CONFIG"
OLD_CONFIG_ENV = "SQL_SCOPE_GUARD_TENANT_CONFIG"
OLD_CONFIG_FILE = "sql-scope-guard-tenant.json"
CONFIG_FILE = "sql-scope-guard.json"
TENANT_VALUE_MODES = ("bind", "session", "bind_or_session", "any")
DEFAULT_SESSION_FUNCTIONS = ("current_setting", "session_context", "sys_context")
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")

try:
    import sqlglot
    from sqlglot import exp
except ImportError:  # handled in hook mode; library callers get the ImportError on use
    sqlglot = None
    exp = None


class ScopeError(Exception):
    """Raised with a message that is safe to return to the model."""


class ConfigError(Exception):
    """The guard's configuration is unusable. Callers fail closed (exit 2)."""


@dataclass(frozen=True)
class Scope:
    shape: str              # "row list" or "summary"
    narrowing: tuple        # the predicates that count as narrowing
    stars: int              # stars allowed through (COUNT(*), EXISTS)
    tenant_pins: tuple = () # "<table> AS <alias>: <how it is pinned>" per governed reference


# --------------------------------------------------------------------------- config (pure Python)

def parse_governed(spec) -> dict:
    """Normalise governedTables: {"schema.table": "tenant_col"} -> {("schema","table"): "tenant_col"}.

    Also accepts a list of {"table": ..., "tenant_column": ...}. Names are lower-cased; quoting is
    not supported in config (write the identifier as the catalog stores it, case-insensitively).
    """
    if spec is None:
        return {}
    if isinstance(spec, list):
        pairs = []
        for item in spec:
            if not isinstance(item, dict) or "table" not in item or "tenant_column" not in item:
                raise ConfigError('each governedTables entry needs "table" and "tenant_column"')
            pairs.append((item["table"], item["tenant_column"]))
    elif isinstance(spec, dict):
        pairs = list(spec.items())
    else:
        raise ConfigError("governedTables must be an object {table: tenant_column} or a list")
    out = {}
    for table, column in pairs:
        if not isinstance(table, str) or not isinstance(column, str):
            raise ConfigError("governedTables names must be strings")
        parts = tuple(p.strip().lower() for p in table.split("."))
        if not parts or len(parts) > 3 or not all(_IDENT.match(p) for p in parts):
            raise ConfigError(f"governedTables: bad table name {table!r} (want [catalog.][schema.]table)")
        if not _IDENT.match(column.strip()):
            raise ConfigError(f"governedTables: bad tenant column {column!r} for {table!r}")
        if parts in out and out[parts] != column.strip().lower():
            raise ConfigError(f"governedTables: {table!r} listed twice with different columns")
        out[parts] = column.strip().lower()
    return out


def load_config(source) -> dict:
    """Read and validate a config (path or dict). Returns the normalised keyword arguments of check()."""
    if isinstance(source, (str, os.PathLike)):
        try:
            with open(source, encoding="utf-8") as fh:
                cfg = json.load(fh)
        except (OSError, ValueError) as e:
            raise ConfigError(f"config {source} could not be read ({e})")
    else:
        cfg = source
    if not isinstance(cfg, dict):
        raise ConfigError("config must be a JSON object")
    if "governedTables" in cfg and "governed_tables" in cfg:
        raise ConfigError("give governedTables once (not also governed_tables)")
    mode = cfg.get("tenantValue", "bind_or_session")
    if mode not in TENANT_VALUE_MODES:
        raise ConfigError(f"tenantValue must be one of {', '.join(TENANT_VALUE_MODES)}")
    funcs = cfg.get("sessionFunctions", list(DEFAULT_SESSION_FUNCTIONS))
    if not isinstance(funcs, list) or not all(isinstance(f, str) and _IDENT.match(f) for f in funcs):
        raise ConfigError("sessionFunctions must be a list of function names")
    if mode == "session" and not funcs:
        raise ConfigError('tenantValue "session" needs at least one sessionFunctions entry')
    for flag in ("allowSelectStar", "allowCountStar", "requireNarrowingWhere", "rejectAlwaysTrue"):
        if flag in cfg and not isinstance(cfg[flag], bool):
            raise ConfigError(f"{flag} must be true or false")
    fields = cfg.get("sqlFields", ["sql", "query", "statement"])
    if not isinstance(fields, list) or not fields or not all(isinstance(f, str) for f in fields):
        raise ConfigError("sqlFields must be a non-empty list of strings")
    return {
        "dialect": cfg.get("dialect", "databricks"),
        "sql_fields": fields,
        "allow_select_star": cfg.get("allowSelectStar", False),
        "allow_count_star": cfg.get("allowCountStar", True),
        "require_narrowing_where": cfg.get("requireNarrowingWhere", True),
        "reject_always_true": cfg.get("rejectAlwaysTrue", True),
        "governed_tables": parse_governed(cfg.get("governedTables", cfg.get("governed_tables"))),
        "tenant_value": mode,
        "session_functions": tuple(f.lower() for f in funcs),
    }


def governed_column(governed: dict, parts: tuple):
    """Tenant column for a table reference, or None. Matches when either name is a suffix of the
    other, so an unqualified `orders` is governed by `sales.orders` (fail closed on ambiguity)."""
    for key, column in governed.items():
        n = min(len(key), len(parts))
        if n and key[-n:] == parts[-n:]:
            return column
    return None


# --------------------------------------------------------------------------- rules 1-3 (unchanged)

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


# --------------------------------------------------------------------------- rule 4: tenant_key

def _from_of(select):
    return select.args.get("from_") or select.args.get("from")


def _item_count(select) -> int:
    """Every FROM / JOIN item of a SELECT, tables, subqueries and CTE references alike."""
    return (1 if _from_of(select) is not None else 0) + len(select.args.get("joins") or [])


def _cte_names(tree) -> set:
    return {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}


def _sources(select, ctes: set):
    """(alias, Table node) for every table this SELECT reads directly (not via a subquery)."""
    out = []
    frm = _from_of(select)
    nodes = [frm.this] if frm is not None else []
    nodes += [j.this for j in select.args.get("joins") or []]
    for node in nodes:
        if isinstance(node, exp.Table) and node.name:
            parts = tuple(p.name.lower() for p in node.parts)
            if len(parts) == 1 and parts[0] in ctes:
                continue                     # a CTE reference; the CTE body is checked itself
            out.append(((node.alias_or_name or node.name).lower(), parts, node))
    return out


def _value_kind(node, session_functions: tuple):
    """'bind' | 'session' | 'literal' | 'column' | 'other' for the value side of a tenant predicate."""
    node = _unwrap(node)
    while isinstance(node, (exp.Cast, exp.Paren)) and node.this is not None:
        node = node.this
    if isinstance(node, (exp.Placeholder, exp.Parameter)):
        return "bind"
    if isinstance(node, exp.Column):
        return "column"
    if isinstance(node, (exp.Literal, exp.Boolean, exp.Null)):
        return "literal"
    if isinstance(node, exp.Func):
        name = node.name if isinstance(node, exp.Anonymous) else node.sql_name()
        if str(name).lower() in session_functions:
            return "session"
    return "other"


def _accepts(kind: str, mode: str) -> bool:
    if mode == "any":
        return kind != "column"
    if mode == "bind_or_session":
        return kind in ("bind", "session")
    return kind == mode


class _TenantChecker:
    def __init__(self, tree, governed, mode, session_functions, dialect):
        self.tree, self.governed, self.mode = tree, governed, mode
        self.session_functions, self.dialect = session_functions, dialect
        self.ctes = _cte_names(tree)
        self.memo = {}                       # id(select) -> (sources, satisfied keys, reasons)

    def _resolve(self, column, select, sources):
        """Key (id(table node), column) for a column reference, or None when it cannot be resolved."""
        name = column.name.lower()
        qual = column.table.lower() if column.table else ""
        if qual:
            scope = select
            while scope is not None:
                srcs = sources if scope is select else self._state(scope)[0]
                hits = [s for s in srcs if s[0] == qual]
                if len(hits) == 1:
                    return (id(hits[0][2]), name)
                if hits:
                    return None
                scope = scope.find_ancestor(exp.Select)
            return None
        if len(sources) == 1 and _item_count(select) == 1:
            return (id(sources[0][2]), name)
        gov = [s for s in sources if governed_column(self.governed, s[1]) is not None]
        if len(gov) == 1 and governed_column(self.governed, gov[0][1]) == name:
            return (id(gov[0][2]), name)
        return None

    def _contexts(self, select):
        """(predicate, keys it may pin or None for all) - WHERE and inner-join ON apply to every
        source; a LEFT JOIN's ON only to the joined table; a RIGHT/FULL join's ON to none."""
        out = []
        where = select.args.get("where")
        if where is not None and where.this is not None:
            out += [(p, None) for p in _conjuncts(where.this)]
        for join in select.args.get("joins") or []:
            on = join.args.get("on")
            if on is None:
                continue
            side = (join.side or "").upper()
            if side in ("RIGHT", "FULL"):
                continue
            target = {id(join.this)} if side == "LEFT" else None
            out += [(p, target) for p in _conjuncts(on)]
        return out

    def _state(self, select):
        key = id(select)
        if key in self.memo:
            return self.memo[key]
        sources = _sources(select, self.ctes)
        self.memo[key] = (sources, set(), {})          # guard against cycles while resolving
        outer = select.find_ancestor(exp.Select)
        satisfied = set(self._state(outer)[1]) if outer is not None else set()
        how, reasons, edges = {}, {}, []
        for pred, target in self._contexts(select):
            pred = _unwrap(pred)
            allowed = (lambda k, t=target: t is None or k[0] in t)
            if isinstance(pred, exp.EQ):
                pairs = [(pred.left, pred.right), (pred.right, pred.left)]
                for col, val in pairs:
                    col = _unwrap(col)
                    if not isinstance(col, exp.Column):
                        continue
                    ck = self._resolve(col, select, sources)
                    if ck is None or not allowed(ck):
                        continue
                    kind = _value_kind(val, self.session_functions)
                    if kind == "column":
                        vk = self._resolve(_unwrap(val), select, sources)
                        if vk is not None and vk != ck:
                            edges.append((vk, ck))
                    elif _accepts(kind, self.mode):
                        satisfied.add(ck)
                        how.setdefault(ck, f"= {kind}")
                    else:
                        reasons.setdefault(ck, f"compared with a {kind} value; tenantValue is {self.mode}")
            elif isinstance(pred, exp.In):
                col = _unwrap(pred.this)
                if not isinstance(col, exp.Column):
                    continue
                ck = self._resolve(col, select, sources)
                if ck is None or not allowed(ck):
                    continue
                if pred.args.get("query") is not None:
                    kinds = ["other"]
                else:
                    kinds = [_value_kind(v, self.session_functions) for v in pred.expressions] or ["other"]
                if all(_accepts(k, self.mode) for k in kinds):
                    satisfied.add(ck)
                    how.setdefault(ck, "IN " + "/".join(sorted(set(kinds))))
                else:
                    bad = sorted({k for k in kinds if not _accepts(k, self.mode)})
                    reasons.setdefault(ck, f"IN list holds a {'/'.join(bad)} value; tenantValue is {self.mode}")
            elif isinstance(pred, exp.Or):
                for col in pred.find_all(exp.Column):
                    ck = self._resolve(col, select, sources)
                    if ck is not None:
                        reasons.setdefault(ck, "only appears inside an OR branch, which does not pin a tenant")
        changed = True
        while changed:                                   # carry pins across tenant-key equalities
            changed = False
            for src, dst in edges:
                if src in satisfied and dst not in satisfied:
                    satisfied.add(dst)
                    how.setdefault(dst, "= a pinned tenant column")
                    changed = True
        self.memo[key] = (sources, satisfied, {"how": how, "why": reasons})
        return self.memo[key]

    def run(self) -> tuple:
        pins = []
        for select in self.tree.find_all(exp.Select):
            sources, satisfied, notes = self._state(select)
            for alias, parts, node in sources:
                column = governed_column(self.governed, parts)
                if column is None:
                    continue
                ck = (id(node), column)
                table = ".".join(parts)
                if ck not in satisfied:
                    why = notes["why"].get(ck, "no = or IN predicate on it")
                    raise ScopeError(
                        f"Table `{table}` (as `{alias}`) is tenant-scoped: pin `{alias}.{column}` with "
                        f"= or IN against {_mode_text(self.mode)}, as a top-level AND of the WHERE of the "
                        f"SELECT that reads it ({why}).")
                pins.append(f"{table} AS {alias}: {notes['how'].get(ck, 'pinned')}")
        return tuple(pins)


def _mode_text(mode: str) -> str:
    return {"bind": "a bind parameter", "session": "a session function",
            "bind_or_session": "a bind parameter or a session function",
            "any": "a value"}[mode]


# --------------------------------------------------------------------------- check

def check(sql: str, *, dialect: str = "databricks", allow_select_star: bool = False,
          allow_count_star: bool = True, require_narrowing_where: bool = True,
          reject_always_true: bool = True, max_chars: int = MAX_SQL_CHARS,
          governed_tables=None, tenant_value: str = "bind_or_session",
          session_functions=DEFAULT_SESSION_FUNCTIONS) -> Scope:
    if sqlglot is None:
        raise ScopeError("sqlglot is not installed; the scope guard cannot judge this statement.")
    if tenant_value not in TENANT_VALUE_MODES:
        raise ScopeError(f"tenant_value must be one of {', '.join(TENANT_VALUE_MODES)}.")
    governed = governed_tables if governed_tables is None or all(
        isinstance(k, tuple) for k in governed_tables) else parse_governed(governed_tables)
    governed = governed or {}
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

    # Rule 4 - every governed table reference is pinned to one tenant.
    pins = ()
    if governed:
        pins = _TenantChecker(tree, governed, tenant_value,
                              tuple(f.lower() for f in session_functions), dialect).run()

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
    return Scope(shape=shape, narrowing=tuple(narrowing), stars=stars, tenant_pins=pins)


# --------------------------------------------------------------------------- hook + CLI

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
    here = os.path.dirname(os.path.abspath(__file__))
    if os.environ.get(OLD_CONFIG_ENV):
        _fail_closed(f"env {OLD_CONFIG_ENV} is no longer read; set {CONFIG_ENV} instead.")
    if not os.environ.get(CONFIG_ENV) and not os.path.exists(os.path.join(here, CONFIG_FILE)) \
            and os.path.exists(os.path.join(here, OLD_CONFIG_FILE)):
        _fail_closed(f"{OLD_CONFIG_FILE} is no longer read; rename it to {CONFIG_FILE}.")
    if sqlglot is None:
        _fail_closed("sqlglot is not installed (pip install sqlglot); refusing to pass an unchecked statement.")
    cfg_path = os.environ.get(CONFIG_ENV) or os.path.join(here, CONFIG_FILE)
    try:
        cfg = load_config(cfg_path)
    except ConfigError as e:
        _fail_closed(f"{e}; copy sql-scope-guard.example.json.")
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        _fail_closed("hook payload is not valid JSON.")
    ti = payload.get("tool_input") or {} if isinstance(payload, dict) else {}
    sql = None
    for field in cfg["sql_fields"]:
        value = ti.get(field)
        if isinstance(value, str) and value.strip():
            sql = value
            break
    if sql is None:
        _fail_closed("no SQL found in tool_input.")
    cfg.pop("sql_fields", None)
    try:
        check(sql, **cfg)
    except ScopeError as e:
        _deny(str(e))
    sys.exit(0)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Check that a read query states its own scope and tenant.")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--sql")
    src.add_argument("--file")
    ap.add_argument("--config", help="sql-scope-guard.json; flags below override it")
    ap.add_argument("--dialect")
    ap.add_argument("--governed", action="append", default=[], metavar="TABLE=TENANT_COLUMN",
                    help="a tenant-governed table (repeatable); adds to the config's governedTables")
    ap.add_argument("--tenant-value", choices=TENANT_VALUE_MODES)
    ap.add_argument("--allow-select-star", action="store_true")
    ap.add_argument("--no-count-star", action="store_true", help="reject COUNT(*) as well")
    ap.add_argument("--allow-row-list", action="store_true", help="skip rule 2 (narrowing WHERE)")
    ap.add_argument("--allow-always-true", action="store_true", help="skip rule 3")
    args = ap.parse_args(argv)
    try:
        cfg = load_config(args.config) if args.config else load_config({})
        extra = {}
        for item in args.governed:
            if "=" not in item:
                raise ConfigError(f"--governed wants TABLE=TENANT_COLUMN, got {item!r}")
            table, column = item.split("=", 1)
            extra[table] = column
        cfg["governed_tables"].update(parse_governed(extra))
    except ConfigError as e:
        sys.stderr.write(f"config: {e}\n")
        return 2
    if args.dialect:
        cfg["dialect"] = args.dialect
    if args.tenant_value:
        cfg["tenant_value"] = args.tenant_value
    cfg["allow_select_star"] = cfg["allow_select_star"] or args.allow_select_star
    cfg["allow_count_star"] = cfg["allow_count_star"] and not args.no_count_star
    cfg["require_narrowing_where"] = cfg["require_narrowing_where"] and not args.allow_row_list
    cfg["reject_always_true"] = cfg["reject_always_true"] and not args.allow_always_true
    sql = args.sql
    if args.file:
        try:
            with open(args.file, encoding="utf-8") as fh:
                sql = fh.read()
        except OSError as e:
            sys.stderr.write(f"{args.file}: {e}\n")
            return 2
    if sqlglot is None:
        sys.stderr.write("sqlglot is not installed (pip install sqlglot).\n")
        return 2
    cfg.pop("sql_fields", None)
    try:
        scope = check(sql, **cfg)
    except ScopeError as e:
        print(f"FAIL  {e}")
        return 1
    print(f"OK    {scope.shape}; narrowing predicates: {', '.join(scope.narrowing) or 'none (summary)'}")
    for pin in scope.tenant_pins:
        print(f"      tenant pin  {pin}")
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
