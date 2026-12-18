"""Strict, bounded BRL OFX/CSV import. No guessed dates, signs or decimals."""
import csv, io, re, hashlib, os, tempfile, json
from pathlib import Path
from datetime import datetime
from decimal import Decimal
from document_storage import safe_original_filename
from orchestration import uid, now
from orchestration import BatchService

MAX_BYTES=5*1024*1024
MAX_ROWS=10000
class ImportError(ValueError): pass

def money(s, mode='dot', zero=False):
    s=str(s).strip()
    pattern=r'[+-]?\d{1,13}(?:\.\d{1,2})?' if mode=='dot' else r'[+-]?(?:\d{1,13}|\d{1,3}(?:\.\d{3}){1,4})(?:,\d{1,2})?'
    if not re.fullmatch(pattern,s): raise ImportError('Valor inválido; confira o formato decimal.')
    v=Decimal(s if mode=='dot' else s.replace('.','').replace(',','.'))
    if abs(v)>Decimal('9999999999999.99') or (not zero and not v): raise ImportError('Valor fora do limite ou zero.')
    return v

def day(s,fmt):
    try:
        if fmt=='ofx':
            if not re.fullmatch(r'\d{8}(?:\d{6}(?:\.\d+)?(?:\[[^\]\r\n]{1,40}\])?)?',s): raise ValueError()
            return datetime.strptime(s[:8],'%Y%m%d').date().isoformat()
        return datetime.strptime(s,fmt).date().isoformat()
    except ValueError: raise ImportError('Data inválida: confira o formato selecionado.') from None

def parse(raw,kind,encoding='utf-8-sig',delimiter=';',decimal='comma',date_format='%d/%m/%Y'):
    if not raw or len(raw)>MAX_BYTES: raise ImportError('Arquivo vazio ou acima de 5 MB.')
    if encoding not in ('utf-8-sig','cp1252','iso-8859-1'): raise ImportError('Codificação inválida.')
    try: text=raw.decode(encoding)
    except UnicodeError: raise ImportError('Codificação incompatível com o arquivo.') from None
    if '\x00' in text: raise ImportError('Arquivo binário inválido.')
    rows=[]; metadata={}
    def add(d,h,v,ref,source):
        if not h.strip() or len(h)>1000 or len(ref)>200: raise ImportError('Histórico ou referência inválidos.')
        rows.append(dict(date=d,description=h.strip(),amount=format(v,'.2f'),reference=ref.strip(),source=source))
        if len(rows)>MAX_ROWS: raise ImportError('Limite de 10.000 movimentações.')
    if kind=='csv':
        if delimiter not in (';',',','\t') or decimal not in ('dot','comma') or date_format not in ('%d/%m/%Y','%Y-%m-%d'): raise ImportError('Configuração CSV inválida.')
        try:
            rd=csv.DictReader(io.StringIO(text,newline=''),delimiter=delimiter,strict=True)
            names=[x.strip().lower() for x in (rd.fieldnames or [])]
            if len(names)!=len(set(names)) or not {'data','historico','valor'}<=set(names): raise ImportError('CSV exige cabeçalho data, historico, valor; referência opcional: referencia.')
            if set(names)-{'data','historico','valor','referencia'}: raise ImportError('Colunas não reconhecidas; use o modelo CSV.')
            rd.fieldnames=names
            for r in rd:
                if None in r or any(v is None for v in r.values()): raise ImportError('Linha CSV com quantidade de colunas incorreta.')
                add(day(r['data'].strip(),date_format),r['historico'],money(r['valor'],decimal),r.get('referencia',''),f'Linha CSV {rd.line_num}')
        except csv.Error: raise ImportError('Estrutura CSV inválida.') from None
    elif kind=='ofx':
        def tag(s,n,required=True):
            values=re.findall(r'<'+n+r'\s*>\s*([^<\r\n]+)',s,re.I)
            if len(values)>1 or (required and not values): raise ImportError('Campo OFX ausente ou ambíguo: '+n)
            return values[0].strip() if values else ''
        if re.search(r'<!DOCTYPE|<!ENTITY',text,re.I): raise ImportError('Declaração OFX não permitida.')
        if len(re.findall(r'<STMTRS\s*>',text,re.I))!=1 or re.search(r'<CCSTMTRS\s*>|<INVSTMTRS\s*>',text,re.I): raise ImportError('OFX deve conter exatamente um extrato bancário.')
        if tag(text,'CURDEF').upper()!='BRL': raise ImportError('Somente moeda BRL.')
        metadata={'bank_id':tag(text,'BANKID',False),'account_id':tag(text,'ACCTID',False),'start':day(tag(text,'DTSTART'),'ofx'),'end':day(tag(text,'DTEND'),'ofx')}
        ledger=re.findall(r'<LEDGERBAL\s*>(.*?)</LEDGERBAL\s*>',text,re.I|re.S)
        if len(ledger)>1: raise ImportError('Saldo OFX ambíguo.')
        if ledger:
            metadata['closing']=format(money(tag(ledger[0],'BALAMT'),zero=True),'.2f'); metadata['closing_date']=day(tag(ledger[0],'DTASOF'),'ofx')
        blocks=re.findall(r'<STMTTRN\s*>(.*?)</STMTTRN\s*>',text,re.I|re.S)
        if len(blocks)!=len(re.findall(r'<STMTTRN\s*>',text,re.I)): raise ImportError('Movimentação OFX incompleta.')
        ids=set()
        for i,b in enumerate(blocks,1):
            ref=tag(b,'FITID'); h=' | '.join(dict.fromkeys(filter(None,[tag(b,'NAME',False),tag(b,'MEMO',False)])))
            if not ref: raise ImportError('FITID vazio.')
            if ref in ids: raise ImportError('FITID repetido no arquivo; confira o extrato.')
            ids.add(ref); add(day(tag(b,'DTPOSTED'),'ofx'),h,money(tag(b,'TRNAMT')),ref,f'Registro OFX {i}')
    else: raise ImportError('Formato inválido.')
    if not rows: raise ImportError('Nenhuma movimentação encontrada.')
    lo=min(r['date'] for r in rows); hi=max(r['date'] for r in rows)
    if kind=='ofx' and not metadata['start']<=lo<=hi<=metadata['end']: raise ImportError('Datas fora do período OFX.')
    return {'rows':rows,'metadata':metadata,'first':lo,'last':hi,'net':format(sum(Decimal(r['amount']) for r in rows),'.2f'),'sha256':hashlib.sha256(raw).hexdigest()}

def persist(c,storage,actor,batch,raw,filename,kind,parsed,start,end,opening,closing,expected_hash):
    if parsed['sha256']!=expected_hash: raise ImportError('Arquivo alterado após a prévia.')
    start=day(start,'%Y-%m-%d'); end=day(end,'%Y-%m-%d'); a=money(opening,zero=True); b=money(closing,zero=True)
    if not start<=parsed['first']<=parsed['last']<=end or a+Decimal(parsed['net'])!=b: raise ImportError('Período ou fechamento de saldo incompatível.')
    m=parsed['metadata']
    if kind=='ofx' and (start!=m['start'] or end!=m['end'] or ('closing' in m and (m['closing_date']!=end or Decimal(m['closing'])!=b))): raise ImportError('Período ou saldo final diverge do OFX.')
    service=BatchService(c); service.assert_can_receive_document(batch,actor)
    batchrow=c.execute('SELECT * FROM ei_processing_batches WHERE id=?',(batch,)).fetchone(); sha=parsed['sha256']
    if c.execute('SELECT 1 FROM ei_statement_documents WHERE company_id=? AND bank_id=? AND content_sha256=?',(batchrow['company_id'],batchrow['bank_id'],sha)).fetchone(): raise ImportError('Arquivo idêntico já registrado nesta conta.')
    key=f'sha256/{sha[:2]}/{sha}.{kind}'; target=(storage.root/key).resolve()
    if storage.root not in target.parents: raise ImportError('Caminho de armazenamento inválido.')
    target.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(dir=storage.temporary)
    try:
        with os.fdopen(fd,'wb') as f: f.write(raw); f.flush(); os.fsync(f.fileno())
        try:
            if os.name=='nt': os.rename(tmp,target)
            else: os.link(tmp,target)
        except FileExistsError:
            if target.read_bytes()!=raw: raise ImportError('Conflito de armazenamento.')
    finally: Path(tmp).unlink(missing_ok=True)
    media='application/x-ofx' if kind=='ofx' else 'text/csv'
    doc=service.add_stored_document(batch,actor,safe_original_filename(filename),content_sha256=sha,storage_key=key,media_type=media,byte_size=len(raw),page_count=1)
    run=uid(); stamp=now(); metrics={'status':'reconciled','structured_import':kind,'manual_balance_confirmation':True,'opening':str(a),'closing':str(b),'parsed_transactions':len(parsed['rows']),'persisted_transactions':len(parsed['rows']),'source_metadata':m}
    c.execute("INSERT INTO ei_extraction_runs(id,document_id,method,parser_name,status,started_at,finished_at,metrics_json) VALUES(?,?,'manual_correction',?,'completed',?,?,?)",(run,doc,kind,stamp,stamp,json.dumps(metrics)))
    for i,r in enumerate(parsed['rows']):
        c.execute("""INSERT INTO ei_extracted_transactions(id,document_id,extraction_run_id,source_order,transaction_date,original_description,normalized_description,amount_decimal,direction,reference,source_page,source_evidence,extraction_origin) VALUES(?,?,?,?,?,?,?,?,?,?,1,?,'manual')""",(uid(),doc,run,i,r['date'],r['description'],r['description'].casefold(),r['amount'],'credit' if Decimal(r['amount'])>0 else 'debit',r['reference'],r['source']))
    for k,d,v in [('opening',start,a),('closing',end,b)]:
        c.execute('INSERT INTO ei_balance_checkpoints(id,document_id,extraction_run_id,checkpoint_date,amount_decimal,checkpoint_type,source_page,source_evidence) VALUES(?,?,?,?,?,?,1,?)',(uid(),doc,run,d,str(v),k,'Saldo conferido pelo usuário'))
    c.execute("UPDATE ei_document_pages SET source_mode='digital_text',processing_status='processed' WHERE document_id=?",(doc,))
    c.execute("INSERT INTO ei_extraction_page_results(id,document_id,extraction_run_id,page_number,source_mode,processing_status) VALUES(?,?,?,1,'digital_text','processed')",(uid(),doc,run))
    c.execute("UPDATE ei_statement_documents SET status='reconciled',statement_start=?,statement_end=? WHERE id=?",(start,end,doc)); c.execute("UPDATE ei_processing_batches SET status='review',updated_at=? WHERE id=?",(stamp,batch))
    service._audit(actor,batchrow['company_id'],batch,doc,'structured_import_confirmed',metrics)
    return doc
