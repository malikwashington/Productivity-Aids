"""databricks.py - sanitize rules as Databricks SQL (Spark 3.4+ / try_to_timestamp, try_cast).

Spark string literals treat backslash as an escape and concatenate adjacent literals ('a''b' is
"ab", not "a'b"), so quotes are escaped as \\' and backslashes doubled. Regexes are Java regexes;
case-insensitivity is an inline (?i). Spark has no NORMALIZE, so `nfc` is reported as not applied.
"""
from __future__ import annotations

from ._base import Dialect

ZERO_WIDTH_CLASS = (r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F-\x9F\u00AD\u200B-\u200F\u202A-\u202E"
                    r"\u2060\u2066-\u2069\uFEFF]")


class Databricks(Dialect):
    name = "databricks"
    fmt_tokens = {"year4": "yyyy", "year2": "yy", "month": "M", "day": "d", "hour": "H",
                  "minute": "m", "second": "s", "mon": "MMM", "month_name": "MMMM"}

    def lit(self, s):
        return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'"

    def ident(self, name):
        return "`" + super().ident(name) + "`"

    def as_text(self, expr):
        return f"CAST({expr} AS STRING)"

    def regex_replace(self, expr, pattern, repl, ci=False):
        return f"REGEXP_REPLACE({expr}, {self.lit(('(?i)' if ci else '') + pattern)}, {self.lit(repl)})"

    def regex_like(self, expr, pattern):
        return f"({expr} RLIKE {self.lit('^(?:' + pattern + ')$')})"

    def try_date(self, expr, fmt):
        return f"CAST(TRY_TO_TIMESTAMP({expr}, {self.lit(fmt)}) AS DATE)"

    def try_timestamp(self, expr, fmt):
        return f"TRY_TO_TIMESTAMP({expr}, {self.lit(fmt)})"

    def try_decimal(self, expr):
        return f"TRY_CAST({expr} AS DECIMAL(38, 10))"

    def strip_control(self, expr):
        return self.regex_replace(expr, ZERO_WIDTH_CLASS, "")


DIALECT = Databricks()
