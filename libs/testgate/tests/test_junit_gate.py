import unittest

import _libpath  # noqa: F401
import tempfile
from pathlib import Path

from ground_rules.errors import InputError, LoneString, NonFinite, Unsatisfied
from ground_rules.verdict import FAIL as V_FAIL
from ground_rules.verdict import INCONCLUSIVE, UNREADABLE
from testgate.junit import (
    Contradictory,
    CONTRADICTORY,
    FAIL,
    NOTHING_RAN,
    OVER_SKIP_BUDGET,
    PASS,
    audit,
    counts_of,
    read_reports,
    require_pass,
)
from testgate.report_gate import Counts, Gate


def suite(tests, failures=0, errors=0, skipped=0, name="s", declare=True):
    """A suite of `tests` cases: the failing, erroring and skipped ones first, the rest passing."""
    cases = []
    for index in range(tests):
        child = ("<failure/>" if index < failures else
                 "<error/>" if index < failures + errors else
                 "<skipped/>" if index < failures + errors + skipped else "")
        cases.append('<testcase name="c%d">%s</testcase>' % (index, child))
    attributes = (' tests="%d" failures="%d" errors="%d" skipped="%d"' % (tests, failures, errors, skipped)
                  if declare else "")
    return '<testsuite name="%s"%s>%s</testsuite>' % (name, attributes, "".join(cases))


class SkippedIsNeverFoldedIntoPassed(unittest.TestCase):
    def test_a_fully_skipped_run_is_not_a_pass(self):
        # The defining property: "50 tests, 0 failed" is the most misleading
        # summary a report can carry, because the test count is honest.
        result = audit({"a.xml": suite(50, skipped=50)})
        self.assertEqual(result.status, NOTHING_RAN)
        self.assertEqual(result.tests, 50)
        self.assertEqual(result.executed, 0)
        self.assertEqual(result.skipped, 50)

    def test_the_counts_are_reported_separately(self):
        result = audit({"a.xml": suite(10, failures=1, skipped=2)})
        self.assertEqual(
            (result.tests, result.failures, result.skipped, result.executed), (10, 1, 2, 8)
        )

    def test_the_skip_ratio_over_an_empty_report_is_none_not_zero(self):
        self.assertIsNone(audit({"a.xml": suite(0)}).skip_ratio)


class NothingRan(unittest.TestCase):
    def test_an_empty_report_set_does_not_pass(self):
        self.assertEqual(audit({}).status, NOTHING_RAN)

    def test_a_report_with_no_cases_does_not_pass(self):
        self.assertEqual(audit({"a.xml": suite(0)}).status, NOTHING_RAN)

    def test_the_minimum_is_configurable(self):
        self.assertEqual(audit({"a.xml": suite(3)}, gate=Gate(minimum=5)).status, NOTHING_RAN)
        self.assertEqual(audit({"a.xml": suite(5)}, gate=Gate(minimum=5)).status, PASS)

    def test_a_minimum_below_one_is_refused(self):
        with self.assertRaises(InputError) as caught:
            Gate(minimum=0)
        self.assertIn("accepts a suite that no longer exists", str(caught.exception))


class SkipBudget(unittest.TestCase):
    def test_any_skip_fails_the_default_budget(self):
        result = audit({"a.xml": suite(10, skipped=1)})
        self.assertEqual(result.status, OVER_SKIP_BUDGET)
        self.assertIn("10.0%", result.reason)

    def test_a_declared_budget_admits_skips_up_to_it(self):
        self.assertEqual(audit({"a.xml": suite(10, skipped=1)}, gate=Gate(allow_skip_ratio=0.1)).status, PASS)

    def test_the_budget_is_exceeded_above_it_not_at_it(self):
        self.assertEqual(
            audit({"a.xml": suite(10, skipped=2)}, gate=Gate(allow_skip_ratio=0.1)).status,
            OVER_SKIP_BUDGET,
        )

    def test_a_budget_outside_zero_to_one_is_refused(self):
        with self.assertRaises(InputError):
            Gate(allow_skip_ratio=1.5)


class UnparseableEvidence(unittest.TestCase):
    def test_a_malformed_report_raises_rather_than_counting_as_zero(self):
        with self.assertRaises(InputError) as caught:
            audit({"a.xml": "<testsuite tests='1'"})
        self.assertIn("not clean evidence", str(caught.exception))

    def test_a_non_numeric_total_raises(self):
        with self.assertRaises(InputError) as caught:
            audit({"a.xml": '<testsuite tests="many"/>'})
        self.assertIn("not a number", str(caught.exception))

    def test_a_missing_attribute_counts_as_zero_rather_than_raising(self):
        # The cases are counted, so a suite that declares nothing is read from what it holds.
        result = audit({"a.xml": suite(4, declare=False)})
        self.assertEqual((result.tests, result.failures, result.skipped), (4, 0, 0))


class ReportStructures(unittest.TestCase):
    def test_a_testsuites_wrapper_is_totalled(self):
        document = "<testsuites>%s%s</testsuites>" % (suite(3), suite(4, failures=1))
        result = audit({"a.xml": document})
        self.assertEqual((result.tests, result.failures), (7, 1))

    def test_several_files_are_totalled(self):
        result = audit({"a.xml": suite(3), "b.xml": suite(4)})
        self.assertEqual((result.files, result.tests), (2, 7))

    def test_contradictory_totals_are_their_own_status(self):
        report = suite(5).replace('tests="5" failures="0" errors="0" skipped="0"',
                                  'tests="5" failures="0" errors="0" skipped="9"')
        result = audit({"a.xml": report})
        self.assertEqual(result.status, CONTRADICTORY)
        self.assertIn("do not reconcile", result.reason)

    def test_more_failures_than_tests_is_contradictory(self):
        report = suite(2).replace('failures="0"', 'failures="5"')
        self.assertEqual(audit({"a.xml": report}).status, CONTRADICTORY)


class RealOutcomes(unittest.TestCase):
    def test_a_clean_run_passes(self):
        result = audit({"a.xml": suite(12)})
        self.assertTrue(result.ok)
        self.assertIn("12 case(s) executed and passed", result.reason)

    def test_a_failing_run_fails(self):
        result = audit({"a.xml": suite(12, failures=2)})
        self.assertEqual(result.status, FAIL)

    def test_an_errored_run_fails(self):
        self.assertEqual(audit({"a.xml": suite(12, errors=1)}).status, FAIL)

    def test_the_description_carries_every_count(self):
        line = audit({"a.xml": suite(12, failures=2)}).describe()
        for fragment in ("12 test(s)", "12 executed", "0 skipped", "2 failed"):
            self.assertIn(fragment, line)


class RequirePass(unittest.TestCase):
    def test_raises_on_a_skipped_out_run(self):
        with self.assertRaises(Unsatisfied) as caught:
            require_pass({"a.xml": suite(50, skipped=50)})
        self.assertIn("nothing-ran", str(caught.exception))

    def test_returns_the_result_on_a_real_pass(self):
        self.assertTrue(require_pass({"a.xml": suite(4)}).ok)


def cases(*children):
    """Cases with no suite attributes at all: one per child list, '' for a passing case."""
    return "".join('<testcase name="c%d">%s</testcase>' % (i, c) for i, c in enumerate(children))


class DefectsFixed(unittest.TestCase):
    def test_b2_D6a_nested_suites_are_counted_once(self):
        # The parent declares the total of its two children; summing every suite's attribute gave 12.
        document = (
            '<testsuites><testsuite name="p" tests="6" failures="1" errors="0" skipped="0">'
            '<testsuite name="c1" tests="3" failures="1" errors="0" skipped="0">%s</testsuite>'
            '<testsuite name="c2" tests="3" failures="0" errors="0" skipped="0">%s</testsuite>'
            "</testsuite></testsuites>" % (cases("<failure/>", "", ""), cases("", "", ""))
        )
        result = audit({"a.xml": document})
        self.assertEqual((result.tests, result.failures), (6, 1))
        self.assertEqual(result.status, FAIL)

    def test_b2_D6a_nested_suites_with_no_suite_attributes_are_counted_once(self):
        # Pins the same count without a single declared total to lean on.
        document = (
            '<testsuites><testsuite name="p"><testsuite name="c1">%s</testsuite>'
            '<testsuite name="c2">%s</testsuite></testsuite></testsuites>' % (cases("", ""), cases("", "<skipped/>"))
        )
        counts = counts_of({"a.xml": document})
        self.assertEqual(counts, Counts(passed=3, failed=0, errors=0, skipped=1, collected=4))

    def test_b2_D6b_a_skipped_child_counts_as_a_skip(self):
        # No `skipped` attribute: the old reader saw zero skips and called the run clean.
        document = '<testsuite name="s">%s</testsuite>' % cases("", "<skipped/>", "<skipped message='x'/>")
        result = audit({"a.xml": document}, gate=Gate(allow_skip_ratio=1.0))
        self.assertEqual((result.tests, result.skipped, result.executed), (3, 2, 1))
        self.assertEqual(audit({"a.xml": document}).status, OVER_SKIP_BUDGET)

    def test_b2_D6b_a_fully_skipped_report_with_no_attributes_ran_nothing(self):
        document = '<testsuite name="s">%s</testsuite>' % cases("<skipped/>", "<skipped/>")
        self.assertEqual(audit({"a.xml": document}).status, NOTHING_RAN)

    def test_b2_D6b_an_error_outranks_a_failure_which_outranks_a_skip(self):
        document = '<testsuite>%s</testsuite>' % cases("<skipped/><failure/>", "<failure/><error/>", "<skipped/>")
        self.assertEqual(counts_of({"a.xml": document}), Counts(0, 1, 1, 1, 3))

    def test_b2_D6c_an_infinite_total_is_not_finite_rather_than_an_overflow(self):
        for raw in ("inf", "-Infinity", "nan", "1e999"):
            with self.subTest(raw=raw):
                with self.assertRaises(NonFinite):
                    audit({"a.xml": '<testsuite tests="%s">%s</testsuite>' % (raw, cases(""))})

    def test_b2_D6_a_declared_total_the_cases_do_not_show_is_contradictory(self):
        # Three declared failures and none shown must not read as a clean run.
        document = '<testsuite name="s" tests="2" failures="3">%s</testsuite>' % cases("", "")
        result = audit({"a.xml": document})
        self.assertEqual(result.status, CONTRADICTORY)
        self.assertEqual(result.verdict, UNREADABLE)
        self.assertIn("failures=3", result.reason)

    def test_b2_D28_bad_input_is_an_input_error_and_nothing_else(self):
        for bad in (["a.xml"], "a.xml", None, {"a.xml": b"<testsuite/>"}, {"a.xml": None}, {"a.xml": 7}):
            with self.subTest(bad=bad):
                with self.assertRaises(InputError):
                    audit(bad)
        for raw in ("-1", "2.5", "1_0", "0x10"):
            with self.subTest(raw=raw):
                with self.assertRaises(InputError):
                    audit({"a.xml": '<testsuite tests="%s"/>' % raw})

    def test_b2_D28_every_refusal_is_a_value_error_so_a_cli_exits_2(self):
        self.assertTrue(issubclass(NonFinite, ValueError))
        with self.assertRaises(ValueError):
            audit({"a.xml": "not xml"})

    def test_S1_a_doctype_or_entity_is_refused_unparsed(self):
        bomb = ('<?xml version="1.0"?><!DOCTYPE t [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;">]>'
                "<testsuite><testcase name='&b;'/></testsuite>")
        with self.assertRaises(InputError) as caught:
            audit({"a.xml": bomb})
        self.assertIn("DOCTYPE or an ENTITY", str(caught.exception))
        with self.assertRaises(InputError):
            counts_of({"a.xml": "<!entity x 'y'><testsuite/>"})

    def test_a_lone_string_of_reports_is_not_a_mapping(self):
        with self.assertRaises(InputError):
            audit("<testsuite/>")
        self.assertTrue(issubclass(LoneString, InputError))


class TheParserFeedsTheGate(unittest.TestCase):
    def test_counts_of_gives_collected_and_the_split_a_summary_needs(self):
        document = "<testsuites>%s%s</testsuites>" % (suite(5, failures=1, skipped=1), suite(2, errors=1))
        counts = counts_of({"a.xml": document})
        self.assertEqual(counts, Counts(passed=4, failed=1, errors=1, skipped=1, collected=7))
        self.assertEqual("%d tests, %d failed" % (counts.collected, counts.failed + counts.errors), "7 tests, 2 failed")

    def test_counts_of_nothing_is_all_zeros_for_the_gate_to_judge(self):
        self.assertEqual(counts_of({}), Counts(0, 0, 0, 0, 0))
        self.assertEqual(audit({}).verdict, INCONCLUSIVE)

    def test_the_gate_decides_what_the_result_says(self):
        result = audit({"a.xml": suite(10, skipped=3)}, gate=Gate(allow_skipped=3))
        self.assertEqual((result.status, result.verdict), (PASS, "pass"))
        self.assertEqual(audit({"a.xml": suite(10, failures=1)}).verdict, V_FAIL)

    def test_a_gate_that_expects_declared_skips_reports_them_changed(self):
        result = audit({"a.xml": suite(10)}, gate=Gate(allow_skipped=2, require_declared_skips=True))
        self.assertEqual(result.verdict, V_FAIL)
        self.assertIn("declared", result.reason)

    def test_only_a_gate_is_a_gate(self):
        with self.assertRaises(InputError):
            audit({"a.xml": suite(1)}, gate={"minimum": 1})

    def test_require_pass_carries_the_verdict_and_the_result(self):
        with self.assertRaises(Unsatisfied) as caught:
            require_pass({})
        self.assertEqual(caught.exception.verdict, INCONCLUSIVE)
        self.assertEqual(caught.exception.result.status, NOTHING_RAN)


class ReadingReports(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.root = Path(self._dir.name)
        (self.root / "sub").mkdir()
        (self.root / "a.xml").write_text(suite(2), encoding="utf-8")
        (self.root / "sub" / "b.xml").write_text(suite(3), encoding="utf-8")
        (self.root / "c.txt").write_text("ignored", encoding="utf-8")

    def test_every_matching_report_under_the_root_is_read(self):
        found = read_reports(self.root)
        self.assertEqual(sorted(Path(p).name for p in found), ["a.xml", "b.xml"])
        self.assertEqual(counts_of(found).collected, 5)

    def test_the_pattern_and_the_reader_are_injectable(self):
        found = read_reports(self.root, pattern="*.txt", read_text=lambda path: "<testsuite/>")
        self.assertEqual(list(found.values()), ["<testsuite/>"])

    def test_a_root_that_is_not_a_folder_is_refused_not_read_as_no_reports(self):
        with self.assertRaises(InputError):
            read_reports(self.root / "missing")
        with self.assertRaises(InputError):
            read_reports(None)

    def test_an_unreadable_report_is_an_input_error(self):
        (self.root / "bad.xml").write_bytes(b"\xff\xfe\x00")
        with self.assertRaises(InputError):
            read_reports(self.root)


CLEAN_CHILD = '<testsuite name="c" tests="2"><testcase name="a"/><testcase name="b"/></testsuite>'


class EverySuiteIsReconciled(unittest.TestCase):
    """R77: a suite is checked against every case beneath it, nested suites included."""

    def test_r77_a_parent_suite_declaring_failures_its_children_do_not_show(self):
        document = '<testsuites><testsuite name="p" tests="2" failures="2">%s</testsuite></testsuites>' % CLEAN_CHILD
        self.assertEqual(audit({"a.xml": document}).status, CONTRADICTORY)

    def test_r77_the_same_shape_with_a_root_testsuite(self):
        document = '<testsuite name="p" tests="2" failures="2">%s</testsuite>' % CLEAN_CHILD
        self.assertEqual(audit({"a.xml": document}).status, CONTRADICTORY)

    def test_r77_declared_failures_on_the_root_testsuites(self):
        document = '<testsuites tests="2" failures="2">%s</testsuites>' % CLEAN_CHILD
        self.assertEqual(audit({"a.xml": document}).status, CONTRADICTORY)

    def test_r77_a_mixed_suite_is_reconciled_against_direct_and_nested_cases(self):
        document = ('<testsuite name="p" tests="3" failures="0"><testcase name="x"><failure/></testcase>%s</testsuite>'
                    % CLEAN_CHILD)
        result = audit({"a.xml": document})
        self.assertEqual(result.status, CONTRADICTORY)
        self.assertEqual(result.failures, 1)

    def test_r77_a_parent_that_adds_up_its_children_is_clean(self):
        document = '<testsuites><testsuite name="p" tests="2" failures="0">%s</testsuite></testsuites>' % CLEAN_CHILD
        self.assertEqual(audit({"a.xml": document}).status, PASS)


class DeclarationsAreRefusedByTheParser(unittest.TestCase):
    def test_r78_an_html_doctype_inside_cdata_system_out_is_just_text(self):
        document = ('<testsuite name="s" tests="1"><testcase name="a"><system-out><![CDATA[<!DOCTYPE html>'
                    '<!ENTITY x "y">]]></system-out></testcase></testsuite>')
        self.assertEqual(audit({"a.xml": document}).status, PASS)

    def test_r78_a_text_node_or_comment_that_says_doctype_is_not_a_declaration(self):
        document = '<testsuite><!-- <!DOCTYPE x> --><testcase name="a"/></testsuite>'
        self.assertEqual(counts_of({"a.xml": document}).collected, 1)

    def test_r78_a_real_doctype_or_entity_in_the_prolog_is_refused(self):
        for prolog in ('<!DOCTYPE testsuite>', '<!DOCTYPE t [<!ENTITY a "b">]>', '<!DOCTYPE t SYSTEM "x.dtd">'):
            with self.subTest(prolog=prolog):
                with self.assertRaises(InputError) as caught:
                    audit({"a.xml": '<?xml version="1.0"?>%s<testsuite><testcase name="a"/></testsuite>' % prolog})
                self.assertIn("DOCTYPE or an ENTITY", str(caught.exception))


class DeclaredTotalsPolicy(unittest.TestCase):
    CONTRADICTION = '<testsuite name="s" tests="3" failures="3" errors="1">%s</testsuite>' % cases("", "", "")

    def test_r79_counts_of_raises_on_a_contradiction_by_default(self):
        with self.assertRaises(Contradictory) as caught:
            counts_of({"a.xml": self.CONTRADICTION})
        self.assertIsInstance(caught.exception, InputError)
        self.assertIn("failures=3", str(caught.exception))

    def test_r79_worst_takes_the_larger_of_declared_and_counted_failures_and_errors(self):
        counts = counts_of({"a.xml": self.CONTRADICTION}, declared_totals="worst")
        self.assertEqual((counts.failed, counts.errors), (3, 1))
        result = audit({"a.xml": self.CONTRADICTION}, declared_totals="worst")
        self.assertEqual((result.status, result.failures, result.errors), (FAIL, 3, 1))

    def test_r79_worst_never_turns_a_declared_failure_into_a_pass(self):
        document = '<testsuites tests="2" failures="2">%s</testsuites>' % CLEAN_CHILD
        self.assertFalse(audit({"a.xml": document}, declared_totals="worst").ok)
        self.assertEqual(counts_of({"a.xml": document}, declared_totals="worst").failed, 2)

    def test_r79_worst_keeps_a_counted_failure_the_suite_did_not_declare(self):
        document = '<testsuite tests="2" failures="0">%s</testsuite>' % cases("<failure/>", "")
        self.assertEqual(counts_of({"a.xml": document}, declared_totals="worst").failed, 1)

    def test_r79_the_default_audit_counts_are_worst_of_too(self):
        result = audit({"a.xml": self.CONTRADICTION})
        self.assertEqual((result.status, result.failures), (CONTRADICTORY, 3))

    def test_r79_there_is_no_ignore_mode(self):
        with self.assertRaises(InputError):
            counts_of({"a.xml": self.CONTRADICTION}, declared_totals="ignore")
        with self.assertRaises(InputError):
            audit({}, declared_totals="ignore")


class RoundTwo(unittest.TestCase):
    GOTESTSUM = '<testsuites tests="2" failures="0" errors="2">%s</testsuites>' % CLEAN_CHILD

    def test_r80_a_testcase_nested_in_a_testcase_is_malformed(self):
        document = '<testsuite><testcase name="a"><testcase name="b"><failure/></testcase></testcase></testsuite>'
        for mode in ("reconcile", "worst"):
            with self.subTest(mode=mode):
                with self.assertRaises(InputError) as caught:
                    audit({"a.xml": document}, declared_totals=mode)
                self.assertIn("inside a testcase", str(caught.exception))

    def test_r81_root_errors_with_no_case_behind_them_are_contradictory_by_default(self):
        self.assertEqual(audit({"a.xml": self.GOTESTSUM}).status, CONTRADICTORY)
        self.assertEqual(audit({"a.xml": self.GOTESTSUM}, declared_totals="worst").status, FAIL)

    def test_r81_the_gotestsum_setting_leaves_only_root_errors_out(self):
        result = audit({"a.xml": self.GOTESTSUM}, ignore_root_errors=True)
        self.assertEqual((result.status, result.errors), (PASS, 0))
        self.assertEqual(counts_of({"a.xml": self.GOTESTSUM}, ignore_root_errors=True).collected, 2)

    def test_r81_root_failures_and_suite_totals_stay_caught_with_it_set(self):
        root_failures = '<testsuites tests="2" failures="2" errors="2">%s</testsuites>' % CLEAN_CHILD
        self.assertEqual(audit({"a.xml": root_failures}, ignore_root_errors=True).status, CONTRADICTORY)
        suite_errors = ('<testsuites errors="2"><testsuite name="c" tests="2" errors="1">%s</testsuite></testsuites>'
                        % cases("", ""))
        self.assertEqual(audit({"a.xml": suite_errors}, ignore_root_errors=True).status, CONTRADICTORY)
        with self.assertRaises(Contradictory):
            counts_of({"a.xml": root_failures}, ignore_root_errors=True)

    def test_r81_a_testsuite_root_is_not_a_gotestsum_root(self):
        document = '<testsuite name="s" tests="1" errors="1">%s</testsuite>' % cases("")
        self.assertEqual(audit({"a.xml": document}, ignore_root_errors=True).status, CONTRADICTORY)

    def test_r82_worst_counts_declared_tests_and_skips_beyond_the_cases_as_skipped(self):
        document = '<testsuite name="s" tests="10" skipped="8" failures="0">%s</testsuite>' % cases("", "")
        self.assertEqual(audit({"a.xml": document}).status, CONTRADICTORY)
        worst = audit({"a.xml": document}, declared_totals="worst")
        self.assertEqual((worst.tests, worst.skipped, worst.status), (10, 8, OVER_SKIP_BUDGET))
        bare = '<testsuite name="s" tests="5">%s</testsuite>' % cases("", "")
        self.assertEqual(counts_of({"a.xml": bare}, declared_totals="worst").skipped, 3)


if __name__ == "__main__":
    unittest.main()
