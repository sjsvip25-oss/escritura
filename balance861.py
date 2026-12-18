"""Opt-in, monthly accounting guard. All writes use caller's SQLite write transaction."""
import calendar,json
from collections import defaultdict
from datetime import date,timedelta
import company_access as ca
from accounting import AccountingService,AccountingError
from balance86 import cents, classify, normalize, bank_snapshot_status

class GuardError(AccountingError): pass

def migrate(c):
    c.execute('''CREATE TABLE IF NOT EXISTS ei_balance861_policy(company TEXT NOT NULL REFERENCES companies(id),month TEXT NOT NULL,version_id TEXT NOT NULL REFERENCES ei_balance86_versions(id),baseline TEXT NOT NULL CHECK(baseline IN ('unknown','before_bank')),actor TEXT NOT NULL REFERENCES users(username),reason TEXT NOT NULL,active INTEGER NOT NULL CHECK(active IN (0,1)),updated TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(company,month))''')
    c.execute('''CREATE TABLE IF NOT EXISTS ei_balance861_checked(entry_id TEXT PRIMARY KEY REFERENCES ei_accounting_entries(id),version_id TEXT NOT NULL REFERENCES ei_balance86_versions(id))''')

    c.execute('CREATE TABLE IF NOT EXISTS ei_balance861_baseline (version_id TEXT PRIMARY KEY REFERENCES ei_balance86_versions(id), actor TEXT NOT NULL REFERENCES users(username), confirmed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)')

    c.execute("CREATE TABLE IF NOT EXISTS ei_balance861_reconciled (version_id TEXT PRIMARY KEY REFERENCES ei_balance86_versions(id),actor TEXT NOT NULL REFERENCES users(username),reason TEXT NOT NULL,confirmed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
    c.execute("CREATE TABLE IF NOT EXISTS ei_balance861_incorporated (version_id TEXT NOT NULL REFERENCES ei_balance861_reconciled(version_id),entry_id TEXT NOT NULL REFERENCES ei_accounting_entries(id),batch_id TEXT NOT NULL REFERENCES ei_export_batches(id),PRIMARY KEY(version_id,entry_id))")

def reconciliation(c,actor,company,version):
    ca.require(c,actor,company,mode='manage')
    v=c.execute('SELECT * FROM ei_balance86_versions WHERE id=? AND company=?',(version,company)).fetchone()
    if not v:raise GuardError('Balancete não encontrado.')
    if latest(c,company,v['month'],v['chart'])['id']!=version:raise GuardError('Selecione a versão mais recente.')
    AccountingService(c,actor)._active_chart(company,v['chart'])
    done=bool(c.execute('SELECT 1 FROM ei_balance861_reconciled WHERE version_id=?',(version,)).fetchone())
    selected={r[0] for r in c.execute('SELECT DISTINCT batch_id FROM ei_balance861_incorporated WHERE version_id=?',(version,))}
    batches={}
    for r in c.execute("""SELECT b.id,b.status,b.created_at,b.start_date,b.end_date,e.id entry_id,e.decision_status,k.version_id,t.transaction_date,t.amount_decimal,bk.code bank_code FROM ei_export_batches b JOIN ei_export_items i ON i.batch_id=b.id AND i.active=1 JOIN ei_accounting_entries e ON e.id=i.entry_id JOIN ei_extracted_transactions t ON t.id=e.transaction_id JOIN banks bk ON bk.id=e.bank_id LEFT JOIN ei_balance861_checked k ON k.entry_id=e.id WHERE b.company_id=? AND e.company_id=? AND b.status IN ('generated','confirmed') AND substr(t.transaction_date,1,7)=? ORDER BY b.created_at,b.id""",(company,company,v['month'])):
        x=batches.setdefault(r['id'],dict(id=r['id'],status=r['status'],created_at=r['created_at'],start=r['start_date'],end=r['end_date'],count=0,eligible=True,selected=r['id'] in selected,entries=[],banks=[],total_cents=0))
        x['count']+=1;x['entries'].append(r['entry_id']);x['total_cents']+=abs(cents(r['amount_decimal']))
        if r['bank_code'] not in x['banks']:x['banks'].append(r['bank_code'])
        if r['decision_status']!='approved' or r['version_id']==version or r['created_at'][:19].replace('T',' ')>v['created'][:19].replace('T',' '):x['eligible']=False
    return dict(version_id=version,month=v['month'],done=done,batches=list(batches.values()))

def reconcile(c,actor,company,version,body):
    report=reconciliation(c,actor,company,version)
    why=body.get('reason');ids=body.get('batch_ids')
    if body.get('confirmed') is not True or not isinstance(why,str) or not 10<=len(why.strip())<=500 or not isinstance(ids,list) or any(not isinstance(i,str) for i in ids) or len(set(ids))!=len(ids):raise GuardError('Confirme a conferência e informe justificativa de 10 a 500 caracteres.')
    valid={x['id']:x for x in report['batches'] if x['eligible'] and not x['selected'] and (x['status']=='confirmed' or (x['status']=='generated' and body.get('confirm_generated') is True))}
    if not set(ids)<=valid.keys():raise GuardError('Selecione apenas lotes anteriores, ainda não reconhecidos, e confirme a contabilização no Domínio.')
    if report['done'] and not ids:raise GuardError('Conciliação já registrada. Selecione um lote adicional para complementar.')
    # Explicit operator confirmation can register export and incorporation in one transaction.
    # Existing links are immutable here; corrections requiring reversal follow the export reversal workflow.
    if not report['done']:
        c.execute('INSERT INTO ei_balance861_reconciled(version_id,actor,reason) VALUES(?,?,?)',(version,actor,why.strip()))
    for batch in ids:
        if valid[batch]['status']=='generated':
            import exports
            exports.transition(c,actor,company,batch,'confirm',None)
            AccountingService(c,actor).audit(company,'accounting_export_confirmed',dict(batch_id=batch,source='balance_reconciliation',reason=why.strip()))
        c.executemany('INSERT INTO ei_balance861_incorporated VALUES(?,?,?)',[(version,e,batch) for e in valid[batch]['entries']])
    month=report['month'];p=policy(c,company,month)
    if p:c.execute("UPDATE ei_balance861_policy SET version_id=?,baseline='unknown',actor=?,reason=?,updated=CURRENT_TIMESTAMP WHERE company=? AND month=?",(version,actor,why.strip(),company,month))
    # Preserve live reservations from the same chart and revalidate when applied.
    moved=[dict(r) for r in c.execute("SELECT b.id,b.version_id FROM ei_balance863_batches b JOIN ei_balance86_versions old ON old.id=b.version_id JOIN ei_balance86_versions new ON new.id=? WHERE b.company=? AND b.status='reserved' AND b.expires>CAST(strftime('%s','now') AS INTEGER) AND old.month=new.month AND old.chart=new.chart AND old.id!=new.id",(version,company))]
    for item in moved:c.execute('UPDATE ei_balance863_batches SET version_id=? WHERE id=?',(version,item['id']))
    AccountingService(c,actor).audit(company,'balance861_reconciled',dict(version=version,month=month,batches=ids,reservations_rebound=moved,reason=why.strip()))
    return dict(version_id=version,month=month,baseline_confirmed=True,incorporated=sum(valid[i]['count'] for i in ids))


def baseline_confirmed(c, company, month, version):
    p=policy(c,company,month)
    return bool(c.execute('SELECT 1 FROM ei_balance861_reconciled r JOIN ei_balance86_versions v ON v.id=r.version_id WHERE r.version_id=? AND v.company=? AND v.month=?',(version,company,month)).fetchone() or (p and p['version_id']==version and p['baseline']=='before_bank') or c.execute('SELECT 1 FROM ei_balance861_baseline b JOIN ei_balance86_versions v ON v.id=b.version_id WHERE b.version_id=? AND v.company=? AND v.month=?',(version,company,month)).fetchone())

def confirm_baseline(c,actor,company,version):
    ca.require(c,actor,company,mode='approve')
    v=c.execute('SELECT * FROM ei_balance86_versions WHERE id=? AND company=?',(version,company)).fetchone()
    if not v:raise GuardError('Balancete não encontrado.')
    svc=AccountingService(c,actor);svc._active_chart(company,v['chart'])
    p=policy(c,company,v['month'])
    if p and p['version_id']==version and p['baseline']=='unknown' and not baseline_confirmed(c,company,v['month'],version) and not ca.allowed(c,actor,company,mode='manage'):
        raise GuardError('A proteção ativa tem base incerta. Solicite a confirmação ao proprietário ou administrador.')
    if latest(c,company,v['month'],v['chart'])['id']!=version:raise GuardError('Confirme somente a versão mais recente do balancete.')
    if not c.execute('SELECT 1 FROM ei_balance861_baseline WHERE version_id=?',(version,)).fetchone():
        c.execute('INSERT INTO ei_balance861_baseline(version_id,actor) VALUES(?,?)',(version,actor))
        svc.audit(company,'balance861_baseline_confirmed',{'version':version,'month':v['month']})
    return {'version_id':version,'month':v['month'],'baseline_confirmed':True}

def installed(c):
    return bool(c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ei_balance861_policy'").fetchone())

def policy(c,company,month):
    if not installed(c):return None
    return c.execute('SELECT * FROM ei_balance861_policy WHERE company=? AND month=? AND active=1',(company,month)).fetchone()

def list_policy(c,actor,company):
    ca.require(c,actor,company,mode='read')
    return [dict(r,baseline_confirmed=baseline_confirmed(c,company,r['month'],r['version_id'])) for r in c.execute('SELECT p.*,v.chart,v.version FROM ei_balance861_policy p JOIN ei_balance86_versions v ON v.id=p.version_id WHERE p.company=? ORDER BY p.month DESC',(company,))]

def latest(c,company,month,chart):
    return c.execute('SELECT * FROM ei_balance86_versions WHERE company=? AND month=? AND chart=? ORDER BY version DESC LIMIT 1',(company,month,chart)).fetchone()

def set_policy(c,actor,company,body):
    ca.require(c,actor,company,mode='manage')
    if not c.in_transaction:raise GuardError('Controle exige transação de escrita.')
    reason=body.get('reason');ident=body.get('version_id');active=body.get('active');baseline=body.get('baseline','unknown')
    if not isinstance(reason,str) or not 10<=len(reason.strip())<=500 or not isinstance(ident,str) or type(active)!=bool or baseline not in ('unknown','before_bank') or body.get('confirmed') is not True:raise GuardError('Confirme a alteração e informe justificativa de 10 a 500 caracteres.')
    v=c.execute('SELECT * FROM ei_balance86_versions WHERE id=? AND company=?',(ident,company)).fetchone()
    if not v:raise GuardError('Versão de balancete não encontrada.')
    old=policy(c,company,v['month'])
    if active:
        AccountingService(c,actor)._active_chart(company,v['chart'])
        if latest(c,company,v['month'],v['chart'])['id']!=ident:raise GuardError('Selecione o balancete mais recente da competência.')
    elif not old or old['version_id']!=ident:raise GuardError('Selecione a versão vinculada à proteção ativa.')
    c.execute('''INSERT INTO ei_balance861_policy(company,month,version_id,baseline,actor,reason,active) VALUES(?,?,?,?,?,?,?) ON CONFLICT(company,month) DO UPDATE SET version_id=excluded.version_id,baseline=excluded.baseline,actor=excluded.actor,reason=excluded.reason,active=excluded.active,updated=CURRENT_TIMESTAMP''',(company,v['month'],ident,baseline,actor,reason.strip(),int(active)))
    if baseline=='unknown':c.execute('DELETE FROM ei_balance861_baseline WHERE version_id=?',(ident,))
    from balance863 import invalidate
    invalidate(c,company,v['month'])
    AccountingService(c,actor).audit(company,'balance861_policy_changed',{'before':dict(old) if old else None,'version':ident,'month':v['month'],'active':active,'baseline':baseline,'reason':reason.strip()})
    return {'month':v['month'],'active':active,'version_id':ident,'baseline':baseline}

def legacy_guard(c,company):
    if installed(c) and c.execute('SELECT 1 FROM ei_balance861_policy WHERE company=? AND active=1',(company,)).fetchone():raise GuardError('Proteção 8.6.1 ativa: fluxo Excel legado sem controle de competência bloqueado. Use a revisão contábil moderna.')

class Guard:
    def __init__(self,c,actor,company):
        self.c,self.actor,self.company=c,actor,company
        self.cache={};self.data=None
    def context(self,month,chart,review_version=None):
        if month in self.cache:
            cached=self.cache[month]
            if cached and (cached['chart']!=chart or (review_version and cached['version']!=review_version)):raise GuardError('Proteção 8.6.1: plano ou balancete divergente.')
            if review_version and not cached:raise GuardError('Recarregue as sugestões com o balancete atual.')
            return cached
        c=self.c;company=self.company;p=policy(c,company,month)
        if not p and not review_version:self.cache[month]=None;return None
        v=latest(c,company,month,chart)
        if not v or (p and v['id']!=p['version_id']) or (review_version and v['id']!=review_version):raise GuardError('Proteção 8.6.1: balancete ou plano alterado. Revalide o vínculo da competência.')
        if not c.execute('SELECT 1 FROM ei_chart_versions WHERE company_id=? AND id=? AND active=1',(company,chart)).fetchone():raise GuardError('Proteção 8.6.1: plano não está ativo.')
        plan=AccountingService(c,self.actor)._active_chart(company,chart)
        if p and not baseline_confirmed(c,company,month,v['id']):raise GuardError('Proteção 8.6.1: base anterior à contabilização não confirmada.')
        snapshot={a['code']:a for a in json.loads(v['accounts'])}
        accounts={code:a for code,a in snapshot.items() if a['kind']=='A' and a.get('chart_match',True)}
        synthetic=[dict(kind='S',classification=a['classification_code'],name=a['description']) for a in plan.values() if a['kind']=='S']
        if len(synthetic)*len(accounts)>2000000:raise GuardError('Hierarquia do plano excede limite de conferência.')
        for a in accounts.values():a['category']=classify(a,synthetic)
        bank_codes={r[0] for r in c.execute('SELECT code FROM banks WHERE company=?',(company,))}
        # Previous chart approvals remain immutable. Count compatible account
        # reductions exactly once. Isolate ambiguous codes instead of blocking
        # unrelated accounts. Never infer identity from a shared group alone.
        reconciled=bool(c.execute('SELECT 1 FROM ei_balance861_reconciled WHERE version_id=?',(v['id'],)).fetchone())
        incorporated=set(); posted=defaultdict(int)
        for r in c.execute('''SELECT x.entry_id,b.status,i.active,e.decision_status FROM ei_balance861_incorporated x JOIN ei_export_batches b ON b.id=x.batch_id JOIN ei_export_items i ON i.batch_id=x.batch_id AND i.entry_id=x.entry_id JOIN ei_accounting_entries e ON e.id=x.entry_id WHERE x.version_id=?''',(v['id'],)):
            if r['status']!='confirmed' or not r['active'] or r['decision_status']!='approved':raise GuardError('Lote contabilizado foi cancelado ou alterado. Importe e reconcilie um balancete atualizado.')
            incorporated.add(r['entry_id'])
        consumed=defaultdict(int); blocked_codes=set(); historical_entries=set(); incompatible_entries=set()
        by_name=defaultdict(set);by_class=defaultdict(set)
        for code,a in plan.items():
            if a['kind']=='A':
                by_name[normalize(a['description'])].add(code)
                by_class[a['classification_code'].replace('.','')].add(code)
        for l in c.execute('''SELECT e.id,e.chart_version_id,k.version_id,l.side,l.reduced_account_code,l.amount_decimal,old.kind old_kind,old.description old_name,old.classification_code old_class FROM ei_accounting_entries e JOIN ei_extracted_transactions t ON t.id=e.transaction_id LEFT JOIN ei_balance861_checked k ON k.entry_id=e.id JOIN ei_accounting_entry_lines l ON l.entry_id=e.id LEFT JOIN ei_chart_accounts old ON old.chart_version_id=e.chart_version_id AND old.reduced_code=l.reduced_account_code WHERE e.company_id=? AND e.decision_status='approved' AND substr(t.transaction_date,1,7)=?''',(company,month)):
            code=l['reduced_account_code']; current=plan.get(code);a=accounts.get(code)
            if l['id'] in incorporated:
                if a and a['category'] in ('supplier','customer','obligation') and ((a['category']=='customer' and l['side']=='credit') or (a['category']!='customer' and l['side']=='debit')):posted[code]+=cents(l['amount_decimal'])
                continue
            if l['chart_version_id']!=chart:
                historical_entries.add(l['id'])
                compatible=bool(current and current['kind']==l['old_kind']=='A' and normalize(current['description'])==normalize(l['old_name']) and current['classification_code'].replace('.','')==(l['old_class'] or '').replace('.',''))
                if not compatible:
                    incompatible_entries.add(l['id'])
                    if code in plan:blocked_codes.add(code)
                    if l['old_name']:blocked_codes.update(by_name[normalize(l['old_name'])])
                    if not current and not by_name.get(normalize(l['old_name'])) and l['old_class']:blocked_codes.update(by_class[l['old_class'].replace('.','')])
                    continue
            elif not reconciled and l['version_id'] and l['version_id']!=v['id']:
                # Same chart, different snapshot: keep the existing requirement
                # to review these accounts; do not freeze unrelated suppliers.
                incompatible_entries.add(l['id']);
                if code not in bank_codes:blocked_codes.add(code)
            if not a:continue
            if a['category'] in ('supplier','customer','obligation') and ((a['category']=='customer' and l['side']=='credit') or (a['category']!='customer' and l['side']=='debit')):consumed[a['code']]+=cents(l['amount_decimal'])
        from balance863 import active
        reserved=defaultdict(int); reserved_ids=set()
        for item in active(c,company):
            source=c.execute('SELECT chart,month FROM ei_balance86_versions WHERE id=? AND company=?',(item['version_id'],company)).fetchone()
            if not source or source['month']!=month:continue
            reserved_ids.add(item['tx'])
            if source['chart']!=chart:
                old=c.execute('SELECT kind,description,classification_code FROM ei_chart_accounts WHERE chart_version_id=? AND reduced_code=?',(source['chart'],item['code'])).fetchone()
                current=plan.get(item['code'])
                if not old or not current or old['kind']!=current['kind'] or normalize(old['description'])!=normalize(current['description']) or old['classification_code'].replace('.','')!=current['classification_code'].replace('.',''):
                    if current:blocked_codes.add(item['code'])
                    if old:
                        blocked_codes.update(by_name[normalize(old['description'])]);blocked_codes.update(by_class[old['classification_code'].replace('.','')])
                    continue
            reserved[item['code']]+=item['amount']
        ctx=dict(reconciled=reconciled,incorporated=incorporated,posted=posted,version=v['id'],chart=chart,accounts=accounts,banks=bank_codes,plan=plan,snapshot=snapshot,consumed=consumed,reserved=reserved,reserved_ids=reserved_ids,month=month,blocked_codes=blocked_codes,historical_entries=historical_entries,incompatible_entries=incompatible_entries);self.cache[month]=ctx;return ctx
    def bank_ok(self,ctx,bank,tx):
        import fpa
        if self.data is None:
            movements,_,docs,excluded,_=fpa.collect(self.c,self.actor,self.company)
            self.data=({m['id']:m for m in movements},docs,excluded)
        moves,docs,excluded=self.data;month=ctx['month'];start=month+'-01';end=month+'-'+str(calendar.monthrange(int(month[:4]),int(month[5:]))[1])
        status=bank_snapshot_status(bank,ctx['plan'],ctx['banks'],ctx['snapshot'])
        if status=='invalid_bank_account':raise GuardError('Proteção 8.6.1: banco não é conta analítica válida do PDC ativo ou possui registro incompatível no balancete.')
        if status=='bank_omitted_partial' and not baseline_confirmed(self.c,self.company,month,ctx['version']):raise GuardError('Proteção 8.6.1: confirme a base anterior à contabilização para usar banco omitido do balancete parcial.')
        if status in ('possible_duplicate','partial_or_other'):raise GuardError('Proteção 8.6.1: banco com contabilização anterior/parcial; possível duplicidade.')
        if bank in ctx['blocked_codes']:raise GuardError('Proteção 8.6.1: conta bancária com aprovação histórica incompatível; revise esta conta.')
        m=moves.get(tx)
        if not m or m['bank']!=bank or m['date'][:7]!=month or not m['bank_active']:raise GuardError('Proteção 8.6.1: movimentação não elegível ou extrato sobreposto.')
        spans=sorted((max(start,d['start']),min(end,d['end'])) for d in docs if d['bank_code']==bank and d['range_source']=='statement' and d['start']<=end and d['end']>=start)
        if not spans or spans[0][0]!=start or spans[-1][1]!=end or any(date.fromisoformat(b[0])!=date.fromisoformat(a[1])+timedelta(days=1) for a,b in zip(spans,spans[1:])):raise GuardError('Proteção 8.6.1: extrato precisa cobrir toda a competência sem sobreposição.')
        if any(d['bank_id']==m['bank_id'] and (not d['start'] or not d['end'] or d['start']<=end and d['end']>=start) and d['reason']!='Extrato redundante confirmado na conciliação' for d in excluded):raise GuardError('Proteção 8.6.1: há extrato pendente ou sobreposto neste banco.')
        # Personal mode can hide documents created by other users; fail closed.
        if not ca.shared(self.c,self.company) and self.c.execute('''SELECT 1 FROM ei_statement_documents d JOIN ei_processing_batches p ON p.id=d.batch_id WHERE d.company_id=? AND d.bank_id=? AND (d.created_by!=? OR p.created_by!=?)''',(self.company,m['bank_id'],self.actor,self.actor)).fetchone():raise GuardError('Proteção 8.6.1: documentos não visíveis para conferência integral.')
    def validate(self,chart,bank,tx,validated):
        ctx=self.context(tx['transaction_date'][:7],chart)
        if not ctx:return None
        self.bank_ok(ctx,bank,tx['id'])
        if tx['id'] in ctx['reserved_ids']:raise GuardError('Movimentação reservada. Aplique ou libere a reserva primeiro.')
        needed=defaultdict(int)
        for side,code,value in validated:
            if code==bank:continue
            if code in ctx['blocked_codes']:raise GuardError('Proteção 8.6.1: conta '+code+' com aprovação histórica incompatível; revise esta conta.')
            if code in ctx['banks']:raise GuardError('Proteção 8.6.1: transferência entre bancos ainda não homologada no modo protegido.')
            a=ctx['accounts'].get(code)
            # A missing balance account could conceal an omitted zero-balance supplier.
            if not a:raise GuardError('Proteção 8.6.1: conta de contrapartida não incluída no balancete parcial desta competência. Inclua essa conta no TXT para validar o saldo ou selecione outra conta.')
            cat=a['category']
            if cat not in ('supplier','customer','obligation'):continue
            if (cat=='customer' and side=='credit') or (cat!='customer' and side=='debit'):needed[code]+=cents(value)
        for code,n in needed.items():
            a=ctx['accounts'][code];capacity=max(0,a['closing'] if a['category']=='customer' else -a['closing'])
            if ctx['consumed'][code]+ctx['reserved'][code]+n>capacity:raise GuardError('Proteção 8.6.1: saldo insuficiente ou invertido na conta '+code+'. Revise as partidas.')
        for code,n in needed.items():ctx['consumed'][code]+=n
        return ctx['version']
    def export_check(self,row):
        p=policy(self.c,self.company,row['date'][:7])
        if not p:
            if self.c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ei_balance861_incorporated'").fetchone() and self.c.execute("SELECT 1 FROM ei_balance861_incorporated i JOIN ei_balance86_versions v ON v.id=i.version_id WHERE i.entry_id=? AND v.company=? AND v.month=?",(row['entry_id'],self.company,row['date'][:7])).fetchone():raise GuardError('Lançamento já contabilizado em balancete conciliado. Não exporte novamente.')
            return
        ctx=self.context(row['date'][:7],row['chart'])
        if row['entry_id'] in ctx['incorporated']:raise GuardError('Lançamento já contabilizado nesta base. Não exporte novamente.')
        self.bank_ok(ctx,row['bank'],row['transaction_id'])
        if not self.data[0][row['transaction_id']]['approved']:raise GuardError('Proteção 8.6.1: aprovação não está mais válida.')
        checked=self.c.execute('SELECT version_id FROM ei_balance861_checked WHERE entry_id=?',(row['entry_id'],)).fetchone()
        if any(l[0] in ctx['blocked_codes'] for l in self.c.execute('SELECT reduced_account_code FROM ei_accounting_entry_lines WHERE entry_id=?',(row['entry_id'],))):raise GuardError('Proteção 8.6.1: conta com aprovação histórica incompatível; revise antes de exportar.')
        if not checked or (checked[0]!=ctx['version'] and not ctx['reconciled']):raise GuardError('Proteção 8.6.1: aprovação anterior à proteção ou versão diferente. Revise antes de exportar.')
        if any(l[0]!=row['bank'] and l[0] not in ctx['accounts'] for l in self.c.execute('SELECT reduced_account_code FROM ei_accounting_entry_lines WHERE entry_id=?',(row['entry_id'],))):raise GuardError('Contrapartida ausente no balancete atual. Revise antes de exportar.')
        for code,n in ctx['consumed'].items():
            a=ctx['accounts'][code];capacity=max(0,a['closing'] if a['category']=='customer' else -a['closing'])
            if n>capacity:raise GuardError('Proteção 8.6.1: saldo comprometido acima da cobertura na conta '+code+'.')

def coverage_report(c,actor,company,ident,review=False):
    ca.require(c,actor,company,mode='read')
    v=c.execute('SELECT id,month,chart FROM ei_balance86_versions WHERE company=? AND id=?',(company,ident)).fetchone()
    if not v:raise GuardError('Balancete não encontrado.')
    if review and not baseline_confirmed(c,company,v['month'],ident):raise GuardError('Confirme a base anterior à contabilização bancária.')
    guard=Guard(c,actor,company);ctx=guard.context(v['month'],v['chart'],review_version=ident if review else None)
    if not ctx or ctx['version']!=ident:raise GuardError('Selecione o balancete vinculado à proteção ativa e validada.')
    rows=[]
    for code,a in ctx['accounts'].items():
        if a['category'] not in ('supplier','customer','obligation') or code in ctx['banks']:continue
        signed=a['closing'] if a['category']=='customer' else -a['closing'];cap=max(0,signed);used=ctx['consumed'][code]
        rows.append(dict(code=code,name=a['name'],category=a['category'],balance=a['closing'],capacity=cap,committed=used,incorporated=ctx['posted'][code],reserved=ctx['reserved'][code],remaining=0 if code in ctx['blocked_codes'] else max(0,cap-used-ctx['reserved'][code]),excess=max(0,used+ctx['reserved'][code]-cap),status='historical_review' if code in ctx['blocked_codes'] else 'inverted' if signed<0 else 'zero' if signed==0 else 'exceeded' if used>cap else 'normal'))
    return dict(month=v['month'],version_id=ident,rows=rows,warning='Aprovações pendentes de contabilização e reservas reduzem a cobertura. Lotes confirmados como refletidos nesta versão não são descontados novamente.')

def compare_previous(c,actor,company,ident):
    ca.require(c,actor,company,mode='read')
    v=c.execute('SELECT * FROM ei_balance86_versions WHERE company=? AND id=?',(company,ident)).fetchone()
    if not v:raise GuardError('Balancete não encontrado.')
    prev=c.execute('SELECT * FROM ei_balance86_versions WHERE company=? AND chart=? AND month=? AND version<? ORDER BY version DESC LIMIT 1',(company,v['chart'],v['month'],v['version'])).fetchone()
    if not prev:raise GuardError('Não há versão anterior no mesmo plano e competência.')
    a={x['code']:x for x in json.loads(prev['accounts'])};b={x['code']:x for x in json.loads(v['accounts'])};rows=[]
    for code in sorted(a.keys()|b.keys(),key=lambda code:(int(code),code)):
        old,new=a.get(code),b.get(code)
        if old==new:continue
        rows.append(dict(code=code,name=(new or old)['name'],kind=(new or old)['kind'],status='added' if old is None else 'removed' if new is None else 'changed',before=old,after=new,delta=new['closing']-old['closing'] if old is not None and new is not None else None))
    return dict(month=v['month'],previous=prev['version'],current=v['version'],rows=rows,warning='Comparação de arquivos, não prova de contabilização individual; conta ausente não significa saldo zero.')
