#!/usr/bin/env python3
"""sql_lint.py - a stdlib SQL linter for the mistakes that pass review and break data.

Answers "does this SQL contain one of the bugs that look fine, run fine, and return the wrong rows?".
The tokenizer understands string literals ('it''s'), dollar quoting ($$...$$), quoted identifiers
("x", `x`), line comments (--) and block comments (/* */), so a keyword inside a string or a comment
is never mistaken for code.

Core rules (ids):
    delete-without-where     DELETE with no WHERE: empties the table
    update-without-where     UPDATE with no WHERE: rewrites every row
    not-in-subquery          NOT IN (SELECT ...): returns no rows at all if the subquery yields a NULL
    comma-join               FROM a, b: join condition hidden in WHERE; easy to lose
    implicit-cross-join      FROM a, b with no WHERE, or JOIN with no ON/USING: a cartesian product
    select-star-in-view      SELECT * in CREATE VIEW: the view's columns change when the table does
    between-timestamp        <x_ts|x_at> BETWEEN a AND b: inclusive upper bound double-counts midnight
    hardcoded-env            identifiers or literals naming an environment (_dev, _prod ...)
    missing-tenant-predicate a governed table read without the tenant column in a predicate
    order-by-without-limit   ORDER BY in a view or subquery without LIMIT: the order is not kept
    eq-null                  = NULL / <> NULL: always unknown; use IS [NOT] NULL
Vendor packs (--pack): redshift, snowflake, databricks, postgres (see <pack>/rules.py), e.g.
redshift: truncate-in-transaction.

Inline suppression (applies to its own line and the next line):
    -- sql-lint: disable=<rule>[,<rule>] reason="why this is safe"
A suppression without a reason, or naming an unknown rule, is itself a finding (bad-suppression)
and suppresses nothing.

Usage:
    python sql_lint.py <file-or-dir> [...] [--config sql-lint.json] [--pack redshift] [--format json]
    python sql_lint.py --list-rules [--pack ...]

Inputs:
    paths      .sql files, or folders searched recursively for *.sql
    --config   JSON (see sql-lint.example.json): disable, packs, timestamp_suffixes, env_markers,
               governed_tables, tenant_column, enable
    --pack     vendor rule pack, repeatable (adds to config "packs")
    --enable   turn on a rule a pack ships off by default (opt-in); repeatable, also config "enable"

Outputs:
    text: one line per finding  "path:line rule message";  json: {"findings": [...], ...}

Exit codes: 0 clean, 1 findings, 2 bad input or config.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PACKS = ("redshift", "snowflake", "databricks", "postgres")
DEFAULTS = {"disable": [], "packs": [], "timestamp_suffixes": ["_ts", "_at"],
            "env_markers": ["dev", "prod", "uat", "qa"], "governed_tables": [], "tenant_column": "tenant_id",
            "backslash_escapes": False, "enable": []}
SUPPRESS = re.compile(r"sql-lint:\s*disable=([A-Za-z0-9_,\-]+)(?:\s+reason=\"([^\"]*)\")?")
FROM_END = {"WHERE", "GROUP", "ORDER", "HAVING", "LIMIT", "UNION", "INTERSECT", "EXCEPT", "MINUS", "QUALIFY",
            "WINDOW", "RETURNING", "FETCH", "OFFSET", "SET", "VALUES", "SELECT", "WHEN", "ON", "USING", "PIVOT",
            "UNPIVOT"}
JOIN_WORDS = {"JOIN"}
LATERALISH = {"LATERAL", "UNNEST", "TABLE", "FLATTEN"}


class Tok:
    __slots__ = ("kind", "value", "line", "up")

    def __init__(self, kind, value, line):
        self.kind, self.value, self.line = kind, value, line
        self.up = value.upper() if kind == "word" else value

    def __repr__(self):
        return f"Tok({self.kind},{self.value!r},{self.line})"


def tokenize(text: str, backslash_escapes=False) -> list:
    """kinds: word, qident, string, number, op, comment."""
    out, i, n, line = [], 0, len(text), 1
    while i < n:
        c = text[i]
        if c == "\n":
            line += 1
            i += 1
        elif c.isspace():
            i += 1
        elif text.startswith("--", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(Tok("comment", text[i:j], line))
            i = j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append(Tok("comment", text[i:j], line))
            line += text.count("\n", i, j)
            i = j
        elif c == "'":
            j, start = i + 1, line
            while j < n:
                if backslash_escapes and text[j] == "\\":
                    j += 2
                    continue
                if text[j] == "'":
                    if j + 1 < n and text[j + 1] == "'":
                        j += 2
                        continue
                    break
                j += 1
            out.append(Tok("string", text[i:j + 1], start))
            line += text.count("\n", i, j + 1)
            i = j + 1
        elif c in "\"`":
            j = i + 1
            while j < n:
                if text[j] == c:
                    if j + 1 < n and text[j + 1] == c:
                        j += 2
                        continue
                    break
                j += 1
            out.append(Tok("qident", text[i + 1:j].replace(c * 2, c), line))
            line += text.count("\n", i, j + 1)
            i = j + 1
        elif c == "$" and re.match(r"\$([A-Za-z_]\w*)?\$", text[i:]):
            tag = re.match(r"\$([A-Za-z_]\w*)?\$", text[i:]).group(0)
            j = text.find(tag, i + len(tag))
            j = n if j < 0 else j + len(tag)
            out.append(Tok("string", text[i:j], line))
            line += text.count("\n", i, j)
            i = j
        elif c.isalpha() or c == "_":
            m = re.match(r"[A-Za-z_][A-Za-z0-9_$]*", text[i:])
            out.append(Tok("word", m.group(0), line))
            i += len(m.group(0))
        elif c.isdigit():
            m = re.match(r"\d+(\.\d*)?([eE][+-]?\d+)?", text[i:])
            out.append(Tok("number", m.group(0), line))
            i += len(m.group(0))
        else:
            two = text[i:i + 2]
            if two in ("<>", "!=", "<=", ">=", "||", "::", "=>", "->"):
                out.append(Tok("op", two, line))
                i += 2
            else:
                out.append(Tok("op", c, line))
                i += 1
    return out


class Stmt:
    """One statement with paren depth, enclosing block and block kinds.

    `t` holds the code tokens only; the statement's comment tokens are kept apart on `comments`, so a
    rule about SQL text never sees a comment and a rule about comments never sees code.
    """

    def __init__(self, toks, comments=()):
        self.t = toks
        self.comments = tuple(comments)
        self.depth, self.block = [], []
        self.kind = {-1: "top"}       # block id (index of its '(') -> top | sub | other
        self.opener_prev = {-1: None}  # token before the '('
        stack = [-1]
        for i, tk in enumerate(toks):
            if tk.value == ")" and len(stack) > 1:
                stack.pop()
            self.depth.append(len(stack) - 1)
            self.block.append(stack[-1])
            if tk.value == "(":
                nxt = toks[i + 1].up if i + 1 < len(toks) else ""
                self.kind[i] = "sub" if nxt in ("SELECT", "WITH") else "other"
                self.opener_prev[i] = toks[i - 1] if i else None
                stack.append(i)
        self.verb = self._verb()

    def up(self, i):
        return self.t[i].up if 0 <= i < len(self.t) and self.t[i].kind == "word" else ""

    def _verb(self):
        if not self.t:
            return ""
        first = self.up(0)
        if first != "WITH":
            return first
        for i, tk in enumerate(self.t):
            if self.depth[i] == 0 and tk.up in ("SELECT", "INSERT", "UPDATE", "DELETE", "MERGE") and i > 0:
                return tk.up
        return "WITH"

    def is_view(self):
        if self.up(0) != "CREATE":
            return False
        for i, tk in enumerate(self.t):
            if tk.up == "AS" and self.depth[i] == 0:
                return False
            if tk.up == "VIEW":
                return True
        return False

    def name_at(self, j):
        """dotted name starting at j -> (name, next index) or (None, j)."""
        parts = []
        while j < len(self.t) and self.t[j].kind in ("word", "qident"):
            parts.append(self.t[j].value)
            if j + 1 < len(self.t) and self.t[j + 1].value == ".":
                j += 2
            else:
                j += 1
                break
        return (".".join(parts), j) if parts else (None, j)


def split_statements(toks):
    """Split on `;`. A comment goes to the statement it precedes or sits inside, except one on the same
    line as the previous statement's `;`, which belongs to that statement."""
    stmts, cur, notes, end_line = [], [], [], None
    for tk in toks:
        if tk.kind == "comment":
            if not cur and not notes and stmts and tk.line == end_line:
                stmts[-1].comments += (tk,)
            else:
                notes.append(tk)
        elif tk.value == ";":
            if cur:
                stmts.append(Stmt(cur, notes))
                notes = []
            end_line = tk.line
            cur = []
        else:
            cur.append(tk)
    if cur:
        stmts.append(Stmt(cur, notes))
    return stmts


# ---- core rules: each yields (token, message) -------------------------------------------------
def r_delete_update(ctx, s):
    if s.verb not in ("DELETE", "UPDATE"):
        return
    verb_i = next(i for i, tk in enumerate(s.t) if tk.up == s.verb and s.depth[i] == 0)
    if not any(tk.up == "WHERE" and s.depth[i] == 0 for i, tk in enumerate(s.t)):
        rule = "delete-without-where" if s.verb == "DELETE" else "update-without-where"
        yield rule, s.t[verb_i], f"{s.verb} has no WHERE: it touches every row (add WHERE, or TRUNCATE if you mean it)"


def r_not_in(ctx, s):
    for i in range(len(s.t) - 3):
        if s.up(i) == "NOT" and s.up(i + 1) == "IN" and s.t[i + 2].value == "(" and s.up(i + 3) in ("SELECT", "WITH"):
            yield "not-in-subquery", s.t[i], "NOT IN (subquery) returns no rows if the subquery yields any NULL; use NOT EXISTS"


def from_clauses(s):
    """yield (from_index, items, joins_without_on, has_where) for each FROM in a query block."""
    for i, tk in enumerate(s.t):
        if tk.up != "FROM" or s.kind[s.block[i]] == "other" or s.up(i - 1) == "DISTINCT":
            continue
        if s.verb == "DELETE" and s.depth[i] == 0 and s.up(i - 1) == "DELETE":
            continue  # DELETE FROM t [USING ...]: the USING list is not a join
        b, items, bad_joins, j = s.block[i], [], [], i + 1
        expect_item, in_join = True, None
        while j < len(s.t):
            t = s.t[j]
            if s.block[j] != b:
                j += 1
                continue
            if t.value == ")" or (t.kind == "word" and t.up in FROM_END and not (in_join and t.up in ("ON", "USING"))):
                break
            if t.kind == "word" and t.up in ("ON", "USING") and in_join:
                in_join = None
            elif t.kind == "word" and t.up in JOIN_WORDS:
                if in_join is not None:
                    bad_joins.append(in_join)
                in_join = None if s.up(j - 1) in ("CROSS", "NATURAL") else t
                expect_item = True
            elif t.value == ",":
                if in_join is not None:
                    bad_joins.append(in_join)
                    in_join = None
                nxt = s.t[j + 1] if j + 1 < len(s.t) else None
                lateral = nxt is not None and (nxt.up in LATERALISH or
                                               (j + 2 < len(s.t) and nxt.kind == "word" and s.t[j + 2].value == "("))
                if not lateral:
                    items.append(("comma", t))
                expect_item = True
            elif expect_item and t.kind in ("word", "qident") and t.up not in ("LATERAL", "ONLY"):
                name, _ = s.name_at(j)
                items.append(("table", name, t))
                expect_item = False
            elif expect_item and t.value == "(":
                expect_item = False
            j += 1
        if in_join is not None:
            bad_joins.append(in_join)
        has_where = any(s.t[k].up == "WHERE" and s.block[k] == b for k in range(i, len(s.t)))
        yield i, items, bad_joins, has_where


def r_joins(ctx, s):
    for _, items, bad_joins, has_where in from_clauses(s):
        for it in items:
            if it[0] == "comma":
                if has_where:
                    yield "comma-join", it[1], "comma join: write JOIN ... ON so the join condition cannot be lost"
                else:
                    yield "implicit-cross-join", it[1], "comma join with no WHERE: a cartesian product"
        for jt in bad_joins:
            yield "implicit-cross-join", jt, "JOIN without ON/USING: a cartesian product (write CROSS JOIN if meant)"


def r_select_star_view(ctx, s):
    if not s.is_view():
        return
    in_list = {}
    for i, tk in enumerate(s.t):
        b = s.block[i]
        if tk.up == "SELECT":
            op = s.opener_prev.get(b)
            in_list[b] = not (op is not None and op.up == "EXISTS")
        elif tk.up == "FROM":
            in_list[b] = False
        elif tk.value == "*" and in_list.get(b):
            prev = s.t[i - 1]
            if prev.up in ("SELECT", "DISTINCT", "ALL") or prev.value in (",", "."):
                yield "select-star-in-view", tk, "SELECT * in a view: its columns silently change with the table; list them"


def r_between_ts(ctx, s):
    sufs = tuple(x.lower() for x in ctx.cfg["timestamp_suffixes"])
    for i, tk in enumerate(s.t):
        if tk.up != "BETWEEN" or i == 0:
            continue
        p = i - 2 if s.up(i - 1) == "NOT" else i - 1
        if p >= 0 and s.t[p].kind in ("word", "qident") and s.t[p].value.lower().endswith(sufs):
            yield "between-timestamp", tk, (f"{s.t[p].value} BETWEEN: the upper bound is inclusive, so a midnight row "
                                            "lands in two windows; use >= start AND < end")


def r_hardcoded_env(ctx, s):
    seen = set()
    for tk in s.t:
        if tk.kind in ("word", "qident", "string") and ctx.env_re.search(tk.value) and (tk.line, tk.value) not in seen:
            seen.add((tk.line, tk.value))
            yield "hardcoded-env", tk, f"{tk.value} names an environment; take it from config or a variable"


def table_refs(s):
    for i, tk in enumerate(s.t):
        nxt = None
        if tk.up in ("JOIN", "UPDATE") or (tk.up == "INTO" and s.up(i - 1) == "MERGE") or \
                (tk.up == "USING" and s.verb in ("MERGE", "DELETE")):
            nxt = i + 1
        if nxt is not None:
            name, _ = s.name_at(nxt)
            if name:
                yield name, s.t[nxt]
    for _, items, _, _ in from_clauses(s):
        for it in items:
            if it[0] == "table":
                yield it[1], it[2]
    for i, tk in enumerate(s.t):  # DELETE FROM t
        if tk.up == "FROM" and s.up(i - 1) == "DELETE":
            name, _ = s.name_at(i + 1)
            if name:
                yield name, s.t[i + 1]


def governed_match(ref: str, governed: list) -> str:
    r = ref.lower().split(".")
    for g in governed:
        gp = g.lower().split(".")
        if r[-len(gp):] == gp and len(r) >= len(gp):
            return g
    return ""


def r_tenant(ctx, s):
    gov = ctx.cfg["governed_tables"]
    if not gov:
        return
    col = ctx.cfg["tenant_column"].lower()
    has_pred = False
    in_pred = False
    for tk in s.t:
        if tk.up in ("WHERE", "ON", "HAVING", "QUALIFY", "AND", "OR"):
            in_pred = True
        elif tk.up in ("SELECT", "FROM", "GROUP", "ORDER", "SET", "VALUES"):
            in_pred = False
        if in_pred and tk.kind in ("word", "qident") and tk.value.lower() == col:
            has_pred = True
    if has_pred:
        return
    done = set()
    for ref, tk in table_refs(s):
        g = governed_match(ref, gov)
        if g and g not in done:
            done.add(g)
            yield "missing-tenant-predicate", tk, f"{ref} is governed: filter or join on {ctx.cfg['tenant_column']}"


def r_order_by(ctx, s):
    view = s.is_view()
    for i, tk in enumerate(s.t):
        if tk.up != "ORDER" or s.up(i + 1) != "BY":
            continue
        b = s.block[i]
        k = s.kind[b]
        if not (k == "sub" or (k == "top" and view)):
            continue
        limited = any(s.block[j] == b and s.t[j].up in ("LIMIT", "TOP", "FETCH", "OFFSET") for j in range(len(s.t)))
        if not limited:
            where = "view" if k == "top" else "subquery"
            yield "order-by-without-limit", tk, f"ORDER BY in a {where} without LIMIT is not guaranteed to survive; order the outer query"


def r_eq_null(ctx, s):
    assigning = {}
    for i, tk in enumerate(s.t):
        b = s.block[i]
        if tk.up == "SET":
            assigning[b] = True
        elif tk.up in ("WHERE", "FROM", "ON", "HAVING", "WHEN", "SELECT", "RETURNING", "VALUES", "AND", "OR"):
            assigning[b] = False
        if tk.value in ("=", "<>", "!=") and not assigning.get(b):
            if s.up(i + 1) == "NULL" or (s.up(i - 1) == "NULL" and tk.value != "="):
                yield "eq-null", tk, f"{tk.value} NULL is never true; use IS NULL / IS NOT NULL"
            elif s.up(i - 1) == "NULL":
                yield "eq-null", tk, "NULL = ... is never true; use IS NULL"


CORE = {
    "delete-without-where": ("DELETE without WHERE", r_delete_update),
    "update-without-where": ("UPDATE without WHERE", None),
    "not-in-subquery": ("NOT IN (subquery) is empty when the subquery yields NULL", r_not_in),
    "comma-join": ("comma join (FROM a, b)", r_joins),
    "implicit-cross-join": ("comma join with no WHERE, or JOIN with no ON", None),
    "select-star-in-view": ("SELECT * inside CREATE VIEW", r_select_star_view),
    "between-timestamp": ("BETWEEN on a *_ts / *_at column", r_between_ts),
    "hardcoded-env": ("hard-coded environment name", r_hardcoded_env),
    "missing-tenant-predicate": ("governed table without a tenant predicate", r_tenant),
    "order-by-without-limit": ("ORDER BY in a view/subquery without LIMIT", r_order_by),
    "eq-null": ("= NULL / <> NULL", r_eq_null),
}


class Ctx:
    def __init__(self, cfg):
        self.cfg = cfg
        markers = "|".join(re.escape(m) for m in cfg["env_markers"]) or "(?!x)x"
        self.env_re = re.compile(rf"(?i)(?:^|[_.\-/:])(?:{markers})(?:$|[_.\-/:0-9])")
        self.rules = {k: v for k, v in CORE.items()}
        self.file_rules = {}
        self.pack_tokenizer = {}
        self.opt_in = set()
        for p in cfg["packs"]:
            self.load_pack(p)
        unknown = [r for r in cfg["enable"] if r not in self.opt_in]
        if unknown:
            raise ValueError(f"cannot enable {', '.join(map(repr, unknown))}: not an opt-in rule of the loaded packs "
                             f"(opt-in: {', '.join(sorted(self.opt_in)) or 'none'})")
        self.enabled = set(cfg["enable"])

    def load_pack(self, name):
        if name not in PACKS:
            raise ValueError(f"unknown pack {name!r}; choose from {PACKS}")
        path = HERE / name / "rules.py"
        if not path.exists():
            raise ValueError(f"pack file missing: {path}")
        spec = importlib.util.spec_from_file_location(f"sql_lint_pack_{name}", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.rules.update(getattr(mod, "RULES", {}))
        self.file_rules.update(getattr(mod, "FILE_RULES", {}))
        self.pack_tokenizer.update(getattr(mod, "TOKENIZER", {}))
        self.opt_in |= set(getattr(mod, "OPT_IN", ()))


def lint_text(text: str, path: str, ctx: Ctx):
    toks = tokenize(text, ctx.cfg["backslash_escapes"] or ctx.pack_tokenizer.get("backslash_escapes", False))
    findings, sup = [], {}
    for tk in toks:
        if tk.kind != "comment":
            continue
        m = SUPPRESS.search(tk.value)
        if not m:
            continue
        rules = [r for r in m.group(1).split(",") if r]
        reason = (m.group(2) or "").strip()
        unknown = [r for r in rules if r not in ctx.rules and r not in ctx.file_rules]
        if not reason or unknown:
            why = "has no reason=\"...\"" if not reason else f"names unknown rule(s) {', '.join(unknown)}"
            findings.append({"path": path, "line": tk.line, "rule": "bad-suppression",
                             "message": f"suppression {why}; nothing suppressed"})
            continue
        for ln in (tk.line, tk.line + 1):
            sup.setdefault(ln, set()).update(rules)
    disabled = set(ctx.cfg["disable"])
    suppressed = 0
    stmts = split_statements(toks)
    for rule_id, (_, fn) in ctx.rules.items():
        if fn is None:
            continue
        for s in stmts:
            for rid, tk, msg in fn(ctx, s):
                if rid in disabled or (rid in ctx.opt_in and rid not in ctx.enabled):
                    continue
                if rid in sup.get(tk.line, ()):
                    suppressed += 1
                    continue
                findings.append({"path": path, "line": tk.line, "rule": rid, "message": msg})
    for rule_id, (_, fn) in ctx.file_rules.items():  # rules that need state across statements
        for rid, tk, msg in fn(ctx, stmts):
            if rid in disabled or (rid in ctx.opt_in and rid not in ctx.enabled):
                continue
            if rid in sup.get(tk.line, ()):
                suppressed += 1
                continue
            findings.append({"path": path, "line": tk.line, "rule": rid, "message": msg})
    findings.sort(key=lambda f: (f["path"], f["line"], f["rule"]))
    return findings, suppressed


def load_config(path, packs):
    cfg = json.loads(json.dumps(DEFAULTS))
    if path:
        try:
            user = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            raise ValueError(f"cannot read config {path}: {e}")
        unknown = set(user) - set(DEFAULTS) - {"_comment"}
        if unknown:
            raise ValueError(f"unknown config keys: {sorted(unknown)}")
        cfg.update({k: v for k, v in user.items() if k != "_comment"})
    cfg["packs"] = list(dict.fromkeys(list(cfg["packs"]) + list(packs or [])))
    return cfg


def sql_files(paths):
    for p in paths:
        p = Path(p)
        if p.is_dir():
            yield from sorted(p.rglob("*.sql"))
        elif p.is_file():
            yield p
        else:
            raise ValueError(f"no such file or folder: {p}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="*")
    ap.add_argument("--config")
    ap.add_argument("--pack", action="append", default=[])
    ap.add_argument("--enable", action="append", default=[], metavar="RULE",
                    help="turn on an opt-in rule of a loaded pack (repeatable); an unknown id is exit 2")
    ap.add_argument("--format", choices=("text", "json"), default="text")
    ap.add_argument("--list-rules", action="store_true")
    a = ap.parse_args(argv)
    try:
        cfg = load_config(a.config, a.pack)
        cfg["enable"] = list(dict.fromkeys(list(cfg["enable"]) + a.enable))
        ctx = Ctx(cfg)
        if a.list_rules:
            for rid, (desc, _) in sorted({**ctx.rules, **ctx.file_rules}.items()):
                print(f"{rid:28} {desc}" + (" (opt-in: --enable)" if rid in ctx.opt_in else ""))
            return 0
        if not a.paths:
            raise ValueError("give at least one .sql file or folder")
        findings, suppressed, files = [], 0, 0
        for f in sql_files(a.paths):
            files += 1
            fs, sp = lint_text(f.read_text(encoding="utf-8-sig"), f.as_posix(), ctx)
            findings += fs
            suppressed += sp
    except (ValueError, OSError, UnicodeDecodeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if a.format == "json":
        print(json.dumps({"files": files, "findings": findings, "suppressed": suppressed,
                          "packs": ctx.cfg["packs"]}, indent=2))
    else:
        for f in findings:
            print(f"{f['path']}:{f['line']} {f['rule']} {f['message']}")
        print(f"{files} file(s), {len(findings)} finding(s), {suppressed} suppressed", file=sys.stderr)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
