import unittest

from stale_comment import STALE, assert_comments_current, audit


class AStaleThresholdIsFound(unittest.TestCase):
    def test_a_comment_stating_the_old_value_is_a_finding(self):
        # The defining property: the comment is the more confident of the two and
        # usually wins a review.
        files = {
            "src/policy.py": (
                "# 30 days: the retention window agreed with the data owner\n"
                "RETENTION_DAYS = 90\n"
            )
        }
        report = audit(files)
        finding = report.findings[0]
        self.assertEqual(finding.kind, STALE)
        self.assertEqual(finding.stated, ("30",))
        self.assertEqual(finding.found, ("90",))
        self.assertEqual(finding.line_number, 1)

    def test_a_matching_comment_is_clean(self):
        files = {"src/policy.py": "# 90 days: agreed window\nRETENTION_DAYS = 90\n"}
        self.assertTrue(audit(files).ok)

    def test_an_inline_comment_annotates_the_following_code(self):
        files = {"src/a.py": "x = 1  # limit is 5\nLIMIT = 9\n"}
        self.assertFalse(audit(files).ok)


class NarrowByDesign(unittest.TestCase):
    def test_a_comment_with_no_number_is_not_examined(self):
        files = {"src/a.py": "# the agreed retention window\nRETENTION_DAYS = 90\n"}
        report = audit(files)
        self.assertTrue(report.ok)
        self.assertEqual(report.comments_examined, 0)

    def test_code_with_no_number_is_not_compared(self):
        files = {"src/a.py": "# 30 days\nRETENTION = compute()\n"}
        self.assertTrue(audit(files).ok)

    def test_a_number_appearing_anywhere_in_the_window_clears_the_comment(self):
        # Reporting a number used in a different role is a false positive this
        # cannot distinguish, and reporting it would get the check switched off.
        files = {"src/a.py": "# 30 days\nWINDOW = timedelta(days=30).total_seconds()\n"}
        self.assertTrue(audit(files).ok)

    def test_a_year_is_never_the_threshold(self):
        files = {"src/a.py": "# agreed in 2024\nLIMIT = 9\n"}
        self.assertTrue(audit(files).ok)

    def test_an_issue_reference_is_ignored(self):
        files = {"src/a.py": "# see #4412 for the rationale\nLIMIT = 9\n"}
        self.assertTrue(audit(files).ok)

    def test_a_version_is_ignored(self):
        files = {"src/a.py": "# since v2\nLIMIT = 9\n"}
        self.assertTrue(audit(files).ok)

    def test_the_ignore_patterns_can_be_replaced(self):
        files = {"src/a.py": "# agreed in 2024\nLIMIT = 9\n"}
        self.assertFalse(audit(files, ignore=()).ok)


class TheWindow(unittest.TestCase):
    def test_the_window_covers_the_declared_number_of_code_lines(self):
        # The matching value sits on the second code line, so only a window of
        # two or more reaches it.
        files = {"src/a.py": "# limit 5\nretries = 9\nLIMIT = 5\n"}
        self.assertFalse(audit(files, window=1).ok)
        self.assertTrue(audit(files, window=2).ok)

    def test_code_with_no_number_in_the_window_is_not_compared(self):
        files = {"src/a.py": "# limit 5\nhelper()\n"}
        self.assertTrue(audit(files, window=1).ok)

    def test_a_comment_with_no_code_after_it_is_not_compared(self):
        self.assertTrue(audit({"src/a.py": "# limit 5\n"}).ok)

    def test_a_window_below_one_is_refused(self):
        with self.assertRaises(ValueError):
            audit({"src/a.py": "# 1\nx = 2\n"}, window=0)

    def test_a_following_comment_does_not_end_the_search_for_code(self):
        files = {"src/a.py": "# limit 5\n# another note\nLIMIT = 9\n"}
        self.assertFalse(audit(files).ok)


class Decimals(unittest.TestCase):
    def test_a_decimal_threshold_is_compared(self):
        files = {"src/a.py": "# ratio 0.75\nRATIO = 0.9\n"}
        self.assertEqual(audit(files).findings[0].stated, ("0.75",))

    def test_a_matching_decimal_is_clean(self):
        self.assertTrue(audit({"src/a.py": "# ratio 0.75\nRATIO = 0.75\n"}).ok)


class Counting(unittest.TestCase):
    def test_only_numeric_comments_are_counted_as_examined(self):
        files = {
            "src/a.py": "# no number here\nx = 1\n# limit 5\nLIMIT = 5\n",
        }
        self.assertEqual(audit(files).comments_examined, 1)


class AssertCommentsCurrent(unittest.TestCase):
    def test_raises_quoting_the_comment(self):
        with self.assertRaises(ValueError) as caught:
            assert_comments_current({"src/a.py": "# 30 days\nRETENTION = 90\n"})
        message = str(caught.exception)
        self.assertIn("30 days", message)
        self.assertIn("src/a.py:1", message)

    def test_current_comments_do_not_raise(self):
        assert_comments_current({"src/a.py": "# 90 days\nRETENTION = 90\n"})


if __name__ == "__main__":
    unittest.main()
