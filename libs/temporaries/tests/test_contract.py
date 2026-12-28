"""The shared contract suite (P1 to P11 and the exception bases) over every public function of temporaries."""
import datetime as dt

import _libpath  # noqa: F401
import temporaries
from temporaries import deferral_markers as dm
from temporaries import exception_register as er
from temporaries import owner_sweep as osw
from temporaries import plan_status as ps
from temporaries import suppression_hygiene as sh
from temporaries import temporary_lifecycle as tl
from ground_rules.contract import Param, Subject, contract_tests
from ground_rules.verdict import INCONCLUSIVE, PASS

TODAY = dt.date(2026, 12, 23)
LATER = dt.date(2027, 6, 1)
REGISTER = dm.parse_register([("DEF-1", "open")], floor=1)
GOOD_FILES = {"plan/a.md": "status: open\ndate: 2026-12-01\n"}


def _rule():
    return sh.Suppression("R-1", "hardcoded", "accepted for the pilot", "team", LATER)


def _entry(name):
    return er.Entry(name, name)


def _row(name):
    return (name, "open")


def _candidate(name):
    return osw.Candidate(name, 999, 120.0)


def _plan(candidates, max_age_seconds):
    return osw.plan(candidates, max_age_seconds=max_age_seconds, is_alive=lambda pid: False)


def _sweep(candidates, max_age_seconds):
    return osw.apply(_plan(candidates, max_age_seconds), remove=lambda name: None)


def _decided(plan):
    # A plan holds no verdict of its own: it has decided something, or it looked at nothing.
    return PASS if plan.removable or plan.retained else INCONCLUSIVE


def _plan_check(files, statuses, header_lines):
    return ps.check(files, resolves=lambda condition: False, today=TODAY, statuses=statuses,
                    header_lines=header_lines)


SUBJECTS = [
    Subject("temporary_lifecycle.audit",
            call=lambda defined, warn_days: tl.verdict(tl.audit(defined, today=TODAY, warn_days=warn_days),
                                                       checked=len(defined)),
            valid=dict(defined={"flag-a": tl.Temporary("platform", "2027-06-01")}, warn_days=14),
            params={"defined": Param("population"), "warn_days": Param("number")},
            judge=lambda verdict: verdict),
    Subject("temporary_lifecycle.verdict",
            call=lambda checked: tl.verdict([], checked=checked),
            valid=dict(checked=3), params={"checked": Param("number")},
            judge=lambda verdict: verdict),
    Subject("suppression_hygiene.apply",
            call=lambda findings: sh.apply(findings, [_rule()], today=TODAY),
            valid=dict(findings=[("R-1", "hardcoded secret")]),
            params={"findings": Param("population")},
            judge=lambda result: result.verdict),
    Subject("suppression_hygiene.apply",
            call=lambda rules: sh.apply([("R-1", "hardcoded secret")], rules, today=TODAY),
            valid=dict(rules=[_rule()]),
            params={"rules": Param("population")},
            judge=lambda result: result.verdict),
    Subject("exception_register.check",
            call=lambda entries, subjects, live_statuses: er.check(entries, subjects,
                                                                    live_statuses=live_statuses),
            valid=dict(entries=[_entry("fork-a")], subjects=["fork-a"], live_statuses=["active"]),
            params={"entries": Param("named", make_item=_entry, name_of=lambda entry: entry.id),
                    "subjects": Param("population"), "live_statuses": Param("names")},
            judge=lambda report: report.verdict),
    Subject("exception_register.assert_register",
            call=lambda entries, subjects, live_statuses: er.assert_register(entries, subjects,
                                                                              live_statuses=live_statuses),
            valid=dict(entries=[_entry("fork-a")], subjects=["fork-a"], live_statuses=["active"]),
            params={"entries": Param("named", make_item=_entry, name_of=lambda entry: entry.id),
                    "subjects": Param("population"), "live_statuses": Param("names")},
            judge=lambda report: report.verdict),
    Subject("deferral_markers.parse_register",
            call=lambda rows, floor: dm.parse_register(rows, floor=floor),
            valid=dict(rows=[_row("DEF-1")], floor=1),
            params={"rows": Param("named", make_item=_row, name_of=lambda row: row[0]),
                    "floor": Param("number")}),
    Subject("deferral_markers.verdict",
            call=lambda markers: dm.verdict(markers, REGISTER),
            valid=dict(markers=[("a.py", 1, "DEF-1")]),
            params={"markers": Param("population")},
            judge=lambda verdict: verdict),
    Subject("plan_status.check",
            call=_plan_check,
            valid=dict(files=GOOD_FILES, statuses=list(ps.DEFAULT_STATUSES), header_lines=10),
            params={"files": Param("population"), "statuses": Param("names"),
                    "header_lines": Param("number")},
            judge=lambda report: report.verdict),
    Subject("plan_status.assert_plan_current",
            call=lambda files: ps.assert_plan_current(files, resolves=lambda condition: False, today=TODAY),
            valid=dict(files=GOOD_FILES), params={"files": Param("population")},
            judge=lambda report: report.verdict),
    Subject("owner_sweep.plan",
            call=_plan,
            valid=dict(candidates=[_candidate("a")], max_age_seconds=60.0),
            params={"candidates": Param("named", make_item=_candidate, name_of=lambda c: c.name),
                    "max_age_seconds": Param("number")},
            judge=_decided),
    Subject("owner_sweep.apply",
            call=_sweep,
            valid=dict(candidates=[_candidate("a")], max_age_seconds=60.0),
            params={"candidates": Param("named", make_item=_candidate, name_of=lambda c: c.name),
                    "max_age_seconds": Param("number")},
            judge=lambda outcome: outcome.verdict),
    Subject("owner_sweep.require_clean",
            call=lambda candidates: osw.require_clean(_sweep(candidates, 60.0)),
            valid=dict(candidates=[_candidate("a")]),
            params={"candidates": Param("named", make_item=_candidate, name_of=lambda c: c.name)},
            judge=lambda outcome: outcome.verdict),
]

load_tests = contract_tests(SUBJECTS, package=temporaries, exempt={
    "temporary_lifecycle.fatal_only": "filters the findings audit returned; audit and verdict are registered",
    "deferral_markers.dangling": "returns a problem list, where empty is the clean case; "
                                 "deferral_markers.verdict judges it, and is registered",
    "deferral_markers.unreferenced": "returns a problem list, where empty is the clean case; "
                                     "deferral_markers.verdict judges it, and is registered",
    "deferral_markers.find_markers": "scans one text for citations; it judges nothing",
    "plan_status.parse": "reads one file's header; plan_status.check judges the declarations, and is registered",
})
