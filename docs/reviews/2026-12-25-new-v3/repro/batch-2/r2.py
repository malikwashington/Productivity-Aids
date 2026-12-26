import sys, os as _os; sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "..", "..", "..", "..", "new-v3", "capabilities"))
def T(name, f):
    try: print(name, "->", f())
    except BaseException as e: print(name, "-> RAISED", type(e).__name__, str(e)[:140])
import merge_lint as ml
T("R11a string with --", lambda: [f.kind for f in ml.lint({"m":"merge into t using s on t.k=s.k when matched then update set note='--' when not matched by source then delete"})])
T("R11a2 control (no dashes)", lambda: [f.kind for f in ml.lint({"m":"merge into t using s on t.k=s.k when matched then update set note='x' when not matched by source then delete"})])
T("R11b partition", lambda: [f.kind for f in ml.lint({"o":"insert overwrite table t partition (dt='1') (a,b) select a,b from s"})])
T("R11b2 partition only", lambda: [f.kind for f in ml.lint({"o":"insert overwrite table t partition (dt) select a,b from s"})])
T("R11c empty", lambda: ml.lint({}))
T("R11d replace()", lambda: [(f.kind,f.severity) for f in ml.lint({"m":"merge into t using (select replace(x,'a','b') x from s) s on t.k=s.x when matched then update set v=1"})])
T("R11e '/*' in string", lambda: [f.kind for f in ml.lint({"m":"merge into t using s on t.k=s.k when matched then update set a='/*' when not matched by source then delete -- */"})])
import monolith_pin as mp
src="def f(x=1):\n    return x\nX=1\n"
p=mp.pin(src)
T("R12 pin", lambda: p.definitions)
T("R12b syntax err", lambda: mp.pin("def (:"))
T("R12c dup def", lambda: mp.diff(mp.pin("def f():\n  return 1\ndef f():\n  return 2\n"), mp.pin("def f():\n  return 99\ndef f():\n  return 2\n")))
T("R12d aug/tuple keys", lambda: mp.pin("a, b = 1, 2\nc += 1\n").module_keys)
import nested_budget as nb
T("R13 equal", lambda: nb.audit(nb.Budget("o",60,1,(nb.Budget("c",60),))).findings)
T("R13b equal w/ repeats 3 inner", lambda: nb.audit(nb.Budget("o",90,1,(nb.Budget("c",30,3),))).findings)
T("R13c negative seconds leaf", lambda: nb.audit(nb.Budget("o",-5)).findings)
T("R13d nan", lambda: nb.audit(nb.Budget("o",float('nan'),1,(nb.Budget("c",60),))).findings)
T("R13e per child understated", lambda: nb.audit(nb.Budget("o",10,1,(nb.Budget("a",100),nb.Budget("b",100)),applies_per_child=True)).findings)
import one_way_verb as ow
T("R14 future approval", lambda: ow.adjudicate([ow.Step("drop",True)], evidence={"drop":2}, now=100, approved_at=500, cooling_seconds=0))
T("R14b future approval w/ cooling", lambda: ow.adjudicate([ow.Step("drop",True)], evidence={"drop":2}, now=100, approved_at=500, cooling_seconds=60).withheld)
T("R14c bool evidence", lambda: ow.adjudicate([ow.Step("r",False)], evidence={"r":True}, now=1, approved_at=0).executable)
T("R14d empty steps", lambda: ow.adjudicate([], evidence={}, now=1, approved_at=0))
import oracle_independence as oi
T("R15a sys.path", lambda: oi.faults("import sys\nsys.path.insert(0,'x')\n", allowed_top_level=frozenset({'sys'})))
T("R15b from sys import path", lambda: oi.faults("from sys import path\npath.insert(0,'x')\n", allowed_top_level=frozenset({'sys'})))
T("R15c alias", lambda: oi.faults("import sys as s\ns.path.insert(0,'x')\n", allowed_top_level=frozenset({'sys'})))
T("R15d subprocess", lambda: oi.faults("import subprocess\nsubprocess.run(['python','-c','1'])\n", allowed_top_level=oi.stdlib_names()))
T("R15e getattr builtin", lambda: oi.faults("f=getattr(__builtins__,'ev'+'al')\nf('1')\n", allowed_top_level=oi.stdlib_names()))
import parameter_registry as pr
from datetime import date
T("R16 future open row", lambda: pr.resolve([pr.Row("k","5","int",date(2099,1,1),None)], required={"k":"int"}).values)
T("R16b None value string", lambda: pr.resolve([pr.Row("k",None,"string")], required={"k":"string"}).values)
T("R16c nan float", lambda: pr.resolve([pr.Row("k","nan","float")], required={"k":"float"}).values)
T("R16d empty required", lambda: pr.resolve([], required={}))
import parameter_contract as pc
T("R16e default sentinel", lambda: pc.resolve({}, [pc.Parameter("a", False, "CHANGEME")]))
T("R16f lowercase sentinel", lambda: pc.check({"a":"changeme"}, [pc.Parameter("a")]).ok)
T("R16g 'TODO: x' sentinel", lambda: pc.check({"a":"TODO: set"}, [pc.Parameter("a")]).ok)
import path_budget as pb
T("R17 unicode collide", lambda: (pb.shorten("文档",budget=50), pb.shorten("报告",budget=50)))
T("R17b 'a b' vs 'a_b'", lambda: (pb.shorten("a b",budget=50), pb.shorten("a_b",budget=50)))
T("R17c fits but altered", lambda: pb.shorten("my report (final).txt", budget=100))
T("R17d long", lambda: pb.shorten("x"*100+".csv", budget=40, extension=".csv"))
import plan_status as ps
T("R18a vague substring", lambda: [f.kind for f in ps.check({"a.md":"status: deferred\ndate: 2026-01-01\ncloses-when: exists src/soonest_module.py\n"}, resolves=lambda c: False, today="2026-12-25").findings])
T("R18b empty files", lambda: ps.check({}, resolves=lambda c: True, today="2026-12-25").ok)
T("R18c bad today fmt", lambda: [f.kind for f in ps.check({"a.md":"status: open\ndate: 2026-12-30\n"}, resolves=lambda c: True, today="2026-9-1").findings])
T("R18d invalid calendar date", lambda: [f.kind for f in ps.check({"a.md":"status: open\ndate: 2026-13-45\n"}, resolves=lambda c: True, today="2026-12-25").findings])
T("R18e md bold", lambda: [f.kind for f in ps.check({"a.md":"**Status:** open\n"}, resolves=lambda c: True, today="2026-12-25").findings])
