"""Gate a vendor runner's result on its own report, counting skips apart from passes.

Capability
    Read the XML reports a test runner emitted, total them, and return a verdict
    that refuses a report proving nothing -- no executed cases, a skip ratio over
    budget, or a report that will not parse.

Design problem
    An in-process runner can be made to prove something executed.  A vendor
    runner cannot be reached that way: the only thing crossing the boundary is a
    report file, so the verdict has to be computed from an artifact, and an
    artifact can prove nothing while looking fine.

    Three ways that happens, all of which read as success:

      * no cases ran at all.  A selector matched nothing, a project
        configuration was wrong, the runner started and found no suite.  Totals
        of zero, failures of zero.
      * every case was skipped.  Fifty tests, fifty skipped, zero failed -- and a
        reader that folds skipped into passed summarises that as "50 tests, 0
        failed".  This is the single most misleading summary a report can carry,
        because the number of tests is honest and the verdict is not.
      * the report did not parse.  A truncated or malformed file read as an
        absence of findings is evidence that was never evidence.

    A skip budget belongs here rather than in the caller, because the point is to
    make the ratio part of the verdict: a suite is allowed some skips, and the
    allowance is declared rather than discovered after the fact.

Shape
    audit(report_texts, *, min_executed=1, allow_skip_ratio=0.0) -> Result
    read_reports(root, *, read_text=None) -> {path: text}

    ``report_texts`` maps a label to XML text, so the audit is testable without a
    filesystem.  A Result carries files, tests, failures, errors, skipped and
    executed as separate integers -- skipped is never folded into anything.

Deliberately not
    Does not run tests.  Does not decide what the budget should be.  Does not
    write anything.  Does not treat an unparseable report as an empty one: it
    raises, because unparseable evidence is not clean evidence.  Does not accept
    a report whose own totals contradict each other.

Evidence
    Failure class 1 (silent success) and class 3 (evidence that does not describe
    what shipped).  Observed where a JUnit reader discarded the skipped count
    entirely, so a fully-skipped run summarised as a clean one.
"""

from __future__ import annotations

import xml.etree.ElementTree as ElementTree
from pathlib import Path
from typing import Callable, Mapping, NamedTuple, Optional

PASS = "pass"
FAIL = "fail"
NOTHING_RAN = "nothing-ran"
OVER_SKIP_BUDGET = "over-skip-budget"
CONTRADICTORY = "contradictory"


class Result(NamedTuple):
    status: str
    files: int
    tests: int
    failures: int
    errors: int
    skipped: int
    executed: int
    reason: str

    @property
    def ok(self) -> bool:
        return self.status == PASS

    @property
    def skip_ratio(self) -> Optional[float]:
        """Skipped over total, or None when nothing was reported at all.

        None rather than 0.0: a ratio over an empty population is not zero, and
        reporting it as zero is how an empty run passes a skip budget.
        """
        if self.tests <= 0:
            return None
        return self.skipped / self.tests

    def describe(self) -> str:
        return (
            "%s: %d file(s), %d test(s) -- %d executed, %d skipped, %d failed, "
            "%d errored. %s"
            % (
                self.status,
                self.files,
                self.tests,
                self.executed,
                self.skipped,
                self.failures,
                self.errors,
                self.reason,
            )
        )


def _int_attr(element, name: str) -> int:
    raw = element.get(name)
    if raw is None or raw == "":
        return 0
    try:
        return int(float(raw))
    except ValueError as exc:
        raise ValueError(
            "report attribute %s=%r is not a number; a report whose own totals "
            "cannot be read is not evidence" % (name, raw)
        ) from exc


def read_reports(
    root: Path,
    *,
    read_text: Optional[Callable[[Path], str]] = None,
    pattern: str = "*.xml",
) -> Mapping[str, str]:
    """Collect every report under one explicit root.

    The root is required.  A gate that guesses where the reports are will find
    somebody else's, or none, and report the second as a clean run.
    """
    reader = read_text or (lambda path: path.read_text(encoding="utf-8"))
    found = {}
    for path in sorted(Path(root).rglob(pattern)):
        if path.is_file():
            found[str(path)] = reader(path)
    return found


def audit(
    report_texts: Mapping[str, str],
    *,
    min_executed: int = 1,
    allow_skip_ratio: float = 0.0,
) -> Result:
    """Total the reports and return the verdict.

    Raises ``ValueError`` on a report that will not parse, rather than counting
    it as zero findings.
    """
    if min_executed < 1:
        raise ValueError(
            "min_executed must be at least 1; a gate that accepts zero executed "
            "cases is not a gate"
        )
    if not 0.0 <= allow_skip_ratio <= 1.0:
        raise ValueError("allow_skip_ratio must be between 0 and 1, got %r" % (allow_skip_ratio,))

    tests = failures = errors = skipped = 0

    for label in sorted(report_texts):
        try:
            root_element = ElementTree.fromstring(report_texts[label])
        except ElementTree.ParseError as exc:
            raise ValueError(
                "unparseable report %s: %s -- unparseable evidence is not clean evidence"
                % (label, exc)
            ) from exc

        if root_element.tag == "testsuite":
            suites = [root_element]
        else:
            suites = list(root_element.iter("testsuite"))

        for suite in suites:
            tests += _int_attr(suite, "tests")
            failures += _int_attr(suite, "failures")
            errors += _int_attr(suite, "errors")
            skipped += _int_attr(suite, "skipped")

    executed = tests - skipped
    base = Result(
        PASS, len(report_texts), tests, failures, errors, skipped, executed, ""
    )

    if skipped > tests or failures + errors > tests:
        return base._replace(
            status=CONTRADICTORY,
            reason="the report's own totals do not reconcile: %d test(s), %d skipped, "
            "%d failed, %d errored" % (tests, skipped, failures, errors),
        )

    if executed < min_executed:
        return base._replace(
            status=NOTHING_RAN,
            reason="%d case(s) executed against a minimum of %d; %d of %d were skipped, "
            "and a fully-skipped run reports zero failures"
            % (executed, min_executed, skipped, tests),
        )

    ratio = skipped / tests if tests else 0.0
    if ratio > allow_skip_ratio:
        return base._replace(
            status=OVER_SKIP_BUDGET,
            reason="%.1f%% of cases were skipped against a budget of %.1f%%"
            % (ratio * 100, allow_skip_ratio * 100),
        )

    if failures or errors:
        return base._replace(
            status=FAIL,
            reason="%d failure(s) and %d error(s) across %d executed case(s)"
            % (failures, errors, executed),
        )

    return base._replace(
        reason="%d case(s) executed and passed, %d skipped within budget"
        % (executed, skipped)
    )


def require_pass(
    report_texts: Mapping[str, str],
    *,
    min_executed: int = 1,
    allow_skip_ratio: float = 0.0,
) -> Result:
    """Raise unless the reports prove a real run that passed."""
    result = audit(
        report_texts, min_executed=min_executed, allow_skip_ratio=allow_skip_ratio
    )
    if not result.ok:
        raise ValueError(result.describe())
    return result
