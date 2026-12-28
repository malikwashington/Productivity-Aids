"""Find tests that cannot fail: no assertion, or an exception swallowed.

Capability
    Statically scan test sources for bodies that assert nothing and for handlers
    that swallow the exception a failure would have raised, so a test that cannot
    fail is visible as a finding rather than as a pass.

Design problem
    A test that cannot fail is worse than a missing test, because it occupies the
    slot where the missing test would be noticed.  Three shapes produce one:

      * a body with no assertion at all.  It calls the thing, nothing raises, the
        runner records a pass.  This happens most often to a test that was
        gutted during a refactor and left behind.
      * a bare ``except`` around the whole body.  Every failure, including the
        assertion failure the test exists to produce, is caught and discarded.
      * a comparison whose result is thrown away -- ``result == expected`` on a
        line by itself.  It reads as an assertion to a reviewer skimming the
        file and does nothing at all.

    The same blindness appears one level up: a suite that validates its targets
    but not whether the target list is empty will print a pass over nothing.  So
    an empty collection of tests is itself reported rather than being clean.

Shape
    audit(files, *, assertion_names=...) -> Report
    assert_falsifiable(files, *, assertion_names=...) -> Report

    ``files`` maps a path to Python source.  A Report carries findings with path,
    line and the name of the test, and counts the tests it examined so the result
    carries its own denominator.  A file that does not parse is an `unparseable`
    finding, never a skip (b3 16), and a call counts as an assertion when its name
    is in ``assertion_names``: the unittest family including ``assertIsInstance``,
    ``assertRegex``, the ordering and sequence forms, and pytest's ``raises``,
    ``warns`` and ``fail``.  The verdict is FAIL for a body that cannot fail,
    UNREADABLE for an unparseable file, INCONCLUSIVE for no tests at all.

Deliberately not
    Does not run anything.  Does not judge whether an assertion is a *good* one --
    that is review, and a check that tries it produces noise.  Does not flag an
    ``except`` that re-raises, or one that asserts inside the handler, because
    both are legitimate.  Does not read the filesystem.

Evidence
    Failure class 1 (silent success).  Observed where a comparison tool validated
    its targets and printed a pass over an empty compare list, and where a gutted
    test kept its name and its green result for a year.
"""

from __future__ import annotations

import ast
from typing import Mapping, NamedTuple, Optional, Sequence, Set, Tuple

from ground_rules.errors import Unsatisfied
from ground_rules.require import require_names
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS, UNREADABLE, worst

from ._inputs import require_sources
from ._parse import Unparseable, parse_python

__all__ = ["NO_ASSERTION", "SWALLOWED_EXCEPTION", "DISCARDED_COMPARISON", "NO_TESTS", "UNPARSEABLE",
           "DEFAULT_ASSERTION_NAMES", "TEST_PREFIX", "VERDICT_OF", "Finding", "Report", "Unfalsifiable",
           "audit", "assert_falsifiable"]

NO_ASSERTION = "no-assertion"
SWALLOWED_EXCEPTION = "swallowed-exception"
DISCARDED_COMPARISON = "discarded-comparison"
NO_TESTS = "no-tests"
UNPARSEABLE = "unparseable"

STATES = (NO_ASSERTION, SWALLOWED_EXCEPTION, DISCARDED_COMPARISON, NO_TESTS, UNPARSEABLE)
VERDICT_OF = {
    NO_ASSERTION: FAIL,
    SWALLOWED_EXCEPTION: FAIL,
    DISCARDED_COMPARISON: FAIL,
    NO_TESTS: INCONCLUSIVE,
    UNPARSEABLE: UNREADABLE,
}

DEFAULT_ASSERTION_NAMES: Tuple[str, ...] = (
    "assertEqual",
    "assertNotEqual",
    "assertTrue",
    "assertFalse",
    "assertIs",
    "assertIsNot",
    "assertIsNone",
    "assertIsNotNone",
    "assertIsInstance",
    "assertNotIsInstance",
    "assertIn",
    "assertNotIn",
    "assertRaises",
    "assertRaisesRegex",
    "assertAlmostEqual",
    "assertNotAlmostEqual",
    "assertGreater",
    "assertGreaterEqual",
    "assertLess",
    "assertLessEqual",
    "assertRegex",
    "assertNotRegex",
    "assertCountEqual",
    "assertSequenceEqual",
    "assertListEqual",
    "assertTupleEqual",
    "assertSetEqual",
    "assertDictEqual",
    "assertMultiLineEqual",
    "assertWarns",
    "assertWarnsRegex",
    "assertLogs",
    "assertNoLogs",
    "fail",
    "raises",
    "warns",
)

TEST_PREFIX = "test"


class Finding(NamedTuple):
    kind: str
    path: str
    line_number: int
    test_name: str
    detail: str


class Report(NamedTuple):
    findings: Tuple[Finding, ...]
    tests_examined: int
    files_examined: int

    @property
    def verdict(self) -> str:
        return worst([PASS] + [VERDICT_OF[f.kind] for f in self.findings]) if self.tests_examined else \
            worst([INCONCLUSIVE] + [VERDICT_OF[f.kind] for f in self.findings])

    @property
    def ok(self) -> bool:
        return self.verdict == PASS

    def of_kind(self, kind: str) -> Tuple[Finding, ...]:
        return tuple(f for f in self.findings if f.kind == kind)


class Unfalsifiable(Unsatisfied):
    """A test cannot fail, a file was unreadable, or no test was found. `.result` is the Report."""


def _is_test(node: ast.AST) -> bool:
    return isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith(
        TEST_PREFIX
    )


def _call_name(call: ast.AST) -> Optional[str]:
    if isinstance(call, ast.Call):
        func = call.func
        if isinstance(func, ast.Attribute):
            return func.attr
        if isinstance(func, ast.Name):
            return func.id
    return None


def _called_names(node: ast.AST) -> Set[str]:
    names = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            names.add(_call_name(child))
        elif isinstance(child, (ast.With, ast.AsyncWith)):
            for item in child.items:
                names.add(_call_name(item.context_expr))
    names.discard(None)
    return names


def _has_assert_statement(node: ast.AST) -> bool:
    return any(isinstance(child, ast.Assert) for child in ast.walk(node))


def _handler_swallows(handler: ast.ExceptHandler, assertion_names: Sequence[str]) -> bool:
    """True when a handler discards what it caught.

    A handler that re-raises, or that asserts inside itself, is doing its job and
    is not reported.
    """
    for child in ast.walk(handler):
        if isinstance(child, ast.Raise):
            return False
        if isinstance(child, ast.Assert):
            return False
    if _called_names(handler) & set(assertion_names):
        return False
    return True


def _discarded_comparisons(node: ast.AST) -> Sequence[ast.Expr]:
    found = []
    for child in ast.walk(node):
        if isinstance(child, ast.Expr) and isinstance(child.value, ast.Compare):
            found.append(child)
    return found


def audit(
    files: Mapping[str, str],
    *,
    assertion_names: Sequence[str] = DEFAULT_ASSERTION_NAMES,
) -> Report:
    """Scan test sources for bodies that cannot fail."""
    sources = require_sources(files)
    names = frozenset(require_names(assertion_names, what="assertion_names"))
    findings = []
    tests = 0
    parsed = 0

    for path in sorted(sources):
        try:
            tree = parse_python(sources[path], filename=path)
        except Unparseable as exc:
            findings.append(Finding(UNPARSEABLE, path, 0, "", "the file does not parse (%s); nothing in it was checked" % exc.detail))
            continue
        parsed += 1

        for node in ast.walk(tree):
            if not _is_test(node):
                continue
            tests += 1

            for statement in _discarded_comparisons(node):
                findings.append(
                    Finding(
                        DISCARDED_COMPARISON,
                        path,
                        statement.lineno,
                        node.name,
                        "a comparison's result is discarded; it reads as an assertion "
                        "and does nothing",
                    )
                )

            for child in ast.walk(node):
                if isinstance(child, ast.ExceptHandler) and _handler_swallows(child, names):
                    findings.append(
                        Finding(
                            SWALLOWED_EXCEPTION,
                            path,
                            child.lineno,
                            node.name,
                            "the handler discards what it caught, including the "
                            "assertion failure this test exists to produce",
                        )
                    )

            if _has_assert_statement(node):
                continue
            if _called_names(node) & names:
                continue
            findings.append(
                Finding(
                    NO_ASSERTION,
                    path,
                    node.lineno,
                    node.name,
                    "the body asserts nothing; it occupies the slot where a missing "
                    "test would be noticed",
                )
            )

    if tests == 0:
        findings.append(
            Finding(
                NO_TESTS,
                "<collection>",
                0,
                "",
                "no tests were found in %d parsed file(s); a pass over an empty collection "
                "is not a pass" % parsed,
            )
        )

    return Report(tuple(findings), tests, parsed)


def assert_falsifiable(
    files: Mapping[str, str],
    *,
    assertion_names: Sequence[str] = DEFAULT_ASSERTION_NAMES,
) -> Report:
    """Raise `Unfalsifiable` when any test cannot fail, a file did not parse, or no test was found."""
    report = audit(files, assertion_names=assertion_names)
    if not report.ok:
        lines = "\n".join(
            "  %s:%d [%s] %s: %s" % (f.path, f.line_number, f.kind, f.test_name, f.detail)
            for f in report.findings
        )
        raise Unfalsifiable(
            "%d finding(s) across %d test(s):\n%s"
            % (len(report.findings), report.tests_examined, lines),
            verdict=report.verdict, result=report)
    return report
