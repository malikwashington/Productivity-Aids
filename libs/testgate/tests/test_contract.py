"""The shared contract suite (P1 to P11 and the exception bases) over every public function of testgate.

`report_gate.Gate.judge` is a method, so the property harness cannot reach it; test_test_report_gate.py
holds its empty, malformed and verdict cases by hand.
"""
import atexit
import shutil
import tempfile
from pathlib import Path

import _libpath  # noqa: F401
import testgate
from ground_rules.contract import Param, Subject, contract_tests
from ground_rules.verdict import FAIL, INCONCLUSIVE, PASS, from_counts
from testgate import blind_scanner as bs
from testgate import check_executed as ce
from testgate import gate_harness as gh
from testgate import junit
from testgate import refusal_registry as rr
from testgate import report_gate as rg
from testgate import suite_floor as sf

# Two real reports under one root, made once: read_reports reads them and nothing writes to them.
ROOT = Path(tempfile.mkdtemp(prefix="testgate-contract-"))
atexit.register(shutil.rmtree, str(ROOT), ignore_errors=True)
(ROOT / "unit.xml").write_text('<testsuite name="u"><testcase name="a"/><testcase name="b"/></testsuite>',
                               encoding="utf-8")

REPORTS = {"unit.xml": '<testsuite name="u"><testcase name="a"/><testcase name="b"/></testsuite>'}
FLOORS = {"alpha": 2, "beta": 1}
OBSERVED = {"alpha": 2, "beta": 3}
RUNS = [ce.Run("unit", "abc123", ce.COMPLETED, 100.0, ce.SUCCESS)]
CASES = [gh.Case("benign", {"command": "report"}, "allow")]
FOUND = bs.Found("dist/_canary.js", 1, "KEY=canary")


def _gate(record, gate_path, config_path):
    return (0, "allow") if gate_path is None else (0, "deny")


def _clock():
    return 1000.0


def _consumed():
    reg = rr.refuse_next(rr.registry(_clock), "store", RuntimeError("boom"))
    return rr.consume(reg, "store")[0]


def _allow(reg, fake):
    return not any(injection.fake == fake for injection in rr.outstanding(reg))


def _line(text):
    # A log line is OK when the canary was found and nothing forbidden was; BLIND is INCONCLUSIVE.
    return PASS if text.startswith("OK") else INCONCLUSIVE if text.startswith("BLIND") else FAIL


SUBJECTS = [
    Subject("report_gate.parse_summary", call=lambda text: rg.parse_summary(text),
            valid=dict(text="3 passed in 0.1s"), params={}),
    Subject("junit.read_reports", call=lambda root: junit.read_reports(root), valid=dict(root=ROOT), params={}),
    Subject("junit.counts_of", call=lambda report_texts: junit.counts_of(report_texts),
            valid=dict(report_texts=REPORTS), params={"report_texts": Param("population")},
            judge=lambda counts: from_counts(checked=counts.collected - counts.skipped,
                                             failed=counts.failed + counts.errors)),
    Subject("junit.audit", call=lambda report_texts: junit.audit(report_texts),
            valid=dict(report_texts=REPORTS), params={"report_texts": Param("population")},
            judge=lambda result: result.verdict),
    Subject("junit.require_pass", call=lambda report_texts: junit.require_pass(report_texts),
            valid=dict(report_texts=REPORTS), params={"report_texts": Param("population")}),
    Subject("suite_floor.check", call=lambda observed, floors: sf.check(observed, floors),
            valid=dict(observed=OBSERVED, floors=FLOORS),
            params={"observed": Param("population"), "floors": Param("population")},
            judge=lambda report: report.verdict),
    Subject("suite_floor.propose_floors", call=lambda observed, floors: sf.propose_floors(observed, floors),
            valid=dict(observed=OBSERVED, floors=FLOORS), params={}),
    Subject("suite_floor.assert_floor", call=lambda observed, floors: sf.assert_floor(observed, floors),
            valid=dict(observed=OBSERVED, floors=FLOORS),
            params={"observed": Param("population"), "floors": Param("population")}),
    Subject("check_executed.audit",
            call=lambda runs, required: ce.audit(runs, required=required, commit="abc123"),
            valid=dict(runs=RUNS, required=["unit"]),
            params={"runs": Param("population"), "required": Param("names")},
            judge=lambda report: report.verdict),
    Subject("check_executed.assert_executed",
            call=lambda runs, required: ce.assert_executed(runs, required=required, commit="abc123"),
            valid=dict(runs=RUNS, required=["unit"]),
            params={"runs": Param("population"), "required": Param("names")}),
    Subject("gate_harness.run_cases", call=lambda cases: gh.run_cases(cases, invoke=_gate),
            valid=dict(cases=CASES), params={"cases": Param("population")},
            judge=lambda report: report.verdict),
    Subject("gate_harness.sweep_garbage", call=lambda samples: gh.sweep_garbage(samples, invoke=_gate),
            valid=dict(samples=["{"]), params={"samples": Param("population")},
            judge=lambda report: report.verdict),
    Subject("gate_harness.prove_suite_can_fail",
            call=lambda cases: gh.prove_suite_can_fail(cases, invoke=_gate, broken_gate_path="/opt/broken"),
            valid=dict(cases=[gh.Case("benign", {"command": "report"}, "allow")]),
            params={"cases": Param("population")}),
    Subject("refusal_registry.registry", call=lambda: rr.registry(_clock), valid={}, params={}),
    Subject("refusal_registry.refuse_next",
            call=lambda: rr.refuse_next(rr.registry(_clock), "store", RuntimeError("boom")), valid={}, params={}),
    Subject("refusal_registry.consume",
            call=lambda: rr.consume(rr.registry(_clock), "store"), valid={}, params={}),
    Subject("refusal_registry.outstanding", call=lambda reg: rr.outstanding(reg),
            valid=dict(reg=_consumed()), params={}),
    Subject("refusal_registry.assert_consumed", call=lambda reg: rr.assert_consumed(reg),
            valid=dict(reg=_consumed()), params={"reg": Param("population")}),
    Subject("refusal_registry.self_test",
            call=lambda fakes: rr.self_test(rr.registry(_clock), fakes=fakes, allow=_allow),
            valid=dict(fakes=["store"]), params={"fakes": Param("names")}),
    Subject("blind_scanner.verify", call=lambda canary_hits: bs.verify(canary_hits=canary_hits),
            valid=dict(canary_hits=[FOUND]), params={"canary_hits": Param("population")}),
    Subject("blind_scanner.assert_absent",
            call=lambda hits, canary_hits: bs.assert_absent(hits, canary_hits),
            valid=dict(hits=[], canary_hits=[FOUND]), params={"canary_hits": Param("population")}),
    Subject("blind_scanner.report", call=lambda hits, canary_hits: bs.report(hits, canary_hits),
            valid=dict(hits=[], canary_hits=[FOUND]), params={"canary_hits": Param("population")},
            judge=_line),
]

load_tests = contract_tests(SUBJECTS, package=testgate)
