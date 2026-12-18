"""Contextual review suggestions. Read-only analysis; approval reuses the existing Guard."""
import re
from collections import defaultdict
from functools import lru_cache
from decimal import Decimal
from rapidfuzz import fuzz
from balance86 import normalize, normalize_month
from balance861 import Guard, GuardError, latest, baseline_confirmed, confirm_baseline
from balance862 import lookup
from accounting import AccountingError

NOISE=set('PAGAMENTO PAGAMENTOS PGTO PGT PAGO TITULO TITULOS BOLETO BOLETOS IB INTERNET BANKING PIX TED DOC RECEBIMENTO RECEBIMENTOS RECEBIDO RECEBIDA ENVIADO ENVIADA TRANSFERENCIA DE DO DA DOS DAS PARA EM A O E LTDA LIMITADA ME EPP EIRELI SA S A CIA INDUSTRIA COMERCIO SERVICOS FORNECEDOR FORNECEDORES CLIENTE CLIENTES'.split())
GENERIC=set('MOVEIS TRANSPORTES TRANSPORTE LOGISTICA COMERCIAL INDUSTRIAL DIVERSOS OUTROS GERAL VENDAS COMPRA COMPRAS PRODUTOS EMPRESA BANCO'.split())
SPECIAL=[('tarifa',r'\b(TARIFAS?|CESTA DE SERVICOS|PACOTE DE SERVICOS|IOF|ANUIDADE)\b'),('tributo',r'\b(DARF|DAS SIMPLES|SIMPLES NACIONAL|TRIBUTOS?|IMPOSTOS?|GPS|FGTS|ICMS|IPTU|ISSQN)\b'),('folha',r'\b(FOLHA DE PAGAMENTO|SALARIOS?|PRO LABORE|FERIAS|RESCISAO)\b'),('aplicacao',r'\b(APLICACAO|RESGATE|RENDIMENTO DE APLICACAO)\b'),('emprestimo',r'\b(EMPRESTIMO|FINANCIAMENTO|AMORTIZACAO)\b'),('adiantamento',r'\b(ADIANTAMENTO|ANTECIPACAO)\b'),('transferencia',r'\b(TRANSFERENCIA ENTRE CONTAS|MESMA TITULARIDADE|CONTA PROPRIA|ESTORNO)\b')]

def nature(text,amount):
    n=normalize(text)
    for label,pattern in SPECIAL:
        if re.search(pattern,n):return label
    return 'customer' if amount>0 else 'supplier'

@lru_cache(maxsize=20000)
def tokens(text):
    return tuple(w for w in normalize(text).split() if w not in NOISE and not w.isdigit() and len(w)>=2)

@lru_cache(maxsize=20000)
def ids(text):
    return set(re.findall(r'(?<!\d)\d{14}(?!\d)',re.sub(r'(?<=\d)[./-](?=\d)','',str(text or ''))))

def similarity(text,target):
    a,b=set(tokens(text)),set(tokens(target)); distinctive=(a&b)-GENERIC
    ai,bi=ids(text),ids(target)
    if ai and bi:return 1.0 if ai&bi else 0.0
    if not a or not b or not (a-GENERIC) or not (b-GENERIC):return 0.0
    if a==b and a-GENERIC:return 0.99 if len(a)>1 else .91
    if distinctive:
        coverage=len(a&b)/min(len(a),len(b))
        if coverage==1 and any(len(x)>=4 for x in distinctive):return .93 if len(distinctive)>1 else .89
        return max(fuzz.token_set_ratio(' '.join(sorted(a)),' '.join(sorted(b)))/100*.94,0)
    # Typo tolerance, but never match a purely generic label.
    if not (a-GENERIC and b-GENERIC):return 0.0
    return fuzz.ratio(' '.join(sorted(a)),' '.join(sorted(b)))/100*.93


def identify(text, counterparty, pool, aliases, remembered, direction, threshold):
    out=[]; alias_codes={aliases[(direction,normalize(x))] for x in (text,counterparty) if (direction,normalize(x)) in aliases}
    for a in pool:
        code=a['code']; known=ids(a['name'])|ids(a.get('source_name',a['name'])); observed=ids(text)|ids(counterparty)
        if known and observed and not known&observed:continue
        best=max(similarity(x,y) for x in (text,counterparty) for y in (a['name'],a.get('source_name',a['name'])))
        source='Nome da contraparte no balancete'
        if code in alias_codes:best=1.0;source='Identidade confirmada'
        for old in remembered.get(code,()):
            s=max(similarity(text,old),similarity(counterparty,old))
            if s>=.89 and s+.03>best:best=min(.99,s+.03);source='Memória de associações confirmadas'
        if best>=threshold:out.append(dict(code=code,name=a['name'],score=round(best,4),reason=source))
    out.sort(key=lambda x:(-x['score'],x['code']))
    if alias_codes and (len(alias_codes)!=1 or not out or out[0]['code'] not in alias_codes or any(x['code'] not in alias_codes and x['score']>=.98 for x in out)):return out[:5],True
    return out[:5],bool(len(out)>1 and out[0]['score']-out[1]['score']<.06)


def relevant_groups(accounts, plan):
    nodes=[(a['classification_code'].replace('.',''),normalize(a['description'])) for a in plan.values() if a['kind']=='S']
    groups={k:[] for k in ('supplier','customer')}
    for a in accounts.values():
        cat=a['category']
        if cat not in groups:continue
        cls=a['classification'].replace('.','');ancestors=[n for prefix,n in nodes if prefix and cls.startswith(prefix)]
        opposite='ATIVO' if cat=='supplier' else 'PASSIVO'
        if any(n==opposite or n.startswith(opposite+' ') for n in ancestors):continue
        patterns=('FORNECEDORES',) if cat=='supplier' else ('CLIENTES','DUPLICATAS A RECEBER','CONTAS A RECEBER DE CLIENTES')
        if any(n==p or n.startswith(p+' ') for n in ancestors for p in patterns):groups[cat].append(a)
    return groups

SPECIAL_ACCOUNT={
    'tarifa':r'\b(TARIFAS? BANCARIAS?|DESPESAS BANCARIAS|IOF|CESTA DE SERVICOS|PACOTE DE SERVICOS)\b',
    'tributo':r'\b(DARF|SIMPLES NACIONAL|TRIBUTOS?|IMPOSTOS?|GPS|FGTS|ICMS|IPTU|ISSQN|INSS|PIS|COFINS|IRPJ|CSLL)\b',
    'folha':r'\b(SALARIOS?|FOLHA DE PAGAMENTO|PRO LABORE|FERIAS|RESCISAO)\b',
    'aplicacao':r'\b(APLICACOES?|RESGATES?)\b',
    'emprestimo':r'\b(EMPRESTIMOS?|FINANCIAMENTOS?)\b',
    'adiantamento':r'\bADIANTAMENTOS?\b',
}
def special_choices(text,cat,pool,remembered):
    pattern=SPECIAL_ACCOUNT.get(cat)
    if not pattern:return []
    phrase=normalize(text);matches=[]
    for a in pool:
        n=normalize(a['name'])
        if not re.search(pattern,n):continue
        # Require specific shared terms or a confirmed exact association. A generic category alone is not identity.
        terms=set(re.findall(pattern,phrase)) & set(re.findall(pattern,n))
        exact_memory=any(normalize(x)==phrase for x in remembered.get(a['code'],()))
        exact_name=n==phrase or (' '+n+' ') in (' '+phrase+' ')
        specific=terms-{'TRIBUTO','TRIBUTOS','IMPOSTO','IMPOSTOS','SALARIO','SALARIOS'}
        score=.98 if exact_memory or exact_name else .90 if specific and cat in ('tarifa','tributo','folha') else .0
        if score:matches.append(dict(code=a['code'],name=a['name'],score=score,reason='Memória confirmada' if exact_memory else 'Natureza e descrição contábil'))
    return sorted(matches,key=lambda a:(-a['score'],a['code']))[:5]


def analyze(service, document, chart, review, version=None, baseline=False, threshold=.80, persist_baseline=False, baseline_month=None):
    if not .75<=threshold<=1:raise AccountingError('Similaridade mínima inválida.')
    c,actor=service.c,service.actor;doc=service._document(document);company=doc['company_id'];bank=doc['bank_code']
    pending=[t for t in review['items'] if t['status'] not in ('approved','blocked')]; summary=dict(analyzed=len(pending),suggested=0,review=0,unmatched=0,warning=None)
    review['intelligence_summary']=summary
    if not review['items']:return review
    def unavailable(message):
        summary['warning']=message
        for t in pending:
            sign=Decimal(t['amount_decimal'])>0
            t.update(status='pending',reason=message,debit=bank if sign else None,credit=None if sign else bank,rule_ids=[])
        summary['unmatched']=len(pending)
        return review
    months={t['transaction_date'][:7] for t in review['items']}
    if len(months)!=1:
        return unavailable('Extrato com várias competências: selecione um extrato mensal para validar saldos.')
    month=next(iter(months));v=latest(c,company,month,chart)
    if not v or (version and v['id']!=version):
        return unavailable('Importe e selecione o balancete mais recente da competência. Nenhuma sugestão automática com saldo foi liberada.')
    if persist_baseline and baseline:
        if baseline_month and normalize_month(baseline_month)!=month:return unavailable('Competência da confirmação diferente do extrato. Selecione o balancete da competência correta.')
        confirm_baseline(c,actor,company,v['id'])
    if not baseline and not baseline_confirmed(c,company,month,v['id']):
        return unavailable('Confirme que o balancete é anterior à contabilização bancária. Nenhuma sugestão automática com saldo foi liberada.')
    guard=Guard(c,actor,company)
    try:ctx=guard.context(month,chart,review_version=v['id'])
    except GuardError as e:return unavailable(str(e))
    historical_warning=(str(len(ctx['historical_entries']))+' aprovação(ões) de PDC anterior preservada(s); contas incompatíveis ficam para revisão.') if ctx['historical_entries'] else None
    from fpa import collect
    moves,_,docs,excluded,_=collect(c,actor,company);moves={m['id']:m for m in moves};guard.data=(moves,docs,excluded)
    # Analyze all accessible documents in this competence, once; shared availability is global.
    reviews={document:review}; banks={document:bank}
    related={m['document']:m['bank'] for m in moves.values() if m['date'][:7]==month and m['bank_active']}
    for other,b in related.items():
        if other==document:continue
        try:
            r=service.suggestions(other,chart)
        except AccountingError:continue
        if any(t['transaction_date'][:7]!=month for t in r['items']):continue
        reviews[other]=r;banks[other]=b
        r['intelligence_summary']=dict(analyzed=0,suggested=0,review=0,unmatched=0,warning=None)
    work=[(d,t) for d,r in reviews.items() for t in r['items'] if t['status'] not in ('approved','blocked')]
    if len(work)>10000:raise AccountingError('Limite de 10.000 movimentos por competência; divida a análise.')
    # Stable chronology across banks. Tie-break by document/transaction id.
    work.sort(key=lambda item:(item[1]['transaction_date'],banks[item[0]],item[0],item[1]['id']))
    pool=relevant_groups({k:a for k,a in ctx['accounts'].items() if k not in ctx['banks']},service._active_chart(company,chart))
    special_pool=[a for a in ctx['accounts'].values() if a['code'] not in ctx['banks'] and a['category'] in ('other','obligation')]
    aliases=lookup(c,company,chart); memory={s:defaultdict(list) for s in ('in','out')}
    for r in c.execute('SELECT sign,debit,credit,original_description FROM ei_approved_memory WHERE company_id=? AND chart_version_id=? AND active=1',(company,chart)):
        direction='in' if r['sign']>0 else 'out';code=r['credit'] if r['sign']>0 else r['debit']
        if r['original_description'] not in memory[direction][code]:memory[direction][code].append(r['original_description'])
    if len(work)*max([len(special_pool),*map(len,pool.values())],default=0)>1000000:raise AccountingError('Volume de comparações excede limite. Divida a revisão em extratos menores.')
    planned=defaultdict(int); cache={}
    # Count each review independently; reserve capacity only provisionally across this run.
    for r in reviews.values():r['intelligence_summary']['analyzed']=0
    for docid,t in work:
        summary=reviews[docid]['intelligence_summary'];summary['analyzed']+=1;bank=banks[docid]
        m=moves.get(t['id']); amount=int(Decimal(t['amount_decimal'])*100);direction='in' if amount>0 else 'out';cat=nature(t['original_description'],amount);old=dict(t)
        t.update(status='pending',reason='Sem correspondência confiável.',debit=bank if amount>0 else None,credit=bank if amount<0 else None,rule_ids=[])
        detail=dict(nature=cat,confidence='baixa',alternatives=[],version_id=v['id'],available=None,reserved=None,projected=None,committed=None,prior_suggestions=None,eligible=False)
        t['intelligence']=detail
        try:guard.bank_ok(ctx,bank,t['id'])
        except GuardError as e:t.update(status='review',reason=str(e));summary['review']+=1;continue
        if not m or m['approved'] or m['invalid_approval'] or t['id'] in ctx['reserved_ids']:
            t.update(status='review',reason='Movimentação reservada ou com aprovação anterior a revisar.');summary['review']+=1;continue
        if cat not in pool:
            # Route recognized non-counterparty movements only to matching account names.
            # Transfers are not homologated by the existing guard; leave them pending.
            choices=special_choices(t['original_description'],cat,special_pool,memory[direction]);detail['alternatives']=choices
            if not choices:
                t['reason']='Natureza '+cat+' identificada; confirme conta específica.';summary['unmatched']+=1;continue
            ambiguous=len(choices)>1 and choices[0]['score']-choices[1]['score']<.06
            top=choices[0];a=ctx['accounts'][top['code']];previous=old.get('credit') if amount>0 else old.get('debit')
            if a['category']=='other' or amount>0:
                detail.update(code=a['code'],name=a['name'],score=top['score'],confidence='baixa' if ambiguous else 'média')
                t.update(status='review',reason='Natureza identificada; metodologia atual não calcula cobertura desta operação. Confira a conta e o saldo manualmente.')
                # No prefilled accounting pair when the current method cannot calculate coverage.
                summary['review']+=1;continue
        else:
            key=(t['original_description'],m['counterparty'],direction)
            if key not in cache:cache[key]=identify(key[0],key[1] or '',pool[cat],aliases,memory[direction],direction,threshold)
            choices,ambiguous=cache[key];detail['alternatives']=choices
        if not choices:summary['unmatched']+=1;continue
        top=choices[0];code=top['code'];a=ctx['accounts'][code];cap=max(0,a['closing'] if amount>0 else -a['closing']);used=ctx['consumed'][code];reserved=ctx['reserved'][code];available=max(0,cap-used-reserved-planned[code]);projected=available-abs(amount)
        detail.update(balance=a['closing'],code=code,name=a['name'],entity=a['name'],confidence='alta' if top['score']>=.95 and not ambiguous else 'média' if not ambiguous else 'baixa',score=top['score'],available=available,reserved=reserved,committed=used,incorporated=ctx['posted'][code],prior_suggestions=planned[code],projected=projected)
        # Conflicting existing decisions are never overwritten silently.
        previous=old.get('credit') if amount>0 else old.get('debit')
        if code in ctx['blocked_codes']:
            detail.update(eligible=False,available=0,projected=-abs(amount));t.update(status='review',reason='Conta com aprovação histórica incompatível; revise esta conta.');summary['review']+=1;continue
        if ambiguous or old['status']=='conflict' or (previous and previous!=code):t.update(status='review',reason='Identidade ambígua ou memória divergente. Escolha a conta após conferência.');summary['review']+=1;continue
        if projected<0:t.update(status='review',reason='Saldo insuficiente, invertido ou comprometido.');summary['review']+=1;continue
        if top['score']<.85:t.update(status='review',reason='Identidade de baixa confiança. Confirme manualmente.');summary['review']+=1;continue
        planned[code]+=abs(amount);detail['eligible']=True
        t.update(status='suggested' if detail['confidence']=='alta' else 'review',reason=top['reason']+' · saldo suficiente',debit=bank if amount>0 else code,credit=code if amount>0 else bank)
        summary['suggested']+=1
    for r in reviews.values():
        r['intelligence_summary']['warning']=historical_warning
        r['intelligence_summary']['baseline_confirmed']=baseline_confirmed(c,company,month,v['id'])
        r['intelligence_summary']['version_id']=v['id']
        r['intelligence_summary']['month']=month
        r['intelligence_summary']['version']=v['version']
    review['other_reviews']={d:r for d,r in reviews.items() if d!=document}
    review['competence_summary']={k:sum(r['intelligence_summary'][k] for r in reviews.values()) for k in ('analyzed','suggested','review','unmatched')}
    review['competence_summary']['documents']=len(reviews)
    return review
