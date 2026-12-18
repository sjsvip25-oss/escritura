"""Provider-neutral declarative bank layouts. No executable rules or user regex.
SONE — Portable Bank Layout Engine V1/V2.
"""
from __future__ import annotations
import hashlib, json, re, uuid
from datetime import datetime, timezone
from decimal import Decimal
from extrato_engine.models import Metadata, Transaction, Checkpoint, Validation, PageExtraction, ParseResult
from extrato_engine.normalize import normalize_text

MAX_SPEC=32768
MAX_ROWS=2000
FORMATS={'dd/MM/yyyy':'%d/%m/%Y','yyyy-MM-dd':'%Y-%m-%d','dd.MM.yyyy':'%d.%m.%Y','MM/dd/yyyy':'%m/%d/%Y','dd/MM':'%d/%m'}
FIELDS={'date','description','amount','direction','balance','debit','credit','reference','counterparty'}
class LayoutError(ValueError): pass

def require(ok,msg):
    if not ok: raise LayoutError(msg)
def clean(v,limit=120):
    require(isinstance(v,str) and 0<len(v)<=limit and v.strip()==v and not any(ord(c)<32 or 0xD800<=ord(c)<=0xDFFF for c in v),'Texto de configuração inválido.')
    return v
def arr(v,low=0,high=20):
    require(isinstance(v,list) and low<=len(v)<=high,'Lista de configuração inválida.')
    vals=[clean(x) for x in v];require(len({x.casefold() for x in vals})==len(vals),'Itens repetidos.');return vals
def canon(d):return json.dumps(d,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def digest(s):return hashlib.sha256(s.encode('utf-8')).hexdigest()
def unique_pairs(pairs):
    d={}
    for k,v in pairs:
        require(k not in d,'Chave JSON duplicada.');d[k]=v
    return d

def validate(raw):
    require(isinstance(raw,str),'Layout deve ser JSON UTF-8.')
    try: size=len(raw.encode('utf-8'))
    except UnicodeError as e:raise LayoutError('UTF-8 inválido.') from e
    require(size<=MAX_SPEC,'Layout deve ser JSON UTF-8 de até 32 KiB.')
    try:d=json.loads(raw,object_pairs_hook=unique_pairs,parse_constant=lambda _:None)
    except (ValueError,RecursionError) as e:raise LayoutError('JSON inválido ou duplicado.') from e
    require(isinstance(d,dict),'A raiz do layout deve ser um objeto JSON.')
    if type(d.get('schema_version')) is int and d.get('schema_version')==2:
        return validate_v2(d)
    required={'schema_version','id','version','bank','markers','header','separator','columns','date_format','decimal_separator','amount_mode','opening_prefix','closing_prefix','period_prefix','ignore_prefixes','order'}
    require(required<=d.keys() and d.keys()<=required|{'continuation_prefix'},'Campos obrigatórios ou desconhecidos: consulte o contrato v1.')
    require(type(d['schema_version']) is int and d['schema_version']==1,'Versão de esquema não suportada.')
    require(isinstance(d['id'],str) and re.fullmatch(r'[a-z][a-z0-9_-]{2,63}',d['id']),'ID inválido.')
    require(type(d['version']) is int and 1<=d['version']<=1000000,'Versão deve ser inteiro positivo.')
    for k in ('bank','header','opening_prefix','closing_prefix','period_prefix'):clean(d[k])
    markers=arr(d['markers'],2,10);ignores=arr(d['ignore_prefixes'],0,20)
    require(d['header'].casefold() not in {m.casefold() for m in markers},'O cabeçalho deve ser distinto dos marcadores.')
    require(isinstance(d['separator'],str) and d['separator'] in ('whitespace','|',';','\t'),'Separador não suportado.')
    cols=arr(d['columns'],3,8);require(set(cols)<=FIELDS and {'date','description'}<=set(cols),'Colunas inválidas.')
    require(cols[0]=='date','A primeira coluna deve ser date.')
    require(isinstance(d['amount_mode'],str) and d['amount_mode'] in ('signed','suffix_dc','direction','split'),'Modo de valor inválido.')
    money={'signed':{'amount'},'suffix_dc':{'amount'},'direction':{'amount','direction'},'split':{'debit','credit'}}[d['amount_mode']]
    require(set(cols)&{'amount','direction','debit','credit'}==money,'Colunas monetárias incompatíveis com o modo.')
    require(isinstance(d['date_format'],str) and d['date_format'] in FORMATS,'Formato de data inválido.')
    require(isinstance(d['decimal_separator'],str) and d['decimal_separator'] in (',','.'),'Separador decimal inválido.')
    require(isinstance(d['order'],str) and d['order'] in ('ascending','descending'),'Ordem inválida.')
    prefixes=[d[k] for k in ('opening_prefix','closing_prefix','period_prefix')]+ignores
    if 'continuation_prefix' in d:prefixes.append(clean(d['continuation_prefix']))
    require(not any(x.casefold().startswith(y.casefold()) for i,x in enumerate(prefixes) for j,y in enumerate(prefixes) if i!=j),'Prefixos sobrepostos.')
    require(not any(re.match(r'^\d',p) for p in prefixes+markers+[d['header']]),'Marcadores, cabeçalho e prefixos não podem começar por dígito.')
    return d

def identification_markers(spec):
    """Return the validated profile's identifying markers across V1 and V2."""
    if not isinstance(spec, dict):
        spec = validate(spec)
    if spec.get('schema_version') == 2:
        return tuple(spec['identification']['markers'])
    return tuple(spec['markers'])


def norm(s):return normalize_text(s).casefold()
def matches(d,pages):
    if not pages:return False
    if d.get('schema_version')==2:
        cfg=d['identification']; lines=[norm(x) for x in pages[0].text.splitlines()[:cfg['search_lines']] if x.strip()]
        found=[any(norm(m) in line for line in lines) for m in cfg['markers']]
        return all(found) if cfg['match_mode']=='all' else any(found)
    first={norm(x) for x in pages[0].text.splitlines()[:40] if x.strip()}
    return all(norm(m) in first for m in d['markers'])

def money(raw,d,mode='signed'):
    s=raw.strip();sep=d['decimal_separator'];th='.' if sep==',' else ','
    pattern=rf'(?:\d{{1,3}}(?:{re.escape(th)}\d{{3}})+|\d+){re.escape(sep)}\d{{2}}'
    if mode=='suffix_dc':
        m=re.fullmatch('('+pattern+r')\s*([DC])',s,re.I)
        require(m is not None,'Valor D/C inválido.');sign=-1 if m[2].upper()=='D' else 1;s=m[1]
    else:
        m=re.fullmatch('([+-]?)('+pattern+')',s)
        require(m is not None,'Valor inválido.');sign=-1 if m[1]=='-' else 1;s=m[2]
    require(len(s)<=24,'Valor acima do limite.')
    return Decimal(s.replace(th,'').replace(sep,'.'))*sign

def full_date(s,fmt):
    try:
        value=datetime.strptime(s,fmt).date()
        require(value.strftime(fmt)==s,'Data fora do formato declarado.')
        return value
    except ValueError as e:raise LayoutError('Data inválida.') from e

def tx_date(s,d,period):
    fmt=FORMATS[d['date_format']]
    if d['date_format']!='dd/MM':return full_date(s,fmt)
    require(period is not None,'Data sem ano exige período impresso.')
    choices=[]
    for y in range(period[0].year,period[1].year+1):
        try:x=full_date(s+'/'+str(y),'%d/%m/%Y')
        except LayoutError:continue
        if period[0]<=x<=period[1]:choices.append(x)
    require(len(choices)==1,'Ano ambíguo ou fora do período.');return choices[0]

def cells(line,d):
    cols=d['columns'];sep=d['separator']
    if sep=='whitespace':
        parts=line.split();i=cols.index('description');tail=len(cols)-i-1
        require(len(parts)>=len(cols),'Colunas insuficientes.')
        vals=parts[:i]+[' '.join(parts[i:len(parts)-tail if tail else len(parts)])]+(parts[-tail:] if tail else [])
    else:vals=[x.strip() for x in line.split(sep)]
    require(len(vals)==len(cols),'Quantidade de colunas divergente.');return dict(zip(cols,vals))

def parse_pages(d,pages,source=''):
    if d.get('schema_version')==2:
        return parse_pages_v2(d,pages,source)
    meta=Metadata(institution=d['bank'])
    # Period must be explicit and unambiguous; do not infer from transactions.
    meta.period_start=meta.period_end=None
    issues=[];txs=[];cps=[];results=[];periods=[];openings=[];closings=[];section=False;positions=[]
    def issue(page,reason,raw=''):
        if len(issues)>=2000:raise LayoutError('Limite de inconsistências atingido.')
        issues.append({'page':page,'reason':reason,'raw':raw[:500],'severity':'error'})
    require(len(pages)<=500 and sum(len(p.text) for p in pages)<=4_000_000,'Texto ou número de páginas acima do limite.')
    if not matches(d,pages):issue(1,'Marcadores de identificação não encontrados.')
    printed=[];totals=[]
    for p in pages:
        for m in re.finditer(r'(?mi)^\s*(?:(?:Página|Pagina|Folha)\s*:?\s+)?(\d{1,3})\s*(?:de|/)\s*(\d{1,3})\s*$',p.text):
            n,t=map(int,m.groups());printed.append(n);totals.append(t)
    if printed:
        if len(set(totals))!=1 or any(not 1<=n<=totals[0] for n in printed):issue(1,'Paginação impressa conflitante.')
        else:
            meta.source_page_numbers=sorted(set(printed));meta.missing_source_pages=sorted(set(range(1,totals[0]+1))-set(printed))
            if meta.missing_source_pages:issue(1,'Páginas impressas ausentes.')
    prefix=d['period_prefix'];fmt=FORMATS[d['date_format']] if d['date_format']!='dd/MM' else '%d/%m/%Y'
    for p in pages:
        for line in p.text.splitlines():
            line=line.strip()
            if line.casefold().startswith(prefix.casefold()):
                try:
                    parts=line[len(prefix):].strip().split(' a ');require(len(parts)==2,'Período deve usar separador literal " a ".')
                    a,b=[full_date(x,fmt) for x in parts];require(a<=b and (b-a).days<=366,'Período inválido ou superior a 366 dias.');periods.append((a,b))
                except LayoutError as e:issue(p.number,str(e),line)
    period=periods[0] if periods and len(set(periods))==1 else None
    if not period:issue(1,'Período impresso ausente ou conflitante.')
    else:meta.period_start,meta.period_end=period
    markers={norm(m) for m in d['markers']};header=norm(d['header']);header_count=0;last_tx=None
    for p in pages:
        bad=p.source_mode=='unreadable' or bool(p.ocr_error)
        results.append(PageExtraction(p.number,p.source_mode,'failed' if bad else 'processed',p.ocr_error,p.text))
        if bad:issue(p.number,'Página ilegível ou OCR falhou.')
        if len(p.text.splitlines())>20000:raise LayoutError('Página excede limite de linhas.')
        for raw in p.text.splitlines():
            line=raw.strip();n=norm(line)
            if not line:continue
            if len(line)>3000:issue(p.number,'Linha acima do limite.');continue
            if n==header:section=True;header_count+=1;last_tx=None;continue
            if n in markers or line.casefold().startswith(prefix.casefold()):last_tx=None;continue
            cp=False
            for key,items,label in [('opening_prefix',openings,'Saldo inicial'),('closing_prefix',closings,'Saldo final')]:
                pre=d[key]
                if line.casefold().startswith(pre.casefold()):
                    try:
                        val=money(line[len(pre):].strip(),d,'suffix_dc' if d['amount_mode']=='suffix_dc' else 'signed');items.append(val);positions.append((key,len(txs)));cps.append(Checkpoint(period[0 if key=='opening_prefix' else 1] if period else None,val,p.number,label))
                    except LayoutError as e:issue(p.number,str(e),line)
                    cp=True;last_tx=None;break
            if cp:continue
            # Never ignore lines starting with a date or numeric token.
            if any(line.casefold().startswith(x.casefold()) for x in d['ignore_prefixes']):last_tx=None;continue
            pre=d.get('continuation_prefix')
            if pre and line.casefold().startswith(pre.casefold()):
                if last_tx is None or last_tx.page!=p.number:issue(p.number,'Continuação sem lançamento anterior na página.',line)
                else:last_tx.description+=' '+line[len(pre):].strip().upper();last_tx.raw_text+='\n'+line
                continue
            try:
                require(section,'Linha não reconhecida antes do cabeçalho.');v=cells(line,d);dt=tx_date(v['date'],d,period);require(period and period[0]<=dt<=period[1],'Data fora do período.')
                mode=d['amount_mode'];require(bool(v['description'].strip()),'Histórico vazio.')
                if mode=='split':
                    deb=money(v['debit'],d) if v['debit'] else Decimal(0);cre=money(v['credit'],d) if v['credit'] else Decimal(0)
                    require(deb>=0 and cre>=0 and bool(deb)!=bool(cre),'Débito/crédito incompatível.');val=cre-deb
                elif mode=='direction':
                    val=money(v['amount'],d);require(val>0 and v['direction'].upper() in ('D','C'),'Indicador de direção inválido.');val*= -1 if v['direction'].upper()=='D' else 1
                else:val=money(v['amount'],d,mode)
                require(val!=0,'Movimentação zero exige revisão.')
                bal=money(v['balance'],d,'suffix_dc' if mode=='suffix_dc' else 'signed') if 'balance' in v else None
                require(len(txs)<MAX_ROWS,'Limite de movimentações atingido.')
                last_tx=Transaction(dt,v['description'].upper(),val,document=v.get('reference',''),balance=bal,bank=d['bank'],page=p.number,raw_text=line,strategy=f"custom:{d['id']}@{d['version']}");txs.append(last_tx)
            except LayoutError as e:issue(p.number,str(e),line);last_tx=None
    if not header_count:issue(1,'Cabeçalho não encontrado.')
    if not txs:issue(1,'Nenhuma movimentação extraída.')
    if len(openings)!=1 or len(closings)!=1:issue(1,'Exatamente um saldo inicial e final são obrigatórios.')
    expected_positions={'opening_prefix':0,'closing_prefix':len(txs)} if d['order']=='ascending' else {'opening_prefix':len(txs),'closing_prefix':0}
    if any(expected_positions[k]!=n for k,n in positions):issue(1,'Posição do saldo inicial/final incompatível com a ordem.')
    chronological=txs if d['order']=='ascending' else list(reversed(txs))
    if any(a.date>b.date for a,b in zip(chronological,chronological[1:])):issue(1,'Ordem cronológica divergente.')
    v=Validation(order='crescente' if d['order']=='ascending' else 'decrescente')
    for t in txs:
        if t.value>0:v.total_credits+=t.value
        else:v.total_debits+=t.value
    v.net=v.total_credits+v.total_debits;v.high_confidence_count=len(txs)
    if len(openings)==len(closings)==1:
        running=openings[0]
        for t in chronological:
            running+=t.value
            if t.balance is not None and running!=t.balance:issue(t.page,'Saldo intermediário divergente.',t.raw_text)
        if running!=closings[0]:issue(1,'Saldo inicial + movimentações não fecha com saldo final.')
    for a,b in zip(chronological,chronological[1:]):
        if a.balance is not None and b.balance is not None:
            v.balance_pairs_checked+=1;v.balance_pairs_closed+=int(a.balance+b.value==b.balance)
    if any(p.ocr_used for p in pages):meta.warnings.append('OCR: conferência manual obrigatória.')
    if issues:meta.warnings.append('Layout personalizado: inconsistências bloqueiam a extração.')
    return ParseResult(source,txs,cps,meta,v,issues,0.0 if issues else 1.0,'Baixa' if issues else 'Alta',pages=results,profile_name=f"custom:{d['id']}@{d['version']}:{digest(canon(d))[:16]}")


# Portable Bank Layout v2 -----------------------------------------------------
# V2 keeps the existing manager, storage, approval and audit lifecycle. It only
# expands the declarative extraction contract; it never executes user code.
V2_MODES={'sequential_records','delimited_rows','fixed_width_rows','visual_columns'}
V2_DATE_FORMATS={'dd/MM/yyyy':'%d/%m/%Y','dd/MM/yy':'%d/%m/%y','yyyy-MM-dd':'%Y-%m-%d','dd.MM.yyyy':'%d.%m.%Y','MM/dd/yyyy':'%m/%d/%Y','dd/MM':'%d/%m'}


def _v2_keys(obj, required, optional=(), label='objeto'):
    require(isinstance(obj,dict) and set(required)<=obj.keys() and obj.keys()<=set(required)|set(optional),f'Estrutura inválida em {label}.')


def validate_v2(d):
    _v2_keys(d,('schema_version','id','version','bank','identification','mode','period','money'),('sequence','table','notes'),'layout v2')
    require(type(d['schema_version']) is int and d['schema_version']==2,'Versão de esquema não suportada.')
    require(isinstance(d['id'],str) and re.fullmatch(r'[a-z][a-z0-9_-]{2,63}',d['id']),'ID inválido.')
    require(type(d['version']) is int and 1<=d['version']<=1000000,'Versão deve ser inteiro positivo.')
    clean(d['bank'],160)
    ident=d['identification'];_v2_keys(ident,('markers','match_mode','search_lines'),label='identification')
    arr(ident['markers'],2,12);require(ident['match_mode'] in ('all','any'),'match_mode inválido.')
    require(type(ident['search_lines']) is int and 5<=ident['search_lines']<=100,'search_lines deve estar entre 5 e 100.')
    require(d['mode'] in V2_MODES,'Modo de extração v2 inválido.')
    period=d['period'];_v2_keys(period,('prefix','separator','date_format','max_days'),label='period')
    clean(period['prefix'],120);clean(period['separator'],24)
    require(period['date_format'] in V2_DATE_FORMATS and period['date_format']!='dd/MM','Formato de período inválido; o período impresso deve conter o ano.')
    require(type(period['max_days']) is int and 1<=period['max_days']<=730,'max_days inválido.')
    money_cfg=d['money'];_v2_keys(money_cfg,('decimal_separator','thousands_separator','currency_symbols','negative_style','allow_dc_suffix'),label='money')
    require(money_cfg['decimal_separator'] in (',','.'),'Separador decimal inválido.')
    require(money_cfg['thousands_separator'] in ('.',',',' ','','none') and money_cfg['thousands_separator']!=money_cfg['decimal_separator'],'Separador de milhar inválido.')
    arr(money_cfg['currency_symbols'],0,5)
    require(money_cfg['negative_style'] in ('leading','trailing','parentheses','leading_or_parentheses','leading_or_trailing','all'),'negative_style inválido.')
    require(type(money_cfg['allow_dc_suffix']) is bool,'allow_dc_suffix deve ser booleano.')
    if d['mode']=='sequential_records':
        require('sequence' in d and 'table' not in d,'Modo sequencial exige sequence e não aceita table.')
        q=d['sequence'];_v2_keys(q,('opening_labels','closing_labels','ignore_labels','table_header_markers','reference_policy','description_policy','max_description_lines','max_reference_lines','balance_required','order_policy','opening_before_period_days','date_regression'),('date_format','inline_money','checkpoints_required'),'sequence')
        for k in ('opening_labels','closing_labels','ignore_labels','table_header_markers'):arr(q[k],1 if k=='table_header_markers' else 0,20)
        label_sets=[q['opening_labels'],q['closing_labels'],q['ignore_labels']]
        normalized_labels=[[norm(x) for x in group] for group in label_sets]
        for i,a in enumerate(normalized_labels):
            for b in normalized_labels[i+1:]:
                require(not any(x==y or x.startswith(y) or y.startswith(x) for x in a for y in b),'Rótulos de saldo e linhas ignoradas ambíguos.')
        require(q['reference_policy'] in ('collect_non_money_lines','first_line_description_rest_reference','none'),'reference_policy inválida.')
        require(q.get('inline_money','none') in ('none','currency_tokens'),'inline_money inválido.')
        if q.get('inline_money')=='currency_tokens':require(bool(money_cfg['currency_symbols']),'inline_money exige currency_symbols configurado.')
        require(q['description_policy']=='same_line_or_next_line','description_policy inválida.')
        for k in ('max_description_lines','max_reference_lines'):
            require(type(q[k]) is int and 1<=q[k]<=12,f'{k} inválido.')
        require(type(q['balance_required']) is bool,'balance_required inválido.')
        require(q['order_policy'] in ('source','ascending','descending'),'order_policy inválido.')
        require(type(q['opening_before_period_days']) is int and 0<=q['opening_before_period_days']<=7,'opening_before_period_days inválido.')
        require(q['date_regression'] in ('warn','block'),'date_regression inválido.')
        require(type(q.get('checkpoints_required',True)) is bool,'checkpoints_required inválido.')
    else:
        require('table' in d and 'sequence' not in d,'Modo de tabela exige table e não aceita sequence.')
        t=d['table'];_v2_keys(t,('header','columns','date_format','amount_mode','order','opening_prefix','closing_prefix'),('separator','period_prefix','ignore_prefixes','continuation_prefix','ranges','row_tolerance','opening_labels','closing_labels','ignore_labels','header_markers','continuation_target','continuation_max_gap','balance_required','opening_before_period_days','date_regression','allow_page_continuation'),'table')
        clean(t['header'],240);arr(t['columns'],3,8)
        require(t['columns'][0]=='date' and 'description' in t['columns'] and set(t['columns'])<=FIELDS,'Colunas de tabela inválidas.')
        require(t['date_format'] in V2_DATE_FORMATS,'Formato de data inválido.')
        require(t['amount_mode'] in ('signed','suffix_dc','direction','split'),'amount_mode inválido.')
        if t['amount_mode']=='suffix_dc':require(money_cfg['allow_dc_suffix'],'suffix_dc exige allow_dc_suffix=true.')
        monetary={'signed':{'amount'},'suffix_dc':{'amount'},'direction':{'amount','direction'},'split':{'debit','credit'}}[t['amount_mode']]
        require(set(t['columns'])&{'amount','direction','debit','credit'}==monetary,'Colunas monetárias incompatíveis com amount_mode.')
        require(t['date_format']==period['date_format'] or t['date_format']=='dd/MM','Formato de data da tabela deve coincidir com o período ou usar dd/MM com ano inferido do período.')
        require(t['order'] in ('source','ascending','descending'),'order inválido.')
        require(type(t.get('balance_required',False)) is bool,'balance_required inválido.')
        require(type(t.get('allow_page_continuation',False)) is bool,'allow_page_continuation inválido.')
        require(type(t.get('opening_before_period_days',1)) is int and 0<=t.get('opening_before_period_days',1)<=7,'opening_before_period_days inválido.')
        require(t.get('date_regression','warn') in ('warn','block'),'date_regression inválido.')
        if 'header_markers' in t:arr(t['header_markers'],2,12)
        if 'continuation_target' in t:require(t['continuation_target'] in ('description','reference','counterparty'),'continuation_target inválido.')
        if 'continuation_max_gap' in t:require(type(t['continuation_max_gap']) in (int,float) and 1<=t['continuation_max_gap']<=60,'continuation_max_gap inválido.')
        clean(t['opening_prefix']);clean(t['closing_prefix'])
        if 'period_prefix' in t:clean(t['period_prefix'])
        if 'ignore_prefixes' in t:arr(t['ignore_prefixes'],0,30)
        for k in ('opening_labels','closing_labels','ignore_labels'):
            if k in t:arr(t[k],1 if k!='ignore_labels' else 0,30)
        label_groups=[[norm(x) for x in t.get(k,[])] for k in ('opening_labels','closing_labels','ignore_labels')]
        for i,a in enumerate(label_groups):
            for b in label_groups[i+1:]:require(not any(x==y or x.startswith(y) or y.startswith(x) for x in a for y in b),'Rótulos tabulares de saldo e ignorados ambíguos.')
        if 'continuation_prefix' in t:clean(t['continuation_prefix'])
        if d['mode']=='delimited_rows':
            require(t.get('separator') in ('whitespace','|',';','\t'),'Separador inválido.')
        elif d['mode']=='fixed_width_rows':
            require(isinstance(t.get('ranges'),list) and len(t['ranges'])==len(t['columns']),'ranges deve mapear todas as colunas.')
            previous_end=-1
            for r,field in zip(t['ranges'],t['columns']):
                _v2_keys(r,('field','start','end'),label='range')
                require(r['field']==field and type(r['start']) is int and type(r['end']) is int and 0<=r['start']<r['end']<=2000 and r['start']>=previous_end,'Faixa de coluna inválida ou sobreposta.')
                previous_end=r['end']
        elif d['mode']=='visual_columns':
            require(isinstance(t.get('ranges'),list) and len(t['ranges'])==len(t['columns']),'ranges deve mapear todas as colunas.')
            previous_x1=-1.0
            for r,field in zip(t['ranges'],t['columns']):
                _v2_keys(r,('field','x0','x1'),label='range')
                require(r['field']==field and type(r['x0']) in (int,float) and type(r['x1']) in (int,float) and 0<=r['x0']<r['x1']<=1 and r['x0']>=previous_x1,'Faixa visual inválida ou sobreposta.')
                previous_x1=r['x1']
            tol=t.get('row_tolerance',0.004);require(type(tol) in (int,float) and 0.001<=tol<=0.03,'row_tolerance inválida.')
    if 'notes' in d:clean(d['notes'],500)
    return d


def _v2_parse_date(raw,fmt,period=None):
    if fmt=='dd/MM' and period:
        choices=[]
        for y in range(period[0].year,period[1].year+1):
            try:x=datetime.strptime(raw+'/'+str(y),'%d/%m/%Y').date()
            except ValueError:continue
            if period[0]<=x<=period[1]:choices.append(x)
        require(len(choices)==1,'Data sem ano ambígua ou fora do período.');return choices[0]
    try:
        x=datetime.strptime(raw,V2_DATE_FORMATS[fmt]).date()
        require(x.strftime(V2_DATE_FORMATS[fmt])==raw,'Data fora do formato declarado.')
        return x
    except ValueError as e:raise LayoutError('Data inválida.') from e


def _v2_period(d,pages,issues):
    cfg = d['period']
    found = []
    prefix = norm(cfg['prefix'])
    n_sep = norm(cfg['separator'])
    separator = re.compile(re.escape(cfg['separator']), re.I)
    for p in pages:
        for line in p.text.splitlines():
            if norm(line).startswith(prefix):
                payload=line.strip()[len(cfg['prefix']):].strip()
                # separator matching is case/diacritic insensitive, but otherwise literal.
                n_payload=norm(payload)
                if n_sep not in n_payload:
                    issues.append({'page':p.number,'reason':'Separador do período não encontrado.','raw':line[:500],'severity':'error'});continue
                # Find the original separator by normalized token boundaries.
                parts = separator.split(payload, maxsplit=1)
                if len(parts) != 2:
                    # Normalized accents differ only in unusual cases; use a safe token fallback.
                    parts=re.split(r'\s+(?:a|até|ate|[-–])\s+',payload,maxsplit=1,flags=re.I)
                    if len(parts)!=2:continue
                left, right = parts
                try:
                    a=_v2_parse_date(left.strip(),cfg['date_format']);b=_v2_parse_date(right.strip(),cfg['date_format'])
                    require(a<=b and (b-a).days<=cfg['max_days'],'Período inválido ou acima do limite configurado.')
                    found.append((a,b))
                except LayoutError as e:issues.append({'page':p.number,'reason':str(e),'raw':line[:500],'severity':'error'})
    if not found or len(set(found))!=1:
        issues.append({'page':1,'reason':'Período impresso ausente ou conflitante.','raw':'','severity':'error'});return None
    return found[0]


def _v2_money_token(raw,d):
    cfg=d['money'];s=raw.strip().replace('\u00a0',' ')
    require(len(s)<=64,'Valor monetário acima do limite.')
    neg=False
    # Currency symbols may precede or follow the numeric token, but are always literal.
    changed=True
    while changed:
        changed=False
        for sym in sorted(cfg['currency_symbols'],key=len,reverse=True):
            if sym and s.startswith(sym):s=s[len(sym):].strip();changed=True
            elif sym and s.endswith(sym):s=s[:-len(sym)].strip();changed=True
    if s.startswith('(') and s.endswith(')'):
        require(cfg['negative_style'] in ('parentheses','leading_or_parentheses','all'),'Parênteses negativos não permitidos.');neg=True;s=s[1:-1].strip()
        for sym in sorted(cfg['currency_symbols'],key=len,reverse=True):
            if sym and s.startswith(sym):s=s[len(sym):].strip()
            elif sym and s.endswith(sym):s=s[:-len(sym)].strip()
    if s.startswith('-'):
        require(cfg['negative_style'] in ('leading','leading_or_parentheses','leading_or_trailing','all'),'Sinal negativo inicial não permitido.');neg=True;s=s[1:].strip()
        for sym in cfg['currency_symbols']:
            if sym and s.startswith(sym):s=s[len(sym):].strip()
    elif s.endswith('-'):
        require(cfg['negative_style'] in ('trailing','leading_or_trailing','all'),'Sinal negativo final não permitido.');neg=True;s=s[:-1].strip()
    elif s.startswith('+'):s=s[1:].strip()
    if cfg['allow_dc_suffix'] and s[-1:].upper() in ('D','C'):
        suffix=s[-1:].upper();s=s[:-1].strip()
        require(not (neg and suffix=='C'),'Sinal e indicador D/C conflitantes.')
        neg=suffix=='D'
    sep=cfg['decimal_separator'];th=cfg['thousands_separator']
    if th=='none':th=''
    require(s.count(sep)==1,'Separador decimal ausente ou repetido.')
    integer,fraction=s.rsplit(sep,1)
    require(re.fullmatch(r'\d{2}',fraction) is not None,'Casas decimais inválidas.')
    if th and th in integer:
        group_pattern=r'\d{1,3}(?:'+re.escape(th)+r'\d{3})+'
        require(re.fullmatch(group_pattern,integer) is not None,'Agrupamento de milhares inválido.')
        integer=integer.replace(th,'')
    else:require(re.fullmatch(r'\d+',integer) is not None,'Parte inteira inválida.')
    val=Decimal(integer+'.'+fraction)
    return -val if neg else val


def _v2_money_line(line,d):
    # Strict full-line recognizer. It never extracts a substring from an arbitrary description.
    cfg=d['money'];symbols=sorted(cfg['currency_symbols'],key=len,reverse=True)
    candidates=[line.strip()]
    for sym in symbols:
        if sym in line:candidates.append(line.strip())
    for raw in candidates:
        try:return _v2_money_token(raw,d)
        except LayoutError:pass
    return None


def _v2_identifiers_and_description(text,reference_policy):
    text=(text or '').strip()
    if not text:return '',[]
    if reference_policy in ('none','first_line_description_rest_reference'):
        return text,[]
    desc=[];refs=[]
    for token in text.split():
        digits=sum(ch.isdigit() for ch in token)
        clean_token=token.strip('.,;:')
        if len(clean_token)>=6 and digits>=5 and re.fullmatch(r'[A-Za-z0-9._/-]+',clean_token):refs.append(token)
        elif token in ('.',) and refs:refs.append(token)
        else:desc.append(token)
    return ' '.join(desc).strip(),refs


def _v2_extract_inline_currency_values(text,d):
    """Extract only complete currency-marked tokens; never mine bare numbers from descriptions."""
    symbols=d['money']['currency_symbols']
    if not symbols or not text:return text,[]
    tokens=list(re.finditer(r'\S+',text))
    found=[];i=0
    while i<len(tokens):
        hit=None
        for count in range(min(3,len(tokens)-i),0,-1):
            start=tokens[i].start();end=tokens[i+count-1].end();candidate=text[start:end]
            if not any(sym in candidate for sym in symbols):continue
            try:value=_v2_money_token(candidate,d)
            except LayoutError:continue
            hit=(count,start,end,value);break
        if hit:
            count,start,end,value=hit;found.append((start,end,value));i+=count
        else:i+=1
    if not found:return text,[]
    # Overlapping matches are impossible by construction; remove right-to-left to retain offsets.
    remainder=text
    for start,end,_ in reversed(found):remainder=remainder[:start]+' '+remainder[end:]
    return re.sub(r'\s+',' ',remainder).strip(),[x[2] for x in found]


def _v2_seq_parse(d,pages,source):
    meta=Metadata(institution=d['bank']);issues=[];transactions=[];checkpoints=[];page_results=[]
    period=_v2_period(d,pages,issues)
    if period:meta.period_start,meta.period_end=period
    # Identification and account metadata are evidence only; never use the holder/account to infer transactions.
    all_text='\n'.join(p.text for p in pages)
    ma=re.search(r'(?mi)^\s*(?:CONTA|CONTA CORRENTE)\s*:\s*([^\n]+)',all_text)
    if ma:meta.account=ma.group(1).strip()[:80]
    mh=re.search(r'(?mi)^\s*TITULAR\s*:\s*([^\n]+)',all_text)
    if mh:meta.holder=mh.group(1).strip()[:160]
    require(len(pages)<=500 and sum(len(p.text) for p in pages)<=4_000_000,'Texto ou número de páginas acima do limite.')
    for p in pages:require(len(p.text.splitlines())<=20000,'Página excede limite de linhas.')
    q=d['sequence'];date_fmt=q.get('date_format',d['period']['date_format'])
    date_re={
      'dd/MM/yyyy':r'^(\d{2}/\d{2}/\d{4})(?:\s+(.*))?$',
      'dd/MM/yy':r'^(\d{2}/\d{2}/\d{2})(?:\s+(.*))?$',
      'yyyy-MM-dd':r'^(\d{4}-\d{2}-\d{2})(?:\s+(.*))?$',
      'dd.MM.yyyy':r'^(\d{2}\.\d{2}\.\d{4})(?:\s+(.*))?$',
      'MM/dd/yyyy':r'^(\d{2}/\d{2}/\d{4})(?:\s+(.*))?$',
      'dd/MM':r'^(\d{2}/\d{2})(?:\s+(.*))?$'}[date_fmt]
    state=None;table_started=False;last_date=None;source_direction=None;last_tx=None;source_order=[];opening=None;closing=None
    def issue(page,reason,raw=''):
        if len(issues)<2000:issues.append({'page':page,'reason':reason,'raw':raw[:500],'severity':'error'})
    def finalize_state():
        nonlocal state,last_tx
        if not state:return
        if state['kind']=='pending':
            issue(state['page'],'Registro datado sem descrição ou classificação.',state['raw'])
        elif state['kind']=='tx':
            if state.get('amount') is None:issue(state['page'],'Movimentação sem valor identificado.',state['raw'])
            elif q['balance_required'] and state.get('balance') is None:issue(state['page'],'Movimentação sem saldo após o valor.',state['raw'])
            elif not state.get('description','').strip():issue(state['page'],'Movimentação sem histórico identificável.',state['raw'])
            else:
                require(len(transactions)<MAX_ROWS,'Limite de 2000 movimentações atingido.')
                tx=Transaction(state['date'],state['description'].upper(),state['amount'],document=' '.join(state['refs']).strip(),balance=state.get('balance'),bank=d['bank'],page=state['page'],raw_text=state['raw'],strategy=f"custom:{d['id']}@{d['version']}")
                transactions.append(tx);last_tx=tx;source_order.append(tx.date)
        state=None
    header_markers=[norm(x) for x in q['table_header_markers']]
    # Bank PDF extractors often emit each header label on a separate text line.
    table_started=any(all(any(marker in norm(line) for line in page.text.splitlines()[:80]) for marker in header_markers) for page in pages)
    if not table_started:issue(1,'Cabeçalho de movimentações não identificado.')
    printed=[];totals=[]
    for p in pages:
        for mm in re.finditer(r'(?mi)^\s*(?:(?:Página|Pagina|Folha)\s*:?\s*)?(\d{1,3})\s*(?:de|/)\s*(\d{1,3})\s*$',p.text):
            n,total=map(int,mm.groups());printed.append(n);totals.append(total)
    if printed:
        if len(set(totals))!=1 or any(not 1<=n<=totals[0] for n in printed):issue(1,'Paginação impressa conflitante.')
        else:
            meta.source_page_numbers=sorted(set(printed));meta.missing_source_pages=sorted(set(range(1,totals[0]+1))-set(printed))
            if meta.missing_source_pages:issue(1,'Páginas impressas ausentes.')
    for p in pages:
        page_results.append(PageExtraction(p.number,p.source_mode,'failed' if p.source_mode=='unreadable' or p.ocr_error else 'processed',p.ocr_error,p.text))
        if p.source_mode=='unreadable' or p.ocr_error:issue(p.number,'Página ilegível ou OCR falhou.')
        for raw in p.text.splitlines():
            line=raw.strip()
            if not line:continue
            n=norm(line)
            if n in header_markers:continue
            m=re.match(date_re,line)
            if m:
                finalize_state()
                try:dt=_v2_parse_date(m.group(1),date_fmt,period)
                except LayoutError as e:issue(p.number,str(e),line);continue
                rest=(m.group(2) or '').strip();inline_values=[]
                if q.get('inline_money','none')=='currency_tokens':rest,inline_values=_v2_extract_inline_currency_values(rest,d)
                label=norm(rest)
                kind='pending' if not rest else 'tx'
                if rest and any(label==norm(x) or label.startswith(norm(x)) for x in q['opening_labels']):kind='opening'
                elif rest and any(label==norm(x) or label.startswith(norm(x)) for x in q['closing_labels']):kind='closing'
                elif rest and any(label==norm(x) or label.startswith(norm(x)) for x in q['ignore_labels']):kind='ignore'
                if kind=='tx':
                    if not period or not period[0]<=dt<=period[1]:issue(p.number,'Data da movimentação fora do período.',line);continue
                    if last_date:
                        step='ascending' if dt>last_date else 'descending' if dt<last_date else None
                        violation=(step=='descending' if q['order_policy']=='ascending' else step=='ascending' if q['order_policy']=='descending' else bool(step and source_direction and step!=source_direction))
                        if violation:
                            msg='Mudança de direção das datas na ordem física do PDF; a ordem original será preservada.'
                            if q['order_policy']!='source' or q['date_regression']=='block':issue(p.number,msg,line)
                            else:meta.warnings.append(msg)
                        if step and source_direction is None:source_direction=step
                    last_date=dt
                    desc,refs=_v2_identifiers_and_description(rest,q['reference_policy'])
                    state={'kind':'tx','date':dt,'page':p.number,'description':desc,'refs':refs,'amount':None,'balance':None,'raw':line,'desc_lines':1 if desc else 0,'ref_lines':0,'ref_started':bool(refs)}
                else:
                    state={'kind':kind,'date':dt,'page':p.number,'label':rest,'raw':line,'amount':None}
                    if kind=='opening' and period and dt<period[0] and (period[0]-dt).days>q['opening_before_period_days']:
                        issue(p.number,'Saldo inicial muito anterior ao período declarado.',line)
                if inline_values:
                    if kind in ('opening','closing'):
                        if len(inline_values)!=1:issue(p.number,'Checkpoint contém mais de um valor monetário na mesma linha.',line)
                        else:
                            if kind=='opening':opening=(dt,inline_values[0],p.number)
                            else:closing=(dt,inline_values[0],p.number)
                            state=None
                    elif kind=='tx':
                        if len(inline_values)>2:issue(p.number,'Mais de dois valores monetários inline na movimentação.',line)
                        else:
                            state['amount']=inline_values[0]
                            if len(inline_values)==2:state['balance']=inline_values[1]
                    elif kind=='pending':issue(p.number,'Registro datado contém valores, mas não possui descrição.',line);state=None
                elif state and rest:
                    val=_v2_money_line(rest,d)
                    if val is not None:
                        if kind in ('opening','closing'):
                            if kind=='opening':opening=(dt,val,p.number)
                            else:closing=(dt,val,p.number)
                            state=None
                        elif kind=='tx':state['amount']=val
                continue
            if not table_started and not state:continue
            inline_values=[];line_text=line
            if q.get('inline_money','none')=='currency_tokens':line_text,inline_values=_v2_extract_inline_currency_values(line,d)
            val=_v2_money_line(line_text,d) if not inline_values else None
            if state and state['kind']=='pending':
                label=norm(line_text)
                if any(label==norm(x) or label.startswith(norm(x)) for x in q['opening_labels']):state['kind']='opening';state['label']=line;state['raw']+='\n'+line
                elif any(label==norm(x) or label.startswith(norm(x)) for x in q['closing_labels']):state['kind']='closing';state['label']=line;state['raw']+='\n'+line
                elif any(label==norm(x) or label.startswith(norm(x)) for x in q['ignore_labels']):state['kind']='ignore';state['label']=line;state['raw']+='\n'+line
                elif val is not None:issue(p.number,'Registro datado sem descrição antes do valor.',state['raw']+'\n'+line);state=None;continue
                else:
                    dt=state['date']
                    if not period or not period[0]<=dt<=period[1]:issue(p.number,'Data da movimentação fora do período.',state['raw']+'\n'+line);state=None;continue
                    if last_date:
                        step='ascending' if dt>last_date else 'descending' if dt<last_date else None
                        violation=(step=='descending' if q['order_policy']=='ascending' else step=='ascending' if q['order_policy']=='descending' else bool(step and source_direction and step!=source_direction))
                        if violation:
                            msg='Mudança de direção das datas na ordem física do PDF; a ordem original será preservada.'
                            if q['order_policy']!='source' or q['date_regression']=='block':issue(p.number,msg,state['raw']+'\n'+line)
                            else:meta.warnings.append(msg)
                        if step and source_direction is None:source_direction=step
                    last_date=dt
                    desc,refs=_v2_identifiers_and_description(line_text,q['reference_policy'])
                    state.update(kind='tx',description=desc,refs=refs,amount=None,balance=None,desc_lines=1 if desc else 0,ref_lines=0,ref_started=bool(refs),raw=state['raw']+'\n'+line)
                    if not desc:issue(p.number,'Descrição da movimentação vazia.',line)
                    if inline_values:
                        if len(inline_values)>2:issue(p.number,'Mais de dois valores monetários inline na movimentação.',line)
                        else:
                            state['amount']=inline_values[0]
                            if len(inline_values)==2:state['balance']=inline_values[1]
                continue
            if state:
                state['raw']+='\n'+line
                if state['kind'] in ('opening','closing'):
                    if val is not None:
                        if state['amount'] is not None:issue(p.number,'Mais de um valor no checkpoint.',line)
                        else:state['amount']=val
                        if state['kind']=='opening':
                            if opening is not None:issue(p.number,'Mais de um saldo inicial.',line)
                            opening=(state['date'],state['amount'],state['page'])
                        else:
                            if closing is not None:issue(p.number,'Mais de um saldo final.',line)
                            closing=(state['date'],state['amount'],state['page'])
                        state=None
                    continue
                if state['kind']=='ignore':
                    if val is not None:state=None
                    continue
                if state['kind']=='tx':
                    if inline_values:
                        if len(inline_values)>2:issue(p.number,'Mais de dois valores monetários inline na movimentação.',line)
                        else:
                            for item in inline_values:
                                if state['amount'] is None:state['amount']=item
                                elif state['balance'] is None:state['balance']=item
                                else:issue(p.number,'Valor monetário excedente na movimentação.',line)
                    elif val is not None:
                        if state['amount'] is None:state['amount']=val
                        elif state['balance'] is None:state['balance']=val
                        else:issue(p.number,'Valor monetário excedente na movimentação.',line)
                    else:
                        desc,refs=_v2_identifiers_and_description(line_text,q['reference_policy'])
                        if q['reference_policy']=='first_line_description_rest_reference' and state['desc_lines']>0 and state['ref_lines']<q['max_reference_lines']:
                            state['refs'].append(line);state['ref_lines']+=1;state['ref_started']=True
                        elif refs and q['reference_policy']=='collect_non_money_lines' and state['ref_lines']<q['max_reference_lines']:
                            state['refs'].extend(refs);state['ref_lines']+=1;state['ref_started']=True
                        elif state.get('ref_started') and q['reference_policy']=='collect_non_money_lines' and state['ref_lines']<q['max_reference_lines']:
                            state['refs'].append(line);state['ref_lines']+=1
                        elif desc and state['desc_lines']<q['max_description_lines']:
                            state['description']=(state['description']+' '+desc).strip();state['desc_lines']+=1
                        elif q['reference_policy']=='collect_non_money_lines' and state['ref_lines']<q['max_reference_lines']:
                            state['refs'].append(line);state['ref_lines']+=1;state['ref_started']=True
                        else:issue(p.number,'Linha adicional não prevista na movimentação.',line)
                    continue
            # An isolated monetary line or dated-looking table artifact is not silently converted.
            if val is not None and table_started:issue(p.number,'Valor sem registro de origem identificado.',line)
    finalize_state()
    if opening is None:
        if q.get('checkpoints_required',True):issue(1,'Saldo inicial não identificado.')
    else:checkpoints.append(Checkpoint(opening[0],opening[1],opening[2],'Saldo inicial'))
    if closing is None:
        if q.get('checkpoints_required',True):issue(1,'Saldo final não identificado.')
    else:checkpoints.append(Checkpoint(closing[0],closing[1],closing[2],'Saldo final'))
    if not transactions:issue(1,'Nenhuma movimentação extraída.')
    v=Validation(order='ordem do documento')
    for tx in transactions:
        if tx.value>0:v.total_credits+=tx.value
        elif tx.value<0:v.total_debits+=tx.value
        v.high_confidence_count+=1
    v.net=v.total_credits+v.total_debits
    running=opening[1] if opening else None
    for tx in transactions:
        if running is not None and tx.balance is not None:
            v.balance_pairs_checked+=1
            if running+tx.value==tx.balance:v.balance_pairs_closed+=1
            else:issue(tx.page,'Saldo consecutivo divergente.',tx.raw_text)
        running=tx.balance if tx.balance is not None else (running+tx.value if running is not None else None)
    if closing and running is not None and running!=closing[1]:issue(closing[2],'Saldo final não coincide com a última posição calculada.',str(closing[1]))
    if opening and closing and opening[1]+v.net!=closing[1]:issue(1,'Saldo inicial + créditos + débitos não fecha com saldo final.')
    if any(p.ocr_used for p in pages):meta.warnings.append('OCR utilizado: revisão manual obrigatória.')
    if issues:meta.warnings.append('Layout V2: inconsistências bloqueiam a homologação.')
    conf=0.0 if issues else 1.0
    return ParseResult(source,transactions,checkpoints,meta,v,issues,conf,'Baixa' if issues else 'Alta',pages=page_results,profile_name=f"custom:{d['id']}@{d['version']}:{digest(canon(d))[:16]}")


def _v2_table_money_for_v1(raw,d,amount_mode,field):
    if not raw.strip():return ''
    value=_v2_money_token(raw,d)
    sep=d['money']['decimal_separator']
    number=f"{abs(value):.2f}".replace('.',sep)
    if amount_mode=='suffix_dc':return number+('D' if value<0 else 'C')
    if amount_mode=='direction':return number
    if amount_mode=='split':return number
    return ('-' if value<0 else '')+number


def _v2_table_as_pages(d,pages):
    t=d['table'];mode=d['mode'];out=[]
    if mode=='visual_columns':
        for page_index,p in enumerate(pages):
            groups=[];word_rows=[]
            for w in p.words or []:
                try:x0,y0,x1,y1,txt=w[:5]
                except Exception:continue
                word_rows.append((float(x0),float(y0),float(x1),float(y1),str(txt)))
            word_rows.sort(key=lambda z:((z[1]+z[3])/2,z[0]))
            for x0,y0,x1,y1,txt in word_rows:
                cy=(y0+y1)/2;tol=max(1.5,p.height*t.get('row_tolerance',0.004))
                if not groups or abs(cy-groups[-1]['cy'])>tol:groups.append({'cy':cy,'words':[]})
                groups[-1]['words'].append((x0,x1,txt))
            idx={field:i for i,field in enumerate(t['columns'])}
            lines=[]
            if page_index==0:lines.extend(d['identification']['markers'])
            for source_line in p.text.splitlines():
                if norm(source_line.strip()).startswith(norm(d['period']['prefix'])):
                    lines.append(source_line.strip())
            header_added=False
            for group in groups:
                vals=[]
                for r in t['ranges']:
                    words=[z[2] for z in group['words'] if (z[0]+z[1])/2>=r['x0']*p.width and (z[0]+z[1])/2<r['x1']*p.width]
                    vals.append(' '.join(words).strip())
                if not any(vals):continue
                if norm(' | '.join(vals))==norm(t['header']) or norm(vals[0]) in ('data','date'):
                    if not header_added:lines.append(t['header']);header_added=True
                    continue
                date_value=vals[idx['date']]
                try:_v2_parse_date(date_value,t['date_format'])
                except LayoutError:continue
                description=vals[idx['description']] if 'description' in idx else ''
                label=norm(description)
                if any(label==norm(x) or label.startswith(norm(x)) for x in t.get('opening_labels',[])):
                    bal=vals[idx['balance']] if 'balance' in idx and vals[idx['balance']] else vals[idx['amount']] if 'amount' in idx else ''
                    if bal:lines.append(t['opening_prefix']+' '+_v2_table_money_for_v1(bal,d,t['amount_mode'],'balance'))
                    continue
                if any(label==norm(x) or label.startswith(norm(x)) for x in t.get('closing_labels',[])):
                    bal=vals[idx['balance']] if 'balance' in idx and vals[idx['balance']] else vals[idx['amount']] if 'amount' in idx else ''
                    if bal:lines.append(t['closing_prefix']+' '+_v2_table_money_for_v1(bal,d,t['amount_mode'],'balance'))
                    continue
                if any(label==norm(x) or label.startswith(norm(x)) for x in t.get('ignore_labels',[])):continue
                for field in ('amount','balance','debit','credit'):
                    if field in idx and vals[idx[field]]:
                        vals[idx[field]]=_v2_table_money_for_v1(vals[idx[field]],d,t['amount_mode'],field)
                if t['amount_mode']=='direction' and 'amount' in idx and 'direction' in idx:
                    raw_amount=vals[idx['amount']]
                    if raw_amount.startswith('-'):
                        vals[idx['amount']]=raw_amount[1:]
                        if not vals[idx['direction']]:vals[idx['direction']]='D'
                lines.append(' | '.join(vals))
            if not header_added:lines.append(t['header'])
            out.append(type(p)(p.number,'\n'.join(lines),lines,[],p.width,p.height,p.ocr_used,p.ocr_error))
    elif mode=='fixed_width_rows':
        for p in pages:
            lines=[]
            for line in p.text.splitlines():
                if not line.strip():continue
                if line.strip()==t['header']:lines.append(t['header']);continue
                if any(norm(marker) in norm(line.strip()) for marker in d['identification']['markers']):lines.append(line.strip());continue
                if norm(line.strip()).startswith(norm(t['opening_prefix'])) or norm(line.strip()).startswith(norm(t['closing_prefix'])) or norm(line.strip()).startswith(norm(d['period']['prefix'])):lines.append(line.strip());continue
                vals=[line[r['start']:r['end']].strip() for r in t['ranges']]
                if any(vals):
                    idx={field:i for i,field in enumerate(t['columns'])}
                    for field in ('amount','balance','debit','credit'):
                        if field in idx and vals[idx[field]]:vals[idx[field]]=_v2_table_money_for_v1(vals[idx[field]],d,t['amount_mode'],field)
                    lines.append(' | '.join(vals))
            out.append(type(p)(p.number,'\n'.join(lines),lines,[],p.width,p.height,p.ocr_used,p.ocr_error))
    else:
        for p in pages:
            lines=[];idx={field:i for i,field in enumerate(t['columns'])}
            for line in p.text.splitlines():
                stripped=line.strip()
                if not stripped:continue
                if stripped==t['header'] or norm(stripped).startswith(norm(t['opening_prefix'])) or norm(stripped).startswith(norm(t['closing_prefix'])) or norm(stripped).startswith(norm(d['period']['prefix'])):
                    lines.append(stripped);continue
                if mode=='delimited_rows' and t.get('separator')!='whitespace':
                    vals=[x.strip() for x in stripped.split(t['separator'])]
                    if len(vals)==len(t['columns']):
                        for field in ('amount','balance','debit','credit'):
                            if field in idx and vals[idx[field]]:vals[idx[field]]=_v2_table_money_for_v1(vals[idx[field]],d,t['amount_mode'],field)
                        if t['amount_mode']=='direction' and 'amount' in idx and 'direction' in idx and vals[idx['amount']].startswith('-'):
                            vals[idx['amount']]=vals[idx['amount']][1:]
                            if not vals[idx['direction']]:vals[idx['direction']]='D'
                        lines.append(' | '.join(vals));continue
                lines.append(stripped)
            out.append(type(p)(p.number,'\n'.join(lines),lines,[],p.width,p.height,p.ocr_used,p.ocr_error))
    return out


def _v2_page_number_metadata(meta, pages, issue):
    printed=[];totals=[]
    for p in pages:
        for mm in re.finditer(r'(?mi)^\s*(?:(?:Página|Pagina|Folha)\s*:?\s*)?(\d{1,3})\s*(?:de|/)\s*(\d{1,3})\s*$',p.text):
            n,total=map(int,mm.groups());printed.append(n);totals.append(total)
    if printed:
        if len(set(totals))!=1 or any(not 1<=n<=totals[0] for n in printed):issue(1,'Paginação impressa conflitante.')
        else:
            meta.source_page_numbers=sorted(set(printed));meta.missing_source_pages=sorted(set(range(1,totals[0]+1))-set(printed))
            if meta.missing_source_pages:issue(1,'Páginas impressas ausentes.')


def _v2_visual_rows(page, table):
    words=[]
    for w in page.words or []:
        try:x0,y0,x1,y1,txt=w[:5]
        except Exception:continue
        txt=str(txt).strip()
        if txt:words.append((float(x0),float(y0),float(x1),float(y1),txt))
    words.sort(key=lambda z:((z[1]+z[3])/2,z[0]))
    tol=max(1.25,page.height*float(table.get('row_tolerance',0.004)))
    groups=[]
    for w in words:
        cy=(w[1]+w[3])/2
        if not groups or abs(cy-groups[-1]['cy'])>tol:
            groups.append({'centers':[cy],'cy':cy,'words':[w]})
        else:
            groups[-1]['centers'].append(cy);groups[-1]['words'].append(w)
            groups[-1]['cy']=sum(groups[-1]['centers'])/len(groups[-1]['centers'])
    rows=[]
    for g in groups:
        cells={}
        for r in table['ranges']:
            lo=float(r['x0'])*page.width;hi=float(r['x1'])*page.width
            selected=[w for w in g['words'] if lo <= (w[0]+w[2])/2 < hi]
            cells[r['field']]=' '.join(w[4] for w in sorted(selected,key=lambda z:z[0])).strip()
        rows.append({'cells':cells,'page':page.number,'y':g['cy'],'raw':' | '.join(v for v in cells.values() if v)})
    return rows


def _v2_text_rows(page, table, mode):
    rows=[];cols=table['columns']
    for raw in page.text.splitlines():
        line=raw.rstrip('\r')
        if not line.strip():continue
        if mode=='fixed_width_rows':
            vals=[line[r['start']:r['end']].strip() for r in table['ranges']]
        elif table.get('separator','|')=='whitespace':
            # Two or more spaces are the delimiter; a single space remains part of a description.
            vals=re.split(r'\s{2,}',line.strip())
        else:
            vals=[x.strip() for x in line.split(table['separator'])]
        if len(vals)!=len(cols):
            rows.append({'cells':{},'page':page.number,'y':None,'raw':line,'unmapped':True})
            continue
        rows.append({'cells':dict(zip(cols,vals)),'page':page.number,'y':None,'raw':line})
    return rows


def _v2_is_label(text, labels):
    n=norm(text or '')
    return any(n==norm(x) or n.startswith(norm(x)) for x in labels)


def _v2_table_parse(d,pages,source=''):
    t=d['table'];mode=d['mode'];meta=Metadata(institution=d['bank']);issues=[];txs=[];cps=[];page_results=[]
    def issue(page,reason,raw=''):
        if len(issues)<2000:issues.append({'page':page,'reason':reason,'raw':str(raw)[:500],'severity':'error'})
    require(len(pages)<=500 and sum(len(p.text) for p in pages)<=4_000_000,'Texto ou número de páginas acima do limite.')
    for p in pages:require(len(p.text.splitlines())<=20000,'Página excede limite de linhas.')
    period=_v2_period(d,pages,issues)
    if period:meta.period_start,meta.period_end=period
    all_text='\n'.join(p.text for p in pages)
    # Generic metadata labels are deliberately literal and optional.
    ma=re.search(r'(?mi)^\s*(?:CONTA|CONTA CORRENTE)\s*:\s*([^\n]+)',all_text)
    if ma:meta.account=ma.group(1).strip()[:80]
    mh=re.search(r'(?mi)^\s*TITULAR\s*:\s*([^\n]+)',all_text)
    if mh:meta.holder=mh.group(1).strip()[:160]
    _v2_page_number_metadata(meta,pages,issue)
    for p in pages:
        page_results.append(PageExtraction(p.number,p.source_mode,'failed' if p.source_mode=='unreadable' or p.ocr_error else 'processed',p.ocr_error,p.text))
        if p.source_mode=='unreadable' or p.ocr_error:issue(p.number,'Página ilegível ou OCR falhou.')
    markers=t.get('header_markers') or [x.strip() for x in re.split(r'[|;\t]+|\s{2,}',t['header']) if x.strip()]
    if not markers:markers=[t['header']]
    header_found=all(any(norm(marker) in norm(line) for p in pages[:2] for line in p.text.splitlines()[:100]) for marker in markers)
    raw_rows=[]
    for p in pages:
        if mode=='visual_columns':
            if not p.words:
                issue(p.number,'Layout visual exige coordenadas de palavras; OCR/texto sem coordenadas não pode ser interpretado por faixas visuais.')
                continue
            raw_rows.extend(_v2_visual_rows(p,t))
        else:
            raw_rows.extend(_v2_text_rows(p,t,mode))
    if mode=='visual_columns' and not header_found:
        visual_header=' '.join(' '.join(row.get('cells',{}).values()) for row in raw_rows[:20])
        header_found=all(norm(marker) in norm(visual_header) for marker in markers)
    if not header_found:issue(1,'Cabeçalho/colunas do layout não foram identificados no PDF.')
    opening=None;closing=None;last_tx=None;last_row_y=None;source_direction=None;last_date=None;last_page=None
    chronological=[]
    opening_before=None
    cols=t['columns']
    for row in raw_rows:
        c=row.get('cells',{});raw=row.get('raw','');pg=row.get('page',1);y=row.get('y')
        if last_page is not None and pg!=last_page and not t.get('allow_page_continuation',False):
            last_tx=None;last_row_y=None
        last_page=pg
        # Standalone textual opening/closing balances are supported in delimited/fixed-width layouts.
        if norm(raw.strip()).startswith(norm(t['opening_prefix'])):
            payload=raw.strip()[len(t['opening_prefix']):].strip()
            try:val=_v2_money_token(payload,d)
            except LayoutError as e:issue(pg,str(e),raw);val=None
            if val is not None:
                if opening is not None:issue(pg,'Mais de um saldo inicial.',raw)
                else:opening=(period[0] if period else None,val,pg);opening_before=len(txs);cps.append(Checkpoint(period[0] if period else None,val,pg,'Saldo inicial'))
            else:issue(pg,'Saldo inicial sem valor identificável.',raw)
            continue
        if norm(raw.strip()).startswith(norm(t['closing_prefix'])):
            payload=raw.strip()[len(t['closing_prefix']):].strip()
            try:val=_v2_money_token(payload,d)
            except LayoutError as e:issue(pg,str(e),raw);val=None
            if val is not None:
                if closing is not None:issue(pg,'Mais de um saldo final.',raw)
                else:closing=(period[1] if period else None,val,pg);cps.append(Checkpoint(period[1] if period else None,val,pg,'Saldo final'))
            else:issue(pg,'Saldo final sem valor identificável.',raw)
            continue
        if row.get('unmapped'):
            # Non-row text is ignored only when clearly outside the table or explicitly configured.
            if any(norm(raw.strip()).startswith(norm(x)) for x in t.get('ignore_prefixes',[])):continue
            if re.match(r'^\s*(?:(?:Página|Pagina|Folha)\s*)?\d{1,3}\s*(?:de|/)\s*\d{1,3}\s*$',raw,re.I):continue
            if re.match(r'^\s*(?:CONTA|TITULAR|AGENCIA|AGÊNCIA|EXTRATO|PERIODO|PERÍODO)\b',raw,re.I):continue
            if re.match(r'^\s*\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\b',raw) or re.search(r'R\$\s*\d+[,.]\d{2}',raw):
                issue(pg,'Linha potencialmente financeira não corresponde às colunas declaradas.',raw)
            elif last_tx is not None:
                issue(pg,'Linha textual após movimentação não mapeada; configure a continuação ou uma regra de exclusão explícita.',raw)
            continue
        if not c:continue
        # Skip repeated table headings and literal configured non-transaction rows.
        joined=' '.join(c.get(f,'') for f in cols).strip()
        if not joined:continue
        if any(norm(joined)==norm(m) or norm(joined).startswith(norm(m)) for m in markers):continue
        desc=c.get('description','').strip()
        if any(norm(raw.strip()).startswith(norm(x)) for x in t.get('ignore_prefixes',[])) or _v2_is_label(desc,t.get('ignore_labels',[])):
            continue
        date_text=c.get('date','').strip()
        dt=None
        if date_text:
            try:dt=_v2_parse_date(date_text,t['date_format'],period)
            except LayoutError:
                # Header/footer dates are not transaction rows unless money is also present.
                if any(c.get(k,'').strip() for k in ('amount','debit','credit','balance')):issue(pg,'Data de linha tabular inválida.',raw)
                continue
        if dt is None:
            # A visual table can wrap any text column onto subsequent visual lines.
            text_fields=[f for f in ('description','reference','counterparty') if c.get(f,'').strip()]
            money_fields=[f for f in ('amount','debit','credit','balance') if c.get(f,'').strip()]
            if mode=='visual_columns' and last_tx is not None and (t.get('allow_page_continuation',False) or last_tx.page==pg) and text_fields and not money_fields and y is not None and last_row_y is not None and 0 <= y-last_row_y <= float(t.get('continuation_max_gap',24)):
                for f in text_fields:
                    value=c[f].strip()
                    if f=='description':last_tx.description=(last_tx.description+' '+value).strip().upper()
                    elif f=='reference':last_tx.document=(last_tx.document+' '+value).strip()
                    elif f=='counterparty':last_tx.counterparty=(last_tx.counterparty+' '+value).strip()
                    last_tx.raw_text=(last_tx.raw_text+'\n'+raw).strip()
                last_row_y=y
                continue
            prefix=t.get('continuation_prefix')
            if prefix and raw.strip().startswith(prefix) and last_tx is not None:
                target=t.get('continuation_target','description');value=raw.strip()[len(prefix):].strip()
                if target=='description':last_tx.description=(last_tx.description+' '+value).strip().upper()
                elif target=='reference':last_tx.document=(last_tx.document+' '+value).strip()
                else:last_tx.counterparty=(last_tx.counterparty+' '+value).strip()
                last_tx.raw_text=(last_tx.raw_text+'\n'+raw).strip();continue
            if money_fields:
                issue(pg,'Linha tabular sem data não reconhecida como continuação, saldo ou informação ignorável.',raw)
            elif text_fields and last_tx is not None:
                issue(pg,'Linha textual sem data não corresponde a uma continuação configurada.',raw)
            continue
        # A date + a label may represent an opening/closing checkpoint or a dated summary.
        is_open=_v2_is_label(desc,t.get('opening_labels',[])) or norm(desc).startswith(norm(t['opening_prefix']))
        is_close=_v2_is_label(desc,t.get('closing_labels',[])) or norm(desc).startswith(norm(t['closing_prefix']))
        if is_open or is_close:
            raw_balance=c.get('balance','').strip() or c.get('amount','').strip()
            try:val=_v2_money_token(raw_balance,d) if raw_balance else None
            except LayoutError as e:issue(pg,str(e),raw);val=None
            if val is None:issue(pg,'Saldo inicial/final sem valor identificável.',raw)
            elif is_open:
                if period and dt<period[0] and (period[0]-dt).days>t.get('opening_before_period_days',1):issue(pg,'Saldo inicial muito anterior ao período declarado.',raw)
                if opening is not None:issue(pg,'Mais de um saldo inicial.',raw)
                else:opening=(dt,val,pg);opening_before=len(txs)
                cps.append(Checkpoint(dt,val,pg,'Saldo inicial'))
            else:
                if closing is not None:issue(pg,'Mais de um saldo final.',raw)
                else:closing=(dt,val,pg)
                cps.append(Checkpoint(dt,val,pg,'Saldo final'))
            last_tx=None;last_row_y=y
            continue
        if _v2_is_label(desc,t.get('ignore_labels',[])):continue
        if not period or not period[0]<=dt<=period[1]:
            issue(pg,'Data da movimentação fora do período declarado.',raw);last_tx=None;last_row_y=y;continue
        # Preserve source order; ordering is a validation rule, never a sorting instruction.
        if last_date:
            step='ascending' if dt>last_date else 'descending' if dt<last_date else None
            violation=(step=='descending' if t['order']=='ascending' else step=='ascending' if t['order']=='descending' else bool(step and source_direction and step!=source_direction))
            if violation:
                msg='Mudança de direção das datas na ordem física do PDF; a ordem original será preservada.'
                if t['order']!='source' or t.get('date_regression','warn')=='block':issue(pg,msg,raw)
                else:meta.warnings.append(msg)
            if step and source_direction is None:source_direction=step
        last_date=dt
        try:
            mode_amount=t['amount_mode']
            if mode_amount=='split':
                deb=_v2_money_token(c['debit'],d) if c.get('debit','').strip() else Decimal('0.00')
                cre=_v2_money_token(c['credit'],d) if c.get('credit','').strip() else Decimal('0.00')
                require(deb>=0 and cre>=0 and bool(deb)!=bool(cre),'Débito/crédito incompatível ou simultâneo.')
                value=cre-deb
            elif mode_amount=='direction':
                amount=_v2_money_token(c.get('amount',''),d)
                direction=norm(c.get('direction',''))
                debit_values={'d','debito','saida','out'};credit_values={'c','credito','entrada','in'}
                require(amount>0 and direction in debit_values|credit_values,'Indicador D/C não reconhecido.')
                value=-amount if direction in debit_values else amount
                deb=amount if value<0 else None;cre=amount if value>0 else None
            else:
                value=_v2_money_token(c.get('amount',''),d)
                if mode_amount=='suffix_dc':
                    # _v2_money_token already normalizes D/C suffix when enabled.
                    pass
                deb=abs(value) if value<0 else None;cre=value if value>0 else None
            require(value!=0,'Movimentação zero exige revisão.')
            bal=_v2_money_token(c['balance'],d) if c.get('balance','').strip() else None
            if t.get('balance_required',False):require(bal is not None,'Saldo após movimentação obrigatório não encontrado.')
            doc=c.get('reference','').strip()
            counter=c.get('counterparty','').strip()
            tx=Transaction(dt,desc.upper(),value,document=doc,debit=deb,credit=cre,balance=bal,bank=d['bank'],page=pg,counterparty=counter,raw_text=raw,strategy=f"custom:{d['id']}@{d['version']}")
            require(len(txs)<MAX_ROWS,'Limite de 2000 movimentações atingido.')
            txs.append(tx);last_tx=tx;last_row_y=y;chronological.append(tx)
        except (LayoutError,KeyError) as e:
            issue(pg,str(e),raw);last_tx=None;last_row_y=y
    if not header_found and not txs:issue(1,'Nenhuma linha tabular reconhecida.')
    if not txs:issue(1,'Nenhuma movimentação extraída.')
    if opening is None and closing is None:
        meta.warnings.append('Layout sem saldos inicial/final explícitos; confira os totais do banco.')
    # Validate balance chains using the physical order and printed checkpoint position.
    v=Validation(order='ordem do documento' if t['order']=='source' else ('crescente' if t['order']=='ascending' else 'decrescente'))
    for tx in txs:
        if tx.value>0:v.total_credits+=tx.value
        else:v.total_debits+=tx.value
        v.high_confidence_count+=1
    v.net=v.total_credits+v.total_debits
    if opening and closing and txs:
        opening_at_start=(opening_before==0)
        sequence=txs if opening_at_start else list(reversed(txs))
        running=opening[1]
        for tx in sequence:
            expected=running+tx.value
            if tx.balance is not None:
                v.balance_pairs_checked+=1;v.balance_pairs_closed+=int(expected==tx.balance)
                if expected!=tx.balance:issue(tx.page,'Saldo consecutivo divergente.',tx.raw_text)
                running=tx.balance
            else:
                if t.get('balance_required',False):issue(tx.page,'Saldo após movimentação obrigatório não encontrado.',tx.raw_text)
                running=expected
        if running!=closing[1]:issue(closing[2],'Saldo final não coincide com o saldo calculado.',str(closing[1]))
    else:
        pairs=zip(txs,txs[1:]) if t['order']!='descending' else zip(reversed(txs[1:]),reversed(txs[:-1]))
        for prev,cur in pairs:
            if prev.balance is not None and cur.balance is not None:
                v.balance_pairs_checked+=1
                ok=(prev.balance+cur.value==cur.balance) if t['order']!='descending' else (prev.balance+cur.value==cur.balance)
                v.balance_pairs_closed+=int(ok)
                if not ok:issue(cur.page,'Saldo consecutivo divergente.',cur.raw_text)
    if any(p.ocr_used for p in pages):meta.warnings.append('OCR utilizado: revisão manual obrigatória.')
    if issues:meta.warnings.append('Layout V2: inconsistências bloqueiam a homologação.')
    conf=0.0 if issues else 1.0
    return ParseResult(source,txs,cps,meta,v,issues,conf,'Baixa' if issues else 'Alta',pages=page_results,profile_name=f"custom:{d['id']}@{d['version']}:{digest(canon(d))[:16]}")


def parse_pages_v2(d,pages,source=''):
    if d['mode']=='sequential_records':return _v2_seq_parse(d,pages,source)
    return _v2_table_parse(d,pages,source)

def migrate(c):
    c.executescript('''CREATE TABLE IF NOT EXISTS ei_bank_layouts(owner TEXT NOT NULL REFERENCES users(username), layout_id TEXT NOT NULL, version INTEGER NOT NULL, spec TEXT NOT NULL, sha256 TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 0 CHECK(active IN(0,1)), created_at TEXT NOT NULL, PRIMARY KEY(owner,layout_id,version));
    CREATE UNIQUE INDEX IF NOT EXISTS ei_bank_layout_active ON ei_bank_layouts(owner,layout_id) WHERE active=1;
    CREATE TABLE IF NOT EXISTS ei_bank_layout_tests(id TEXT PRIMARY KEY, owner TEXT NOT NULL, layout_id TEXT NOT NULL, version INTEGER NOT NULL, pdf_sha256 TEXT NOT NULL, spec_sha256 TEXT NOT NULL, passed INTEGER NOT NULL, summary TEXT NOT NULL, created_at TEXT NOT NULL, FOREIGN KEY(owner,layout_id,version) REFERENCES ei_bank_layouts(owner,layout_id,version));
    CREATE TABLE IF NOT EXISTS ei_bank_layout_events(id TEXT PRIMARY KEY, owner TEXT NOT NULL, layout_id TEXT NOT NULL, version INTEGER NOT NULL, action TEXT NOT NULL, test_id TEXT, created_at TEXT NOT NULL);''')
def now():return datetime.now(timezone.utc).isoformat()
def get(c,u,i,v):
    r=c.execute('SELECT * FROM ei_bank_layouts WHERE owner=? AND layout_id=? AND version=?',(u,i,v)).fetchone();require(r is not None,'Layout não encontrado.');return r
def event(c,u,i,v,action,test=None):c.execute('INSERT INTO ei_bank_layout_events VALUES(?,?,?,?,?,?,?)',(uuid.uuid4().hex,u,i,v,action,test,now()))
def save(c,u,raw):
    d=validate(raw);s=canon(d);i=d['id'];v=d['version'];c.execute('BEGIN IMMEDIATE')
    require(not c.execute('SELECT 1 FROM ei_bank_layouts WHERE owner=? AND layout_id=? AND version=?',(u,i,v)).fetchone(),'Versão já existente; crie uma nova versão.')
    require(c.execute('SELECT count(*) FROM ei_bank_layouts WHERE owner=?',(u,)).fetchone()[0]<200,'Limite de 200 versões por usuário.')
    c.execute('INSERT INTO ei_bank_layouts VALUES(?,?,?,?,?,0,?)',(u,i,v,s,digest(s),now()));event(c,u,i,v,'import');return {'id':i,'version':v}
def list_layouts(c,u):
    return [dict(id=r['layout_id'],version=r['version'],bank=json.loads(r['spec'])['bank'],active=bool(r['active']),sha256=r['sha256'],created_at=r['created_at']) for r in c.execute('SELECT * FROM ei_bank_layouts WHERE owner=? ORDER BY layout_id,version DESC',(u,))]
def active_specs(c,u):
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ei_bank_layouts'").fetchone():return []
    return [validate(r[0]) for r in c.execute('SELECT spec FROM ei_bank_layouts WHERE owner=? AND active=1 ORDER BY layout_id',(u,))]
def test_result(parsed):
    v=parsed.validation
    balances_ok=(v.balance_pairs_checked==0 or v.balance_pairs_closed==v.balance_pairs_checked)
    daily_ok=(v.daily_checkpoints_checked==0 or v.daily_checkpoints_closed==v.daily_checkpoints_checked)
    passed=bool(parsed.transactions and not parsed.discarded and not parsed.metadata.missing_source_pages and all(p.processing_status=='processed' for p in parsed.pages) and balances_ok and daily_ok and parsed.document_confidence_label!='Baixa')
    # OCR may be homologated only after explicit human review; it never changes the automatic checks.
    cps=parsed.checkpoints;summary={'transactions':len(parsed.transactions),'pages':len(parsed.pages),'issues':len(parsed.discarded),'ocr':any(p.source_mode=='ocr' for p in parsed.pages),'credits':str(v.total_credits),'debits':str(v.total_debits),'net':str(v.net),'opening':next((str(x.balance) for x in cps if x.label=='Saldo inicial'),None),'closing':next((str(x.balance) for x in cps if x.label=='Saldo final'),None),'balance_pairs_checked':v.balance_pairs_checked,'balance_pairs_closed':v.balance_pairs_closed,'daily_checkpoints_checked':v.daily_checkpoints_checked,'daily_checkpoints_closed':v.daily_checkpoints_closed,'order':v.order}
    return passed,summary,{'passed':passed,'summary':summary,'warnings':parsed.metadata.warnings,'missing_pages':parsed.metadata.missing_source_pages,'issues':parsed.discarded[:200],'transactions':[{'date':t.date.isoformat(),'description':t.description,'amount':str(t.value),'balance':str(t.balance) if t.balance is not None else None,'page':t.page,'evidence':t.raw_text} for t in parsed.transactions]}
def test_record(c,u,i,v,sha,parsed):
    r=get(c,u,i,v);passed,summary,response=test_result(parsed);test=uuid.uuid4().hex
    # Do not store transaction descriptions, balances, totals or PDF text in homologation history.
    stored={k:summary[k] for k in ('transactions','pages','issues','ocr','balance_pairs_checked','balance_pairs_closed','daily_checkpoints_checked','daily_checkpoints_closed','order')}
    c.execute('INSERT INTO ei_bank_layout_tests VALUES(?,?,?,?,?,?,?,?,?)',(test,u,i,v,sha,r['sha256'],int(passed),canon(stored),now()));event(c,u,i,v,'test',test)
    return {'test_id':test,**response}

def activate(c,u,i,v,test,confirmed):
    require(confirmed is True and isinstance(test,str),'Confirme a conferência integral e informe a homologação.');c.execute('BEGIN IMMEDIATE');r=get(c,u,i,v)
    require(c.execute('SELECT 1 FROM ei_bank_layout_tests WHERE id=? AND owner=? AND layout_id=? AND version=? AND spec_sha256=? AND passed=1',(test,u,i,v,r['sha256'])).fetchone(),'Homologação válida obrigatória.')
    c.execute('UPDATE ei_bank_layouts SET active=0 WHERE owner=? AND layout_id=?',(u,i));c.execute('UPDATE ei_bank_layouts SET active=1 WHERE owner=? AND layout_id=? AND version=?',(u,i,v));event(c,u,i,v,'activate',test)
def deactivate(c,u,i,v):
    c.execute('BEGIN IMMEDIATE');get(c,u,i,v);c.execute('UPDATE ei_bank_layouts SET active=0 WHERE owner=? AND layout_id=? AND version=?',(u,i,v));event(c,u,i,v,'deactivate')
def history(c,u,i,v):
    get(c,u,i,v);return {'tests':[dict(id=r['id'],passed=bool(r['passed']),created_at=r['created_at'],summary=json.loads(r['summary']),pdf_sha256=r['pdf_sha256']) for r in c.execute('SELECT * FROM ei_bank_layout_tests WHERE owner=? AND layout_id=? AND version=? ORDER BY created_at DESC LIMIT 100',(u,i,v))],'events':[dict(r) for r in c.execute('SELECT action,test_id,created_at FROM ei_bank_layout_events WHERE owner=? AND layout_id=? AND version=? ORDER BY created_at DESC LIMIT 100',(u,i,v))]}
