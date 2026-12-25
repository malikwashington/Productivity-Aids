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

    ``files`` maps a path to Python source.  A Report carries findings with path,
    line and the name of the test, and counts the tests it examined so the result
    carries its own denominator.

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
from typing import Mapping, NamedTuple, Sequence, Set, Tuple

NO_ASSERTION = "no-assertion"
SWALLOWED_EXCEPTION = "swallowed-exception"
DISCARDED_COMPARISON = "discarded-comparison"
NO_TESTS = "no-tests"

DEFAULT_ASSERTION_NAMES: Tuple[str, ...] = (
    "assertEqual",
    "assertNotEqual",
    "assertTrue",
    "assertFalse",
    "assertIs",
    "assertIsNot",
    "assertIsNone",
    "assertIsNotNone",
    "assertIn",
    "assertNotIn",
    "assertRaises",
    "assertRaisesRegex",
    "assertAlmostEqual",
    "assertGreater",
    "assertLess",
    "assertCountEqual",
    "assertSetEqual",
    "assertDictEqual",
    "assertListEqual",
    "assertWarns",
    "assertLogs",
    "fail",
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
    def ok(self) -> bool:
        return not self.findings

    def of_kind(self, kind: str) -> Tuple[Finding, ...]:
        return tuple(f for f in self.findings if f.kind == kind)


def _is_test(node: ast.AST) -> bool:
    return isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith(
        TEST_PREFIX
    )


def _called_names(node: ast.AST) -> Set[str]:
    names = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            func = child.func
            if isinstance(func, ast.Attribute):
                names.add(func.attr)
            elif isinstance(func, ast.Name):
                names.add(func.id)
        elif isinstance(child, ast.With):
            for item in child.items:
                expression = item.context_expr
                if isinstance(expression, ast.Call):
                    func = expression.func
                    if isinstance(func, ast.Attribute):
                        names.add(func.attr)
                    elif isinstance(func, ast.Name):
                        names.add(func.id)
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
    findings = []
    tests = 0
    parsed = 0

    for path in sorted(files):
        source = files[path] or ""
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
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
                if isinstance(child, ast.ExceptHandler) and _handler_swallows(
                    child, assertion_names
                ):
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
            if _called_names(node) & set(assertion_names):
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
                "no tests were found in %d file(s); a pass over an empty collection "
                "is not a pass" % parsed,
            )
        )

    return Report(tuple(findings), tests, parsed)


def assert_falsifiable(
    files: Mapping[str, str],
    *,
    assertion_names: Sequence[str] = DEFAULT_ASSERTION_NAMES,
) -> Report:
    """Raise when any test cannot fail."""
    report = audit(files, assertion_names=assertion_names)
    if report.findings:
        lines = "\n".join(
            "  %s:%d [%s] %s: %s" % (f.path, f.line_number, f.kind, f.test_name, f.detail)
            for f in report.findings
        )
        raise ValueError(
            "%d finding(s) across %d test(s):\n%s"
            % (len(report.findings), report.tests_examined, lines)
        )
    return report
