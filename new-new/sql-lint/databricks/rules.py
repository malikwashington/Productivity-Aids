"""Databricks rule pack for sql_lint.py (--pack databricks). Loaded by file path; not imported directly.

Also switches the tokenizer to backslash escapes ('it\\'s'), as Spark SQL string literals use them.

insert-overwrite-all      INSERT OVERWRITE without PARTITION (...) or REPLACE WHERE replaces the whole
                          table; on a partitioned table that is rarely what a daily job means.
vacuum-short-retention    VACUUM ... RETAIN n HOURS below 168 (7 days) removes files that running readers
                          and time travel still need.
transaction-statement     BEGIN / COMMIT / ROLLBACK: no multi-statement transactions here; each statement
                          is atomic on its own, so the script is not the unit you think it is.
"""

TOKENIZER = {"backslash_escapes": True}


def insert_overwrite(ctx, s):
    if s.up(0) != "INSERT" or s.up(1) != "OVERWRITE":
        return
    top = [s.up(i) if s.t[i].kind == "word" else s.t[i].value for i in range(len(s.t)) if s.depth[i] == 0]
    partition = any(top[i] == "PARTITION" and top[i + 1] == "(" for i in range(len(top) - 1))
    replace_where = any(top[i] == "REPLACE" and top[i + 1] == "WHERE" for i in range(len(top) - 1))
    if not (partition or replace_where):
        yield ("insert-overwrite-all", s.t[0],
               "INSERT OVERWRITE without PARTITION/REPLACE WHERE replaces the whole table")


def vacuum_retain(ctx, s):
    if s.up(0) != "VACUUM":
        return
    for i in range(len(s.t) - 2):
        if s.up(i) == "RETAIN" and s.t[i + 1].kind == "number" and s.up(i + 2) == "HOURS":
            if float(s.t[i + 1].value) < 168:
                yield ("vacuum-short-retention", s.t[i],
                       f"VACUUM RETAIN {s.t[i + 1].value} HOURS is under 7 days; readers and time travel may break")


def txn(ctx, s):
    if s.up(0) in ("BEGIN", "COMMIT", "ROLLBACK") or (s.up(0) == "START" and s.up(1) == "TRANSACTION"):
        yield ("transaction-statement", s.t[0],
               f"{s.up(0)}: no multi-statement transactions; make each statement idempotent on its own")


RULES = {
    "insert-overwrite-all": ("INSERT OVERWRITE without PARTITION / REPLACE WHERE", insert_overwrite),
    "vacuum-short-retention": ("VACUUM RETAIN under 168 hours", vacuum_retain),
    "transaction-statement": ("BEGIN/COMMIT/ROLLBACK (not supported)", txn),
}
