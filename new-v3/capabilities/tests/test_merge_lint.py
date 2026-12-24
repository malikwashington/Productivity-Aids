import unittest

from merge_lint import (
    MISSING_BY_SOURCE_ARM,
    OVERWRITE_WITHOUT_COLUMNS,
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
        with self.assertRaises(ValueError) as caught:
            assert_clean({"upsert.sql": UPSERT_ONLY})
        message = str(caught.exception)
        self.assertIn("upsert.sql", message)
        self.assertIn("medium", message)

    def test_clean_statements_do_not_raise(self):
        assert_clean({"refresh.sql": FULL_MERGE})


if __name__ == "__main__":
    unittest.main()
