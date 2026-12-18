import company_access as ca
"""Conservative, reversible human review of statement overlap and transfers."""
from collections import Counter, defaultdict
from datetime import date,timedelta
from decimal import Decimal, InvalidOperation
import json, unicodedata
from orchestration import uid,now

class ReconciliationError(ValueError): pass

def migrate(c):
    c.execute('''CREATE TABLE IF NOT EXISTS ei_reconciliation_decisions(id TEXT PRIMARY KEY,company_id TEXT NOT NULL REFERENCES companies(id),kind TEXT NOT NULL CHECK(kind IN ('redundant','transfer')),left_id TEXT NOT NULL,right_id TEXT NOT NULL,left_run TEXT NOT NULL,right_run TEXT NOT NULL,actor TEXT NOT NULL REFERENCES users(username),reason TEXT NOT NULL,created_at TEXT NOT NULL,revoked_at TEXT)''')
    c.execute('CREATE INDEX IF NOT EXISTS ei_reconciliation_company ON ei_reconciliation_decisions(company_id,kind,revoked_at)')

def exists(c): return bool(c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ei_reconciliation_decisions'").fetchone())
def active(c,company,kind=None):
    if not exists(c): return []
    return [dict(r) for r in c.execute('SELECT * FROM ei_reconciliation_decisions WHERE company_id=? AND revoked_at IS NULL'+(' AND kind=?' if kind else ''),(company,kind) if kind else (company,))]
def norm(s): return ' '.join(unicodedata.normalize('NFKC',s or '').casefold().split())
def fingerprint(t): return (t['transaction_date'],Decimal(t['amount_decimal']),norm(t['original_description']))
def documents(c,actor,company):
    if not ca.allowed(c,actor,company): raise ReconciliationError('Empresa não encontrada.')
    docs={r['id']:dict(r) for r in c.execute('''SELECT d.id,d.original_filename,d.bank_id,d.statement_start,d.statement_end,b.code,b.label,r.id run FROM ei_statement_documents d JOIN banks b ON b.id=d.bank_id AND b.company=d.company_id JOIN ei_processing_batches p ON p.id=d.batch_id AND p.company_id=d.company_id AND p.bank_id=d.bank_id JOIN ei_extraction_runs r ON r.id=(SELECT id FROM ei_extraction_runs WHERE document_id=d.id AND method!='ai_recovery' ORDER BY started_at DESC,id DESC LIMIT 1) WHERE d.company_id=? AND (d.created_by=? AND p.created_by=? OR ?) AND b.active=1 AND d.status='reconciled' AND r.status='completed' AND NOT EXISTS(SELECT 1 FROM ei_extraction_issues i WHERE i.document_id=d.id AND (i.extraction_run_id=r.id OR i.extraction_run_id IS NULL) AND i.status='open' AND i.severity IN ('error','blocking'))''',(company,actor,actor,ca.shared(c,company)))}
    for d in docs.values(): d['rows']=[]
    for row in c.execute('SELECT t.* FROM ei_extracted_transactions t JOIN ei_statement_documents d ON d.id=t.document_id WHERE d.company_id=?',(company,)):
        d=docs.get(row['document_id']);
        if d and d['run']==row['extraction_run_id']: d['rows'].append(dict(row))
    for k,d in list(docs.items()):
        try:
            dates=[date.fromisoformat(r['transaction_date']) for r in d['rows']]; a=date.fromisoformat(d['statement_start']); b=date.fromisoformat(d['statement_end'])
            if not dates or not a<=min(dates)<=max(dates)<=b or any(r['is_candidate'] or r['currency']!='BRL' or r['extraction_origin']=='ai' or not Decimal(r['amount_decimal']).is_finite() or not Decimal(r['amount_decimal']) or r['direction']!=('credit' if Decimal(r['amount_decimal'])>0 else 'debit') for r in d['rows']): raise ValueError()
        except (ValueError,TypeError,InvalidOperation): del docs[k]
    return docs

def redundant(a,b):
    return a['id']!=b['id'] and a['bank_id']==b['bank_id'] and b['statement_start']<=a['statement_start']<=a['statement_end']<=b['statement_end'] and Counter(fingerprint(r) for r in a['rows'])==Counter(fingerprint(r) for r in b['rows'] if a['statement_start']<=r['transaction_date']<=a['statement_end'])
def protected(c,doc):
    if not exists(c): return False
    return bool(c.execute('''SELECT 1 FROM ei_reconciliation_decisions WHERE revoked_at IS NULL AND ((kind='redundant' AND (left_id=? OR right_id=?)) OR (kind='transfer' AND (left_run IN (SELECT id FROM ei_extraction_runs WHERE document_id=?) OR right_run IN (SELECT id FROM ei_extraction_runs WHERE document_id=?))))''',(doc,doc,doc,doc)).fetchone())
def excluded(c,actor,company):
    dec=active(c,company,'redundant');
    if not dec: return set()
    docs=documents(c,actor,company); out=set()
    for x in dec:
        a,b=docs.get(x['left_id']),docs.get(x['right_id'])
        if a and b and a['run']==x['left_run'] and b['run']==x['right_run'] and redundant(a,b): out.add(a['id'])
    return out

def describe(d,t): return dict(id=t['id'],document=d['id'],filename=d['original_filename'],bank=d['label'] or d['code'],date=t['transaction_date'],amount=t['amount_decimal'],description=t['original_description'],reference=t['reference'])
def overview(c,actor,company):
    docs=documents(c,actor,company); dec=active(c,company); ignored=excluded(c,actor,company); overlaps=[]; transfers=[]; dup=[]; limit=300; truncated=False
    def append(target,row):
        nonlocal truncated
        if len(target)<limit: target.append(row)
        else: truncated=True
    groups=defaultdict(list); index=defaultdict(list)
    for d in docs.values():
        if d['id'] in ignored: continue
        groups[d['bank_id']].append(d)
        for t in d['rows']:
            index[(t['transaction_date'],Decimal(t['amount_decimal']))].append((d,t))
        same=defaultdict(list)
        for t in d['rows']: same[fingerprint(t)].append(t)
        for matches in same.values():
            if len(matches)>1: append(dup,{'count':len(matches),'transaction':describe(d,matches[0])})
    for group in groups.values():
        group.sort(key=lambda d:d['statement_start'])
        for i,a in enumerate(group):
            for b in group[i+1:]:
                if b['statement_start']>a['statement_end']: break
                common=sum((Counter(fingerprint(t) for t in a['rows']) & Counter(fingerprint(t) for t in b['rows'])).values())
                append(overlaps,{'left':a['id'],'right':b['id'],'left_name':a['original_filename'],'right_name':b['original_filename'],'left_period':[a['statement_start'],a['statement_end']],'right_period':[b['statement_start'],b['statement_end']],'matches':common,'left_redundant':redundant(a,b),'right_redundant':redundant(b,a)})
    matched={i for x in dec if x['kind']=='transfer' for i in (x['left_id'],x['right_id'])}
    for (dt,v),rows in index.items():
        if v>=0: continue
        for d,t in rows:
            if t['id'] in matched: continue
            for offset in (-1,0,1):
                try: nearby=(date.fromisoformat(dt)+timedelta(days=offset)).isoformat()
                except OverflowError: continue
                for e,u in index.get((nearby,-v),[]):
                    if e['bank_id']==d['bank_id'] or u['id'] in matched: continue
                    append(transfers,{'left':describe(d,t),'right':describe(e,u),'days':abs(offset)})
                    if len(transfers)>=limit: break
                if len(transfers)>=limit: break
            if len(transfers)>=limit: truncated=True; break
        if len(transfers)>=limit: break
    return dict(overlaps=overlaps,transfers=transfers,duplicates=dup,decisions=dec,truncated=truncated)

def decide(c,actor,company,kind,left,right,reason):
    if not ca.allowed(c,actor,company,mode="approve"):raise ReconciliationError("Sem permissão para confirmar conciliação.")
    if not all(isinstance(v,str) for v in (kind,left,right,reason)) or not 5<=len(reason.strip())<=500 or left==right: raise ReconciliationError('Informe justificativa de 5 a 500 caracteres.')
    docs=documents(c,actor,company); decisions=active(c,company); ignored=excluded(c,actor,company)
    if kind=='redundant':
        a,b=docs.get(left),docs.get(right)
        if not a or not b or not redundant(a,b) or protected(c,left) or protected(c,right): raise ReconciliationError('Redundância integral não comprovada ou documento já vinculado.')
        if c.execute("SELECT 1 FROM ei_accounting_entries WHERE document_id=? AND decision_status='approved'",(left,)).fetchone() or c.execute("SELECT 1 FROM ei_export_items i JOIN ei_accounting_entries e ON e.id=i.entry_id WHERE e.document_id=? AND i.active=1",(left,)).fetchone(): raise ReconciliationError('Documento possui aprovação ou exportação ativa.')
    elif kind=='transfer':
        tx={t['id']:(d,t) for d in docs.values() if d['id'] not in ignored for t in d['rows']}
        if left not in tx or right not in tx: raise ReconciliationError('Movimentação indisponível.')
        a,t=tx[left]; b,u=tx[right]
        if a['bank_id']==b['bank_id'] or Decimal(t['amount_decimal'])>=0 or Decimal(t['amount_decimal'])!=-Decimal(u['amount_decimal']) or abs((date.fromisoformat(t['transaction_date'])-date.fromisoformat(u['transaction_date'])).days)>1: raise ReconciliationError('Transferência incompatível.')
        if c.execute('SELECT COUNT(*) FROM ei_export_items WHERE active=1 AND transaction_id IN (?,?)',(left,right)).fetchone()[0]>1: raise ReconciliationError('Ambas as pontas já foram exportadas. Confira os lotes e estornos antes de vincular.')
        if any(x['kind']=='transfer' and {left,right}&{x['left_id'],x['right_id']} for x in decisions): raise ReconciliationError('Movimentação já vinculada.')
    else: raise ReconciliationError('Tipo inválido.')
    ident=uid(); c.execute('INSERT INTO ei_reconciliation_decisions VALUES(?,?,?,?,?,?,?,?,?,?,NULL)',(ident,company,kind,left,right,a['run'],b['run'],actor,reason.strip(),now())); audit(c,actor,company,'reconciliation_confirmed',ident); return ident

def audit(c,actor,company,event,ident): c.execute('INSERT INTO ei_audit_events(id,company_id,actor,event_type,detail_json,occurred_at) VALUES(?,?,?,?,?,?)',(uid(),company,actor,event,json.dumps({'decision_id':ident}),now()))
def revoke(c,actor,company,ident,reason):
    if not ca.allowed(c,actor,company,mode="approve"):raise ReconciliationError("Sem permissão para revogar conciliação.")
    documents(c,actor,company)
    if not isinstance(reason,str) or not 5<=len(reason.strip())<=500: raise ReconciliationError('Informe justificativa.')
    row=c.execute('SELECT * FROM ei_reconciliation_decisions WHERE id=? AND company_id=? AND revoked_at IS NULL',(ident,company)).fetchone()
    if row and row['kind']=='transfer' and c.execute('SELECT 1 FROM ei_export_items WHERE active=1 AND transaction_id IN (?,?)',(row['left_id'],row['right_id'])).fetchone(): raise ReconciliationError('Cancele o lote de exportação ativo antes de revogar a transferência.')
    if not c.execute('UPDATE ei_reconciliation_decisions SET revoked_at=? WHERE id=? AND company_id=? AND revoked_at IS NULL',(now(),ident,company)).rowcount: raise ReconciliationError('Decisão não encontrada.')
    c.execute('INSERT INTO ei_audit_events(id,company_id,actor,event_type,detail_json,occurred_at) VALUES(?,?,?,?,?,?)',(uid(),company,actor,'reconciliation_revoked',json.dumps({'decision_id':ident,'reason':reason}),now()))
