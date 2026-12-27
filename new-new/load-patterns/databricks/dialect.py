"""Databricks (Delta Lake) dialect for load_patterns.py: Delta MERGE, single-statement SCD2.

Loaded by load_patterns.py (`--dialect databricks`). Rendered SQL is NOT executed by the tests.

Databricks SQL has no multi-statement transaction; each MERGE / INSERT OVERWRITE is atomic on its
own. So SCD2 is ONE MERGE (the "merge_key" union: rows with a NULL merge key never match and are
inserted as the new version, while the real key closes the current one). The watermark is derived
from MAX(target.column), so a failure between statements self-heals on the next run. The audit row
is written before the MERGE and is marked 'pre-apply'.

Change data feed: set TBLPROPERTIES (delta.enableChangeDataFeed = true) on the upstream table and
use `table_changes('<table>', <start_version>)` as the cdc source: map _change_type
insert/update_postimage -> I/U, delete -> D, and use _commit_version as the seq column (drop the
update_preimage rows).
"""


# These MERGEs upsert on purpose; sql-lint's databricks pack asks for a by-source arm otherwise.
UPSERT_OK = ('-- sql-lint: disable=missing-by-source-arm '
             'reason="upsert: rows present only in the target are history and stay"\n')


def build(Ansi, Sqlite, lit, bare, sibling, FULL_TABLE_OK=None):
    class Databricks(Ansi):
        name = "databricks"
        text_type, key_type, ts_type, int_type = "STRING", "STRING", "TIMESTAMP", "BIGINT"
        full_refresh_default = "overwrite"
        audit_status = "pre-apply"
        notes = ("no multi-statement transactions: each MERGE is atomic; SCD2 is a single MERGE.",
                 "the audit row is written before the MERGE (status 'pre-apply').")

        def begin(self):
            return ["-- (Databricks: no multi-statement transaction; each statement below is atomic on its own)"]

        def commit(self):
            return []

        def ne(self, a, b):
            return f"NOT ({a} <=> {b})"

        def ts_minus(self, e, secs):
            return f"CAST({e} AS TIMESTAMP) - INTERVAL {int(secs)} SECONDS"

        def create_stage(self, name, select):
            return [f"CREATE OR REPLACE TEMPORARY VIEW {name} AS\n{select};"]

        def drop_stage(self, name):
            return [f"DROP VIEW IF EXISTS {name};"]

        def merge(self, *args, **kwargs):
            return [UPSERT_OK + stmt for stmt in Ansi.merge(self, *args, **kwargs)]

        def close_current(self, *args, **kwargs):
            return [UPSERT_OK + stmt for stmt in Ansi.close_current(self, *args, **kwargs)]

        @classmethod
        def pk(cls, cols):
            return ""  # constraints are informational only; MERGE keeps the keys unique

        def p_full_refresh(self):
            s = self.s
            if (s.fr_method or "overwrite") != "overwrite":
                return Ansi.p_full_refresh(self)
            select = self.stage_select()
            read, rej = self.counts_src(None)
            cols = ", ".join(s.columns)
            return (self.audit(read, f"SELECT COUNT(*) FROM ({select}) n", "SELECT 0", f"SELECT COUNT(*) FROM {s.target}", rej)
                    + [f"{FULL_TABLE_OK('insert-overwrite-all')}\nINSERT OVERWRITE TABLE {s.target} ({cols})\nSELECT {cols} FROM (\n{select}\n) x;  -- atomic, keeps Delta history"])

        scd2_comment = "-- close the current version and open the new one: ONE atomic MERGE"

        def scd2_apply(self, tgt, stage):
            s = self.s
            mk = ", ".join(f"s.{k} AS mk__{k}" for k in s.keys)
            nk = ", ".join(f"CAST(NULL AS {self.text_type}) AS mk__{k}" for k in s.keys)
            on = " AND ".join(f"t.{k} = u.mk__{k}" for k in s.keys)
            cols = s.columns + [s.hash_col, s.valid_from, s.valid_to, s.is_current]
            vals = [f"u.{c}" for c in s.columns] + ["u.row_hash__", f"u.{s.effective}", self.ts_lit(s.end_of_time), "TRUE"]
            return [UPSERT_OK + f"MERGE INTO {tgt} t\nUSING (\n  SELECT {mk}, s.* FROM {stage} s\n  UNION ALL\n"
                    f"  SELECT {nk}, s.* FROM {stage} s\n  JOIN {tgt} c ON {self.km('c', 's')} AND c.{s.is_current} = TRUE\n"
                    f"   WHERE c.{s.hash_col} <> s.row_hash__ AND s.{s.effective} > c.{s.valid_from}\n) u\n"
                    f"  ON {on} AND t.{s.is_current} = TRUE\n"
                    f"WHEN MATCHED AND t.{s.hash_col} <> u.row_hash__ AND u.{s.effective} > t.{s.valid_from} THEN UPDATE SET "
                    f"{s.valid_to} = u.{s.effective}, {s.is_current} = FALSE\n"
                    f"WHEN NOT MATCHED THEN INSERT ({', '.join(cols)})\n  VALUES ({', '.join(vals)});"]

    return Databricks
