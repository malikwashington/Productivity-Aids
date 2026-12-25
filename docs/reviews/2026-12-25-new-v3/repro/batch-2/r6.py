import sys, os as _os, random; sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "..", "..", "..", "..", "new-v3", "capabilities"))
import parent_forest as pf
random.seed(1); bad=0
for trial in range(3000):
    n=random.randint(1,9); nodes=[str(i) for i in range(n)]
    po={x:(random.choice(nodes+[None,"ghost"])) for x in nodes}
    f=pf.Forest(po)
    # naive
    res={k:(v if v in po and v!=k else None) for k,v in po.items()}
    naive_root={}; naive_cyc=set()
    for s in nodes:
        seen=[]; cur=s
        while cur is not None and cur not in seen:
            seen.append(cur); cur=res[cur]
        if cur is None: naive_root[s]=seen[-1]
        else:
            naive_root[s]=None
            naive_cyc.update(seen[seen.index(cur):])
    if f.root_of!=naive_root or set(f.cycles)!=naive_cyc:
        bad+=1
        if bad<3: print("MISMATCH",po,f.root_of,naive_root,f.cycles,naive_cyc)
print("mismatches",bad)
