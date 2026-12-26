import sys, os as _os; sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "..", "..", "..", "..", "new-v3", "capabilities"))
def t(name, f):
    try: print(name,'=>',f())
    except Exception as e: print(name,'=> EXC',type(e).__name__,e)
import decide_number as dn
s=dn.State()
s,a=dn.land(s,'b1',now=1.0); s,b=dn.land(s,'b2',now=2.0)
s2=dn.supersede(s,a,by=b,now=3.0)
t('supersede cycle', lambda: dn.supersede(s2,b,by=a,now=4.0).landed)
s3,n1=dn.land(s,'b1',now=5.0)
t('land same branch twice', lambda: (n1, [l.number for l in s3.landed]))
import decision_merge as dm
Row=dm.Row
ex=[Row('k',dm.APPROVED,{'t':'old'},fingerprint=dm.fingerprint_of({'t':'old'},['t']))]
prop=[Row('k',dm.PROPOSED,{'t':'new'})]
m1,o1=dm.merge(ex,prop,reviewed=['t'])
print('merge1',[(r.key,r.state,r.version,r.superseded_by) for r in m1])
m2,o2=dm.merge(m1,prop,reviewed=['t'])
print('merge2',[(r.key,r.state,r.version,r.superseded_by) for r in m2], o2)
m3,o3=dm.merge(m2,[Row('k',dm.PROPOSED,{'t':'newer'})],reviewed=['t'])
print('merge3',[(r.key,r.state,r.version,r.superseded_by) for r in m3])
import deploy_certify as dc
O=dc.Observation
obs=[O(0,'ok',100,5),O(100,'ok',100,5)]
t('certify past deadline', lambda: dc.certify([O(1000,'ok',1000,5),O(1100,'ok',1000,5)],submitted_at=0,terminal_good=['ok'],settle_seconds=90,deadline_seconds=120).status)
t('certify later bad ignored', lambda: dc.certify([O(0,'ok',0,5),O(100,'ok',0,5),O(120,'failed',0,5)],submitted_at=-1,terminal_good=['ok'],terminal_bad=['failed']).status)
import deterministic_archive as da, zipfile, io
z=da.build({'img.bin':b'\x89PNG\r\n\x1a\n\x00\r\x00'})
print('zip content', zipfile.ZipFile(io.BytesIO(z)).read('img.bin'))
import enumeration_anchor as ea
t('id anchor punctuation', lambda: ea.recount('See ADR-1: Title and ADR-1. Also ADR-2, ADR-2).', 'id:ADR-'))
import evaluated_scope as es
O2=es.Outcome
t('evaluated dup fail then pass', lambda: es.rollup([O2('x','fail'),O2('x','pass')],registered=['x']).failed)
t('evaluated dup registered', lambda: es.rollup([O2('x','pass')],registered=['x','x']))
import evidence_rollup as er
E=er.Evidence
t('rollup same source twice', lambda: er.rollup([E('a','v',0.7),E('a','v',0.7)]).band)
t('rollup single', lambda: er.rollup([E('a','v',0.7)]).band)
import experiment_quarantine as eq
t('quarantine submodule overblock', lambda: eq.check({'a.py':'import app.core\n'},quarantined=['app.experiments']).breaches)
import fail_closed_rollup as fc
R=fc.Result
t('fcr dup allow then deny', lambda: fc.combine([R('r','allow'),R('r','deny','bad')],expected=['r']).outcome)
t('fcr dup deny then allow', lambda: fc.combine([R('r','deny','bad'),R('r','allow')],expected=['r']).outcome)
import field_allowlist as fa
t('allowlist Email', lambda: fa.screen({'Email':'x'},honoured=['Email']))
t('allowlist userId', lambda: fa.screen({'userId':'x'},honoured=['userId','tenantId']))
import freshness_window as fw
from datetime import datetime,timedelta,timezone
now=datetime(2026,1,1,tzinfo=timezone.utc)
t('fw future newest', lambda: fw.assess(now+timedelta(days=30),now=now,window=timedelta(days=1)).state)
import gap_register as gr
r=gr.empty('DEC',width=2)
r2,i1=gr.open_item(r,'a',owner='o'); r3,i2=gr.open_item(r2,'b',owner='o')
print('gap ids',i1,i2,r2.prefix,r2.width)
import gate_command as gc, tempfile, os, pathlib
d=tempfile.mkdtemp()
pathlib.Path(d,'hooks.json').write_text('{"hooks": [ {"command": "true"} ')
pathlib.Path(d,'ok.json').write_text('{"hooks": [ {"command": "true"} ]}')
t('gate tree malformed json', lambda: [ (f.label.split('/')[-1],f.reason[:30]) for f in gc.check_registration_tree(pathlib.Path(d))])
os.chmod(os.path.join(d,'ok.json'),0)
t('gate tree unreadable', lambda: gc.check_registration_tree(pathlib.Path(d)))
import config_cache_key as ck
print('hashseed')
import absence_verdict as ab
S=ab.Source
nan=float('nan')
t('absence nan sla', lambda: ab.proven_absent([S('a',100.0,False)],key_resolves=lambda:True,now=10**9,sla_seconds=nan).state)
t('absence nan read', lambda: ab.proven_absent([S('a',nan,False)],key_resolves=lambda:True,now=100.0,sla_seconds=10).state)
import artifact_evidence as ae, pathlib
root=pathlib.Path(d)
t('ae non-dict entry', lambda: ae.verify({'artifacts':{'ok.json':'abc'}},root=root))
t('ae traversal', lambda: ae.verify({'artifacts':{'../../../../etc/hosts':{'sha256':'x','bytes':0}}},root=root))
import fixture_provenance as fp
t('fixture synthetic ignored', lambda: fp.audit({'f.txt':'plain'},declarations={'f.txt':fp.Provenance('prod export',synthetic=False)}).ok)
import clause_sync as cs
t('cs overlap', lambda: cs.validate_clauses([cs.Clause('c','.*')],control='x'))
