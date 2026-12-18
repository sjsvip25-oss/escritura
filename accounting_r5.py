"""R5 additive tools. No automatic accounting decisions or external transmission."""
import hashlib, json
from datetime import date, timedelta
import balance86 as bal
import bank_layouts as bl
import organizations as org
import company_access as ca
import exports
from accounting import AccountingService
from balance861 import Guard
from fastapi import HTTPException


def derive(current, previous, cnpj):
    a=bal.parse(current,cnpj,allow_accumulated=True)
    b=bal.parse(previous,cnpj,allow_accumulated=True)
    start=date.fromisoformat(a['start']); end=date.fromisoformat(a['end']); first=end.replace(day=1)
    if start>=first or a['start']!=b['start'] or date.fromisoformat(b['end'])!=first-timedelta(days=1):
        raise bal.BalanceError('Os dois acumulados devem ter o mesmo início e terminar em meses consecutivos completos.')
    old={x['code']:x for x in b['accounts']};new={x['code']:x for x in a['accounts']}
    if old.keys()!=new.keys():raise bal.BalanceError('Conjunto de contas divergente; não presuma saldo zero nas contas omitidas.')
    rows=[]
    for x in a['accounts']:
        y=old[x['code']]
        if any(x[k]!=y[k] for k in ('opening','kind','nature','classification','name')):
            raise bal.BalanceError('Identidade ou saldo inicial divergente na conta '+x['code']+'.')
        d=x['debit']-y['debit']; cr=x['credit']-y['credit']
        if min(d,cr)<0 or y['closing']+d-cr!=x['closing']:
            raise bal.BalanceError('Movimentação acumulada inconsistente na conta '+x['code']+'.')
        rows.append(dict(x,opening=y['closing'],debit=d,credit=cr))
    def money(v):return ('-' if v<0 else '')+f'{abs(v)//100},{abs(v)%100:02d}'
    lines=[]
    for x in rows:
        f=['']*28;f[:9]=[x['code'],x['name'],x['classification'],x['kind'],*[money(x[k]) for k in ('opening','debit','credit','closing')],a['cnpj']]
        f[16:19]=[first.strftime('%d/%m/%Y'),end.strftime('%d/%m/%Y'),x['nature']];lines.append('\t'.join(f))
    raw=('\n'.join(lines)+'\n').encode('utf-8-sig')
    # Validate the derived document with the unchanged monthly contract.
    bal.parse(raw,cnpj,first.isoformat()[:7])
    return raw, {'month':first.isoformat()[:7],'start':a['start'],'previous_end':b['end'],'end':a['end'],'current_sha256':a['sha256'],'previous_sha256':b['sha256'],'derived_sha256':hashlib.sha256(raw).hexdigest(),'count':len(rows),'rows':rows[:50]}


def conversion(c,u,company,chart,current,previous,token=None):
    ca.require(c,u,company,mode='approve')
    plan=AccountingService(c,u)._active_chart(company,chart)
    co=c.execute('SELECT cnpj FROM companies WHERE id=?',(company,)).fetchone()
    if not co or not co[0]:raise bal.BalanceError('Cadastre o CNPJ antes da conversão.')
    raw,p=derive(current,previous,co[0]);parsed=bal.parse(raw,co[0],p['month'])
    if any(x['code'] not in plan or plan[x['code']]['kind']!=x['kind'] or plan[x['code']]['classification_code'].replace('.','')!=x['classification'].replace('.','') for x in parsed['accounts']):
        raise bal.BalanceError('Conta ou classificação divergente do plano ativo; confira os arquivos.')
    p['token']=hashlib.sha256(exports.canonical([company,chart,p['current_sha256'],p['previous_sha256'],p['derived_sha256']])).hexdigest()
    if token is None:return p
    if token!=p['token']:raise HTTPException(409,'Arquivos ou plano alterados após a prévia.')
    result=bal.save(c,u,company,chart,p['month'],raw)
    detail={k:v for k,v in p.items() if k not in ('rows','token')};detail.update(balance_id=result['id'],chart=chart)
    AccountingService(c,u).audit(company,'r5_accumulated_conversion',detail)
    return result|{'provenance':detail}


def catalog(c,u):
    from workspace import layout_catalog
    entries=[]
    o=org.active_org(c,u)
    scopes=[('personal',bl.list_layouts(c,u),lambda i,v:bl.history(c,u,i,v))]
    if o:scopes.append(('organization',org.list_layouts(c,u,o),lambda i,v:org.history(c,u,o,i,v)))
    for scope,layouts,history in scopes:
        for row in layouts:
            if not row['active']:continue
            h=history(row['id'],row['version'])
            activation=next((e for e in h['events'] if e['action'] in ('activate','layout_activate')),None)
            test=next((t for t in h['tests'] if activation and t['id']==activation['test_id'] and t['passed']),None)
            if not test:continue
            table, scope_col, scope_id=('ei_bank_layout_tests','owner',u) if scope=='personal' else ('ei_org_layout_tests','org',o)
            if not c.execute(f'SELECT 1 FROM {table} WHERE id=? AND {scope_col}=? AND layout_id=? AND version=? AND spec_sha256=? AND passed=1',(test['id'],scope_id,row['id'],row['version'],row['sha256'])).fetchone():continue
            entries.append({'scope':scope,'id':row['id'],'version':row['version'],'bank':row['bank'],'sha256':row['sha256'],'test_id':test['id'],'tested_at':test['created_at'],'format':'PDF / .eslayout','status':'active_locally_homologated'})
    return {'homologated':entries,'built_in_profiles':layout_catalog()}

# Segment-specific reusable candidate filters; no assumptions about reduced codes.
TEMPLATES={
 'comercio': [('Receitas de vendas',('VENDA','MERCADORIA')),('Estoque',('ESTOQUE','MERCADORIAS')),('Fornecedores',('FORNECEDOR',)),('Taxas de cartões',('TAXA CARTAO','TAXAS CARTAO','TAXAS DE CARTAO'))],
 'servicos': [('Receitas de serviços',('SERVICO','SERVICOS')),('Clientes',('CLIENTE','CLIENTES')),('Serviços de terceiros',('TERCEIROS',)),('Despesas administrativas',('ADMINISTRATIVA','ADMINISTRATIVAS'))],
 'industria': [('Matérias-primas',('MATERIA PRIMA','MATERIAS PRIMAS')),('Produção',('PRODUCAO',)),('Custos industriais',('INDUSTRIAL','INDUSTRIAIS')),('Fornecedores',('FORNECEDOR','FORNECEDORES'))],
 'condominios': [('Cotas condominiais',('COTA CONDOMINIAL','COTAS CONDOMINIAIS','TAXA CONDOMINIAL')),('Manutenção',('MANUTENCAO',)),('Água e energia',('AGUA','ENERGIA')),('Fundo de reserva',('FUNDO DE RESERVA',))],
 'rural': [('Receitas rurais',('RECEITA RURAL','PRODUCAO RURAL')),('Insumos',('INSUMO','INSUMOS')),('Máquinas e equipamentos',('MAQUINAS','EQUIPAMENTOS')),('Arrendamentos',('ARRENDAMENTO','ARRENDAMENTOS'))]}

def template(c,u,company,chart,segment):
    ca.require(c,u,company,mode='read');plan=AccountingService(c,u)._active_chart(company,chart)
    if segment not in TEMPLATES:raise HTTPException(400,'Segmento indisponível.')
    normalized=[(code,a, ' '+bal.normalize(a['description'])+' ') for code,a in plan.items() if a['kind']=='A']
    rows=[]
    for title,terms in TEMPLATES[segment]:
        candidates=[{'code':code,'description':a['description'],'classification':a['classification_code']} for code,a,n in normalized if any(' '+t+' ' in n for t in terms)]
        rows.append({'category':title,'count':len(candidates),'candidates':candidates[:50]})
    return {'segment':segment,'version':1,'chart':chart,'suggestions_only':True,'categories':rows}


def neutral_export(c,u,company,batch):
    ca.require(c,u,company,mode='approve');r=exports.get_batch(c,u,company,batch)
    if r['status']!='generated':raise exports.ExportError('Somente lote gerado e ainda não confirmado pode usar o adaptador alternativo.')
    s=json.loads(r['snapshot'])
    if exports.digest(r['txt'])!=r['txt_sha']:raise exports.ExportError('Integridade do lote inválida.')
    exports.validate_txt(r['txt'],s)
    guard=Guard(c,u,company);items=[]
    for item in s['rows']:
        if len(item['pairs'])!=1 or c.execute('SELECT count(*) FROM ei_accounting_entry_lines WHERE entry_id=?',(item['entry_id'],)).fetchone()[0]!=2:raise exports.ExportError('Partida histórica não suportada.')
        guard.export_check(item)
        pair=item['pairs'][0];items.append({'entry_id':item['entry_id'],'date':item['date'],'history':item['history'],'debit':pair['debit'],'credit':pair['credit'],'amount_cents':pair['cents']})
    if len(items)!=r['entry_count'] or sum(i['amount_cents'] for i in items)!=int(r['total_cents']):raise exports.ExportError('Totais divergentes.')
    return {'format':'escritura-neutral-v1','batch_id':batch,'cnpj':s['cnpj'],'start':s['start'],'end':s['end'],'source_txt_sha256':r['txt_sha'],'entries':items}
