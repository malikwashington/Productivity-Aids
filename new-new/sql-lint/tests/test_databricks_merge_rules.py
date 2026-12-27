"""The Databricks pack's merge and overwrite rules, run as SQL files through `sql_lint.py --pack databricks`.

They replaced static-scan's merge_lint (folds Task 31). Each case below is one of merge_lint's tests, keeping
its intent; the checks now read tokens, so comments, literals and quoted identifiers are different things
rather than text to strip.
"""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import sql_lint as sl  # noqa: E402

ARM = "missing-by-source-arm"
AUTHORITY = "merge-authority-without-by-source"
OVERWRITE = "overwrite-without-column-list"

FULL_MERGE = """
MERGE INTO target t USING source s ON t.id = s.id
WHEN MATCHED THEN UPDATE SET t.v = s.v
WHEN NOT MATCHED THEN INSERT (id, v) VALUES (s.id, s.v)
WHEN NOT MATCHED BY SOURCE THEN DELETE
"""

UPSERT_ONLY = """
MERGE INTO target t USING source s ON t.id = s.id
WHEN MATCHED THEN UPDATE SET t.v = s.v
WHEN NOT MATCHED THEN INSERT (id, v) VALUES (s.id, s.v)
"""

BARE_MERGE = "MERGE INTO t USING s ON 1=1 WHEN MATCHED THEN DELETE"
NEW_RULES = {ARM, AUTHORITY, OVERWRITE}


def run(files, enable=(ARM,)):
    """`files` maps a file name to SQL text. Returns (exit code, findings) from the real command line.

    missing-by-source-arm is opt-in, so it is enabled here unless a test says otherwise."""
    with tempfile.TemporaryDirectory() as t:
        for name, text in files.items():
            (Path(t) / name).write_text(text, encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = sl.main(["--pack", "databricks", "--format", "json"] + ["--enable=" + r for r in enable] + [t])
    findings = json.loads(out.getvalue())["findings"]
    for f in findings:
        f["path"] = Path(f["path"]).name
    return rc, findings


def found(sql, enable=(ARM,)):
    """The new rules' findings for one statement text, as (rule, line)."""
    return [(f["rule"], f["line"]) for f in run({"a.sql": sql}, enable)[1] if f["rule"] in NEW_RULES]


def ids(sql, enable=(ARM,)):
    return [rule for rule, _ in found(sql, enable)]


class MissingBySourceArm(unittest.TestCase):
    def test_a_merge_without_a_by_source_arm_is_flagged(self):
        rc, findings = run({"upsert.sql": UPSERT_ONLY})
        self.assertEqual(rc, 1)
        self.assertEqual([f["rule"] for f in findings], [ARM])
        self.assertIn("union of every version", findings[0]["message"])

    def test_a_merge_with_the_arm_is_clean(self):
        self.assertEqual(run({"refresh.sql": FULL_MERGE}), (0, []))

    def test_a_statement_claiming_authority_raises_the_severity(self):
        # sql-lint has no severity: the claim is a second rule id, and it replaces the plain one.
        rc, findings = run({"refresh.sql": "-- full refresh of the target\n" + UPSERT_ONLY})
        self.assertEqual([f["rule"] for f in findings], [AUTHORITY])
        self.assertIn("claims authority", findings[0]["message"])

    def test_an_ordinary_upsert_is_flagged_at_medium(self):
        self.assertEqual(ids(UPSERT_ONLY), [ARM])  # medium: the plain id, not the authority one

    def test_a_non_merge_statement_is_not_flagged(self):
        self.assertEqual(ids("UPDATE target SET v = 1 WHERE id = 2"), [])


class OptIn(unittest.TestCase):
    """R88: a correct upsert has no by-source arm, so missing-by-source-arm is off unless asked for."""

    def test_a_plain_upsert_is_clean_by_default(self):
        self.assertEqual(run({"upsert.sql": UPSERT_ONLY}, enable=()), (0, []))

    def test_the_same_upsert_is_flagged_with_the_option(self):
        self.assertEqual(ids(UPSERT_ONLY, enable=(ARM,)), [ARM])

    def test_an_authority_claim_without_an_arm_fires_by_default(self):
        self.assertEqual(ids("-- mirror of s\n" + BARE_MERGE, enable=()), [AUTHORITY])

    def test_an_unknown_or_non_opt_in_rule_is_exit_2(self):
        for rule in ("no-such-rule", OVERWRITE):
            with self.subTest(rule=rule):
                err = io.StringIO()
                with redirect_stdout(io.StringIO()), redirect_stderr(err):
                    rc = sl.main(["--pack", "databricks", "--enable", rule, "x.sql"])
                self.assertEqual(rc, 2)
                self.assertIn(rule, err.getvalue())

    def test_enable_without_its_pack_is_exit_2(self):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(sl.main(["--enable", ARM, "x.sql"]), 2)

    def test_list_rules_marks_it_opt_in(self):
        out = io.StringIO()
        with redirect_stdout(out):
            sl.main(["--list-rules", "--pack", "databricks"])
        lines = {ln.split()[0]: ln for ln in out.getvalue().splitlines()}
        self.assertIn("opt-in", lines[ARM])
        self.assertNotIn("opt-in", lines[OVERWRITE])

    def test_the_config_key_enable_turns_it_on(self):
        with tempfile.TemporaryDirectory() as t:
            cfg = Path(t) / "c.json"
            cfg.write_text('{"enable": ["%s"]}' % ARM, encoding="utf-8")
            (Path(t) / "a.sql").write_text(BARE_MERGE, encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(io.StringIO()):
                rc = sl.main(["--pack", "databricks", "--config", str(cfg), "--format", "json", str(Path(t) / "a.sql")])
        self.assertEqual((rc, [f["rule"] for f in json.loads(out.getvalue())["findings"]]), (1, [ARM]))


class OverwriteWithoutColumns(unittest.TestCase):
    def test_an_overwrite_with_no_column_list_is_flagged(self):
        rc, findings = run({"load.sql": "INSERT OVERWRITE TABLE target SELECT a, b FROM src"})
        self.assertEqual([f["rule"] for f in findings if f["rule"] in NEW_RULES], [OVERWRITE])
        self.assertIn("shifts every value one place", findings[-1]["message"])

    def test_a_directory_export_has_no_column_list(self):
        for sql in ("INSERT OVERWRITE DIRECTORY '/tmp/o' USING parquet SELECT a FROM s",
                    "INSERT OVERWRITE LOCAL DIRECTORY '/tmp/o' SELECT a FROM s"):
            with self.subTest(sql=sql):
                self.assertEqual(ids(sql), [])
        self.assertEqual(ids("INSERT OVERWRITE TABLE t SELECT a FROM s"), [OVERWRITE])

    def test_a_directory_export_does_not_replace_a_table(self):
        # M3: insert-overwrite-all flagged directory exports too; like R89, a directory is not a table
        for sql in ("INSERT OVERWRITE DIRECTORY '/tmp/o' USING parquet SELECT a FROM s",
                    "INSERT OVERWRITE LOCAL DIRECTORY '/tmp/o' SELECT a FROM s"):
            with self.subTest(sql=sql):
                self.assertEqual(run({"export.sql": sql}), (0, []))
        rules = [f["rule"] for f in run({"load.sql": "INSERT OVERWRITE TABLE t SELECT a FROM s"})[1]]
        self.assertIn("insert-overwrite-all", rules)

    def test_an_overwrite_with_a_column_list_is_clean(self):
        self.assertEqual(ids("INSERT OVERWRITE TABLE target (a, b) SELECT a, b FROM src"), [])

    def test_the_target_is_named_in_the_finding(self):
        findings = run({"load.sql": "INSERT OVERWRITE target SELECT a FROM src"})[1]
        self.assertIn("into target ", [f for f in findings if f["rule"] == OVERWRITE][0]["message"])

    def test_the_alternative_spelling_is_matched(self):
        self.assertEqual(ids("OVERWRITE INTO target SELECT a FROM src"), [OVERWRITE])

    def test_several_overwrites_in_one_statement_are_all_flagged(self):
        sql = "INSERT OVERWRITE TABLE a SELECT x FROM s;\nINSERT OVERWRITE TABLE b SELECT y FROM s;\n"
        self.assertEqual(found(sql), [(OVERWRITE, 1), (OVERWRITE, 2)])


class NoiseIsStrippedFirst(unittest.TestCase):
    def test_a_by_source_arm_mentioned_only_in_a_comment_does_not_satisfy(self):
        sql = UPSERT_ONLY + "\n-- TODO: add WHEN NOT MATCHED BY SOURCE THEN DELETE\n"
        self.assertEqual(ids(sql), [ARM])

    def test_a_keyword_inside_a_string_literal_does_not_satisfy(self):
        sql = UPSERT_ONLY.rstrip() + "\nWHEN MATCHED AND t.note = 'when not matched by source' THEN DELETE\n"
        self.assertEqual(ids(sql), [ARM])

    def test_a_block_comment_is_stripped(self):
        self.assertEqual(ids(BARE_MERGE + " /* when not matched by source */"), [ARM])

    def test_a_line_comment_is_stripped(self):
        self.assertEqual(ids(BARE_MERGE + " -- WHEN NOT MATCHED BY SOURCE THEN DELETE"), [ARM])

    def test_doubled_quotes_inside_a_literal_do_not_break_stripping(self):
        # The literal ends at its closing quote, so the real arm after it is still seen ...
        self.assertEqual(ids("MERGE INTO t USING s ON t.n = 'don''t' WHEN NOT MATCHED BY SOURCE THEN DELETE"), [])
        # ... and an arm written inside it is still a literal.
        self.assertEqual(ids("MERGE INTO t USING s ON t.n = 'it''s not matched by source' WHEN MATCHED THEN DELETE"),
                         [ARM])

    def test_an_identifier_in_double_quotes_is_stripped(self):
        self.assertEqual(ids('MERGE INTO t USING s ON 1=1 WHEN "NOT" "MATCHED" "BY" "SOURCE" THEN DELETE'), [ARM])


class BothTogether(unittest.TestCase):
    def test_a_statement_can_carry_both_findings(self):
        sql = UPSERT_ONLY.rstrip() + ";\nINSERT OVERWRITE TABLE other SELECT a FROM s;\n"
        self.assertEqual(sorted(ids(sql)), [ARM, OVERWRITE])

    def test_several_statements_are_each_linted(self):
        findings = run({"a.sql": UPSERT_ONLY, "b.sql": FULL_MERGE})[1]
        self.assertEqual([f["path"] for f in findings if f["rule"] in NEW_RULES], ["a.sql"])


class AssertClean(unittest.TestCase):
    """merge_lint.assert_clean raised; the command line reports through its exit code and the finding's path, line and rule."""

    def test_raises_naming_the_label_and_severity(self):
        rc, findings = run({"upsert.sql": UPSERT_ONLY})
        self.assertEqual(rc, 1)
        self.assertEqual((findings[0]["path"], findings[0]["line"], findings[0]["rule"]), ("upsert.sql", 2, ARM))

    def test_clean_statements_do_not_raise(self):
        self.assertEqual(run({"refresh.sql": FULL_MERGE})[0], 0)


class NoiseIsStrippedInOnePass(unittest.TestCase):
    """b2 D11: comments and strings were stripped one kind at a time, so each could hide inside the other."""

    def test_b2_D11_a_comment_marker_inside_a_string_is_not_a_comment(self):
        # '--' is a literal, so the arm after it is code and the trailing comment is the comment.
        sql = "MERGE INTO t USING s ON 1=1 WHEN MATCHED THEN UPDATE SET v = '--' WHEN NOT MATCHED BY SOURCE THEN DELETE -- trailing"
        self.assertEqual(ids(sql), [])

    def test_b2_D11_a_quote_inside_a_comment_does_not_open_a_string(self):
        sql = "-- it's a merge\n" + BARE_MERGE
        self.assertEqual(ids(sql), [(ARM)])

    def test_b2_D11_a_block_comment_marker_inside_a_string_is_not_a_comment(self):
        sql = "MERGE INTO t USING s ON t.x = '/*' WHEN MATCHED THEN DELETE WHEN NOT MATCHED BY SOURCE THEN DELETE /* real */"
        self.assertEqual(ids(sql), [])

    def test_b2_D11_a_by_source_arm_hidden_after_a_dash_in_a_string_is_still_seen(self):
        sql = "MERGE INTO t USING s ON 1=1 WHEN MATCHED THEN UPDATE SET v = '--' WHEN NOT MATCHED BY SOURCE THEN DELETE"
        self.assertEqual(ids(sql), [])

    def test_b2_D11_a_keyword_in_a_comment_does_not_satisfy_the_check(self):
        self.assertEqual(ids(BARE_MERGE + " -- WHEN NOT MATCHED BY SOURCE"), [ARM])

    def test_b2_D11_a_doubled_quote_stays_inside_the_string(self):
        sql = "MERGE INTO t USING s ON t.n = 'it''s -- not a comment' WHEN NOT MATCHED BY SOURCE THEN DELETE"
        self.assertEqual(ids(sql), [])

    def test_b2_D11_an_unterminated_string_or_comment_runs_to_the_end(self):
        # An open string swallows the arm that follows it; an open block comment swallows it too.
        self.assertEqual(ids(BARE_MERGE + " 'open string WHEN NOT MATCHED BY SOURCE"), [ARM])
        self.assertEqual(ids(BARE_MERGE + " /* open comment WHEN NOT MATCHED BY SOURCE"), [ARM])

    def test_b2_D11_a_backtick_identifier_is_kept_and_starts_no_comment(self):
        sql = "MERGE INTO `a--b` USING s ON 1=1 WHEN NOT MATCHED BY SOURCE THEN DELETE"
        self.assertEqual(ids(sql), [])

    def test_b2_D11_a_partition_clause_may_precede_the_column_list(self):
        sql = "INSERT OVERWRITE TABLE t PARTITION (dt = '2026-01-01') (a, b) SELECT a, b FROM s"
        self.assertEqual(ids(sql), [])

    def test_partition_before_column_list_is_allowed(self):
        # The plan's name for the same case, with the partition value a nested expression.
        sql = "INSERT OVERWRITE TABLE t PARTITION (dt = date_add('2026-01-01', 1)) (a, b) SELECT a, b FROM s"
        self.assertEqual(ids(sql), [])

    def test_b2_D11_a_partition_clause_is_not_a_column_list(self):
        sql = "INSERT OVERWRITE TABLE t PARTITION (dt = '2026-01-01') SELECT a, b FROM s"
        self.assertEqual(ids(sql), [OVERWRITE])

    def test_b2_D11_a_parenthesised_select_is_not_a_column_list(self):
        self.assertEqual(ids("INSERT OVERWRITE t (SELECT a FROM s)"), [OVERWRITE])

    def test_b2_D11_authority_words_are_whole_words(self):
        for header in ("-- a mirrored copy", "-- replacement rows", "-- unauthoritative"):
            with self.subTest(header=header):
                self.assertEqual(ids(header + "\n" + BARE_MERGE), [ARM])
        for header in ("-- full refresh of t", "-- Mirror of s", "-- REPLACE the target", "-- the source of truth",
                       "/* the  full   refresh */"):
            with self.subTest(header=header):
                self.assertEqual(ids(header + "\n" + BARE_MERGE), [AUTHORITY])

    def test_an_authority_word_in_code_or_a_literal_raises_nothing(self):
        # Comment tokens decide the claim; SQL text does not.
        sql = "MERGE INTO t USING s ON t.mode = 'full refresh' WHEN MATCHED THEN UPDATE SET v = replace(v, 'a', 'b')"
        self.assertEqual(ids(sql), [ARM])

    def test_a_comment_belongs_to_its_own_statement(self):
        # An authority claim reaches only its own statement, not the ones after it.
        sql = "-- mirror\n" + FULL_MERGE.strip() + ";\n" + BARE_MERGE + ";\n"
        self.assertEqual(found(sql), [(ARM, 6)])
        sql = BARE_MERGE + "; -- mirror of s\n" + BARE_MERGE + ";\n"
        self.assertEqual(found(sql), [(AUTHORITY, 1), (ARM, 2)])

    def test_an_arm_in_one_statement_does_not_satisfy_another(self):
        sql = FULL_MERGE.strip() + ";\n" + BARE_MERGE + ";\n"
        self.assertEqual(ids(sql), [ARM])

    def test_a_merge_nested_below_the_top_level_is_not_a_merge_statement(self):
        self.assertEqual(ids("SELECT 'MERGE INTO t' AS m FROM (SELECT 1)"), [])

    def test_the_new_rules_have_their_own_ids_for_suppression(self):
        sql = "-- sql-lint: disable=missing-by-source-arm reason=\"upsert on purpose\"\n" + BARE_MERGE
        self.assertEqual(ids(sql), [])
        sql = "-- sql-lint: disable=missing-by-source-arm reason=\"x\"\n-- mirror\n" + BARE_MERGE
        self.assertEqual(ids(sql), [AUTHORITY])  # suppressing the plain id does not hide the claim

    def test_empty_or_comment_only_input_reports_no_merge_finding(self):
        # sql-lint reads a file with no statements as having nothing to flag, as it always has; the old
        # lint() refused it. Recorded so the difference is a decision, not an accident.
        for sql in ("", "  \n", "-- full refresh\n"):
            self.assertEqual(run({"a.sql": sql}), (0, []))


class ExistingRulesAreUnchanged(unittest.TestCase):
    """Goldens recorded from bf2332f, before the two rule ids and Stmt.comments existed."""

    SQL = (
        "-- mirror\nDELETE FROM t;\n"
        "INSERT OVERWRITE t SELECT a FROM s; -- trailing\n"
        "VACUUM t RETAIN 1 HOURS;\n"
        "UPDATE t SET a = 1;\n"
        "BEGIN;\n"
    )

    def test_the_comments_kept_on_statements_change_no_existing_finding(self):
        rc, findings = run({"a.sql": self.SQL})
        old = [(f["line"], f["rule"]) for f in findings if f["rule"] not in NEW_RULES]
        self.assertEqual(old, [(2, "delete-without-where"), (3, "insert-overwrite-all"),
                               (4, "vacuum-short-retention"), (5, "update-without-where"),
                               (6, "transaction-statement")])
        self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
