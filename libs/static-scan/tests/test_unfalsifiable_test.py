import unittest

import _libpath  # noqa: F401
from ground_rules.errors import EmptyInput, InputError
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS, UNREADABLE
from static_scan.unfalsifiable_test import (
    DISCARDED_COMPARISON,
    NO_ASSERTION,
    NO_TESTS,
    SWALLOWED_EXCEPTION,
    UNPARSEABLE,
    Unfalsifiable,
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
        with self.assertRaises(Unfalsifiable) as caught:
            assert_falsifiable({"tests/t.py": "def test_gutted():\n    run()\n"})
        message = str(caught.exception)
        self.assertIn("test_gutted", message)
        self.assertIn("tests/t.py:1", message)

    def test_a_sound_suite_does_not_raise(self):
        assert_falsifiable(GOOD)


def audit_body(body, **kwargs):
    source = "def test_x():\n" + "".join("    %s\n" % line for line in body.splitlines())
    return audit({"t.py": source}, **kwargs)


class MoreAssertionForms(unittest.TestCase):
    """b3 16: assertions the default list did not know were reported as no assertion."""

    def test_b3_16_each_added_assertion_counts(self):
        for call in ("self.assertIsInstance(x, int)", "self.assertRegex(x, 'a')", "self.assertLessEqual(1, 2)",
                     "self.assertGreaterEqual(2, 1)", "self.assertSequenceEqual([1], [1])",
                     "self.assertNotIsInstance(x, str)", "self.assertNotRegex(x, 'b')",
                     "self.assertTupleEqual((1,), (1,))", "self.assertMultiLineEqual('a', 'a')"):
            with self.subTest(call=call):
                self.assertEqual(audit_body(call).of_kind(NO_ASSERTION), ())

    def test_b3_16_pytest_raises_counts_as_an_assertion(self):
        report = audit_body("with pytest.raises(ValueError):\n    run()")
        self.assertEqual(report.findings, ())
        self.assertEqual(audit_body("pytest.raises(ValueError, run)").findings, ())

    def test_b3_16_an_async_with_raises_counts_as_an_assertion(self):
        source = "async def test_x():\n    async with pytest.raises(ValueError):\n        await run()\n"
        self.assertEqual(audit({"t.py": source}).findings, ())

    def test_b3_16_pytest_warns_and_fail_count(self):
        self.assertEqual(audit_body("with pytest.warns(UserWarning):\n    run()").findings, ())
        self.assertEqual(audit_body("pytest.fail('no')").findings, ())

    def test_b3_16_a_call_that_is_not_an_assertion_still_is_not_one(self):
        self.assertEqual([f.kind for f in audit_body("assert_that(x)").findings], [NO_ASSERTION])

    def test_b3_16_a_custom_set_of_names_replaces_the_default(self):
        self.assertEqual(audit_body("check_it(x)", assertion_names=("check_it",)).findings, ())
        self.assertEqual([f.kind for f in audit_body("self.assertEqual(1, 1)", assertion_names=("check_it",)).findings],
                         [NO_ASSERTION])

    def test_b3_16_assertion_names_given_as_a_lone_string_are_refused(self):
        with self.assertRaises(InputError):
            audit_body("self.assertEqual(1, 1)", assertion_names="assertEqual")
        with self.assertRaises(EmptyInput):
            audit_body("self.assertEqual(1, 1)", assertion_names=())


class SyntaxErrorsAreFindings(unittest.TestCase):
    def test_b3_16_a_file_that_does_not_parse_is_a_finding_not_a_skip(self):
        report = audit({**GOOD, "tests/test_bad.py": "def test_x(:\n    pass\n"})
        self.assertEqual([f.kind for f in report.findings], [UNPARSEABLE])
        self.assertEqual(report.findings[0].path, "tests/test_bad.py")
        self.assertEqual(report.verdict, UNREADABLE)
        self.assertEqual(report.tests_examined, 1)

    def test_b3_16_nothing_parsed_and_no_test_is_unreadable_not_inconclusive(self):
        report = audit({"tests/test_bad.py": "def ("})
        self.assertEqual({f.kind for f in report.findings}, {UNPARSEABLE, NO_TESTS})
        self.assertEqual(report.verdict, UNREADABLE)

    def test_b3_16_a_falsifiability_assertion_raises_for_an_unparseable_file(self):
        with self.assertRaises(Unfalsifiable) as caught:
            assert_falsifiable({**GOOD, "tests/test_bad.py": "def ("})
        self.assertEqual(caught.exception.verdict, UNREADABLE)

    def test_b3_16_a_failing_body_outranks_an_unparseable_file(self):
        report = audit({"a.py": "def test_x():\n    run()\n", "b.py": "def ("})
        self.assertEqual(report.verdict, FAIL)

    def test_a_clean_collection_passes(self):
        report = audit(GOOD)
        self.assertEqual((report.verdict, report.ok), (PASS, True))

    def test_no_files_is_inconclusive(self):
        self.assertEqual(audit({}).verdict, INCONCLUSIVE)
        with self.assertRaises(Unfalsifiable):
            assert_falsifiable({})

    def test_a_source_that_is_not_text_is_refused(self):
        with self.assertRaises(InputError):
            audit({"a.py": None})


if __name__ == "__main__":
    unittest.main()
