"""Explicitly confirmed counterparty aliases, never accounting rules or approvals."""
import json,re
import company_access as ca
from accounting import AccountingService,AccountingError
from balance86 import normalize,classify

class AliasError(AccountingError): pass

GENERIC={'PIX','PAGAMENTO','RECEBIMENTO','TRANSFERENCIA','RECEBIMENTO VENDAS','CLIENTES DIVERSOS','FORNECEDORES DIVERSOS','BOLETO','CARTAO','DEBITO','CREDITO','COMPRA','VENDA','DINHEIRO','TARIFA','SALDO','ESTORNO','OUTROS','DIVERSOS','BANCO','SEM IDENTIFICACAO','NAO IDENTIFICADO'}

def alias_key(value):
    if not isinstance(value,str) or not 1<=len(value.strip())<=200 or any(ord(x)<32 for x in value):raise AliasError('Informe uma descrição de contraparte válida (até 200 caracteres).')
    n=normalize(value)
    # Remove no distinguishing tokens; reject generic descriptions and numeric-only labels.
    if len(n)<5 or not re.search('[A-Z]{3}',n) or n in GENERIC or all(w in {'PIX','PAGAMENTO','RECEBIMENTO','TRANSFERENCIA','VENDAS','VENDA','BOLETO','CARTAO','DEBITO','CREDITO','COMPRA','DE','EM','PARA','ENVIADO','RECEBIDO','TED','DOC','LTDA','SA','ME','EPP','DIVERSOS','OUTROS','BANCO','TARIFA','ESTORNO','CLIENTES','FORNECEDORES','DINHEIRO','FISICO','MAQUININHA'} or w.isdigit() for w in n.split()):raise AliasError('Descrição genérica ou curta; identifique a contraparte individualmente.')
    return n

def migrate(c):
    c.execute('''CREATE TABLE IF NOT EXISTS ei_balance862_aliases(company TEXT NOT NULL REFERENCES companies(id),chart TEXT NOT NULL REFERENCES ei_chart_versions(id),direction TEXT NOT NULL CHECK(direction IN ('out','in')),normalized TEXT NOT NULL,alias TEXT NOT NULL,code TEXT NOT NULL,active INTEGER NOT NULL CHECK(active IN (0,1)),revision INTEGER NOT NULL CHECK(revision>0),actor TEXT NOT NULL REFERENCES users(username),reason TEXT NOT NULL,updated TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(company,chart,direction,normalized),FOREIGN KEY(chart,code) REFERENCES ei_chart_accounts(chart_version_id,reduced_code))''')

def _pool(c,actor,company,chart,direction):
    plan=AccountingService(c,actor)._active_chart(company,chart)
    banks={r[0] for r in c.execute('SELECT code FROM banks WHERE company=?',(company,))}
    rows=[dict(code=a['reduced_code'],name=a['description'],classification=a['classification_code'],kind=a['kind']) for a in plan.values()]
    synthetics=[a for a in rows if a['kind']=='S']
    if len(rows)*len(synthetics)>2000000:raise AliasError('Plano excede limite de análise de hierarquia.')
    categories=('supplier','obligation') if direction=='out' else ('customer',)
    return {a['code']:a for a in rows if a['kind']=='A' and a['code'] not in banks and classify(a,synthetics) in categories}

def _read_chart(c,actor,company,chart):
    ca.require(c,actor,company,mode='read')
    if not c.execute('SELECT 1 FROM ei_chart_versions WHERE company_id=? AND id=?',(company,chart)).fetchone():raise AliasError('Plano não encontrado.')

def list_aliases(c,actor,company,chart):
    _read_chart(c,actor,company,chart)
    return [dict(r) for r in c.execute('''SELECT a.*,p.description AS name FROM ei_balance862_aliases a JOIN ei_chart_accounts p ON p.chart_version_id=a.chart AND p.reduced_code=a.code WHERE a.company=? AND a.chart=? ORDER BY a.normalized,a.direction''',(company,chart))]

def history(c,actor,company,chart):
    _read_chart(c,actor,company,chart)
    return [dict(actor=r['actor'],at=r['occurred_at'],**json.loads(r['detail_json'])) for r in c.execute("SELECT actor,occurred_at,detail_json FROM ei_audit_events WHERE company_id=? AND event_type='balance862_alias_changed' AND json_extract(detail_json,'$.chart')=? ORDER BY occurred_at DESC,id DESC LIMIT 500",(company,chart))]

def change(c,actor,company,chart,body):
    ca.require(c,actor,company,mode='approve')
    if not c.in_transaction:raise AliasError('Operação exige transação de escrita.')
    direction=body.get('direction'); alias=body.get('alias'); reason=body.get('reason'); expected=body.get('revision'); action=body.get('action')
    if direction not in ('in','out') or action not in ('save','revoke') or type(expected)!=int or expected<0 or body.get('confirmed') is not True or not isinstance(reason,str) or not 10<=len(reason.strip())<=500:raise AliasError('Confirme a associação e informe justificativa de 10 a 500 caracteres.')
    n=alias_key(alias);AccountingService(c,actor)._active_chart(company,chart)
    old=c.execute('SELECT * FROM ei_balance862_aliases WHERE company=? AND chart=? AND direction=? AND normalized=?',(company,chart,direction,n)).fetchone()
    if expected!=(old['revision'] if old else 0):raise AliasError('Associação alterada ou já existente. Atualize a lista antes de editar.')
    if action=='revoke':
        if not old or not old['active']:raise AliasError('Associação ativa não encontrada.')
        code=old['code'];alias=old['alias'];active=0
    else:
        code=body.get('code');pool=_pool(c,actor,company,chart,direction)
        if not isinstance(code,str) or code not in pool:raise AliasError('Selecione uma conta analítica de contraparte compatível com a direção.')
        if any(a['code']!=code and normalize(a['name'])==n for a in pool.values()):raise AliasError('Conflito com nome exato de outra conta do plano.')
        active=1
        if not old and c.execute('SELECT count(*) FROM ei_balance862_aliases WHERE company=? AND chart=?',(company,chart)).fetchone()[0]>=10000:raise AliasError('Limite de associações do plano atingido.')
    c.execute('''INSERT INTO ei_balance862_aliases(company,chart,direction,normalized,alias,code,active,revision,actor,reason) VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(company,chart,direction,normalized) DO UPDATE SET alias=excluded.alias,code=excluded.code,active=excluded.active,revision=excluded.revision,actor=excluded.actor,reason=excluded.reason,updated=CURRENT_TIMESTAMP''',(company,chart,direction,n,alias.strip(),code,active,expected+1,actor,reason.strip()))
    AccountingService(c,actor).audit(company,'balance862_alias_changed',dict(chart=chart,direction=direction,normalized=n,alias=alias.strip(),code=code,active=bool(active),revision=expected+1,reason=reason.strip(),before=dict(old) if old else None))
    return dict(normalized=n,code=code,active=bool(active),revision=expected+1)

def lookup(c,company,chart):
    # Internal caller already authorized the company and active chart. No cross-plan reuse.
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ei_balance862_aliases'").fetchone():return {}
    return {(r['direction'],r['normalized']):r['code'] for r in c.execute('SELECT direction,normalized,code FROM ei_balance862_aliases WHERE company=? AND chart=? AND active=1',(company,chart))}

def identify(name,pool,learned,direction,threshold):
    from balance86 import matches
    found=matches(name,pool,threshold)
    try:n=alias_key(name)
    except AliasError:return found,None
    code=learned.get((direction,n))
    if not code:return found,None
    a=next((a for a in pool if a['code']==code),None)
    if not a or any(x['code']!=code and x['score']==1 for x in found):return found,'conflict'
    return [dict(code=code,name=a['name'],score=1.0,source='confirmed_alias')]+[x for x in found if x['code']!=code][:4],'confirmed_alias'
