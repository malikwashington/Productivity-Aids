import sys, os as _os; sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "..", "..", "..", "..", "new-v3", "capabilities"))
def t(name, f):
    try: print(name,'=>',f())
    except Exception as e: print(name,'=> EXC',type(e).__name__,e)
import address_guard as ag
for a in ['::ffff:127.0.0.1','::ffff:10.0.0.1','::ffff:169.254.169.254','64:ff9b::7f00:1','2002:7f00:1::','::127.0.0.1','0:0:0:0:0:ffff:7f00:1']:
    t('ag '+a, lambda a=a: ag.address_problem([a], ag.Policy(allow_private=False)))
import attested_verdict as av
t('attest floor0', lambda: av.attest(eligible=0,judged=0,unjudgeable=0,failed=0,floor=0))
import approval_digest as ad
m=ad.Mark(digest=ad.digest_of({'a':1}),upstream={'x':'d1'})
t('approval upstream None', lambda: ad.state_of(m,{'a':1}))
import batch_envelope as be
t('row_id None vs ""', lambda: be.row_id('b',['a',None])==be.row_id('b',['a','']))
t('row_id sep', lambda: be.row_id('b',['a\x1fb'])==be.row_id('b',['a','b']))
t('row_id batch sep', lambda: be.row_id('b\x1ex',['y'])==be.row_id('b',['x\x1fy']) )
import json,time
ser=lambda d: json.dumps(d).encode()
for n in (2000,4000):
    s=time.time(); be.pack([{'i':i} for i in range(n)],max_rows=10**9,max_bytes=10**9,serialize=ser); print('pack',n,round(time.time()-s,2))
import blast_radius as br
t('blast 3 floor5', lambda: br.allowance(3, br.Rails(0.1,5,10)))
import canonical_json as cj
t('cj key collide', lambda: cj.canonical({1:'a','1':'b'}))
t('cj defaults True==1', lambda: cj.canonical({'k':True,'z':1},defaults={'k':1}))
t('cj big float', lambda: cj.encode({'x':1e300})[:30])
t('cj 2^53+1 float vs int', lambda: (cj.digest({'x':float(2**60)})==cj.digest({'x':2**60})))
import catalog_parity as cp, dead_definition as dd, dead_flag as df, clause_sync as cs, doc_claims as dc, exception_register as er, experiment_quarantine as eq, fidelity_ledger as fl, fitness_envelope as fe, effect_adjudication as ea, engine_attestation as en, checked_population as chp, descriptor_identity as di, coverage_denominator as cd
t('catalog_parity empty', lambda: cp.compare({},{},fields=['v']).ok)
t('dead_definition empty', lambda: dd.audit([],imports_from={}).ok)
t('dead_flag empty', lambda: df.audit([]).ok)
t('clause_sync no clauses', lambda: cs.audit({'a':'x'},[]).ok)
t('doc_claims no claims', lambda: dc.check('hello',exists=lambda p:False,population=lambda n:None).ok)
t('exception_register empty', lambda: er.check([],[]).ok)
t('quarantine empty tree', lambda: eq.check({},quarantined=['x']).ok)
t('fidelity verify empty', lambda: fl.verify(fl.record([],vocabulary=['r']),observed_units=[]).ok)
t('fe coverage empty honest', lambda: fe.coverage([]).honest)
t('effect empty', lambda: ea.adjudicate('',{'deploy.sh':'irreversible'}))
t('effect inspector subst', lambda: ea.adjudicate('echo $(deploy.sh)',{'deploy.sh':'irreversible'},inspectors=['echo']))
t('effect inspector bg', lambda: ea.adjudicate('echo hi & deploy.sh',{'deploy.sh':'irreversible'},inspectors=['echo']))
t('effect inspector backtick', lambda: ea.adjudicate('grep x `deploy.sh`',{'deploy.sh':'irreversible'},inspectors=['grep']))
t('engine only init', lambda: en.audit_engine(['{"type":"init"}']))
t('engine init no result want_model', lambda: en.audit_engine(['{"type":"init","model":"m1"}'],want_model='m1'))
t('checked_pop report empty', lambda: chp.report('x',[],[]))
t('di empty', lambda: di.compare({},{},reference='r',artifacts_present=lambda p:False).ok)
import chain_verify as cv
D=lambda i,p,prev: f'{i}:{p}:{prev}'
r0=cv.Record(0,'p0',None,D(0,'p0',None)); r1=cv.Record(1,'p1',r0.digest,D(1,'p1',r0.digest)); r2=cv.Record(2,'p2',r1.digest,D(2,'p2',r1.digest))
t('chain intact', lambda: cv.verify([r0,r1,r2]).status)
tam=cv.Record(1,'EVIL',r0.digest,r1.digest)
t('chain tampered payload', lambda: cv.verify([r0,tam,r2]).status)
t('chain ckpt beyond end', lambda: cv.verify([r0,r1,r2],from_checkpoint=50))
bad=cv.Record(2,'p2','wrong','zz')
t('chain ckpt beyond end w/ bad tail', lambda: cv.verify([r0,r1,bad],from_checkpoint=3).status)
import check_executed as ce
R=ce.Run
t('ce fail+success', lambda: ce.audit([R('t','c','completed','failure'),R('t','c','completed','success')],required=['t'],commit='c').ok)
t('ce success + inprogress', lambda: ce.audit([R('t','c','completed','success'),R('t','c','in-progress','')],required=['t'],commit='c').ok)
