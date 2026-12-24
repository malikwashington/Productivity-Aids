import unittest

from enumeration_anchor import (
    FAIL,
    PASS,
    SKIPPED,
    check,
    count_table_columns,
    count_table_rows,
    recount,
)

TABLE = """\
Intro text.

| id | owner | decision |
| --- | --- | --- |
| a-1 | data-owner | approved |
| a-2 | data-owner | approved |
| a-3 | reviewer | held |

Trailer.
"""


class TableAnchor(unittest.TestCase):
    def test_header_and_rule_line_are_not_data_rows(self):
        self.assertEqual(count_table_rows(TABLE), 3)

    def test_columns_come_from_the_header(self):
        self.assertEqual(count_table_columns(TABLE), 3)

    def test_the_largest_contiguous_block_wins(self):
        # First block: 1 data row.  Second: 2.  The larger block is the ledger.
        text = "| x |\n| - |\n| 1 |\n\nprose\n\n| a | b |\n| - | - |\n| 1 | 2 |\n| 3 | 4 |\n"
        self.assertEqual(count_table_rows(text), 2)
        self.assertEqual(count_table_columns(text), 2)

    def test_no_table_counts_zero(self):
        self.assertEqual(count_table_rows("no table here"), 0)


class OtherAnchors(unittest.TestCase):
    def test_list_items_at_the_start_of_a_line(self):
        text = "- one\n- two\n* three\n1. four\nnot an item\n  - nested is not top level\n"
        self.assertEqual(recount(text, "list"), 4)

    def test_headings(self):
        self.assertEqual(recount("# a\ntext\n### b\n#nothash\n", "heading"), 2)

    def test_id_prefix_counts_distinct_tokens(self):
        text = "REQ-1 REQ-2 REQ-1 OTHER-9"
        self.assertEqual(recount(text, "id:REQ-"), 2)

    def test_an_empty_id_prefix_is_not_recognised(self):
        self.assertIsNone(recount("REQ-1", "id:"))


class RegexAnchor(unittest.TestCase):
    def test_a_capture_group_does_not_collapse_the_count(self):
        # The implementation trap: findall with a capture group returns the
        # group, so three distinct ids whose captured groups collide would count
        # as one.  group(0) keeps them distinct.
        text = "ID(a) ID(b) ID(c)"
        self.assertEqual(recount(text, r"re:ID\((\w)\)"), 3)

    def test_matches_are_deduplicated_not_merely_counted(self):
        self.assertEqual(recount("X X X", "re:X"), 1)

    def test_a_double_escaped_pattern_from_configuration_still_works(self):
        # A pattern that travelled through a config file arrives with doubled
        # backslashes.  It still compiles -- it matches a literal backslash -- so
        # it fails by matching nothing, which would read as an empty artifact.
        self.assertEqual(recount("a1 b2 c3", r"re:\\d"), 3)

    def test_a_genuine_zero_is_still_reported_as_zero(self):
        self.assertEqual(recount("no digits here", r"re:\\d"), 0)

    def test_the_literal_form_wins_when_it_matches(self):
        self.assertEqual(recount(r"a\d b\d", r"re:\\d"), 1)

    def test_an_uncompilable_pattern_is_not_recognised(self):
        self.assertIsNone(recount("text", "re:[unclosed"))


class UnrecognisedAnchorIsNeverAPass(unittest.TestCase):
    def test_a_typo_in_the_anchor_name_skips(self):
        result = check(TABLE, anchor="tabel", rows=3)
        self.assertEqual(result.status, SKIPPED)
        self.assertIn("not a pass", result.reason)

    def test_an_empty_anchor_skips(self):
        self.assertEqual(check(TABLE, anchor="", rows=3).status, SKIPPED)

    def test_a_skip_reports_no_counted_rows(self):
        self.assertIsNone(check(TABLE, anchor="nope", rows=3).counted_rows)


class RowsAndColumnsAreSeparate(unittest.TestCase):
    def test_a_matching_recount_passes(self):
        result = check(TABLE, anchor="table", rows=3, columns=3)
        self.assertEqual(result.status, PASS)

    def test_a_shrunk_list_fails_with_both_numbers(self):
        result = check(TABLE, anchor="table", rows=4)
        self.assertEqual(result.status, FAIL)
        self.assertIn("declared 4", result.reason)
        self.assertIn("recounted 3", result.reason)

    def test_rows_can_balance_while_the_deciding_columns_are_gone(self):
        # The defining property: the ledger still has three rows, but the
        # decision column has been dropped, and a row-only check calls that fine.
        stripped = """\
| id | owner |
| --- | --- |
| a-1 | data-owner |
| a-2 | data-owner |
| a-3 | reviewer |
"""
        self.assertEqual(check(stripped, anchor="table", rows=3).status, PASS)
        narrowed = check(stripped, anchor="table", rows=3, columns=3)
        self.assertEqual(narrowed.status, FAIL)
        self.assertIn("balance on rows", narrowed.reason)
        self.assertEqual(narrowed.counted_columns, 2)

    def test_declaring_columns_against_an_anchor_without_them_skips(self):
        result = check("- a\n- b\n", anchor="list", rows=2, columns=2)
        self.assertEqual(result.status, SKIPPED)
        self.assertIn("no column dimension", result.reason)


if __name__ == "__main__":
    unittest.main()
