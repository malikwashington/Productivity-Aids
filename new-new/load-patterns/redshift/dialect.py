"""Amazon Redshift dialect for load_patterns.py: staged DELETE + INSERT inside one transaction.

Loaded by load_patterns.py (`--dialect redshift`). Rendered SQL is NOT executed by the tests.

Why delete+insert and never TRUNCATE: in Redshift, TRUNCATE commits the current transaction
implicitly. A TRUNCATE inside BEGIN ... COMMIT ends the transaction there, so a failure in the
following INSERT leaves the target EMPTY with no rollback. DELETE stays inside the transaction and
rolls back with it (run VACUUM DELETE ONLY afterwards in a maintenance window).
Redshift does not enforce PRIMARY KEY / UNIQUE; the staged, de-duplicated delete+insert is what keeps
keys unique.
"""


def build(Ansi, Sqlite, lit, bare, sibling, FULL_TABLE_OK=""):
    class Redshift(Ansi):
        name = "redshift"
        text_type, key_type, ts_type, int_type = "VARCHAR(65535)", "VARCHAR(256)", "TIMESTAMP", "BIGINT"
        full_refresh_default = "replace"
        notes = ("never TRUNCATE inside BEGIN...COMMIT: Redshift TRUNCATE commits implicitly, so a failed "
                 "INSERT would leave the target empty. DELETE rolls back with the transaction.",
                 "PRIMARY KEY/UNIQUE are not enforced; uniqueness comes from the de-duplicated stage.")

        def ne(self, a, b):
            # Redshift has no IS DISTINCT FROM; this form is true when exactly one side is NULL
            return f"({a} <> {b} OR ({a} IS NULL) <> ({b} IS NULL))"

        def ts_minus(self, e, secs):
            return f"DATEADD(second, -{int(secs)}, CAST({e} AS TIMESTAMP))"

        def create_stage(self, name, select):
            return [f"DROP TABLE IF EXISTS {name};", f"CREATE TEMP TABLE {name} AS\n{select};"]

        def upsert(self, tgt, rel, cols, keys, compare, guard=None, where=None):
            ref = bare(tgt)
            g = f" AND {guard(ref, 's')}" if guard else ""
            c = ", ".join(cols)
            return [f"DELETE FROM {tgt} USING {rel} s WHERE {self.km(ref, 's', keys)}{g};",
                    f"INSERT INTO {tgt} ({c})\nSELECT {', '.join('s.' + x for x in cols)} FROM {rel} s\n"
                    f"WHERE {where or '1=1'} AND NOT EXISTS (SELECT 1 FROM {tgt} t WHERE {self.km('t', 's', keys)});"]

        def cdc_apply(self, tgt, stage, cols, guard):
            s = self.s
            # delete every matched key (D and I/U); re-insert only the non-delete events
            return self.upsert(tgt, stage, cols, s.keys, [], guard, where=f"s.{s.op_col} <> {lit(s.delete_value)}")

        def close_current(self, tgt, stage):
            s, ref = self.s, bare(tgt)
            return [f"UPDATE {tgt}\n   SET {s.valid_to} = s.{s.effective}, {s.is_current} = FALSE\n  FROM {stage} s\n"
                    f" WHERE {self.km(ref, 's')} AND {ref}.{s.is_current} = TRUE\n"
                    f"   AND s.row_hash__ <> {ref}.{s.hash_col} AND s.{s.effective} > {ref}.{s.valid_from};"]

        def swap(self, tgt, select, audit):
            raise ValueError("redshift full refresh uses method=replace (DELETE + INSERT in one transaction)")

    return Redshift
