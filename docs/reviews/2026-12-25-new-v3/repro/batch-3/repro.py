import sys, os as _os, datetime as dt
sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "..", "..", "..", "..", "new-v3", "capabilities"))
def t(label, fn):
    try: print(label, "->", fn())
    except Exception as e: print(label, "-> RAISED", type(e).__name__, e)

import rowset_fingerprint as rf
t("rf collision", lambda: rf.row_digest(["a|b","c"])==rf.row_digest(["a","b|c"]))
import itertools
rows=[("k%d"%i, v) for i,v in enumerate([0.1,0.2,0.3,0.7,0.9,0.31,0.17,0.33,0.4])]
ds=set()
for p in itertools.permutations(rows[:7]):
    ds.add(rf.fingerprint([list(r) for r in p],metric=1,width=1).digest)
t("rf order-dependent digests across permutations", lambda: len(ds))
# force one bucket: width=1 has 16 buckets; use rows hashed to same bucket
def same_bucket():
    from collections import defaultdict
    d=defaultdict(list)
    for i in range(400):
        r=("k%d"%i, 0.1*(i%7+1)/3)
        d[rf.row_digest(r)[:1]].append(list(r))
    b=max(d.values(), key=len); return b[:7]
b=same_bucket()
s=set()
for p in itertools.permutations(b):
    s.add(rf.fingerprint([list(r) for r in p],metric=1,width=1).digest)
t("rf same-bucket permutations distinct digests (expect 1)", lambda: len(s))
t("rf nan metric", lambda: rf.fingerprint([["a",float("nan")]],metric=1))
t("rf inf metric", lambda: rf.fingerprint([["a",float("inf")]],metric=1))

import router_reachability as rr
t("rr empty", lambda: rr.check([],resolves=lambda x: False).ok)
import scope_stamp as ss
t("ss str dim", lambda: ss.Scope({"estate":None,"catalog":"sales"}).filters())
import secret_sink as sk
v=sk.Vault(); v.record("tok","supersecret-value")
t("sink bytes", lambda: sk.check_outbound(b"x supersecret-value y", vault=v, sink="http"))
t("sink dict", lambda: sk.check_outbound({"a":"supersecret-value"}, vault=v, sink="http"))
t("sink str", lambda: sk.check_outbound("x supersecret-value", vault=v, sink="http"))
import stale_comment as sc
t("stale inline correct", lambda: sc.audit({"a.py":"timeout = 30  # 30 seconds\nretries = 5\n"}).ok)
t("stale inline wrong", lambda: sc.audit({"a.py":"timeout = 30  # 60 seconds\nx = 1\n"}).ok)
t("stale inline wrong last line", lambda: sc.audit({"a.py":"timeout = 30  # 60 seconds\n"}).ok)
import shrink_ratchet as sr
t("ratchet runtime None", lambda: sr.check(["a","b"],["a"],parsed=["a"],runtime=None).ok)
t("ratchet runtime differs", lambda: sr.check(["a","b"],["a"],parsed=["a"],runtime=["a","b"]).ok)
import set_manifest as sm
M=sm.Member
rec=sm.build([M("a","d1",3,"p/a")],set_id="s",built_from="x")
t("sm dup observed bad-then-good", lambda: sm.verify(rec,[M("a","BAD",3,"p/a"),M("a","d1",3,"p/a")]).ok)
t("sm dup observed good-then-bad", lambda: sm.verify(rec,[M("a","d1",3,"p/a"),M("a","BAD",3,"p/a")]).ok)
t("sm source_path changed", lambda: sm.verify(rec,[M("a","d1",3,"ELSEWHERE")]).ok)
import suppression_hygiene as sh
S=sh.Suppression; d=dt.date(2026,1,1)
r=sh.apply([("K","alpha")],[S("K","alpha","r","o",dt.date(2027,1,1)),S("K","zzz-never","r","o",dt.date(2027,1,1))],today=d)
t("sh shared key unused rule reported (expect problem)", lambda: r.problems)
import supersession_sweep as sw
t("sw C++", lambda: sw.sweep({"d.md":"Use C++ here"},[sw.Term("C++","Rust")]).hits)
t("sw empty exempt path", lambda: sw.sweep({"d.md":"old thing"},[sw.Term("old","new")],exempt_paths=[""]).hits)
t("sw empty term via sweep", lambda: len(sw.sweep({"d.md":"abc def"},[sw.Term("","x")]).hits))
import threshold_margin as tm
t("tm fractional", lambda: tm.load({"err":{"value":0.9,"margin":0.05}}))
th=tm.load({"x":{"value":"nan","margin":5}})
t("tm nan value", lambda: tm.evaluate(1e9, th["x"]).state)
t("tm nan observed", lambda: tm.evaluate(float("nan"), tm.Threshold("x",10.0,3.0)).state)
import translation_ledger as tl
t("tl empty emittable", lambda: tl.require_emittable(tl.new("s","v")))
import unfalsifiable_test as ut
t("ut isinstance", lambda: ut.audit({"t.py":"import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertIsInstance(1,int)\n"}).findings)
t("ut pytest raises", lambda: ut.audit({"t.py":"def test_a():\n    with pytest.raises(ValueError):\n        f()\n"}).findings)
good="def test_b():\n    assert 1\n"
t("ut syntax error skipped", lambda: ut.audit({"bad.py":"def test_x(:\n","good.py":good}).ok)
import unfilled_slot as us
t("us empty", lambda: us.sweep({}).ok)
t("us .in substring", lambda: [h.path for h in us.sweep({"src/report.index.html":"x","main.insert.py":"y"}).templates])
t("us html tag", lambda: len(us.sweep({"a.html":"<div>hi</div>"}).slots))
import verdict_tripwire as vt
t("vt empty", lambda: vt.assert_no_loosening([],reference=lambda c:c,candidate=lambda c:c,order=["a","b"]).safe)
import version_lock as vl
t("vl empty current", lambda: vl.assert_locked({}, {"a@1":"x","b@1":"y"}).ok)
import suite_floor as sf
t("sf empty", lambda: sf.check({}, {}).ok)
import review_hash as rh
t("rh set", lambda: rh.review_digest({"s":{"b","a","c","zz","yy"}},scope="x"))
import result_envelope as re_
t("re empty complete", lambda: re_.gather([], lambda k:(True,1)).complete)
import single_root as sr1
t("sr old folder", lambda: sr1.check({"n":["/data/folder/x"]},exists=lambda p:True))
import sql_identifier as si
t("si str idents", lambda: si.Query(identifiers="events").ident("e"))
import run_budget as rb
t("rb str prior", lambda: sorted(rb.open_budget("r",5,prior="ab").done))
import tool_schema as ts
t("ts stale unreachable", lambda: ts.VersionedSchemas("1").get("k", lambda k: {}))
import spec_loader as sl
t("sl dup json key", lambda: sl.load("a",'{"id":"a","k":1,"k":2}',known=["k"]))
import shrink_gate as sg
t("sg 0/0", lambda: sg.assess(0,0).state)
