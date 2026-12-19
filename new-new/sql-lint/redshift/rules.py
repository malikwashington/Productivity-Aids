"""Redshift rule pack for sql_lint.py (--pack redshift). Loaded by file path; not imported directly.

truncate-in-transaction  TRUNCATE between BEGIN/START TRANSACTION and COMMIT/END/ROLLBACK. Redshift
                         TRUNCATE commits the open transaction implicitly: everything before it is
                         committed on the spot, and a failure after it cannot roll back (the table stays
                         empty). Use DELETE FROM inside a transaction.
is-distinct-from         IS [NOT] DISTINCT FROM is not supported by Redshift; write
                         (a <> b OR (a IS NULL) <> (b IS NULL)).
"""

OPEN, CLOSE = {"BEGIN", "START"}, {"COMMIT", "END", "ROLLBACK", "ABORT"}


def truncate_in_txn(ctx, stmts):
    open_at = None
    for s in stmts:
        first = s.up(0)
        if first in OPEN:
            open_at = s.t[0]
        elif first in CLOSE:
            open_at = None
        elif first == "TRUNCATE" and open_at is not None:
            yield ("truncate-in-transaction", s.t[0],
                   f"TRUNCATE inside the transaction opened on line {open_at.line}: Redshift TRUNCATE commits "
                   "implicitly, so a later failure leaves the table empty; use DELETE FROM")


def distinct_from(ctx, s):
    for i in range(len(s.t) - 2):
        if s.up(i) == "IS" and (s.up(i + 1) == "DISTINCT" or (s.up(i + 1) == "NOT" and s.up(i + 2) == "DISTINCT")):
            yield ("is-distinct-from", s.t[i],
                   "Redshift does not support IS DISTINCT FROM; use (a <> b OR (a IS NULL) <> (b IS NULL))")


FILE_RULES = {"truncate-in-transaction": ("TRUNCATE inside BEGIN...COMMIT (implicit commit)", truncate_in_txn)}
RULES = {"is-distinct-from": ("IS DISTINCT FROM is unsupported in Redshift", distinct_from)}
