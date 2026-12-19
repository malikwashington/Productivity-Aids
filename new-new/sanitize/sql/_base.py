"""_base.py - turn a sanitize rule set into one warehouse SELECT (preview text; never executed).

Each dialect subclass supplies the handful of primitives that differ (string literals, regex calls,
safe casts, null-skipping concatenation). The rule semantics live here once, so the three dialects
cannot drift from each other - and the README's table of what is NOT supported in-warehouse is the
`unsupported` set below, not a promise somebody has to remember.

Output columns: every input column, cleaned, plus
    _sanitize_reject   ';'-joined "rule:column" for each failed reject rule (NULL when the row passes)
    _sanitize_flags    ';'-joined "rule:column" for flagged values (e.g. ambiguous dates)
Consumers keep `WHERE _sanitize_reject IS NULL` and route the rest to a quarantine table.
"""
from __future__ import annotations

import re

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")
DOTTED = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*(\.[A-Za-z_][A-Za-z0-9_$]*){0,2}$")
WS_PATTERN = r"\s+"
STRF = [("%Y", "year4"), ("%y", "year2"), ("%m", "month"), ("%d", "day"), ("%H", "hour"),
        ("%M", "minute"), ("%S", "second"), ("%b", "mon"), ("%B", "month_name")]


class SqlConfigError(ValueError):
    """Rule set cannot be expressed safely in SQL. Maps to exit 2."""


class Dialect:
    name = "base"
    fmt_tokens: dict = {}
    unsupported = {"mojibake"}          # needs byte-level re-decoding; run sanitize.py on an extract
    preamble = ""

    # ---- primitives each dialect overrides -------------------------------------------------
    def lit(self, s: str) -> str:
        return "'" + s.replace("'", "''") + "'"

    def ident(self, name: str) -> str:
        if not IDENT.match(name):
            raise SqlConfigError(f"column name {name!r} is not a plain identifier; rename or alias it upstream")
        return name

    def regex_replace(self, expr, pattern, repl, ci=False):
        raise NotImplementedError

    def regex_like(self, expr, pattern):
        """Full-match test. `pattern` is unanchored; the dialect anchors it."""
        raise NotImplementedError

    def try_date(self, expr, fmt):
        raise NotImplementedError

    def try_timestamp(self, expr, fmt):
        raise NotImplementedError

    def try_decimal(self, expr):
        raise NotImplementedError

    def join_nonnull(self, parts):
        """';'-join the non-null parts; NULL when all are null."""
        return f"NULLIF(CONCAT_WS(';', {', '.join(parts)}), '')"

    def strip_control(self, expr):
        raise NotImplementedError

    def nfc(self, expr):
        return None                       # None = unsupported in this dialect

    def length(self, expr):
        return f"LENGTH({expr})"

    def left(self, expr, n):
        return f"SUBSTR({expr}, 1, {n})"

    def position(self, needle, expr):
        return f"POSITION({self.lit(needle)} IN {expr})"

    # ---- shared logic -----------------------------------------------------------------------
    def as_text(self, expr):
        return f"CAST({expr} AS VARCHAR)"

    @staticmethod
    def date_shape(fmt: str) -> str:
        """A strict shape regex for a strptime format, so lenient warehouse parsers see only
        values Python's strptime could also have read."""
        shapes = {"%Y": "[0-9]{4}", "%y": "[0-9]{2}", "%m": "[0-9]{1,2}", "%d": "[0-9]{1,2}",
                  "%H": "[0-9]{1,2}", "%M": "[0-9]{1,2}", "%S": "[0-9]{1,2}",
                  "%b": "[A-Za-z]{3}", "%B": "[A-Za-z]+"}
        out, i = "", 0
        while i < len(fmt):
            tok = fmt[i:i + 2]
            if tok in shapes:
                out += shapes[tok]
                i += 2
                continue
            ch = fmt[i]
            out += ch if ch.isalnum() else f"[{ch}]"
            i += 1
        return out

    def date_format(self, fmt: str) -> str:
        out, i = "", 0
        while i < len(fmt):
            if fmt[i] == "%" and i + 1 < len(fmt):
                tok = fmt[i:i + 2]
                key = dict(STRF).get(tok)
                if key is None or key not in self.fmt_tokens:
                    raise SqlConfigError(f"date format token {tok} has no {self.name} equivalent")
                out += self.fmt_tokens[key]
                i += 2
            else:
                out += fmt[i]
                i += 1
        return out

    def select_sql(self, table: str, columns, rs, view=None) -> str:
        """One statement: a CTE per rule step, so each step references the previous step's column
        by name. (Substituting expressions into each other instead grows exponentially.)"""
        if not DOTTED.match(table):
            raise SqlConfigError(f"table {table!r} is not a plain [catalog.]schema.table name")
        if view and not DOTTED.match(view):
            raise SqlConfigError(f"view {view!r} is not a plain [catalog.]schema.view name")
        columns = list(columns)
        if len(set(columns)) != len(columns):
            raise SqlConfigError("duplicate column in --columns")
        rules = {c: rs.rules_for(c) for c in columns}
        notes, checks = [], []                     # checks: (name, "reject" | "flag")
        stages = [[f"{self.as_text(self.ident(c))} AS {self.ident(c)}" for c in columns]]
        for k in range(max((len(r) for r in rules.values()), default=0)):
            items, rejects, flags = [], [], []
            for c in columns:
                ref = self.ident(c)
                expr = self._apply(rules[c][k], c, ref, rs, rejects, flags, notes) if k < len(rules[c]) else ref
                items.append(f"{expr} AS {ref}" if expr != ref else ref)
            if all(i in [self.ident(c) for c in columns] for i in items) and not rejects and not flags:
                continue                                            # nothing happened in this step
            items += [name for name, _ in checks]                   # carry earlier checks forward
            for kind, found in (("reject", rejects), ("flag", flags)):
                for cond in found:
                    name = f"_chk_{len(checks) + 1}"
                    checks.append((name, kind))
                    items.append(f"{cond} AS {name}")
            stages.append(items)
        rej = [n for n, kind in checks if kind == "reject"]
        flg = [n for n, kind in checks if kind == "flag"]
        final = [self.ident(c) for c in columns]
        final.append(f"{self.join_nonnull(rej) if rej else 'CAST(NULL AS VARCHAR(1))'} AS _sanitize_reject")
        final.append(f"{self.join_nonnull(flg) if flg else 'CAST(NULL AS VARCHAR(1))'} AS _sanitize_flags")
        ctes = []
        for i, items in enumerate(stages):
            source = table if i == 0 else f"s{i - 1}"
            ctes.append(f"s{i} AS (\n  SELECT\n    " + ",\n    ".join(items) + f"\n  FROM {source}\n)")
        body = ("WITH " + ",\n".join(ctes) + "\nSELECT\n    " + ",\n    ".join(final)
                + f"\nFROM s{len(stages) - 1}")
        if view:
            body = f"CREATE OR REPLACE VIEW {view} AS\n" + body
        head = [f"-- generated by sanitize.py sql --dialect {self.name}; PREVIEW ONLY, not executed.",
                "-- Keep rows WHERE _sanitize_reject IS NULL; route the rest to quarantine.",
                "-- _sanitize_reject / _sanitize_flags name rule:column, never the value.",
                "-- An ambiguous date is NULL here (a DATE column cannot hold the raw text) and flagged."]
        grouped = {}
        for rule_name, why, col in notes:
            grouped.setdefault((rule_name, why), []).append(col)
        for (rule_name, why), cols in sorted(grouped.items()):
            head.append(f"-- NOT APPLIED in-warehouse: {rule_name} ({why}); columns: "
                        f"{', '.join(sorted(set(cols)))}")
        parts = ["\n".join(head)]
        if self.preamble:
            parts.append(self.preamble.strip())
        parts.append(body + ";")
        return "\n\n".join(parts) + "\n"

    def _fail(self, rule, col, cond, expr, rejects, flags):
        """Route a failure condition per on_fail; return the (possibly nulled) expression."""
        action = rule.get("on_fail", "reject")
        tag = self.lit(f"{rule['rule']}:{col}")
        if action == "reject":
            rejects.append(f"CASE WHEN {cond} THEN {tag} END")
        elif action == "flag":
            flags.append(f"CASE WHEN {cond} THEN {tag} END")
        elif action == "null":
            return f"CASE WHEN {cond} THEN NULL ELSE {expr} END"
        return expr

    def _apply(self, rule, col, expr, rs, rejects, flags, notes):
        name = rule["rule"]
        if name in self.unsupported:
            notes.append((name, "run sanitize.py over an extract for this rule", col))
            return expr
        if name == "strip_control":
            return self.strip_control(expr)
        if name == "nfc":
            out = self.nfc(expr)
            if out is None:
                notes.append(("nfc", f"{self.name} has no NORMALIZE; run sanitize.py for NFC", col))
                return expr
            return out
        if name == "trim":
            if rule.get("collapse", True):
                collapsed = self.regex_replace(expr, WS_PATTERN, " ")
                return f"TRIM({collapsed})"
            return f"TRIM({expr})"
        if name == "nulls":
            toks = ", ".join(self.lit(t) for t in sorted(rs.null_tokens))
            return f"CASE WHEN UPPER(TRIM({expr})) IN ({toks}) THEN NULL ELSE {expr} END"
        if name == "case":
            fn = {"upper": "UPPER", "lower": "LOWER", "title": "INITCAP"}[rule["mode"]]
            return f"{fn}({expr})"
        if name == "required":
            return self._fail(rule, col, f"{expr} IS NULL", expr, rejects, flags)
        if name == "max_length":
            cond = f"{self.length(expr)} > {int(rule['max'])}"
            if rule.get("on_fail") == "truncate":
                return self.left(expr, int(rule["max"]))
            return self._fail(rule, col, cond, expr, rejects, flags)
        if name == "regex":
            return self._fail(rule, col, f"{expr} IS NOT NULL AND NOT {self.regex_like(expr, rule['pattern'])}",
                              expr, rejects, flags)
        if name == "boolean":
            t = ", ".join(self.lit(x.lower()) for x in rule.get("true", ["true", "t", "yes", "y", "1"]))
            f = ", ".join(self.lit(x.lower()) for x in rule.get("false", ["false", "f", "no", "n", "0"]))
            ot, of = rule.get("output", ["true", "false"])
            low = f"LOWER(TRIM({expr}))"
            self._fail(rule, col, f"{expr} IS NOT NULL AND {low} NOT IN ({t}, {f})", expr, rejects, flags)
            return (f"CASE WHEN {low} IN ({t}) THEN {self.lit(ot)} "
                    f"WHEN {low} IN ({f}) THEN {self.lit(of)} ELSE {expr} END")
        if name == "key":
            width = rule.get("width")
            if rule.get("digits_only"):
                self._fail(rule, col, f"{expr} IS NOT NULL AND NOT {self.regex_like(expr, '[0-9]+')}",
                           expr, rejects, flags)
            self._fail(rule, col, f"{expr} IS NOT NULL AND {self.regex_like(expr, '[0-9]+[.]0+')}",
                       expr, rejects, flags)
            if width:
                return (f"CASE WHEN {self.regex_like(expr, '[0-9]+')} AND {self.length(expr)} < {int(width)} "
                        f"THEN LPAD({expr}, {int(width)}, '0') ELSE {expr} END")
            return expr
        if name == "date":
            fmts = rule["formats"]
            timed = [any(t in f for t in ("%H", "%M", "%S")) for f in fmts]
            conv = self.try_timestamp if any(timed) else self.try_date
            parses = [f"CASE WHEN {self.regex_like(expr, self.date_shape(f))} "
                      f"THEN {conv(expr, self.date_format(f))} END" for f in fmts]
            amb = " OR ".join(f"({a} IS NOT NULL AND {b} IS NOT NULL AND {a} <> {b})"
                              for i, a in enumerate(parses) for b in parses[i + 1:]) or "1 = 0"
            merged = parses[0] if len(parses) == 1 else f"COALESCE({', '.join(parses)})"
            tag = self.lit(f"date:{col}:ambiguous")
            if rule.get("on_ambiguous", "flag") == "reject":
                rejects.append(f"CASE WHEN {amb} THEN {tag} END")
            else:
                flags.append(f"CASE WHEN {amb} THEN {tag} END")
            kept = f"CASE WHEN {amb} THEN NULL ELSE {merged} END"
            return self._fail(rule, col, f"{expr} IS NOT NULL AND {merged} IS NULL AND NOT ({amb})",
                              kept, rejects, flags)
        if name == "number":
            notes.append(("number", "thousands-group shape and trailing-minus checks are CSV-only", col))
            symbols = rule.get("currency_symbols", "$€£¥₹₩₽¢")
            thousands = rule.get("thousands", ",") or ""
            if set(symbols + thousands) & set("]\\^-"):
                raise SqlConfigError(f"number on {col}: currency_symbols/thousands containing ] \\ ^ - "
                                     f"cannot be put in a portable SQL character class")
            codes = "|".join(re.escape(c) for c in rule.get("currency_codes", ["USD", "EUR", "GBP", "JPY"]))
            stripped = self.regex_replace(expr, f"[{symbols}{thousands}%()+ ]", "")
            if codes:
                stripped = self.regex_replace(stripped, f"({codes})", "", ci=True)
            if rule.get("decimal", ".") != ".":
                stripped = f"REPLACE({stripped}, {self.lit(rule['decimal'])}, '.')"
            num = self.try_decimal(stripped)
            neg = f"CASE WHEN TRIM({expr}) LIKE '(%)' THEN -1 ELSE 1 END"
            pct = (f"CASE WHEN {self.position('%', expr)} > 0 THEN 0.01 ELSE 1 END"
                   if rule.get("percent", "fraction") == "fraction" else "1")
            value = f"({neg}) * ({pct}) * {num}"
            return self._fail(rule, col, f"{expr} IS NOT NULL AND {num} IS NULL", value, rejects, flags)
        raise SqlConfigError(f"rule {name} has no SQL form")
