import unittest

from unfalsifiable_test import (
    DISCARDED_COMPARISON,
    NO_ASSERTION,
    NO_TESTS,
    SWALLOWED_EXCEPTION,
    assert_falsifiable,
    audit,
)

GOOD = {
    "tests/test_a.py": (
        "import unittest\n"
        "class T(unittest.TestCase):\n"
        "    def test_one(self):\n"
        "        self.assertEqual(1, 1)\n"
    )
}


def kinds(report):
    return [f.kind for f in report.findings]


class NoAssertion(unittest.TestCase):
    def test_a_body_that_asserts_nothing_is_a_finding(self):
        files = {
            "tests/t.py": "def test_gutted():\n    build_the_thing()\n",
        }
        report = audit(files)
        self.assertIn(NO_ASSERTION, kinds(report))
        self.assertEqual(report.findings[0].test_name, "test_gutted")
        self.assertIn("slot where a missing test would be noticed", report.findings[0].detail)

    def test_a_bare_assert_statement_counts(self):
        files = {"tests/t.py": "def test_x():\n    assert compute() == 2\n"}
        self.assertTrue(audit(files).ok)

    def test_a_unittest_assertion_method_counts(self):
        self.assertTrue(audit(GOOD).ok)

    def test_a_context_manager_assertion_counts(self):
        files = {
            "tests/t.py": (
                "def test_x(self):\n"
                "    with self.assertRaises(ValueError):\n"
                "        boom()\n"
            )
        }
        self.assertTrue(audit(files).ok)

    def test_a_non_test_function_is_not_examined(self):
        files = {"tests/t.py": "def helper():\n    pass\n\ndef test_x():\n    assert True\n"}
        report = audit(files)
        self.assertTrue(report.ok)
        self.assertEqual(report.tests_examined, 1)

    def test_the_assertion_vocabulary_can_be_replaced(self):
        files = {"tests/t.py": "def test_x():\n    expect(1).to_equal(1)\n"}
        self.assertTrue(audit(files, assertion_names=("to_equal",)).ok)


class SwallowedExceptions(unittest.TestCase):
    def test_a_handler_that_discards_is_a_finding(self):
        files = {
            "tests/t.py": (
                "def test_x():\n"
                "    try:\n"
                "        assert compute() == 2\n"
                "    except Exception:\n"
                "        pass\n"
            )
        }
        report = audit(files)
        self.assertIn(SWALLOWED_EXCEPTION, kinds(report))
        self.assertIn("assertion failure this test exists to produce", report.findings[0].detail)

    def test_a_handler_that_reraises_is_not_a_finding(self):
        files = {
            "tests/t.py": (
                "def test_x():\n"
                "    try:\n"
                "        assert compute() == 2\n"
                "    except Exception:\n"
                "        raise\n"
            )
        }
        self.assertEqual(audit(files).of_kind(SWALLOWED_EXCEPTION), ())

    def test_a_handler_that_asserts_inside_itself_is_not_a_finding(self):
        files = {
            "tests/t.py": (
                "def test_x(self):\n"
                "    try:\n"
                "        boom()\n"
                "    except ValueError as exc:\n"
                "        self.assertIn('bad', str(exc))\n"
            )
        }
        self.assertTrue(audit(files).ok)


class DiscardedComparisons(unittest.TestCase):
    def test_a_comparison_on_its_own_line_is_a_finding(self):
        files = {"tests/t.py": "def test_x():\n    assert True\n    compute() == 2\n"}
        report = audit(files)
        self.assertIn(DISCARDED_COMPARISON, kinds(report))
        self.assertIn("reads as an assertion", report.findings[0].detail)

    def test_a_comparison_inside_an_assert_is_not_discarded(self):
        files = {"tests/t.py": "def test_x():\n    assert compute() == 2\n"}
        self.assertTrue(audit(files).ok)


class AnEmptyCollectionIsNotAPass(unittest.TestCase):
    def test_no_tests_at_all_is_its_own_finding(self):
        # The defining property one level up: a pass over an empty collection is
        # the same blindness as a test with no assertion.
        report = audit({"src/app.py": "def helper():\n    pass\n"})
        self.assertEqual(kinds(report), [NO_TESTS])
        self.assertIn("is not a pass", report.findings[0].detail)

    def test_an_empty_file_set_reports_no_tests(self):
        self.assertEqual(kinds(audit({})), [NO_TESTS])


class Counting(unittest.TestCase):
    def test_the_report_carries_its_own_denominator(self):
        files = {
            "tests/a.py": "def test_one():\n    assert True\n\ndef test_two():\n    pass\n"
        }
        report = audit(files)
        self.assertEqual(report.tests_examined, 2)
        self.assertEqual(report.files_examined, 1)

    def test_unparseable_source_is_not_counted_as_examined(self):
        report = audit(dict(GOOD, **{"tests/bad.py": "def test_x(:\n"}))
        self.assertEqual(report.files_examined, 1)


class AssertFalsifiable(unittest.TestCase):
    def test_raises_naming_the_test_and_the_line(self):
        with self.assertRaises(ValueError) as caught:
            assert_falsifiable({"tests/t.py": "def test_gutted():\n    run()\n"})
        message = str(caught.exception)
        self.assertIn("test_gutted", message)
        self.assertIn("tests/t.py:1", message)

    def test_a_sound_suite_does_not_raise(self):
        assert_falsifiable(GOOD)


if __name__ == "__main__":
    unittest.main()
