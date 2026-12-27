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
    read_reports(root, *, read_text=None, pattern="*.xml") -> {path: text}
    counts_of(report_texts) -> report_gate.Counts
    audit(report_texts, *, gate=Gate()) -> Result
    require_pass(report_texts, *, gate=Gate()) -> Result

    ``report_texts`` maps a label to XML text, so the audit is testable without a
    filesystem.  Reading is a parser into ``report_gate.Counts``; the judging is
    ``report_gate.Gate``, the one judge in testgate.  A Result carries files, tests,
    failures, errors, skipped and executed as separate integers -- skipped is never
    folded into anything.

    The cases are counted, not the suites' own totals: every ``<testcase>`` once, a
    ``<failure>`` or ``<error>`` child making it failed or errored, and a ``<skipped/>``
    child making it skipped.  A suite nested in another is therefore counted once.  The
    totals a suite declares are still read, and a suite whose cases do not add up to
    them is CONTRADICTORY: a report that says 3 failures and shows none is not evidence
    that nothing failed.

Deliberately not
    Does not parse a report that declares a DOCTYPE or an ENTITY: a vendor's report
    never needs one, and expanding one is how a small file becomes a large one.
    Does not run tests.  Does not decide what the budget should be.  Does not
    write anything.  Does not treat an unparseable report as an empty one: it
    raises InputError, because unparseable evidence is not clean evidence.  Does not accept
    a report whose own totals contradict each other.

Evidence
    Failure class 1 (silent success) and class 3 (evidence that does not describe
    what shipped).  Observed where a JUnit reader discarded the skipped count
    entirely, so a fully-skipped run summarised as a clean one.
"""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ElementTree
from xml.parsers import expat
from pathlib import Path
from typing import Callable, List, Mapping, NamedTuple, Optional, Tuple

from ground_rules.errors import InputError, NonFinite, Unsatisfied
from ground_rules.verdict import FAIL as V_FAIL
from ground_rules.verdict import INCONCLUSIVE, PASS as V_PASS, UNREADABLE

from . import report_gate
from .report_gate import Counts, Gate

__all__ = ["PASS", "FAIL", "NOTHING_RAN", "OVER_SKIP_BUDGET", "CONTRADICTORY", "UNACCOUNTED", "SKIPS_CHANGED",
           "VERDICT_OF", "Contradictory", "Result", "read_reports", "counts_of", "audit", "require_pass"]

PASS = "pass"
FAIL = "fail"
NOTHING_RAN = report_gate.NOTHING_RAN
OVER_SKIP_BUDGET = report_gate.OVER_SKIP_BUDGET
CONTRADICTORY = "contradictory"
UNACCOUNTED = report_gate.UNACCOUNTED
SKIPS_CHANGED = report_gate.SKIPS_CHANGED

VERDICT_OF = {
    PASS: V_PASS,
    FAIL: V_FAIL,
    NOTHING_RAN: INCONCLUSIVE,
    OVER_SKIP_BUDGET: V_FAIL,
    CONTRADICTORY: UNREADABLE,
    UNACCOUNTED: INCONCLUSIVE,
    SKIPS_CHANGED: V_FAIL,
}

_STATUS_OF_STATE = {report_gate.ACCEPTED: PASS, report_gate.FAILED: FAIL}
_NUMBER = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?")
_NOT_FINITE = re.compile(r"[+-]?(inf|infinity|nan)", re.IGNORECASE)


class Contradictory(InputError):
    """A suite's declared totals do not match the cases it holds; the report cannot be read as evidence."""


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
    def verdict(self) -> str:
        return VERDICT_OF[self.status]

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


def _declared(element, name: str) -> Optional[int]:
    """A count a suite declares, None when it declares none.

    Anything that is not a whole, finite, non-negative number is refused: a report whose own totals
    cannot be read is not evidence, and "inf" is not a count that can be rounded into one.
    """
    raw = element.get(name)
    if raw is None or raw.strip() == "":
        return None
    text = raw.strip()
    if _NOT_FINITE.fullmatch(text):
        raise NonFinite("report attribute %s=%r is not finite; a report whose own totals cannot be read "
                        "is not evidence" % (name, raw))
    if not _NUMBER.fullmatch(text):
        raise InputError("report attribute %s=%r is not a number; a report whose own totals "
                         "cannot be read is not evidence" % (name, raw))
    number = float(text)
    if not math.isfinite(number):
        raise NonFinite("report attribute %s=%r is not finite; a report whose own totals cannot be read "
                        "is not evidence" % (name, raw))
    if number < 0 or number != int(number):
        raise InputError("report attribute %s=%r is not a whole, non-negative count" % (name, raw))
    return int(number)


def _outcome(case) -> str:
    """One case, one outcome: an error outranks a failure, which outranks a skip."""
    tags = {child.tag for child in case}
    if "error" in tags:
        return "errors"
    if "failure" in tags:
        return "failed"
    if "skipped" in tags:
        return "skipped"
    return "passed"


class _Refused(Exception):
    """Raised from an expat handler; turned into InputError once the parser has stopped."""


def _refuse_declaration(*_args):
    raise _Refused()


def _parse(label: str, text: object):
    if not isinstance(text, str):
        raise InputError("report %s is %s, not text" % (label, type(text).__name__))
    # Refused where the parser meets it, so a `<!DOCTYPE` inside a CDATA system-out is just text.
    parser = expat.ParserCreate()
    stack: List[ElementTree.Element] = []
    roots: List[ElementTree.Element] = []

    def start(name, attributes):
        element = ElementTree.Element(name, attributes)
        if stack:
            stack[-1].append(element)
        else:
            roots.append(element)
        stack.append(element)

    parser.StartElementHandler = start
    parser.EndElementHandler = lambda name: stack.pop()
    parser.StartDoctypeDeclHandler = _refuse_declaration
    parser.EntityDeclHandler = _refuse_declaration
    try:
        parser.Parse(text, True)
    except _Refused:
        raise InputError("report %s declares a DOCTYPE or an ENTITY, which a test report never needs and "
                         "which can be made to expand without bound; it was not parsed" % label) from None
    except expat.ExpatError as exc:
        raise InputError(
            "unparseable report %s: %s -- unparseable evidence is not clean evidence" % (label, exc)
        ) from exc
    return roots[0]


_KEYS = (("tests", "tests"), ("failed", "failures"), ("errors", "errors"), ("skipped", "skipped"))


def _add(left: dict, right: dict) -> dict:
    return {name: left[name] + right[name] for name in left}


def _walk(element, label: str, contradictions: List[str], ignore_root_errors: bool, is_root: bool = False):
    """(counted, worst) outcome totals under `element`, each case once.

    `counted` is what the cases show. `worst` raises failed and errors to what a suite or the root
    declares, as extra cases, so declared failures are never lost, and counts declared tests and skips
    beyond the cases as skipped. Every suite (and the root `testsuites`) is reconciled against all the
    cases beneath it, nested suites included. A testcase inside a testcase is malformed (InputError).
    `ignore_root_errors` leaves the root `testsuites@errors` attribute out of all of this.
    """
    counted = {"passed": 0, "failed": 0, "errors": 0, "skipped": 0}
    worst = dict(counted)
    for child in element:
        if child.tag == "testcase":
            if child.find(".//testcase") is not None:
                raise InputError("report %s nests a testcase inside a testcase, so the inner case has no "
                                 "outcome of its own; it was not read" % label)
            counted[_outcome(child)] += 1
            worst[_outcome(child)] += 1
        else:
            c, w = _walk(child, label, contradictions, ignore_root_errors, element.tag == "report")
            counted, worst = _add(counted, c), _add(worst, w)
    if element.tag in ("testsuite", "testsuites"):
        shown = dict(counted, tests=sum(counted.values()))
        for key, attr in _KEYS:
            value = _declared(element, attr)
            if value is None or (ignore_root_errors and is_root and element.tag == "testsuites" and key == "errors"):
                continue
            if value != shown[key]:
                contradictions.append("%s: %s %r declares %s=%d and holds %d" % (
                    label, element.tag, element.get("name", ""), attr, value, shown[key]))
            if key in ("failed", "errors", "skipped") and value > worst[key]:
                worst[key] = value
        declared_tests = _declared(element, "tests")
        if declared_tests is not None and declared_tests > sum(worst.values()):
            worst["skipped"] += declared_tests - sum(worst.values())
    return counted, worst


def _read(report_texts: object, declared_totals: str, ignore_root_errors: bool = False) -> Tuple[Counts, List[str]]:
    """The counts of every case once, and each place a declared total disagrees with its cases."""
    if declared_totals not in ("reconcile", "worst"):
        raise InputError("declared_totals is 'reconcile' or 'worst', not %r" % (declared_totals,))
    if not isinstance(report_texts, Mapping):
        raise InputError("report_texts maps a label to report text, not %s" % type(report_texts).__name__)
    totals = {"passed": 0, "failed": 0, "errors": 0, "skipped": 0}
    contradictions: List[str] = []
    for label in sorted(report_texts, key=str):
        root = _parse(str(label), report_texts[label])
        holder = ElementTree.Element("report")
        holder.append(root)
        _, worst = _walk(holder, str(label), contradictions, ignore_root_errors)
        totals = _add(totals, worst)
    if declared_totals == "worst":
        contradictions = []
    collected = sum(totals.values())
    return Counts(totals["passed"], totals["failed"], totals["errors"], totals["skipped"], collected), contradictions


def read_reports(
    root: Path,
    *,
    read_text: Optional[Callable[[Path], str]] = None,
    pattern: str = "*.xml",
) -> Mapping[str, str]:
    """Collect every report under one explicit root.

    The root is required.  A gate that guesses where the reports are will find
    somebody else's, or none, and report the second as a clean run.  A root that is
    not a folder is an error for the same reason.
    """
    try:
        folder = Path(root)
    except TypeError as exc:
        raise InputError("root must be a path, not %s" % type(root).__name__) from exc
    if not isinstance(pattern, str) or not pattern:
        raise InputError("pattern must be a non-empty glob, got %r" % (pattern,))
    if not folder.is_dir():
        raise InputError("report root %s is not a folder; a gate that finds no reports because it "
                         "looked in the wrong place proves nothing" % folder)
    reader = read_text or (lambda path: path.read_text(encoding="utf-8"))
    found = {}
    for path in sorted(folder.rglob(pattern)):
        if path.is_file():
            try:
                found[str(path)] = reader(path)
            except (OSError, UnicodeDecodeError) as exc:
                raise InputError("cannot read report %s: %s" % (path, exc)) from exc
    return found


def counts_of(report_texts: Mapping[str, str], *, declared_totals: str = "reconcile",
              ignore_root_errors: bool = False) -> Counts:
    """The totals of every case in every report, once: a nested suite's cases are not counted twice.

    `collected` is the number of cases; the others split it by outcome. An empty mapping gives all
    zeros, which `Gate.judge` reads as nothing having run. Raises InputError on a report that will
    not parse, declares a DOCTYPE or an ENTITY, or declares a total that is not a finite whole
    number (NonFinite for "inf").

    `declared_totals` says what a suite's declared tests/failures/errors/skipped mean against its
    cases. "reconcile" (the default) raises `Contradictory` when they disagree; `audit` reports the
    same as CONTRADICTORY. "worst" does not raise, and takes failures, errors and skips as the larger of
    the declared and the counted, and declared tests beyond the cases as skipped, so a declared failure
    is never turned into a pass and missing cases fall under the skip budget.
    `ignore_root_errors=True` leaves only the root `testsuites@errors` out (gotestsum counts stray
    stderr lines there); root failures and every suite's totals stay checked.
    """
    counts, contradictions = _read(report_texts, declared_totals, ignore_root_errors)
    if contradictions:
        raise Contradictory("the report's own totals do not reconcile: %s" % "; ".join(contradictions))
    return counts


def audit(
    report_texts: Mapping[str, str],
    *,
    gate: Gate = Gate(),
    declared_totals: str = "reconcile",
    ignore_root_errors: bool = False,
) -> Result:
    """Total the reports and return the verdict `gate` gives them.

    Raises InputError on a report that will not parse, rather than counting it as zero findings.
    """
    if not isinstance(gate, Gate):
        raise InputError("gate must be a report_gate.Gate, not %s" % type(gate).__name__)
    counts, contradictions = _read(report_texts, declared_totals, ignore_root_errors)
    tests = counts.collected
    executed = tests - counts.skipped

    def result(status: str, reason: str) -> Result:
        return Result(status, len(report_texts), tests, counts.failed, counts.errors, counts.skipped,
                      executed, reason)

    if contradictions:
        return result(CONTRADICTORY, "the report's own totals do not reconcile: %s" % "; ".join(contradictions))
    verdict = gate.judge(counts)
    if verdict.ok:
        return result(PASS, "%d case(s) executed and passed, %d skipped within budget"
                      % (executed, counts.skipped))
    return result(_STATUS_OF_STATE.get(verdict.state, verdict.state), "; ".join(verdict.reasons))


def require_pass(
    report_texts: Mapping[str, str],
    *,
    gate: Gate = Gate(),
) -> Result:
    """Raise Unsatisfied unless the reports prove a real run that passed."""
    result = audit(report_texts, gate=gate)
    if not result.ok:
        raise Unsatisfied(result.describe(), verdict=result.verdict, result=result)
    return result
