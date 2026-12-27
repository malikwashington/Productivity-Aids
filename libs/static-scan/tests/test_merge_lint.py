import unittest

import _libpath  # noqa: F401
from ground_rules.errors import EmptyInput, InputError
from static_scan.merge_lint import (
    MISSING_BY_SOURCE_ARM,
    OVERWRITE_WITHOUT_COLUMNS,
    StatementDefects,
    assert_clean,
    lint,
    strip_noise,
)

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


def kinds(findings):
    return [f.kind for f in findings]


class MissingBySourceArm(unittest.TestCase):
    def test_a_merge_without_a_by_source_arm_is_flagged(self):
        findings = lint({"upsert.sql": UPSERT_ONLY})
        self.assertEqual(kinds(findings), [MISSING_BY_SOURCE_ARM])
        self.assertIn("union of every version", findings[0].detail)

    def test_a_merge_with_the_arm_is_clean(self):
        self.assertEqual(lint({"refresh.sql": FULL_MERGE}), ())

    def test_a_statement_claiming_authority_raises_the_severity(self):
        # The omission contradicts the stated intent.
        claimed = "-- full refresh of the target\n" + UPSERT_ONLY
        findings = lint({"refresh.sql": claimed})
        self.assertEqual(findings[0].severity, "high")
        self.assertIn("claims authority", findings[0].detail)

    def test_an_ordinary_upsert_is_flagged_at_medium(self):
        self.assertEqual(lint({"upsert.sql": UPSERT_ONLY})[0].severity, "medium")

    def test_a_non_merge_statement_is_not_flagged(self):
        self.assertEqual(lint({"s.sql": "UPDATE target SET v = 1 WHERE id = 2"}), ())


class OverwriteWithoutColumns(unittest.TestCase):
    def test_an_overwrite_with_no_column_list_is_flagged(self):
        findings = lint({"load.sql": "INSERT OVERWRITE TABLE target SELECT a, b FROM src"})
        self.assertEqual(kinds(findings), [OVERWRITE_WITHOUT_COLUMNS])
        self.assertIn("shifts every value one place", findings[0].detail)

    def test_an_overwrite_with_a_column_list_is_clean(self):
        self.assertEqual(
            lint({"load.sql": "INSERT OVERWRITE TABLE target (a, b) SELECT a, b FROM src"}), ()
        )

    def test_the_target_is_named_in_the_finding(self):
        findings = lint({"load.sql": "INSERT OVERWRITE target SELECT a FROM src"})
        self.assertIn("target", findings[0].detail)

    def test_the_alternative_spelling_is_matched(self):
        findings = lint({"load.sql": "OVERWRITE INTO target SELECT a FROM src"})
        self.assertEqual(kinds(findings), [OVERWRITE_WITHOUT_COLUMNS])

    def test_several_overwrites_in_one_statement_are_all_flagged(self):
        sql = (
            "INSERT OVERWRITE TABLE a SELECT x FROM s;\n"
            "INSERT OVERWRITE TABLE b SELECT y FROM s;\n"
        )
        self.assertEqual(len(lint({"load.sql": sql})), 2)


class NoiseIsStrippedFirst(unittest.TestCase):
    def test_a_by_source_arm_mentioned_only_in_a_comment_does_not_satisfy(self):
        # The defining property: a keyword inside a comment would otherwise make
        # the gap believed covered, which is worse than no check.
        sql = UPSERT_ONLY + "\n-- TODO: add WHEN NOT MATCHED BY SOURCE THEN DELETE\n"
        self.assertEqual(kinds(lint({"s.sql": sql})), [MISSING_BY_SOURCE_ARM])

    def test_a_keyword_inside_a_string_literal_does_not_satisfy(self):
        sql = UPSERT_ONLY + "\n-- note\nSELECT 'when not matched by source' AS note\n"
        self.assertEqual(kinds(lint({"s.sql": sql})), [MISSING_BY_SOURCE_ARM])

    def test_a_block_comment_is_stripped(self):
        stripped = strip_noise("/* when not matched by source */ SELECT 1")
        self.assertNotIn("source", stripped)

    def test_a_line_comment_is_stripped(self):
        self.assertNotIn("secret", strip_noise("SELECT 1 -- secret"))

    def test_doubled_quotes_inside_a_literal_do_not_break_stripping(self):
        self.assertNotIn("don", strip_noise("SELECT 'don''t' AS x"))

    def test_an_identifier_in_double_quotes_is_stripped(self):
        self.assertNotIn("weird name", strip_noise('SELECT "weird name" FROM t'))


class BothTogether(unittest.TestCase):
    def test_a_statement_can_carry_both_findings(self):
        sql = UPSERT_ONLY + "\nINSERT OVERWRITE TABLE other SELECT a FROM s;\n"
        self.assertEqual(len(lint({"s.sql": sql})), 2)

    def test_several_statements_are_each_linted(self):
        findings = lint({"a.sql": UPSERT_ONLY, "b.sql": FULL_MERGE})
        self.assertEqual([f.label for f in findings], ["a.sql"])


class AssertClean(unittest.TestCase):
    def test_raises_naming_the_label_and_severity(self):
        with self.assertRaises(StatementDefects) as caught:
            assert_clean({"upsert.sql": UPSERT_ONLY})
        message = str(caught.exception)
        self.assertIn("upsert.sql", message)
        self.assertIn("medium", message)

    def test_clean_statements_do_not_raise(self):
        assert_clean({"refresh.sql": FULL_MERGE})


class NoiseIsStrippedInOnePass(unittest.TestCase):
    """b2 D11: comments and strings were stripped one kind at a time, so each could hide inside the other."""

    def test_b2_D11_a_comment_marker_inside_a_string_is_not_a_comment(self):
        text = strip_noise("select '--' as a, 'x' as b from t -- trailing")
        self.assertIn("as b from t", text)
        self.assertNotIn("trailing", text)

    def test_b2_D11_a_quote_inside_a_comment_does_not_open_a_string(self):
        sql = "-- it's a merge\nMERGE INTO t USING s ON t.id = s.id WHEN MATCHED THEN DELETE"
        self.assertEqual([f.kind for f in lint({"a": sql})], [MISSING_BY_SOURCE_ARM])

    def test_b2_D11_a_block_comment_marker_inside_a_string_is_not_a_comment(self):
        text = strip_noise("select '/*' as a from t where x = 1 /* real */")
        self.assertIn("from t where x = 1", text)

    def test_b2_D11_a_by_source_arm_hidden_after_a_dash_in_a_string_is_still_seen(self):
        sql = "MERGE INTO t USING s ON 1=1 WHEN MATCHED THEN UPDATE SET v = '--' WHEN NOT MATCHED BY SOURCE THEN DELETE"
        self.assertEqual(lint({"a": sql}), ())

    def test_b2_D11_a_keyword_in_a_comment_does_not_satisfy_the_check(self):
        sql = "MERGE INTO t USING s ON 1=1 WHEN MATCHED THEN DELETE -- WHEN NOT MATCHED BY SOURCE"
        self.assertEqual([f.kind for f in lint({"a": sql})], [MISSING_BY_SOURCE_ARM])

    def test_b2_D11_a_doubled_quote_stays_inside_the_string(self):
        self.assertEqual(strip_noise("select 'it''s -- not a comment' x"), "select '' x")

    def test_b2_D11_an_unterminated_string_or_comment_runs_to_the_end(self):
        self.assertEqual(strip_noise("a 'open string -- b").strip(), "a ''")
        self.assertEqual(strip_noise("a /* open comment").strip(), "a")

    def test_b2_D11_a_backtick_identifier_is_kept_and_starts_no_comment(self):
        self.assertIn("`a--b`", strip_noise("select `a--b` from t"))

    def test_b2_D11_a_partition_clause_may_precede_the_column_list(self):
        sql = "INSERT OVERWRITE TABLE t PARTITION (dt = '2026-01-01') (a, b) SELECT a, b FROM s"
        self.assertEqual(lint({"a": sql}), ())

    def test_b2_D11_a_partition_clause_is_not_a_column_list(self):
        sql = "INSERT OVERWRITE TABLE t PARTITION (dt = '2026-01-01') SELECT a, b FROM s"
        self.assertEqual([f.kind for f in lint({"a": sql})], [OVERWRITE_WITHOUT_COLUMNS])

    def test_b2_D11_a_parenthesised_select_is_not_a_column_list(self):
        self.assertEqual([f.kind for f in lint({"a": "INSERT OVERWRITE t (SELECT a FROM s)"})],
                         [OVERWRITE_WITHOUT_COLUMNS])

    def test_b2_D11_authority_words_are_whole_words(self):
        merge = "MERGE INTO t USING s ON 1=1 WHEN MATCHED THEN DELETE"
        for header in ("-- a mirrored copy", "-- replacement rows", "-- unauthoritative"):
            with self.subTest(header=header):
                self.assertEqual(lint({"a": header + "\n" + merge})[0].severity, "medium")
        for header in ("-- full refresh of t", "-- Mirror of s", "-- REPLACE the target", "-- the source of truth"):
            with self.subTest(header=header):
                self.assertEqual(lint({"a": header + "\n" + merge})[0].severity, "high")

    def test_b2_D11_an_empty_set_of_statements_is_refused(self):
        with self.assertRaises(EmptyInput):
            lint({})
        with self.assertRaises(EmptyInput):
            assert_clean({})

    def test_b2_D11_a_blank_or_non_text_statement_is_refused(self):
        for bad in ("", "  \n", None, 5):
            with self.subTest(statement=bad):
                with self.assertRaises(InputError):
                    lint({"a": bad})


if __name__ == "__main__":
    unittest.main()
