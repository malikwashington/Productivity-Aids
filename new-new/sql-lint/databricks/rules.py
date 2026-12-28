"""Databricks rule pack for sql_lint.py (--pack databricks). Loaded by file path; not imported directly.

Also switches the tokenizer to backslash escapes ('it\\'s'), as Spark SQL string literals use them.

insert-overwrite-all      INSERT OVERWRITE without PARTITION (...) or REPLACE WHERE replaces the whole
                          table; on a partitioned table that is rarely what a daily job means.
vacuum-short-retention    VACUUM ... RETAIN n HOURS below 168 (7 days) removes files that running readers
                          and time travel still need.
transaction-statement     BEGIN / COMMIT / ROLLBACK: no multi-statement transactions here; each statement
                          is atomic on its own, so the script is not the unit you think it is.
missing-by-source-arm     OPT-IN (--enable missing-by-source-arm). A top-level MERGE with no WHEN NOT MATCHED BY
                          SOURCE arm. Off by default because a correct upsert has no such arm: it would fail
                          every one. Turn it on for a job that claims to mirror its source.
merge-authority-without-by-source
                          the same omission, when a comment in the statement claims authority over the
                          target ("full refresh", "mirror", "replace", "authoritative", "source of truth",
                          as whole words): the omission contradicts the stated intent. On by default. The
                          claim is read from the statement's own comments only (those before it or inside
                          it), never a neighbour's. With missing-by-source-arm enabled it replaces that
                          rule for the statement (one finding, never both); it is suppressed or disabled
                          under its own id.
overwrite-without-column-list
                          INSERT OVERWRITE [TABLE] <target> (or OVERWRITE INTO <target>) not followed by a
                          column list, so the insert depends on positional correspondence with the select.
                          One PARTITION (...) clause may sit before the list.

The three rules read tokens, not text. Code tokens (`s.t`) decide the merge, the arm and the column list, so a
keyword in a comment, a string literal or a quoted identifier never satisfies them. Comment tokens
(`s.comments`) decide the authority claim, so a word in code or a literal never raises it. A statement is
the text up to `;`: a comment before it, or inside it, belongs to it.
"""

import re

TOKENIZER = {"backslash_escapes": True}


def insert_overwrite(ctx, s):
    if s.up(0) != "INSERT" or s.up(1) != "OVERWRITE":
        return
    if s.up(2) == "DIRECTORY" or (s.up(2) == "LOCAL" and s.up(3) == "DIRECTORY"):
        return  # a directory export replaces files, not a table (as overwrite-without-column-list)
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


_AUTHORITY_CLAIMS = ("full refresh", "mirror", "replace", "authoritative", "source of truth")
# Whole words: "mirrored", "replacement" and "unauthoritative" claim nothing about the target.
_AUTHORITY = re.compile(
    r"\b(?:%s)\b" % "|".join(r"\s+".join(map(re.escape, claim.split())) for claim in _AUTHORITY_CLAIMS),
    re.IGNORECASE)
_QUERY_START = ("SELECT", "WITH", "VALUES", "TABLE", "FROM")


def _words(s, i, *words):
    return all(s.up(i + k) == w for k, w in enumerate(words))


def _has_arm(s):
    return any(_words(s, i, "NOT", "MATCHED", "BY", "SOURCE") for i in range(len(s.t)))


def _claims_authority(s):
    return any(_AUTHORITY.search(c.value) for c in s.comments)


def merge_by_source(ctx, s):
    heads = [i for i in range(len(s.t)) if s.depth[i] == 0 and _words(s, i, "MERGE", "INTO")]
    if not heads or _has_arm(s):
        return
    at = heads[0]
    if _claims_authority(s):
        yield ("merge-authority-without-by-source", s.t[at],
               "MERGE with no WHEN NOT MATCHED BY SOURCE arm, in a statement whose own comment claims "
               "authority over the target; the omission contradicts that claim")
    else:
        yield ("missing-by-source-arm", s.t[at],
               "MERGE with no WHEN NOT MATCHED BY SOURCE arm leaves target-only rows untouched; nothing fails "
               "and the target becomes a union of every version it has ever held")


def _close(s, i):
    """The index after the parenthesis that opens at `i`, counting operator tokens only; None if it never closes."""
    depth = 0
    for k in range(i, len(s.t)):
        if s.t[k].kind != "op":
            continue
        depth += (s.t[k].value == "(") - (s.t[k].value == ")")
        if depth == 0:
            return k + 1
    return None


def _column_list_follows(s, j):
    """Whether a column list follows at `j`; one PARTITION (...) clause may come first."""
    if s.up(j) == "PARTITION" and j + 1 < len(s.t) and s.t[j + 1].value == "(" and s.t[j + 1].kind == "op":
        j = _close(s, j + 1)
        if j is None:
            return False
    if j is None or j >= len(s.t) or s.t[j].value != "(" or s.t[j].kind != "op":
        return False
    end = _close(s, j)
    # A parenthesis holding a query is the select, not a column list.
    return end is not None and not (j + 1 < len(s.t) and s.up(j + 1) in _QUERY_START)


def overwrite_columns(ctx, s):
    for i in range(len(s.t)):
        if _words(s, i, "INSERT", "OVERWRITE"):
            j = i + 2
        elif _words(s, i, "OVERWRITE", "INTO") and s.up(i - 1) != "INSERT":
            j = i + 2
        else:
            continue
        if s.up(j) == "INTO" and s.up(i) == "INSERT":
            j += 1
        if s.up(j) == "TABLE" and s.t[j + 1:j + 2] and s.t[j + 1].kind in ("word", "qident"):
            j += 1
        if s.up(j) == "LOCAL" and s.up(j + 1) == "DIRECTORY" or s.up(j) == "DIRECTORY":
            continue  # a directory export has no column list
        name, after = s.name_at(j)
        if name is None or _column_list_follows(s, after):
            continue
        yield ("overwrite-without-column-list", s.t[i],
               f"the overwrite into {name} names no column list, so it depends on positional correspondence "
               "with the select; inserting a column upstream shifts every value one place, and the types "
               "usually still match")


OPT_IN = {"missing-by-source-arm"}

RULES = {
    "insert-overwrite-all": ("INSERT OVERWRITE without PARTITION / REPLACE WHERE", insert_overwrite),
    "vacuum-short-retention": ("VACUUM RETAIN under 168 hours", vacuum_retain),
    "transaction-statement": ("BEGIN/COMMIT/ROLLBACK (not supported)", txn),
    "missing-by-source-arm": ("MERGE without WHEN NOT MATCHED BY SOURCE", merge_by_source),
    "merge-authority-without-by-source": ("MERGE without a by-source arm, though a comment claims authority", None),
    "overwrite-without-column-list": ("INSERT OVERWRITE target with no column list", overwrite_columns),
}
