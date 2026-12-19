"""postgres.py - sanitize rules as PostgreSQL (13+ for NORMALIZE) expressions.

PostgreSQL has no TRY_ cast, and a failed to_date/::numeric aborts the whole statement, so the
output starts with three small plpgsql helpers that return NULL instead of raising. They are
created in the first schema on search_path; review where that is before running the preview.
"""
from __future__ import annotations

from ._base import Dialect

ZERO_WIDTH_CLASS = (r"[\x01-\x08\x0B\x0C\x0E-\x1F\x7F-\x9F\u00AD\u200B-\u200F\u202A-\u202E"
                    r"\u2060\u2066-\u2069\uFEFF]")


class Postgres(Dialect):
    name = "postgres"
    fmt_tokens = {"year4": "YYYY", "year2": "YY", "month": "MM", "day": "DD", "hour": "HH24",
                  "minute": "MI", "second": "SS", "mon": "Mon", "month_name": "FMMonth"}
    preamble = """
-- helpers: return NULL instead of raising, so one bad value cannot abort the statement
CREATE OR REPLACE FUNCTION sanitize_try_date(v text, fmt text) RETURNS date
LANGUAGE plpgsql STABLE AS $$
BEGIN
  RETURN to_date(v, fmt);
EXCEPTION WHEN others THEN
  RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION sanitize_try_timestamp(v text, fmt text) RETURNS timestamp
LANGUAGE plpgsql STABLE AS $$
BEGIN
  RETURN to_timestamp(v, fmt)::timestamp;
EXCEPTION WHEN others THEN
  RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION sanitize_try_numeric(v text) RETURNS numeric
LANGUAGE plpgsql IMMUTABLE AS $$
BEGIN
  RETURN v::numeric;
EXCEPTION WHEN others THEN
  RETURN NULL;
END $$;
"""

    def as_text(self, expr):
        return f"CAST({expr} AS TEXT)"

    def ident(self, name):
        return '"' + super().ident(name) + '"' if name != name.lower() else super().ident(name)

    def regex_replace(self, expr, pattern, repl, ci=False):
        return f"REGEXP_REPLACE({expr}, {self.lit(pattern)}, {self.lit(repl)}, {self.lit('gi' if ci else 'g')})"

    def regex_like(self, expr, pattern):
        return f"({expr} ~ {self.lit('^(?:' + pattern + ')$')})"

    def try_date(self, expr, fmt):
        return f"sanitize_try_date({expr}, {self.lit(fmt)})"

    def try_timestamp(self, expr, fmt):
        return f"sanitize_try_timestamp({expr}, {self.lit(fmt)})"

    def try_decimal(self, expr):
        return f"sanitize_try_numeric({expr})"

    def strip_control(self, expr):
        return self.regex_replace(expr, ZERO_WIDTH_CLASS, "")

    def nfc(self, expr):
        return f"NORMALIZE({expr}, NFC)"


DIALECT = Postgres()
