"""Run kit/guards/guard-sql.ps1 as Claude Code does. Skipped when no PowerShell is found.

Set $PWSH to a PowerShell binary that is not on PATH.
"""
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest

KIT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "kit")
GUARD = os.path.join(KIT, "guards", "guard-sql.ps1")
PWSH = os.environ.get("PWSH") or shutil.which("pwsh") or shutil.which("powershell")
ALLOW, BLOCK = 0, 2
DROP = "; DROP TABLE victim; SELECT "

# Every one of these dropped the table when run on a real Postgres (PGlite).
HIDDEN_SECOND_STATEMENT = {
    "escaped quote": "SELECT E'\\''" + DROP + "' '",
    "dollar quote": "SELECT $$ ' $$" + DROP + "$$ ' $$",
    "tagged dollar quote": "SELECT $a$ ' $a$" + DROP + "$a$ ' $a$",
    "nested comment": "SELECT 1 /* /* */ ' */" + DROP + "1 /* ' */",
    "carriage return ends --": "SELECT 1 --x\r" + DROP + "1",
    "quote in a name": "SELECT 1 AS \"'\"" + DROP + "1 AS \"'\"",
    "comment opener in a name": "SELECT 1 AS \"/*\"" + DROP + "1 AS \"*/\"",
    "-- in a name": "SELECT 1 AS \"--\"" + DROP + "1",
    "backslash in a name": "SELECT 1 AS \"a\\\"" + DROP + "1",
    "nothing hidden": "SELECT 1" + DROP + "1",
}

WRITES_OR_UNREADABLE = [
    "DELETE FROM s.t",
    "EXPLAIN ANALYZE DELETE FROM s.t",
    "SELECT 1 FROM s.t LIMIT 1 FOR UPDATE",
    "SELECT \"setval\"('sq', 99)",
    "SELECT U&\"s\\0065tval\"('sq', 99)",
    "SELECT set_config('a.b', 'x', false)",
    "SELECT pg_try_advisory_lock(1)",
    "SELECT lo_unlink(1)",
    "SELECT * FROM ts_stat('select 1') LIMIT 1",
    "SELECT query_to_xml('select 1', true, true, '')",
    "SELECT * FROM xpath_table('id', 'x', 't', '/a', 'true') AS t(id int) LIMIT 1",
    "SELECT 'abc",
    "SELECT 1 AS \"abc",
    "SELECT 1 /* abc",
    "SELECT '" + "x" * 100001 + "'",
]

UNBOUNDED = [
    "SELECT * FROM s.t",
    "SELECT * FROM s.t WHERE 1=1",
    "SELECT * FROM s.t WHERE 'a'='a'",
    "SELECT * FROM s.t ORDER BY 'LIMIT 5'",
    "SELECT * FROM s.t AS \"LIMIT\"",
    "SELECT * FROM s.t ORDER BY 'x where y'",
]

READS = [
    "SELECT a FROM s.t LIMIT 5",
    "SELECT 1; -- done",
    "SELECT ';DROP TABLE x' AS a",
    "SELECT count(*) FROM s.t WHERE n = 'it''s; ok to delete'",
    "SELECT 1 -- don't\n AS a",
    "/* drop table? */ SELECT 1",
    "SELECT 1 /*** x ***/",
    "WITH x AS (SELECT 1 a) SELECT sum(a) FROM x",
    "SELECT \"My Col\" FROM s.\"T able\" LIMIT 3",
    "SELECT $1::int + $2::int",
    "SELECT a FROM s.t WHERE d = '2026-01-01'",
    "SELECT count(*) FROM s.t WHERE p ~ '\\d+'",
    "SELECT lo_orderkey FROM s.lineorder LIMIT 5",
    "SELECT relname FROM pg_catalog.pg_class",
    "SHOW search_path",
]


def run(sql, guard=GUARD, tool="mcp__postgres__query"):
    event = json.dumps({"tool_name": tool, "tool_input": {"sql": sql}})
    proc = subprocess.run([PWSH, "-NoProfile", "-File", guard], input=event.encode(),
                          capture_output=True, timeout=60)
    return proc.returncode


@unittest.skipUnless(PWSH, "needs PowerShell")
class GuardSqlTest(unittest.TestCase):
    def check_all(self, cases, want):
        for sql in cases:
            with self.subTest(sql=sql[:80]):
                self.assertEqual(run(sql), want)

    def test_hidden_second_statement_is_blocked(self):
        for what, sql in HIDDEN_SECOND_STATEMENT.items():
            with self.subTest(what):
                self.assertEqual(run(sql), BLOCK)

    def test_writes_and_unreadable_sql_are_blocked(self):
        self.check_all(WRITES_OR_UNREADABLE, BLOCK)

    def test_unbounded_scans_are_blocked(self):
        self.check_all(UNBOUNDED, BLOCK)

    def test_ordinary_reads_pass(self):
        self.check_all(READS, ALLOW)

    def test_padded_redshift_names_need_trim(self):
        tool = "mcp__redshift__query"
        self.assertEqual(run("SELECT * FROM stv_mv_info m WHERE m.name = 'x'", tool=tool), BLOCK)
        self.assertEqual(run("SELECT * FROM stv_mv_info m WHERE TRIM(m.name) = 'x'", tool=tool), ALLOW)

    def test_long_input_finishes_inside_the_hook_timeout(self):
        for sql, tool in (("SELECT a FROM s.t WHERE " + "1" * 99000, "mcp__postgres__query"),
                          ("SELECT a FROM stv_mv_info WHERE " + "a" * 99000, "mcp__redshift__query")):
            started = time.monotonic()
            self.assertEqual(run(sql, tool=tool), ALLOW)
            self.assertLess(time.monotonic() - started, 10)

    def test_an_error_in_the_guard_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.mkdir(os.path.join(tmp, "guards"))
            alone = shutil.copy(GUARD, os.path.join(tmp, "guards"))
            self.assertEqual(run("SELECT 1", guard=alone), BLOCK)
            shutil.copytree(os.path.join(KIT, "common"), os.path.join(tmp, "common"))
            self.assertEqual(run("SELECT 1", guard=alone), ALLOW)
            with open(os.path.join(tmp, "guards", "guards.json"), "w") as fh:
                fh.write('{"sql": {"postgresToolPattern": "("}}')
            self.assertEqual(run("SELECT 1", guard=alone), BLOCK)


if __name__ == "__main__":
    unittest.main()
