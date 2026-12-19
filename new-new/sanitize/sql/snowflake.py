"""snowflake.py - sanitize rules as Snowflake expressions (TRY_TO_* casts, ARRAY_CONSTRUCT_COMPACT).

Snowflake string literals treat backslash as an escape, so literals double it. REGEXP_LIKE is
implicitly anchored. There is no NORMALIZE, so `nfc` is reported as not applied in-warehouse.
Control and zero-width characters are removed with TRANSLATE over CHR() code points, which avoids
relying on regex hex-escape support.
"""
from __future__ import annotations

from ._base import Dialect

STRIP_CODEPOINTS = (list(range(1, 9)) + [11, 12] + list(range(14, 32)) + list(range(127, 160))
                    + [0xAD] + list(range(0x200B, 0x2010)) + list(range(0x202A, 0x202F))
                    + [0x2060] + list(range(0x2066, 0x206A)) + [0xFEFF])


class Snowflake(Dialect):
    name = "snowflake"
    fmt_tokens = {"year4": "YYYY", "year2": "YY", "month": "MM", "day": "DD", "hour": "HH24",
                  "minute": "MI", "second": "SS", "mon": "MON", "month_name": "MMMM"}

    def lit(self, s):
        return "'" + s.replace("\\", "\\\\").replace("'", "''") + "'"

    def as_text(self, expr):
        return f"CAST({expr} AS VARCHAR)"

    def regex_replace(self, expr, pattern, repl, ci=False):
        return f"REGEXP_REPLACE({expr}, {self.lit(pattern)}, {self.lit(repl)}, 1, 0, {self.lit('i' if ci else 'c')})"

    def regex_like(self, expr, pattern):
        return f"REGEXP_LIKE({expr}, {self.lit('(' + pattern + ')')})"

    def try_date(self, expr, fmt):
        return f"TRY_TO_DATE({expr}, {self.lit(fmt)})"

    def try_timestamp(self, expr, fmt):
        return f"TRY_TO_TIMESTAMP({expr}, {self.lit(fmt)})"

    def try_decimal(self, expr):
        return f"TRY_TO_DECIMAL({expr}, 38, 10)"

    def join_nonnull(self, parts):
        return f"NULLIF(ARRAY_TO_STRING(ARRAY_CONSTRUCT_COMPACT({', '.join(parts)}), ';'), '')"

    def strip_control(self, expr):
        chars = " || ".join(f"CHR({cp})" for cp in STRIP_CODEPOINTS)
        return f"TRANSLATE({expr}, {chars}, '')"


DIALECT = Snowflake()
