"""Fase 8.6: importação e simulação local, sem alterar partidas contábeis."""
from collections import defaultdict
from datetime import date, datetime
from difflib import SequenceMatcher
from hashlib import sha256
import calendar, json, re, unicodedata, uuid, time
import company_access as ca
from accounting import AccountingService, AccountingError

MAX_BYTES=5*1024*1024
MAX_ROWS=15000
class BalanceError(AccountingError): pass

def normalize(s):
    s=unicodedata.normalize('NFKD',str(s or '')).encode('ascii','ignore').decode().upper()
    return ' '.join(re.findall(r'[A-Z0-9]+',s))

def cents(v):
    """Convert the TXT's signed decimal to exact integer cents, without rounding."""
    text=str(v).strip()
    if not re.fullmatch(r'[+-]?[0-9]+(?:[,.][0-9]+)?',text):
        raise BalanceError('Valor monetário inválido ou com fração de centavo.')
    whole,_,fraction=text.lstrip('+-').replace(',','.').partition('.')
    whole=whole.lstrip('0') or '0'
    if len(whole)>14 or any(d!='0' for d in fraction[2:]):
        raise BalanceError('Valor monetário inválido ou com fração de centavo.')
    amount=int(whole)*100+int((fraction+'00')[:2])
    if amount>10**15:raise BalanceError('Valor monetário inválido ou com fração de centavo.')
    return -amount if text.startswith('-') else amount

def normalize_month(value):
    # Normalize to YYYY-MM; accept native month input and localized MM/YYYY.
    value=str(value or '').strip()
    if re.fullmatch(r'[0-9]{4}-(0[1-9]|1[0-2])',value) and int(value[:4])>0:
        return value
    match=re.fullmatch(r'(0[1-9]|1[0-2])[/.-]([0-9]{4})',value)
    if match and int(match.group(2))>0:
        return f'{match.group(2)}-{match.group(1)}'
    raise BalanceError('Competência inválida. Informe no formato MM/AAAA ou AAAA-MM.')

def parse(raw,cnpj=None,month=None,*,allow_accumulated=False):
    if not raw or len(raw)>MAX_BYTES: raise BalanceError('TXT vazio ou maior que 5 MiB.')
    for enc in ('utf-8-sig','cp1252'):
        try: text=raw.decode(enc); break
        except UnicodeDecodeError: continue
    else: raise BalanceError('Codificação não reconhecida.')
    rows=[]; seen=set(); meta=None
    for i,line in enumerate(text.splitlines(),1):
        if not line.strip():continue
        if len(rows)>=MAX_ROWS:raise BalanceError('Limite de contas excedido.')
        f=line.split('\t')
        try:
            if len(f)!=28 or not re.fullmatch(r'[0-9]{1,30}',f[0]) or not int(f[0]) or f[0] in seen or f[3] not in ('A','S') or f[18] not in ('D','C') or not f[1].strip() or len(f[1])>500 or not re.fullmatch(r'[0-9.]{1,60}',f[2]) or not re.fullmatch(r'[0-9]{14}',f[8]):raise ValueError()
            start,end=(datetime.strptime(f[j],'%d/%m/%Y').date() for j in (16,17))
            if start.day!=1 or start>end or end.day!=calendar.monthrange(end.year,end.month)[1] or (not allow_accumulated and (start.year!=end.year or start.month!=end.month)):
                raise BalanceError('Balancete deve conter um único mês completo, não o acumulado.')
            info=(f[8],start.isoformat(),end.isoformat())
            if meta is not None and meta!=info:raise ValueError()
            meta=info
            opening,debit,credit,closing=map(cents,f[4:8])
            if debit<0 or credit<0 or opening+debit-credit!=closing:raise ValueError()
        except BalanceError as exc:raise BalanceError(f'Registro {i}: {exc}') from exc
        except ValueError:raise BalanceError(f'Registro {i}: estrutura, competência, código ou equação de saldos inválida.')
        seen.add(f[0]);rows.append(dict(code=f[0],name=f[1].strip(),classification=f[2],kind=f[3],opening=opening,debit=debit,credit=credit,closing=closing,nature=f[18]))
    if not rows:raise BalanceError('Nenhuma conta encontrada.')
    if cnpj is not None and re.sub(r'\D','',str(cnpj))!=meta[0]:raise BalanceError('CNPJ divergente da empresa.')
    if month is not None and normalize_month(month)!=meta[2][:7]:raise BalanceError('Competência divergente.')
    return dict(cnpj=meta[0],start=meta[1],end=meta[2],encoding=enc,sha256=sha256(raw).hexdigest(),accounts=rows)

def optimize(items,capacity,mode='whole',max_states=30000,max_ops=1000000):
    """Items (stable id, positive cents) already ordered by date/id. First reached wins ties."""
    if capacity<0 or any(type(v)!=int or v<=0 for _,v in items) or len({i for i,_ in items})!=len(items):raise BalanceError('Itens ou saldo inválidos.')
    eligible=[(i,v) for i,v in items if v<=capacity]
    def greedy(order):
        picked=[]; total=0
        for i,v in order:
            if total+v<=capacity:picked.append(i);total+=v
        return total,picked
    exact=mode!='chronological'; alternatives=[]
    if mode=='chronological':total,picked=greedy(eligible)
    elif sum(v for _,v in eligible)<=capacity:total=sum(v for _,v in eligible);picked=[i for i,_ in eligible]
    else:
        states={0:None};ops=0; stopped=False
        for i,v in eligible:
            if ops+len(states)>max_ops:stopped=True;break
            ops+=len(states)
            for subtotal in list(states):
                new=subtotal+v
                if new<=capacity and new not in states:
                    states[new]=(subtotal,i)
                    if len(states)>=max_states:stopped=True;break
            if stopped or capacity in states:break
        def unpack(s):
            out=[]
            while s:
                prev,i=states[s];out.append(i);s=prev
            return out[::-1]
        total=max(states);picked=unpack(total);exact=not stopped or total==capacity
        if not exact:
            for order in (eligible,sorted(eligible,key=lambda x:-x[1]),sorted(eligible,key=lambda x:x[1])):
                t,p=greedy(order)
                if t>total:total,picked=t,p
            exact=total==capacity
        for s in sorted(states,reverse=True)[:4]:
            if s!=total:alternatives.append(dict(total=s,ids=unpack(s)))
    return dict(ids=picked,total=total,residual=capacity-total,excluded=sum(v for _,v in items)-total,optimal=exact,alternatives=alternatives)

def compare_bank(account,credit,debit,full_period=True):
    if not full_period or not account:return 'incomplete'
    if credit==account['debit'] and debit==account['credit'] and credit+debit>0:return 'possible_duplicate'
    if account['debit'] or account['credit']:return 'partial_or_other'
    return 'no_bank_postings'

def bank_snapshot_status(bank, plan, bank_codes, snapshot, credit=0, debit=0, full_period=True):
    """Distinguish an omitted bank in a sparse balance from a conflicting row.

    Missing does not assert a zero balance or prove absence of prior postings.
    The caller must require a confirmed pre-bank baseline before relying on it.
    """
    if bank not in bank_codes or plan.get(bank, {}).get('kind') != 'A':
        return 'invalid_bank_account'
    if not full_period:
        return 'incomplete'
    a=snapshot.get(bank)
    if a is None:
        return 'bank_omitted_partial'
    if a['kind']!='A' or not a.get('chart_match',True):
        return 'invalid_bank_account'
    return compare_bank(a,credit,debit,full_period)

def classify(a,accounts):
    code=a['classification'].replace('.',''); ancestors=[x for x in accounts if x['kind']=='S' and code.startswith(x['classification'].replace('.',''))]
    names=[normalize(x['name']) for x in ancestors]
    if any('FORNECEDOR' in x for x in names):return 'supplier'
    if any('CLIENTES' in x or 'DUPLICATAS A RECEBER' in x for x in names):return 'customer'
    if any('OBRIGACOES' in x or 'A RECOLHER' in x for x in names):return 'obligation'
    return 'other'

def matches(name,accounts,threshold=.80):
    n=normalize(name)
    if len(n)>500 or len(n)<5:return []
    generic={'PIX','PAGAMENTO','RECEBIMENTO','TRANSFERENCIA','RECEBIMENTO VENDAS','CLIENTES DIVERSOS'}
    if n in generic:return []
    results=[]
    for a in accounts:
        target=normalize(a['name'])
        if target in generic or len(target)<5:continue
        score=1.0 if n==target else SequenceMatcher(None,n,target,autojunk=False).ratio()
        if score>=threshold:results.append(dict(code=a['code'],name=a['name'],score=round(score,4)))
    return sorted(results,key=lambda x:(-x['score'],x['code']))[:5]

def migrate(c):
    c.execute('''CREATE TABLE IF NOT EXISTS ei_balance86_versions(id TEXT PRIMARY KEY,company TEXT NOT NULL REFERENCES companies(id),chart TEXT NOT NULL REFERENCES ei_chart_versions(id),month TEXT NOT NULL,version INTEGER NOT NULL,sha TEXT NOT NULL,encoding TEXT NOT NULL,accounts TEXT NOT NULL,actor TEXT NOT NULL REFERENCES users(username),created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,UNIQUE(company,chart,month,version),UNIQUE(company,chart,month,sha))''')

def get_versions(c,actor,company,chart):
    ca.require(c,actor,company,mode='read')
    from balance861 import baseline_confirmed
    return [dict(r,baseline_confirmed=baseline_confirmed(c,company,r['month'],r['id'])) for r in c.execute('SELECT id,month,version,encoding,actor,created FROM ei_balance86_versions WHERE company=? AND chart=? ORDER BY month DESC,version DESC',(company,chart))]

def save(c,actor,company,chart,month,raw):
    ca.require(c,actor,company,mode='approve')
    # Keep a canonical key in storage regardless of the UI/client month format.
    month=normalize_month(month)
    plan=AccountingService(c,actor)._active_chart(company,chart)
    co=c.execute('SELECT cnpj FROM companies WHERE id=?',(company,)).fetchone()
    if not co or not co[0]:raise BalanceError('Cadastre o CNPJ da empresa antes de importar.')
    p=parse(raw,co[0],month)

    # A monthly balance is intentionally sparse: Domínio may export only accounts
    # with balances or movements. The active PDC remains the source of account
    # identity and hierarchy, but it is not required to have the same row count,
    # descriptions or classification formatting as this monthly snapshot.
    synthetic=[dict(classification=a['classification_code'],name=a['description'],kind='S') for a in plan.values() if a['kind']=='S']
    if len(synthetic)*len(p['accounts'])>2000000:raise BalanceError('Hierarquia excede limite do piloto.')
    mapped_count=0;unmapped=[]
    for a in p['accounts']:
        b=plan.get(a['code'])
        a['source_name']=a['name']
        if not b:
            a['chart_match']=False;a['chart_match_reason']='not_in_active_chart';a['category']='unmapped'
            unmapped.append(dict(code=a['code'],name=a['name'],reason='Conta reduzida não localizada no PDC ativo.'))
            continue
        if b['kind']!=a['kind']:
            a['chart_match']=False;a['chart_match_reason']='kind_mismatch';a['category']='unmapped'
            unmapped.append(dict(code=a['code'],name=a['name'],reason='Tipo de conta diferente do PDC ativo.'))
            continue
        # Use the PDC's canonical metadata for classification and matching while
        # retaining the TXT description in source_name for audit/history.
        a['chart_match']=True;a['chart_match_reason']=None
        a['name']=b['description'];a['classification']=b['classification_code']
        a['category']=classify(a,synthetic) if a['kind']=='A' else 'synthetic'
        mapped_count+=1

    old=c.execute('SELECT id,version FROM ei_balance86_versions WHERE company=? AND chart=? AND month=? AND sha=?',(company,chart,month,p['sha256'])).fetchone()
    if old:return dict(old,count=len(p['accounts']),mapped_count=mapped_count,unmapped_count=len(unmapped),unmapped_accounts=unmapped[:50])
    version=c.execute('SELECT COALESCE(MAX(version),0)+1 FROM ei_balance86_versions WHERE company=? AND chart=? AND month=?',(company,chart,month)).fetchone()[0]
    ident=uuid.uuid4().hex
    c.execute('INSERT INTO ei_balance86_versions(id,company,chart,month,version,sha,encoding,accounts,actor) VALUES(?,?,?,?,?,?,?,?,?)',(ident,company,chart,month,version,p['sha256'],p['encoding'],json.dumps(p['accounts'],ensure_ascii=False),actor))
    AccountingService(c,actor).audit(company,'balance86_imported',{'id':ident,'month':month,'version':version,'count':len(p['accounts']),'mapped_count':mapped_count,'unmapped_count':len(unmapped)})
    return dict(id=ident,version=version,count=len(p['accounts']),mapped_count=mapped_count,unmapped_count=len(unmapped),unmapped_accounts=unmapped[:50])

def simulate(c,actor,company,ident,mode='whole',threshold=.80,baseline='unknown',fallback=None,customer=None):
    import fpa
    import balance862
    from balance861 import Guard,policy,baseline_confirmed
    ca.require(c,actor,company,mode='read')
    if mode not in ('whole','chronological','suggestion') or not .75<=threshold<=1 or baseline not in ('unknown','before_bank'):raise BalanceError('Parâmetros inválidos.')
    v=c.execute('SELECT * FROM ei_balance86_versions WHERE company=? AND id=?',(company,ident)).fetchone()
    if not v:raise BalanceError('Balancete não encontrado.')
    plan=AccountingService(c,actor)._active_chart(company,v['chart'])
    learned=balance862.lookup(c,company,v['chart'])
    rows=json.loads(v['accounts']); by={a['code']:a for a in rows if a['kind']=='A' and a.get('chart_match',True)}; month=v['month']
    # Use the complete active plan: Domínio can omit zero-balance synthetic rows.
    synthetic=[dict(classification=a['classification_code'],name=a['description'],kind='S') for a in plan.values() if a['kind']=='S']
    if len(synthetic)*len(by)>2000000:raise BalanceError('Hierarquia excede limite de análise.')
    for a in by.values():a['category']=classify(a,synthetic)
    bank_codes={r[0] for r in c.execute('SELECT code FROM banks WHERE company=?',(company,))}
    if fallback and (fallback not in by or fallback in bank_codes):raise BalanceError('Contrapartida alternativa inválida.')
    if customer and (customer not in by or by[customer]['category']!='customer'):raise BalanceError('Conta geral de clientes inválida.')
    movements,_,docs,excluded,_=fpa.collect(c,actor,company)
    movements=sorted([m for m in movements if m['date'][:7]==month and m['bank_active']],key=lambda m:(m['date'],m['id']))
    if len(movements)>10000:raise BalanceError('Limite de 10.000 movimentos por simulação.')
    totals=defaultdict(lambda:[0,0]); groups=defaultdict(list); results=[]; available={}; consumed=defaultdict(int)
    for m in movements:
        totals[m['bank']][0 if m['amount']>0 else 1]+=abs(m['amount'])
        for l in m['lines']:
            # Conservative: consume only reductions, never add estimated new capacity.
            a=by.get(l['code'])
            if a and ((a['closing']<0 and l['side']=='debit') or (a['closing']>0 and l['side']=='credit')):consumed[l['code']]+=l['cents']
    reserved_ids=set(); blocked_codes=set()
    p=policy(c,company,month)
    if (p or baseline_confirmed(c,company,month,ident)) and baseline=='before_bank':
        ctx=Guard(c,actor,company).context(month,v['chart'],review_version=ident)
        if ctx['version']!=ident:raise BalanceError('Selecione o balancete protegido atual.')
        consumed=defaultdict(int,ctx['consumed'])
        for code,n in ctx['reserved'].items():consumed[code]+=n
        reserved_ids=ctx['reserved_ids'];blocked_codes=ctx['blocked_codes']
    end=month+'-'+str(calendar.monthrange(int(month[:4]),int(month[5:]))[1]); start=month+'-01'
    coverage={}
    snapshot={a['code']:a for a in rows}
    for bank,(credit,debit) in totals.items():
        spans=sorted((max(start,d['start']),min(end,d['end'])) for d in docs if d['bank_code']==bank and d['range_source']=='statement' and d['start']<=end and d['end']>=start)
        from datetime import timedelta
        full=bool(spans and spans[0][0]==start and spans[-1][1]==end and all(date.fromisoformat(b[0])==date.fromisoformat(a[1])+timedelta(days=1) for a,b in zip(spans,spans[1:])))
        coverage[bank]=bank_snapshot_status(bank,plan,bank_codes,snapshot,credit,debit,full)
    candidates={s:[a for a in by.values() if a['category'] in s and a['code'] not in bank_codes] for s in (('supplier','obligation'),('customer',))}
    # Global budget for matching; fail closed instead of producing incomplete suggestions.
    if len(movements)*max(map(len,candidates.values()),default=0)>1000000:raise BalanceError('Volume de comparações excede limite do piloto.')
    for m in movements:
        sign=m['amount']>0; result={k:m[k] for k in ('id','bank','date','description','amount')};result.update(status='manual',alternatives=[],allocated=0,counterparty=m['counterparty'] or m['description'],direction='in' if sign else 'out');results.append(result)
        if m['id'] in reserved_ids:result['status']='reserved';continue
        if m['approved'] or m['invalid_approval']:result['status']='preserved';continue
        if coverage[m['bank']] not in ('no_bank_postings','bank_omitted_partial') or baseline!='before_bank':result['status']='blocked_baseline';continue
        pool=candidates[('customer',) if sign else ('supplier','obligation')]
        names,source=balance862.identify(result['counterparty'],pool,learned,result['direction'],threshold);result['alternatives']=names
        if source=='conflict':result.update(status='review',reason='Associação indisponível ou conflitante; revise a identidade.',identity_source='conflict');continue
        if source:result['identity_source']=source
        if not names and sign and customer:result.update(status='review',code=customer,reason='Conta geral configurada; confirme natureza.');continue
        if not names:result.update(status='unmatched',fallback=fallback);continue
        top=names[0]
        if top['score']!=1 or (source!='confirmed_alias' and len(names)>1 and names[1]['score']==1):result.update(status='review',reason='Similaridade ou ambiguidade exige confirmação.');continue
        a=by[top['code']]; result['code']=a['code'];result['score']=top['score']
        if a['code'] in blocked_codes:result.update(status='review',reason='Conta histórica incompatível.');continue
        if (sign and a['closing']<=0) or (not sign and a['closing']>=0):result.update(status='zero_or_inverted',fallback=fallback);continue
        available[a['code']]=max(0,abs(a['closing'])-consumed[a['code']]);groups[a['code']].append(result)
    summaries=[]; started=time.monotonic()
    for code,group in sorted(groups.items()):
        # A global time bound is applied between accounts; no partial results mislabeled.
        if time.monotonic()-started>8:raise BalanceError('Limite de tempo de simulação; reduza o volume.')
        cap=available[code];items=[(r['id'],abs(r['amount'])) for r in group]
        sol=optimize(items,cap,'chronological' if mode=='chronological' else 'whole'); selected=set(sol['ids']); used=sol['total']
        for r in group:
            amount=abs(r['amount']); allocation=amount if r['id'] in selected else 0
            r.update(allocated=allocation,status='covered' if allocation==amount else 'uncovered',fallback=fallback if allocation<amount else None,reason='Simulação; confirmação e documentação obrigatórias.')
        summaries.append(dict(code=code,name=by[code]['name'],available=cap,used=used,residual=cap-used,optimal=sol['optimal'],alternatives=sol['alternatives'],excluded=sum(x[1] for x in items)-used))
    unmapped_rows=[dict(code=a['code'],name=a.get('source_name',a['name']),reason=a.get('chart_match_reason')) for a in rows if not a.get('chart_match',True)]
    warning='Não autoriza contabilização ou exportação. Simulação não reserva saldo; reservas ativas são consideradas no modo protegido. Confirme a natureza de cada operação.'
    if 'bank_omitted_partial' in coverage.values():warning+=' Banco ausente do balancete parcial: a análise depende da declaração de base anterior à contabilização; saldo bancário não foi presumido como zero.'
    if unmapped_rows:warning+=' '+str(len(unmapped_rows))+' conta(s) do TXT sem vínculo válido com o PDC foram mantidas apenas para consulta e não participam das sugestões.'
    return dict(month=month,version=v['version'],mode=mode,bank_diagnostics=coverage,accounts=summaries,rows=results,excluded_documents=excluded,unmapped_balance_accounts=unmapped_rows,simulation_only=True,warning=warning)
