"""The shared contract suite (P1 to P11 and the exception bases) over every public function of budgets."""
import _libpath  # noqa: F401
import budgets
from budgets import capacity_preflight as cpf
from budgets import deadline_read as dr
from budgets import headroom as hr
from budgets import nested_budget as nb
from budgets import run_budget as rb
from budgets import sub_deadline as sd
from budgets import threshold_margin as tm
from ground_rules.contract import Param, Subject, contract_tests

BANDS = hr.Bands(warn=0.75, critical=0.9)
LOADED = tm.load({"row_drop": {"value": 100.0, "margin": 5.0}})
STATE = rb.open_budget("run-1", 3, prior=[])


def _nest(seconds, repeats=1):
    return nb.Budget("job", seconds, repeats, children=(nb.Budget("a", 10.0), nb.Budget("b", 10.0)))


def _read_within(deadline, chunk):
    pieces = iter([b"ab", b"cd", b""])  # a fresh stream per call: the valid mapping is reused
    return dr.read_within(lambda _n: next(pieces), deadline=deadline, now=lambda: 0.0, chunk=chunk)


def _pool(name):
    # Zero capacity, so a repeated name changes the verdict: first-wins and last-wins disagree.
    return cpf.Pool(name, 0, 0)


SUBJECTS = [
    Subject("sub_deadline.capped",
            call=lambda want, server_cap: sd.capped(want, server_cap=server_cap),
            valid=dict(want=30.0, server_cap=60.0),
            params={"want": Param("number"), "server_cap": Param("number")}),
    Subject("nested_budget.worst_case",
            call=lambda seconds, repeats: nb.worst_case(_nest(seconds, repeats)),
            valid=dict(seconds=100.0, repeats=1),
            params={"seconds": Param("number"), "repeats": Param("number")}),
    Subject("nested_budget.audit",
            call=lambda seconds, margin_seconds: nb.audit(_nest(seconds), margin_seconds=margin_seconds),
            valid=dict(seconds=100.0, margin_seconds=0.0),
            params={"seconds": Param("number"), "margin_seconds": Param("number")},
            judge=lambda report: report.verdict),
    Subject("nested_budget.assert_nested",
            call=lambda seconds, margin_seconds: nb.assert_nested(_nest(seconds), margin_seconds=margin_seconds),
            valid=dict(seconds=100.0, margin_seconds=0.0),
            params={"seconds": Param("number"), "margin_seconds": Param("number")},
            judge=lambda report: report.verdict),
    Subject("deadline_read.read_within", call=_read_within,
            valid=dict(deadline=100.0, chunk=4),
            params={"deadline": Param("number"), "chunk": Param("number")}),
    Subject("headroom.measure",
            call=lambda used, ceiling, previous_used: hr.measure(used, ceiling, bands=BANDS,
                                                                  previous_used=previous_used),
            valid=dict(used=10.0, ceiling=100.0, previous_used=5.0),
            params={"used": Param("number"), "ceiling": Param("number"), "previous_used": Param("number")},
            judge=lambda reading: reading.verdict),
    Subject("headroom.validate_bands",
            call=lambda warn, critical: hr.validate_bands(hr.Bands(warn, critical)),
            valid=dict(warn=0.5, critical=0.9),
            params={"warn": Param("number"), "critical": Param("number")}),
    Subject("threshold_margin.load",
            call=lambda table, min_margin: tm.load(table, min_margin=min_margin),
            valid=dict(table={"row_drop": {"value": 100.0, "margin": 5.0}}, min_margin=0.0),
            params={"table": Param("population"), "min_margin": Param("number")}),
    Subject("threshold_margin.load",
            call=lambda value, margin: tm.load({"t": {"value": value, "margin": margin}}),
            valid=dict(value=100.0, margin=5.0),
            params={"value": Param("number"), "margin": Param("number")}),
    Subject("threshold_margin.get", call=lambda name: tm.get(LOADED, name), valid=dict(name="row_drop"),
            params={}),
    Subject("threshold_margin.evaluate",
            call=lambda observed: tm.evaluate(observed, tm.Threshold("t", 100.0, 5.0)),
            valid=dict(observed=50.0), params={"observed": Param("number")},
            judge=lambda evaluation: evaluation.verdict),
    Subject("threshold_margin.propose",
            call=lambda new_value: tm.propose(LOADED, "row_drop", new_value, reason="seasonal", by="ops"),
            valid=dict(new_value=90.0), params={"new_value": Param("number")}),
    Subject("capacity_preflight.verdict",
            call=lambda pools, demands: cpf.verdict(pools, demands),
            valid=dict(pools=[cpf.Pool("p", 10, 2)], demands=[cpf.Demand("p", 3)]),
            params={"pools": Param("named", make_item=_pool, name_of=lambda pool: pool.name),
                    "demands": Param("population")},
            judge=lambda verdict: verdict),
    Subject("capacity_preflight.verdict",
            call=lambda limit, used, amount: cpf.verdict([cpf.Pool("p", limit, used)],
                                                         [cpf.Demand("p", amount)]),
            valid=dict(limit=10, used=2, amount=3),
            params={"limit": Param("number"), "used": Param("number"), "amount": Param("number")},
            judge=lambda verdict: verdict),
    Subject("run_budget.open_budget",
            call=lambda run_id, limit: rb.open_budget(run_id, limit, prior=[]),
            valid=dict(run_id="run-1", limit=3), params={"limit": Param("number")},
            permissive=lambda state: not state.latched),
    Subject("run_budget.charge", call=lambda effect_id: rb.charge(STATE, effect_id),
            valid=dict(effect_id="e-1"), params={},
            permissive=lambda result: result[1].outcome in rb.PERMISSIVE),
]

load_tests = contract_tests(SUBJECTS, package=budgets, exempt={
    "headroom.describe": "formats a Reading for a log line; measure checks every number the Reading carries",
    "capacity_preflight.preflight": "capacity_preflight.verdict runs it over the same pools and demands, and is registered",
    "capacity_preflight.ensure": "raises OverCapacity on what preflight finds; the inputs are checked through preflight, "
                                 "which capacity_preflight.verdict runs, and is registered",
})
