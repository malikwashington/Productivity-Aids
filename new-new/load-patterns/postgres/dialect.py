"""PostgreSQL dialect for load_patterns.py: INSERT ... ON CONFLICT, UPDATE ... FROM, transactional TRUNCATE.

Loaded by load_patterns.py (`--dialect postgres`); not imported directly. Rendered SQL is NOT executed
by the tests (they execute the sqlite rendering, which shares the ON CONFLICT shape).
"""


def build(Ansi, Sqlite, lit, bare, sibling, FULL_TABLE_OK=None):
    class Postgres(Sqlite):
        name = "postgres"
        TRUE, FALSE = "TRUE", "FALSE"
        text_type, key_type, ts_type, int_type = "TEXT", "VARCHAR(200)", "TIMESTAMP", "BIGINT"
        full_refresh_default = "replace"
        notes = ("ON CONFLICT needs a UNIQUE index or PRIMARY KEY on the target keys.",
                 "full refresh uses TRUNCATE inside the transaction: in PostgreSQL TRUNCATE is transactional "
                 "(it rolls back), but it takes an ACCESS EXCLUSIVE lock for the whole load.",
                 "swap (rename) is avoided by default: views bind to the table OID, so they would follow the "
                 "renamed __old table and block its DROP.")

        def ne(self, a, b):
            return f"{a} IS DISTINCT FROM {b}"

        def row_hash(self, exprs):
            return Ansi.row_hash(self, exprs)

        def ts_lit(self, v):
            return f"CAST({lit(v)} AS TIMESTAMP)"

        def ts_minus(self, e, secs):
            return f"CAST({e} AS TIMESTAMP) - INTERVAL '{int(secs)} seconds'"

        def replace(self, tgt, select):
            cols = ", ".join(self.s.columns)
            return [f"TRUNCATE TABLE {tgt};", f"INSERT INTO {tgt} ({cols})\nSELECT {cols} FROM (\n{select}\n) x;"]

        def close_current(self, tgt, stage):
            s, ref = self.s, bare(tgt)
            return [f"UPDATE {tgt}\n   SET {s.valid_to} = s.{s.effective}, {s.is_current} = FALSE\n  FROM {stage} s\n"
                    f" WHERE {self.km(ref, 's')} AND {ref}.{s.is_current} = TRUE\n"
                    f"   AND s.row_hash__ <> {ref}.{s.hash_col} AND s.{s.effective} > {ref}.{s.valid_from};"]

    return Postgres
