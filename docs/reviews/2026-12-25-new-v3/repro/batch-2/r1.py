import sys, os as _os; sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "..", "..", "..", "..", "new-v3", "capabilities"))
import math
def T(name, f):
    try: print(name, "->", f())
    except BaseException as e: print(name, "-> RAISED", type(e).__name__, str(e)[:120])
import harness_reachability as hr, ignore_contract as ic
T("R1a hr anchored /build", lambda: hr.check(["build/run.sh"], tracked=["build/run.sh"], ignore_patterns=["/build"]).ok)
T("R1b hr unanchored build", lambda: hr.check(["build/run.sh"], tracked=["build/run.sh"], ignore_patterns=["build"]).ok)
T("R1c hr '*.log' vs dir/x.log", lambda: hr.check(["a/b.log"], tracked=["a/b.log"], ignore_patterns=["*.log"]).ok)
T("R1d hr negation '!keep.log'+'*.log'", lambda: hr.check(["keep.log"], tracked=["keep.log"], ignore_patterns=["*.log","!keep.log"]).ok)
T("R1e ic anchored /build", lambda: [v.kind for v in ic.scan(["build/run.sh"], ignore_patterns=["/build"])])
T("R1f ic .env.example", lambda: [(v.path,v.kind) for v in ic.scan([".env.example","config/.env.sample","app.env"])])
T("R1g ic negation order (neg before ignore)", lambda: [v.kind for v in ic.scan(["a.log"], ignore_patterns=["*.log"], negations=["a.log"])])
import headroom as h
T("R2 headroom nan used", lambda: h.measure(float('nan'), 100, bands=h.Bands(.8,.95)).band)
T("R2b headroom nan ceiling", lambda: h.measure(50, float('nan'), bands=h.Bands(.8,.95)).band)
T("R2c headroom inf used", lambda: h.measure(float('inf'), 100, bands=h.Bands(.8,.95)).band)
import held_removal as hrm
T("R3 held_removal no named sources", lambda: hrm.observe(hrm.Hold("s","d","x",0,2),subject="s",decision="d",set_digest="x",complete=True,sources_read=[],named_sources=[],now=10).action)
import history_sweep as hs
T("R4 dup declared", lambda: hs.adjudicate([], declared_revisions=["a","a"], scanned_revisions=["a"]).describe())
T("R4b findings outside declared", lambda: hs.adjudicate([hs.Finding("zzz","p","k")], declared_revisions=["a"], scanned_revisions=["a"]).status)
import hook_liveness as hl
T("R5 nan at", lambda: hl.check(hl.Heartbeat("g","1",float('nan'),0), now=100, max_age_seconds=10).state)
T("R5b nan max_age", lambda: hl.check(hl.Heartbeat("g","1",0,0), now=100, max_age_seconds=float('nan')).state)
T("R5c ran_checks 0", lambda: hl.check(hl.Heartbeat("g","1",95,0), now=100, max_age_seconds=10))
T("R5d check_all key vs name", lambda: hl.check_all({"guardA": hl.Heartbeat("guardB","1",99,3)}, expected=["guardA"], now=100, max_age_seconds=10))
import issue_catalogue as ik
c=ik.Catalogue({"BAD":ik.Declared(ik.ERROR,"bad"), "NOTE":ik.Declared(ik.INFO,"note")})
T("R7 status_for error w/o status", lambda: c.status_for([c.raise_for("BAD")]))
T("R7b blocking", lambda: len(c.blocking([c.raise_for("BAD")])))
T("R7c Issue default dict shared", lambda: ik.Issue("a","error","m").detail is ik.Issue("b","error","m").detail)
T("R7d msg with brace literal", lambda: ik.Catalogue({"X":ik.Declared(ik.ERROR,"use {} for sets")}))
import junit_gate as jg
nested='<testsuites><testsuite name="p" tests="10" failures="0" skipped="0"><testsuite name="c" tests="4" failures="0" skipped="0"/></testsuite></testsuites>'
T("R8 nested", lambda: jg.audit({"a":nested}).tests)
nested2='<testsuite name="p" tests="10"><testsuite name="c" tests="4"/></testsuite>'
T("R8b nested root testsuite", lambda: jg.audit({"a":nested2}).tests)
sk='<testsuite tests="3" failures="0"><testcase name="a"><skipped/></testcase><testcase name="b"><skipped/></testcase><testcase name="c"><skipped/></testcase></testsuite>'
T("R8c skipped children, no attr", lambda: jg.audit({"a":sk}).describe())
T("R8d inf attr", lambda: jg.audit({"a":'<testsuite tests="inf"/>'}))
T("R8e disabled attr", lambda: jg.audit({"a":'<testsuite tests="3" disabled="3"/>'}).status)
import key_fitness as kf
T("R32 empty rows", lambda: kf.check([], key_columns=["id"], declared_by="x").ok)
T("R32b unhashable", lambda: kf.check([{"id":[1]}], key_columns=["id"], declared_by="x").ok)
T("R32c 1 vs True", lambda: kf.check([{"id":1},{"id":True}], key_columns=["id"], declared_by="x").defects)
import keyed_random as kr
a=kr.stream_for("a\x1fb", key="c", purpose="").random(); b=kr.stream_for("a", key="b\x1fc", purpose="").random()
T("R9 collision", lambda: a==b)
T("R9b 1 vs '1'", lambda: kr.stream_for("s",key=1).random()==kr.stream_for("s",key="1").random())
import loosening_audit as la
T("R10 timeout-minutes", lambda: la.audit([("f","timeout-minutes: 5","timeout-minutes: 90")],[la.Knob("timeout",la.UP)]))
T("R10b negative", lambda: la.audit([("f","max_retries = -1","max_retries = 5")],[la.Knob("max_retries",la.DOWN)]))
T("R10c unlimited -1 as 'retries: 3 -> retries: -1'", lambda: la.audit([("f","retries: 3","retries: -1")],[la.Knob("retries",la.UP)]))
T("R10d dup knob", lambda: la.audit([("f","Timeout: 5","Timeout: 9")],[la.Knob("Timeout",la.UP),la.Knob("timeout",la.DOWN)]))
