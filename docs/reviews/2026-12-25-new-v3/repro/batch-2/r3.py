import sys, os as _os; sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "..", "..", "..", "..", "new-v3", "capabilities"))
def T(name, f):
    try: print(name, "->", f())
    except BaseException as e: print(name, "-> RAISED", type(e).__name__, str(e)[:160])
import pointer_publish as pp, published_pointer as pubp
H=[pp.Pointer("r1","p1",1),pp.Pointer("r2","p2",2),pp.Pointer("r2","p2",2)]
T("R19 retained dup", lambda: pp.retained_prefixes(H))
T("R19b same prefix_for", lambda: pp.publish(pp.Pointer("r1","shared",1), pp.plan_publish("r2",["a"],prefix_for=lambda r:"shared",order_key=2), present=["shared/a"]))
T("R19c published_pointer same version re-advance", lambda: pubp.advance(pubp.Pointer(5), 5))
T("R19d pointer_publish same rev re-advance", lambda: pp.advance(pp.Pointer("r","p",5), pp.Plan("r","p",("a",),5)))
import prefilter_parity as pf
T("R20 empty", lambda: pf.check_parity([], prefilter=bool, gate=bool).status)
T("R20b no positives", lambda: pf.check_parity([1,2,3], prefilter=lambda x:False, gate=lambda x:False).status)
import quantity as q
a=q.Quantity(5,"s"); b=q.Quantity(3,"ms")
T("R21 compare units", lambda: a>b)
T("R21b 2*q", lambda: 2*a)
T("R21c eq vs tuple", lambda: a==(5,"s"))
T("R21d sum", lambda: sum([a,a]))
T("R21e add other", lambda: a+(1,"s"))
T("R21f sorted mixed", lambda: sorted([a,b]))
T("R21g q*2.5 str", lambda: str(a*2))
import readiness as rd
T("R22 forbidden only, empty", lambda: rd.Readiness([],["busy"]).check({}).ready)
T("R22b required+forbidden, only required", lambda: rd.Readiness(["up"],["busy"]).check({"up":True}).ready)
T("R22c zero count required", lambda: rd.Readiness(["rows"]).check({"rows":0}).ready)
import reciprocity as rc
T("R38 no relations", lambda: rc.audit({"a":{"x":("b",)}}).ok)
import propagation_diff as pd
T("R26 empty", lambda: pd.inspect([]).ok)
import redact_or_fail as rf
T("R23 empty tokens", lambda: rf.redact_or_fail("my secret", []))
T("R23b placeholder backslash", lambda: rf.redact("secret x",["secret"],"<\\n>"))
T("R23c bad escape", lambda: rf.redact("secret x",["secret"],"C:\\x"))
T("R23d \\g<0>", lambda: rf.redact_or_fail("secret x",["secret"],"[\\g<0>]"))
T("R23e blank tokens", lambda: rf.redact_or_fail("secret",["", " ", None]))
T("R23f token split across", lambda: rf.redact_or_fail("Jane\n  Smith here",["Jane Smith"]))
T("R23g new match formed", lambda: rf.redact_or_fail("ccatat",["cat"],""))
import opaque_failure as of
T("R34 free_of empty values", lambda: of.free_of("secret-id-123", []))
T("R34b all blank", lambda: of.free_of("secret-id-123", ["", None, "  "]))
T("R34c plus-encoded", lambda: of.free_of("a+b%20c", ["a b c"]))
def cr():
    try:
        try: raise RuntimeError("https://x/secret")
        except RuntimeError: of.clean_raise(ValueError,"/p/{id}","net")
    except ValueError as e: return (e.__context__, e.__cause__, e.__suppress_context__)
T("R34d clean_raise", cr)
import leased_claim as lc
T("R31 empty mapping", lambda: lc.classify_refusal({}, owner="me"))
T("R31b lease inf", lambda: lc.lease_seconds(float('inf')))
T("R31c nan", lambda: lc.lease_seconds(float('nan')))
import qualified_name as qn
T("R30 full IRI", lambda: qn.same("http://x/Thing","ex:Thing",{"ex":"http://x/"}))
T("R30b leading colon", lambda: qn.split(":foo"))
T("R30c expand ':foo' default", lambda: qn.expand(":foo", {}, default="http://d/"))
import intent_pin as ip
T("R35 dotted key collision", lambda: ip.differences({"a.b":1}, {"a":{"b":1}}))
T("R35b int key vs str", lambda: ip.differences({1:"x"}, {"1":"x"}))
T("R35c masked vs map", lambda: ip.differences({"a":"<x>"}, {"a":{"b":1}}))
import hand_count as hc
T("R33 decimal", lambda: [(s.stated,s.actual) for s in hc.suspect_counts("Version 3.5 connectors below", populations={"connectors":16})])
T("R33b singular", lambda: hc.suspect_counts("The twelve connector pages", populations={"connectors":16}))
T("R33c dup", lambda: hc.duplicate_files({"a":{"x":"d"},"b":{"x":"d"}}))
import partial_batch as pb
T("R39 block unplanned", lambda: pb.reconcile(["a"],["a"],blocks={"zz":pb.Block("blocked_by_guard","r")}).complete)
import public_projection as pj
rec={"title":"KEY-1 : Fix","meta":{"internal":"s"}}
out=pj.project(rec,{"title":True,"meta":True})
T("R29 alias+pass-through nested", lambda: (out["meta"] is rec["meta"], out))
import privacy_scan as ps
T("R28 short values", lambda: ps.rescan("ssn 123 here", [ps.FieldRule("a",r"\d+")], original={"a":"1","ssn":"123"}))
T("R28b permitted equals rejected", lambda: ps.rescan("city Springfield", [ps.FieldRule("city","[A-Za-z]+")], original={"city":"Springfield","note":"Springfield!!"}))
import generated_artifact as ga
T("R27 non-bytes", lambda: ga.compare({"a":"x"},{"a":b"x"}))
T("R27b empty", lambda: ga.compare({}, {}).clean)
import gate_harness as gh
T("R-gh crash proves", lambda: gh.prove_suite_can_fail([gh.Case("c",{}, "deny")], invoke=lambda r,g,c: (_ for _ in ()).throw(RuntimeError("x")), broken_gate_path="b"))
import link_graph as lg
g=lg.build({"a":"app"},["a","b"],[lg.Edge("a","c",lg.CONTAINMENT)])
T("link_graph", lambda: (g.ghosts(), g.dangling(), g.orphans()))
T("link_graph empty", lambda: lg.build({}, [], []).summary())
import precondition_ledger as pl
T("R-pl", lambda: pl.gate(pl.establish_all([pl.Precondition("a", verify=lambda: True)])))
import owner_sweep as os_
T("R-os", lambda: os_.plan([os_.Candidate("d",0,9999)], max_age_seconds=1, is_alive=lambda p: False))
import peer_guard as pg
T("R-pg waiting", lambda: pg.assess(["r1"], peer="x", wait_seconds=60, waited_seconds=10))
import lazy_dependency as ld
T("R37", lambda: ld.Requirement("json", install_hint="x", attribute="nope").available())
import landed_assertion as la
T("R36 settle doc", lambda: hasattr(la,"settle"))
import held_removal as hrm
T("R3b incomplete keeps hold", lambda: hrm.observe(hrm.Hold("s","d","x",0,2),subject="s",decision="d",set_digest="x",complete=False,sources_read=["a"],named_sources=["a"],now=10))
