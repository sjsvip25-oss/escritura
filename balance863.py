"""Whole-transaction reservations. All mutations run under BEGIN IMMEDIATE."""
import json,time,uuid
from collections import defaultdict
import company_access as ca
from accounting import AccountingService,AccountingError
from balance86 import simulate,cents
from balance861 import Guard

class ReservationError(AccountingError): pass
TTL=30*60

def migrate(c):
    c.execute('''CREATE TABLE IF NOT EXISTS ei_balance863_batches(id TEXT PRIMARY KEY,company TEXT NOT NULL REFERENCES companies(id),version_id TEXT NOT NULL REFERENCES ei_balance86_versions(id),actor TEXT NOT NULL REFERENCES users(username),expires INTEGER NOT NULL,status TEXT NOT NULL CHECK(status IN ('reserved','released','applied')),reason TEXT NOT NULL,created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
    c.execute('''CREATE TABLE IF NOT EXISTS ei_balance863_items(batch TEXT NOT NULL REFERENCES ei_balance863_batches(id),tx TEXT NOT NULL REFERENCES ei_extracted_transactions(id),code TEXT NOT NULL,amount INTEGER NOT NULL CHECK(amount>0),snapshot TEXT NOT NULL,PRIMARY KEY(batch,tx))''')
    c.execute('CREATE INDEX IF NOT EXISTS ei_balance863_tx ON ei_balance863_items(tx)')
    c.execute('CREATE INDEX IF NOT EXISTS ei_balance863_company ON ei_balance863_batches(company,status,expires)')

def active(c,company,version=None):
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='ei_balance863_batches'").fetchone():return []
    return list(c.execute('''SELECT i.*,b.actor,b.expires,b.version_id FROM ei_balance863_items i JOIN ei_balance863_batches b ON b.id=i.batch WHERE b.company=? AND b.status='reserved' AND b.expires>? AND (? IS NULL OR b.version_id=?)''',(company,int(time.time()),version,version)))

def invalidate(c,company,month):
    c.execute("UPDATE ei_balance863_batches SET status='released' WHERE company=? AND status='reserved' AND version_id IN (SELECT id FROM ei_balance86_versions WHERE company=? AND month=?)",(company,company,month))

def reason(body):
    r=body.get('reason')
    if body.get('confirmed') is not True or not isinstance(r,str) or not 10<=len(r.strip())<=500:raise ReservationError('Confirme a operação e justifique (10 a 500 caracteres).')
    return r.strip()

def context(c,actor,company,ident):
    v=c.execute('SELECT * FROM ei_balance86_versions WHERE id=? AND company=?',(ident,company)).fetchone()
    if not v:raise ReservationError('Balancete não encontrado.')
    g=Guard(c,actor,company);ctx=g.context(v['month'],v['chart'])
    if not ctx or ctx['version']!=ident:raise ReservationError('Ative a proteção no balancete atual antes de reservar ou aplicar.')
    return v,g,ctx

def reserve(c,actor,company,ident,body):
    ca.require(c,actor,company,mode='approve');why=reason(body)
    v,g,ctx=context(c,actor,company,ident)
    items=body.get('items')
    if not isinstance(items,list) or not 1<=len(items)<=600 or any(not isinstance(i,dict) or not isinstance(i.get('id'),str) or not isinstance(i.get('code'),str) or type(i.get('amount'))!=int for i in items) or len({i['id'] for i in items})!=len(items):raise ReservationError('Selecione de 1 a 600 movimentos inteiros distintos.')
    r=simulate(c,actor,company,ident,'whole',baseline='before_bank');by={x['id']:x for x in r['rows'] if x['status']=='covered'}
    batch=uuid.uuid4().hex;expires=int(time.time())+TTL;svc=AccountingService(c,actor);saved=[]
    for i in items:
        m=by.get(i['id'])
        if not m or i['code']!=m['code'] or i['amount']!=m['amount']:raise ReservationError('Proposta mudou. Simule novamente antes de reservar.')
        tx=c.execute('SELECT * FROM ei_extracted_transactions WHERE id=?',(m['id'],)).fetchone();doc=svc._document(tx['document_id'],mode='approve');run=svc._run(doc)
        if doc['company_id']!=company or run!=tx['extraction_run_id'] or cents(tx['amount_decimal'])!=m['amount']:raise ReservationError('Origem da movimentação alterada.')
        a=abs(m['amount']);amount=f'{a//100}.{a%100:02d}';bank=doc['bank_code'];d,cr=(bank,m['code']) if m['amount']>0 else (m['code'],bank)
        g.validate(v['chart'],bank,tx,[('debit',d,amount),('credit',cr,amount)])
        snap=dict(id=m['id'],document=doc['id'],run=run,bank=bank,date=tx['transaction_date'],description=tx['original_description'],page=tx['source_page'],source_order=tx['source_order'],amount=m['amount'],code=m['code'],debit=d,credit=cr)
        saved.append(snap)
    c.execute('INSERT INTO ei_balance863_batches(id,company,version_id,actor,expires,status,reason) VALUES(?,?,?,?,?,\'reserved\',?)',(batch,company,ident,actor,expires,why))
    for s in saved:c.execute('INSERT INTO ei_balance863_items VALUES(?,?,?,?,?)',(batch,s['id'],s['code'],abs(s['amount']),json.dumps(s,ensure_ascii=False)))
    svc.audit(company,'balance863_reserved',dict(batch=batch,version=ident,count=len(saved),expires=expires,reason=why))
    return dict(id=batch,expires=expires,items=saved)

def list_batches(c,actor,company,ident):
    ca.require(c,actor,company,mode='read')
    if not c.execute('SELECT 1 FROM ei_balance86_versions WHERE id=? AND company=?',(ident,company)).fetchone():raise ReservationError('Balancete não encontrado.')
    out=[]
    for b in c.execute('SELECT * FROM ei_balance863_batches WHERE company=? AND version_id=? ORDER BY created DESC,id LIMIT 100',(company,ident)):
        if not ca.shared(c,company) and b['actor']!=actor:continue
        d=dict(b);d['status']='expired' if b['status']=='reserved' and b['expires']<=int(time.time()) else b['status'];d['items']=[json.loads(x[0]) for x in c.execute('SELECT snapshot FROM ei_balance863_items WHERE batch=? ORDER BY tx',(b['id'],))];out.append(d)
    return out

def transition(c,actor,company,batch,body):
    ca.require(c,actor,company,mode='approve');why=reason(body);action=body.get('action')
    b=c.execute('SELECT * FROM ei_balance863_batches WHERE id=? AND company=?',(batch,company)).fetchone()
    if not b or b['status']!='reserved' or b['expires']<=int(time.time()):raise ReservationError('Reserva inexistente, encerrada ou expirada.')
    if b['actor']!=actor:
        if action!='release':raise ReservationError('Somente o autor pode aplicar a reserva.')
        ca.require(c,actor,company,mode='manage')
    svc=AccountingService(c,actor)
    if action=='release':
        c.execute("UPDATE ei_balance863_batches SET status='released' WHERE id=?",(batch,));svc.audit(company,'balance863_released',dict(batch=batch,reason=why));return {'status':'released'}
    if action!='apply':raise ReservationError('Ação inválida.')
    v,g,ctx=context(c,actor,company,b['version_id']);items=[json.loads(x[0]) for x in c.execute('SELECT snapshot FROM ei_balance863_items WHERE batch=? ORDER BY tx',(batch,))]
    # Release own reservation within the same write transaction only; rollback restores it on any failure.
    c.execute("UPDATE ei_balance863_batches SET status='applied' WHERE id=?",(batch,))
    # Recheck identity against current memory, not the old suggestion. Re-optimization may select a different valid combination, so check identity + coverage rather than membership of a new optimum.
    from balance862 import identify,lookup
    learned=lookup(c,company,v['chart']);groups=defaultdict(list)
    for s in items:
        doc=svc._document(s['document'],mode='approve');run=svc._run(doc);tx=c.execute('SELECT * FROM ei_extracted_transactions WHERE id=? AND document_id=? AND extraction_run_id=?',(s['id'],doc['id'],run)).fetchone()
        if not tx or doc['company_id']!=company or doc['bank_code']!=s['bank'] or run!=s['run'] or any(tx[k]!=s[t] for k,t in [('transaction_date','date'),('original_description','description'),('source_page','page'),('source_order','source_order')]) or cents(tx['amount_decimal'])!=s['amount']:raise ReservationError('Origem alterada. Libere e simule novamente.')
        sign=s['amount']>0;pool=[a for a in ctx['accounts'].values() if a['category'] in (('customer',) if sign else ('supplier','obligation')) and a['code'] not in ctx['banks']]
        names,source=identify(tx['counterparty'] or tx['original_description'],pool,learned,'in' if sign else 'out',.80)
        if not names or names[0]['code']!=s['code'] or names[0]['score']!=1 or source=='conflict' or (source!='confirmed_alias' and len(names)>1 and names[1]['score']==1):raise ReservationError('Identidade da contraparte mudou. Libere e simule novamente.')
        n=abs(s['amount']);amount=f'{n//100}.{n%100:02d}'
        groups[(doc['id'],run)].append(dict(transaction_id=s['id'],mode='approve_once',lines=[dict(side='debit',account=s['debit'],amount=amount),dict(side='credit',account=s['credit'],amount=amount)]))
    entries=[]
    for (doc,run),ds in groups.items():entries.extend(svc.approve(doc,v['chart'],run,ds)['entry_ids'])
    svc.audit(company,'balance863_applied',dict(batch=batch,entries=entries,reason=why));return dict(status='applied',entry_ids=entries)
