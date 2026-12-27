"""The shared contract suite (P1 to P11 and the exception bases) over every public function of evidence.

No subject returns a digest, so P6 to P8 have nothing to compare here.
"""
import json

import _libpath  # noqa: F401
import evidence
from ground_rules.contract import Param, Subject, contract_tests
from ground_rules.verdict import INCONCLUSIVE, PASS
from evidence import engine_attestation as ea
from evidence import evidence_rollup as er
from evidence import prefilter_parity as pp
from evidence import provenance_origin as po
from evidence import refutation as rf
from evidence import verdict_tripwire as vt
from evidence import witness_quorum as wq

SUBJECT = "sha256:abc123"
WITNESSES = [wq.Witness(kind, SUBJECT, wq.SUCCESS, "ok") for kind in wq.DEFAULT_REQUIRED_KINDS]
CLAIM = rf.Claim(id="c-1", statement="the bound holds", default=rf.FALLS)
LINES = [json.dumps({"type": "init", "model": "engine-a"}), json.dumps({"type": "result", "billed_model": "engine-a"})]
ITEMS = ["a.py", "b.py", "c.md"]
ORDER = ("allow", "ask", "deny")


def _flags_py(item):
    return str(item).endswith(".py")


def _same(case):
    return "allow"


def _claim_named(name):
    return rf.Claim(id=name, statement="a claim", default=rf.FALLS)


SUBJECTS = [
    # evidence_rollup
    Subject("evidence_rollup.rollup", call=lambda evidence, contest_above: er.rollup(evidence, contest_above=contest_above),
            valid=dict(evidence=[er.Evidence("a", "x", 1.0)], contest_above=0.5),
            params={"evidence": Param("population"), "contest_above": Param("number")},
            judge=lambda verdict: verdict.verdict),
    # witness_quorum
    Subject("witness_quorum.settle",
            call=lambda witnesses, subject, required_kinds: wq.settle(witnesses, subject=subject,
                                                                       required_kinds=required_kinds),
            valid=dict(witnesses=WITNESSES, subject=SUBJECT, required_kinds=wq.DEFAULT_REQUIRED_KINDS),
            params={"witnesses": Param("population"), "subject": Param("population"),
                    "required_kinds": Param("names")},
            judge=lambda settlement: settlement.verdict),
    Subject("witness_quorum.require_settled",
            call=lambda witnesses, subject, required_kinds: wq.require_settled(witnesses, subject=subject,
                                                                                required_kinds=required_kinds),
            valid=dict(witnesses=WITNESSES, subject=SUBJECT, required_kinds=wq.DEFAULT_REQUIRED_KINDS),
            params={"witnesses": Param("population"), "subject": Param("population"),
                    "required_kinds": Param("names")}),
    Subject("witness_quorum.exit_code_witness", call=lambda code, subject: wq.exit_code_witness(code, subject=subject),
            valid=dict(code=0, subject=SUBJECT), params={"code": Param("number"), "subject": Param("population")},
            judge=lambda witness: PASS if witness.outcome == wq.SUCCESS else INCONCLUSIVE),
    # refutation
    Subject("refutation.validate_claim", call=lambda claim: rf.validate_claim(claim), valid=dict(claim=CLAIM),
            params={"claim": Param("population")}),
    Subject("refutation.refuted", call=lambda reason: rf.refuted(reason), valid=dict(reason="broke it"), params={}),
    Subject("refutation.not_refuted", call=lambda reason: rf.not_refuted(reason), valid=dict(reason="held"), params={}),
    Subject("refutation.unable", call=lambda reason: rf.unable(reason), valid=dict(reason="no evidence"), params={}),
    Subject("refutation.adjudicate", call=lambda claim: rf.adjudicate(claim, refute=lambda c: rf.not_refuted("held")),
            valid=dict(claim=CLAIM), params={"claim": Param("population")}, judge=lambda ruling: ruling.judgement),
    Subject("refutation.adjudicate_all",
            call=lambda claims: rf.adjudicate_all(claims, refute=lambda c: rf.not_refuted("held")),
            valid=dict(claims=[CLAIM]),
            params={"claims": Param("named", make_item=_claim_named, name_of=lambda claim: claim.id)},
            judge=lambda found: found[1].judgement),
    # provenance_origin: an authority rank, so a result is permissive only when it is a claim
    Subject("provenance_origin.most_authoritative", call=lambda candidates: po.most_authoritative(candidates),
            valid=dict(candidates=[po.Sourced("x", po.DECLARED, "a")]), params={"candidates": Param("population")},
            permissive=lambda sourced: sourced.is_claim),
    Subject("provenance_origin.resolve", call=lambda candidates: po.resolve(candidates),
            valid=dict(candidates=[po.Sourced("x", po.DECLARED, "a")]), params={"candidates": Param("population")},
            permissive=lambda sourced: sourced.is_claim),
    # engine_attestation
    Subject("engine_attestation.audit_engine", call=lambda event_lines: ea.audit_engine(event_lines, want_model="engine-a"),
            valid=dict(event_lines=LINES), params={"event_lines": Param("population")},
            judge=lambda found: ea.verdict(*found)),
    Subject("engine_attestation.served_engine", call=lambda event_lines: ea.served_engine(event_lines),
            valid=dict(event_lines=LINES), params={"event_lines": Param("population")},
            permissive=lambda served: served is not None),
    Subject("engine_attestation.verdict", call=lambda exit_code: ea.verdict(exit_code, []),
            valid=dict(exit_code=ea.PROVEN), params={"exit_code": Param("number")}, judge=lambda verdict: verdict),
    # prefilter_parity
    Subject("prefilter_parity.check_parity",
            call=lambda items, min_sample: pp.check_parity(items, prefilter=_flags_py, gate=_flags_py,
                                                           min_sample=min_sample),
            valid=dict(items=ITEMS, min_sample=2),
            params={"items": Param("population"), "min_sample": Param("number")}, judge=lambda report: report.verdict),
    Subject("prefilter_parity.assert_superset",
            call=lambda items, min_sample: pp.assert_superset(items, prefilter=_flags_py, gate=_flags_py,
                                                              min_sample=min_sample),
            valid=dict(items=ITEMS, min_sample=2),
            params={"items": Param("population"), "min_sample": Param("number")}),
    # verdict_tripwire
    Subject("verdict_tripwire.compare",
            call=lambda cases, order: vt.compare(cases, reference=_same, candidate=_same, order=order),
            valid=dict(cases=["benign"], order=ORDER),
            params={"cases": Param("population"), "order": Param("names")}, judge=lambda report: report.verdict),
    Subject("verdict_tripwire.assert_no_loosening",
            call=lambda cases, order: vt.assert_no_loosening(cases, reference=_same, candidate=_same, order=order),
            valid=dict(cases=["benign"], order=ORDER),
            params={"cases": Param("population"), "order": Param("names")}),
]

load_tests = contract_tests(SUBJECTS, package=evidence)
