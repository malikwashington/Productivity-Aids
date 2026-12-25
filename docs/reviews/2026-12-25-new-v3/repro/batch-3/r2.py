import sys, os as _os
sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "..", "..", "..", "..", "new-v3", "capabilities"))
import submission_ledger as sl
L=sl.Ledger(); L.begin("k"); L.confirm("k","id1")
print("reconfirm", L.confirm("k","id2").remote_id)
import refusal_registry as rr
r=rr.registry(lambda:0.0); r=rr.refuse_next(r,"f",RuntimeError("x"))
print(rr.consume.__annotations__.get("return"))
import segment_prefix as sp
print(sp.under("x",".") , sp.under("", "a."))
