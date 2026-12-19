"""sql - in-warehouse forms of the sanitize rule set (postgres, snowflake, databricks).

Generators only: they return SQL text for review and never connect to anything.
"""
from __future__ import annotations

import importlib

DIALECTS = ("postgres", "snowflake", "databricks")


def get_dialect(name: str):
    if name not in DIALECTS:
        raise ValueError(f"unknown dialect {name!r}; choose one of {', '.join(DIALECTS)}")
    module = importlib.import_module(f"{__name__}.{name}")
    return module.DIALECT
