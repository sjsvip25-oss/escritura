import company_access as ca
"""Phase 8: supervised automation; never approve or learn without operator confirmation."""
import hashlib
import json
import re
from datetime import date
from decimal import Decimal
from accounting import AccountingService, AccountingError, literal
from orchestration import uid, now
from reconciliation import protected

LIMIT = 600

def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def bulk_preview(c, actor, document, chart):
    s = AccountingService(c, actor)
    review = s.suggestions(document, chart)
    doc=s._document(document)
    allowed={r['id'] for r in s.managed_rules(doc['company_id'],doc['bank_id']) if r['active'] and r['source'] in ('manual','learned') and r['chart_version_id']==chart}
    rows = []
    for t in review['items']:
        if t['status'] == 'suggested' and t['reason'] in ('exact', 'keyword') and t.get('rule_ids') and set(t['rule_ids'])<=allowed:
            row = {k:t[k] for k in ('id','transaction_date','original_description','amount_decimal','debit','credit','reason','rule_ids')}
            row['rule_ids'] = sorted(row['rule_ids'])
            row['token'] = digest([document, chart, review['extraction_run_id'], row])
            rows.append(row)
    return {'chart_version_id':chart, 'extraction_run_id':review['extraction_run_id'], 'rows':rows, 'excluded_count':len(review['items'])-len(rows), 'limit':LIMIT}


def bulk_approve(c, actor, document, body):
    if body.get('confirmed') is not True:
        raise AccountingError('Confirme a revisão das movimentações selecionadas.')
    chosen = body.get('items')
    if not isinstance(chosen,list) or not 1 <= len(chosen) <= LIMIT or any(not isinstance(x,dict) or not isinstance(x.get('id'),str) or not isinstance(x.get('token'),str) for x in chosen) or len({x['id'] for x in chosen}) != len(chosen):
        raise AccountingError('Selecione de 1 a 600 movimentações distintas.')
    chart=body.get('chart_version_id')
    if not isinstance(chart,str): raise AccountingError('Plano inválido.')
    p=bulk_preview(c,actor,document,chart)
    if body.get('extraction_run_id') != p['extraction_run_id']: raise AccountingError('Extração alterada; gere nova prévia.')
    by_id={r['id']:r for r in p['rows']}; decisions=[]
    for x in chosen:
        r=by_id.get(x['id'])
        if not r or x['token']!=r['token']: raise AccountingError('Sugestão alterada; gere nova prévia. Nenhum item foi aprovado.')
        a=r['amount_decimal'].lstrip('-')
        decisions.append({'transaction_id':r['id'],'mode':'approve_once','lines':[{'side':'debit','account':r['debit'],'amount':a},{'side':'credit','account':r['credit'],'amount':a}]})
    s=AccountingService(c,actor); result=s.approve(document,chart,p['extraction_run_id'],decisions)
    doc=s._document(document); s.audit(doc['company_id'],'supervised_bulk_approved',{'entries':result['entry_ids'],'count':len(chosen),'learned':False},document)
    return result


def rule_preview(c, actor, document, body):
    s=AccountingService(c,actor); doc=s._document(document); chart=body.get('chart_version_id')
    if not isinstance(chart,str): raise AccountingError('Plano inválido.')
    accounts=s._active_chart(doc['company_id'],chart); run=s._run(doc)
    history=body.get('history'); sign=body.get('sign'); kind=body.get('match_kind'); d=body.get('debit'); cr=body.get('credit')
    if not isinstance(history,str) or not 1<=len(history.strip())<=500 or not literal(history) or type(sign) is not int or sign not in (-1,1) or kind not in ('exact','keyword') or not isinstance(d,str) or not isinstance(cr,str) or not s._pair_ok(accounts,doc['bank_code'],sign,d,cr): raise AccountingError('Informe histórico, sentido e duas contas analíticas válidas.')
    n=literal(history); rule={'normalized':n,'match_kind':kind}; training=body.get('training') is True
    examples=[r for r in s.memory(doc['company_id'],doc['bank_id']) if r['active'] and r['chart_version_id']==chart and r['sign']==sign and s._matches(rule,r['normalized'])]
    if training and (kind!='keyword' or len({r['normalized'] for r in examples})<2 or any((r['debit'],r['credit'])!=(d,cr) for r in examples)):
        raise AccountingError('Aprendizado por palavra-chave requer pelo menos dois históricos distintos já aprendidos explicitamente, com as mesmas contas, sem divergência.')
    # The same overlap validator used for normal rule creation remains authoritative.
    s._check_rule_overlap(doc['company_id'],doc['bank_id'],n,sign,d,cr,kind,chart)
    current=s.suggestions(document,chart); rows=[]
    for t in current['items']:
        if t['status']=='blocked' or not t.get('amount_decimal'):continue
        if (1 if Decimal(t['amount_decimal'])>0 else -1)!=sign or not s._matches(rule,literal(t['original_description'])):continue
        status=t['status']; outcome='inalterado' if status=='approved' else 'conflito/revisão' if status in ('conflict','blocked_rule','review') or (status in ('suggested','review') and t.get('debit') and t.get('credit') and (t['debit'],t['credit'])!=(d,cr)) else 'sugestão proposta'
        rows.append({'id':t['id'],'date':t['transaction_date'],'description':t['original_description'],'amount':t['amount_decimal'],'status':status,'outcome':outcome})
    clean={'chart_version_id':chart,'history':history.strip(),'sign':sign,'match_kind':kind,'debit':d,'credit':cr,'training':training}
    evidence=[{'id':r['id'],'history':r['original_description'],'debit':r['debit'],'credit':r['credit']} for r in sorted(examples,key=lambda r:r['id'])]
    result={'rule':clean,'rows':rows,'examples':evidence,'extraction_run_id':run}
    result['token']=digest([document,result]);return result


def activate_rule(c, actor, document, body):
    if body.get('confirmed') is not True or not isinstance(body.get('rule'),dict):raise AccountingError('Confirme a simulação da regra.')
    p=rule_preview(c,actor,document,body['rule'])
    if body.get('token')!=p['token']:raise AccountingError('A simulação mudou; gere nova prévia.')
    s=AccountingService(c,actor);doc=s._document(document)
    result=s.save_managed_rule(doc['company_id'],doc['bank_id'],p['rule'])
    s.audit(doc['company_id'],'supervised_rule_activated',{'id':result['id'],'training':p['rule']['training'],'examples':[r['id'] for r in p['examples']],'preview_matches':len(p['rows'])},document)
    return result


def recovery_preview(c,actor,request_id):
    row=c.execute('''SELECT r.*,p.source_run_id FROM ei_ai_recovery_requests r JOIN ei_ai_recovery_previews p ON p.id=r.preview_id WHERE r.id=?''',(request_id,)).fetchone()
    if not row or row['status']!='accepted_for_review' or not row['extraction_run_id']:raise AccountingError('Aceite a proposta de IA para revisão humana primeiro.')
    s=AccountingService(c,actor);doc=s._document(row['document_id']); did=doc['id']
    if row['actor']!=actor and (not ca.shared(c,doc['company_id']) or not ca.allowed(c,actor,doc['company_id'],mode='approve')):raise AccountingError('Proposta de IA indisponível.')
    if doc['media_type']!='application/pdf' or doc['status'] not in ('review_required','incomplete','failed') or protected(c,did) or c.execute("SELECT 1 FROM ei_accounting_entries WHERE document_id=? AND decision_status='approved'",(did,)).fetchone():raise AccountingError('Documento não elegível para correção; verifique o estado e vínculos.')
    latest=c.execute("SELECT id,status FROM ei_extraction_runs WHERE document_id=? AND method!='ai_recovery' ORDER BY started_at DESC,id DESC LIMIT 1",(did,)).fetchone()
    if not latest or latest['id']!=row['source_run_id'] or latest['status']=='started':raise AccountingError('Extração alterada; gere nova proposta de IA.')
    candidate=c.execute("SELECT status FROM ei_extraction_runs WHERE id=? AND document_id=? AND method='ai_recovery'",(row['extraction_run_id'],did)).fetchone()
    if not candidate or candidate['status']!='review_required':raise AccountingError('Proposta indisponível.')
    rows=[dict(t) for t in c.execute('''SELECT id,transaction_date,original_description,amount_decimal,source_page,source_evidence,extraction_origin,uncertainty_json,counterparty,reference FROM ei_extracted_transactions WHERE document_id=? AND extraction_run_id IN (?,?) ORDER BY source_page,extraction_run_id,source_order''',(did,latest['id'],row['extraction_run_id']))]
    if len(rows)>2000:raise AccountingError('Correção assistida limitada a 2.000 linhas. Divida a conferência na origem.')
    checkpoints=[dict(t) for t in c.execute('''SELECT checkpoint_type,checkpoint_date,amount_decimal,source_page,source_evidence FROM ei_balance_checkpoints WHERE document_id=? AND extraction_run_id IN (?,?) ORDER BY source_page''',(did,latest['id'],row['extraction_run_id']))]
    issues=[dict(t) for t in c.execute("SELECT id,category,severity,evidence FROM ei_extraction_issues WHERE document_id=? AND (extraction_run_id=? OR extraction_run_id IS NULL) AND status='open'",(did,latest['id']))]
    result={'document_id':did,'filename':doc['original_filename'],'page_count':doc['page_count'],'start':doc['statement_start'],'end':doc['statement_end'],'source_run_id':latest['id'],'ai_run_id':row['extraction_run_id'],'rows':rows,'checkpoints':checkpoints,'issues':issues}
    result['token']=digest([request_id,result]);return result


def _money(v,nonzero=False):
    if not isinstance(v,str) or not re.fullmatch(r'-?[0-9]{1,15}(?:\.[0-9]{1,2})?',v):raise AccountingError('Valores devem ser decimais com ponto e até duas casas.')
    a=Decimal(v)
    if nonzero and not a:raise AccountingError('Movimentação de valor zero não é permitida.')
    return a


def _date(v):
    if not isinstance(v,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',v):raise AccountingError('Data inválida; use AAAA-MM-DD.')
    try:return date.fromisoformat(v)
    except ValueError:raise AccountingError('Data inválida.') from None


def finish_recovery(c,actor,request_id,body,storage):
    p=recovery_preview(c,actor,request_id);did=p['document_id']; s=AccountingService(c,actor);doc=s._document(did,mode='approve')
    if body.get('token')!=p['token'] or body.get('confirmed') is not True:raise AccountingError('Prévia desatualizada ou conferência integral não confirmada.')
    reason=body.get('reason'); pages=body.get('pages'); rows=body.get('rows')
    if not isinstance(reason,str) or not 10<=len(reason.strip())<=500 or not isinstance(pages,list) or any(type(x) is not int for x in pages) or not doc['page_count'] or sorted(pages)!=list(range(1,doc['page_count']+1)):raise AccountingError('Confirme todas as páginas do original e justifique a correção.')
    if not isinstance(rows,list) or not 1<=len(rows)<=2000:raise AccountingError('Informe de 1 a 2.000 linhas conferidas.')
    start,end=_date(body.get('start')),_date(body.get('end')); opening,closing=_money(body.get('opening')),_money(body.get('closing'))
    if start>end:raise AccountingError('Período inválido.')
    by_id={t['id']:t for t in p['rows']}; seen=set(); clean=[]
    for r in rows:
        if not isinstance(r,dict) or r.get('verified') is not True:raise AccountingError('Confira cada linha com o original.')
        source=r.get('source_id'); pg=r.get('page'); description=r.get('description'); day=_date(r.get('date')); amount=_money(r.get('amount'),True)
        if source is not None and (not isinstance(source,str) or source not in by_id or source in seen):raise AccountingError('Referência de origem inválida ou repetida.')
        if source is not None:seen.add(source)
        if type(pg) is not int or not 1<=pg<=doc['page_count'] or not isinstance(description,str) or not 1<=len(description.strip())<=1000 or not start<=day<=end:raise AccountingError('Página, histórico ou data fora do período informado.')
        extra=[r.get(k) if r.get(k) != '' else None for k in ('counterparty','reference')]
        if any(x is not None and (not isinstance(x,str) or len(x)>500) for x in extra):raise AccountingError('Contraparte ou referência inválida.')
        clean.append((source,pg,description.strip(),day.isoformat(),amount,*extra))
    if any(clean[i][1]>clean[i+1][1] for i in range(len(clean)-1)):raise AccountingError('Organize as linhas por página do extrato, preservando a ordem original.')
    if opening+sum((x[4] for x in clean),Decimal(0))!=closing:raise AccountingError('Saldo inicial + movimentações não coincide com o saldo final.')
    # Require original PDF integrity before any write.
    storage.verify(doc['storage_key'],doc['content_sha256'],doc['byte_size'])
    rid=uid(); stamp=now(); metrics={'status':'reconciled','manual_verified':True,'request_id':request_id,'rows':len(clean),'opening':str(opening),'closing':str(closing),'reason':reason.strip()}
    c.execute("INSERT INTO ei_extraction_runs(id,document_id,method,parser_name,parser_version,status,started_at,finished_at,metrics_json,supersedes_run_id) VALUES(?,?,'manual_correction','SupervisedRecovery','8','completed',?,?,?,?)",(rid,did,stamp,stamp,json.dumps(metrics,ensure_ascii=False),p['source_run_id']))
    mapping=[]
    for i,(source,pg,desc,day,a,counterparty,reference) in enumerate(clean):
        tid=uid();c.execute("""INSERT INTO ei_extracted_transactions(id,document_id,extraction_run_id,source_order,transaction_date,original_description,normalized_description,amount_decimal,currency,direction,source_page,source_evidence,counterparty,reference,extraction_origin,uncertainty_json,is_candidate) VALUES(?,?,?,?,?,?,?,?,'BRL',?,?,?,?,?,'manual',?,0)""",(tid,did,rid,i,day,desc,literal(desc),format(a,'.2f'),'credit' if a>0 else 'debit',pg,'Conferência humana do PDF original',counterparty,reference,json.dumps({'source_transaction_id':source,'ai_request_id':request_id})))
        mapping.append({'new_id':tid,'source_id':source})
    for typ,day,a in [('opening',start,opening),('closing',end,closing)]:
        c.execute('INSERT INTO ei_balance_checkpoints(id,document_id,extraction_run_id,checkpoint_date,amount_decimal,checkpoint_type,source_evidence) VALUES(?,?,?,?,?,?,?)',(uid(),did,rid,day.isoformat(),format(a,'.2f'),typ,'Saldo conferido no PDF original pelo operador'))
    for pg in pages:
        original=c.execute('SELECT * FROM ei_extraction_page_results WHERE extraction_run_id=? AND page_number=?',(p['source_run_id'],pg)).fetchone()
        page=c.execute('SELECT * FROM ei_document_pages WHERE document_id=? AND page_number=?',(did,pg)).fetchone()
        if not page:raise AccountingError('Página original não registrada.')
        mode=original['source_mode'] if original else page['source_mode'];mode=mode if mode!='pending' else 'unreadable'
        key=original['extracted_text_key'] if original else page['extracted_text_key']; sha=original['extracted_text_sha256'] if original else page['extracted_text_sha256']
        count=sum(x[1]==pg for x in clean)
        c.execute("INSERT INTO ei_extraction_page_results(id,document_id,extraction_run_id,page_number,source_mode,processing_status,extracted_text_key,extracted_text_sha256,warning_json,candidate_count) VALUES(?,?,?,?,?,'processed',?,?,?,?)",(uid(),did,rid,pg,mode,key,sha,json.dumps(['Página conferida manualmente']),count))
        c.execute("UPDATE ei_document_pages SET processing_status='processed',candidate_count=? WHERE document_id=? AND page_number=?",(count,did,pg))
    c.execute("UPDATE ei_extraction_issues SET status='resolved',resolved_by=?,resolution=?,resolved_at=? WHERE document_id=? AND status='open' AND (extraction_run_id=? OR extraction_run_id IS NULL)",(actor,reason.strip(),stamp,did,p['source_run_id']))
    c.execute("UPDATE ei_extraction_runs SET status='superseded' WHERE id=?",(p['ai_run_id'],))
    c.execute("UPDATE ei_statement_documents SET status='reconciled',statement_start=?,statement_end=? WHERE id=?",(start.isoformat(),end.isoformat(),did))
    s.audit(doc['company_id'],'supervised_ai_recovery_completed',{'run_id':rid,'request_id':request_id,'source_run':p['source_run_id'],'ai_run':p['ai_run_id'],'mapping':mapping,'omitted_source_ids':sorted(set(by_id)-seen),'pages':pages,'reason':reason.strip()},did)
    return {'document_id':did,'extraction_run_id':rid,'status':'reconciled','rows':len(clean)}


def pending_recoveries(c,actor,company):
    AccountingService(c,actor).company(company)
    return [dict(r) for r in c.execute("""SELECT r.id,r.provider,r.created_at,d.id document_id,d.original_filename FROM ei_ai_recovery_requests r
    JOIN ei_ai_recovery_previews p ON p.id=r.preview_id JOIN ei_statement_documents d ON d.id=r.document_id
    JOIN ei_processing_batches b ON b.id=d.batch_id AND b.company_id=d.company_id AND b.bank_id=d.bank_id JOIN banks k ON k.id=d.bank_id AND k.company=d.company_id
    JOIN ei_extraction_runs a ON a.id=r.extraction_run_id AND a.status='review_required'
    WHERE (r.actor=? OR ?) AND (d.created_by=? AND b.created_by=? OR ?) AND d.company_id=? AND k.active=1 AND r.status='accepted_for_review'
    AND d.status IN ('review_required','incomplete','failed') AND p.source_run_id=(SELECT id FROM ei_extraction_runs WHERE document_id=d.id AND method!='ai_recovery' ORDER BY started_at DESC,id DESC LIMIT 1)
    ORDER BY r.created_at DESC LIMIT 200""",(actor,ca.shared(c,company) and ca.allowed(c,actor,company,mode='approve'),actor,actor,ca.shared(c,company),company))]
