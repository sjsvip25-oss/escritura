"""HTTP routes: excel. Business behavior retained from M.11."""
from fastapi import APIRouter


def build_router(runtime):
    router = APIRouter()
    BankInput = runtime.BankInput
    Book = runtime.Book
    Depends = runtime.Depends
    File = runtime.File
    HTTPException = runtime.HTTPException
    Invalid = runtime.Invalid
    MAX = runtime.MAX
    Path = runtime.Path
    Response = runtime.Response
    UploadFile = runtime.UploadFile
    account = runtime.account
    audit = runtime.audit
    auth = runtime.auth
    balance861 = runtime.balance861
    ca = runtime.ca
    classification = runtime.classification
    clean = runtime.clean
    db = runtime.db
    dump_rules = runtime.dump_rules
    evaluate = runtime.evaluate
    hashlib = runtime.hashlib
    job = runtime.job
    json = runtime.json
    key = runtime.key
    norm = runtime.norm
    now = runtime.now
    one = runtime.one
    own = runtime.own
    pair = runtime.pair
    parse_rules = runtime.parse_rules
    rules = runtime.rules
    scope = runtime.scope
    sqlite3 = runtime.sqlite3
    suggest = runtime.suggest
    uid = runtime.uid
    validate_rule = runtime.validate_rule

    @router.get('/api/companies/{i}/banks')
    def banks(i,u=Depends(auth)):
        with db() as c:own(c,u,i);return [dict(x) for x in c.execute('SELECT * FROM banks WHERE company=? AND active=1 ORDER BY code',(i,))]
    @router.post('/api/companies/{i}/banks')
    def save_bank(i,body:BankInput,u=Depends(auth)):
        b=body.model_dump()
        bid=uid()
        with db() as c:
            c.execute('BEGIN IMMEDIATE');own(c,u,i);code=account(b.get('code'))
            try:c.execute('INSERT INTO banks(id,company,code,label) VALUES(?,?,?,?)',(bid,i,code,clean(b.get('label'))))
            except sqlite3.IntegrityError:raise Invalid('Conta já cadastrada nesta empresa.')
            audit(c,u,i,None,'bank_created',{'bank':bid,'code':code})
        return {'id':bid}
    @router.get('/api/companies/{i}/jobs')
    def history(i,u=Depends(auth)):
        with db() as c:own(c,u,i);return [dict(x) for x in c.execute('SELECT j.id,j.name,j.created,j.status,j.mode,b.code FROM jobs j JOIN banks b ON j.bank=b.id WHERE j.company=? ORDER BY j.created DESC LIMIT 100',(i,))]
    @router.get('/api/jobs/{i}/review')
    def resume_review(i,u=Depends(auth)):
        with db() as c:
            j=job(c,u,i);bank=scope(c,u,j['company'],j['bank'])['code']
            if j['status']!='review' or not j['review']:
                raise Invalid('Esta escrituração não está disponível para continuar a revisão.')
            event=c.execute("SELECT detail FROM audit WHERE job=? AND event='processed' ORDER BY at DESC,id DESC LIMIT 1",(i,)).fetchone()
            skipped=0
            if event:
                try: skipped=int(json.loads(event['detail']).get('skipped',0))
                except (TypeError,ValueError): skipped=0
            return {'id':i,'name':j['name'],'mode':j['mode'],'rows':json.loads(j['review']),'skipped':skipped,'bank':bank}
    @router.delete('/api/jobs/{i}')
    def delete_job(i,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE');j=job(c,u,i);scope(c,u,j['company'],j['bank'])
            if not ca.shared(c,j['company']): c.execute('DELETE FROM audit WHERE job=?',(i,))
            c.execute('DELETE FROM jobs WHERE id=?',(i,))
            audit(c,u,j['company'],None,'job_deleted',{'job':i,'name':j['name'],'status':j['status']})
        return {'ok':True}

    @router.post('/api/upload/{company}/{bank}')
    async def upload(company,bank,file:UploadFile=File(...),u=Depends(auth)):
        name=Path(file.filename or '').name
        if not name.lower().endswith('.xlsx'):raise Invalid('Envie um arquivo .xlsx.')
        with db() as c:scope(c,u,company,bank)
        raw=await file.read(MAX+1);book=Book(raw);i=uid()
        with db() as c:
            c.execute('BEGIN IMMEDIATE');scope(c,u,company,bank);c.execute('INSERT INTO jobs(id,company,bank,name,original,sha,created) VALUES(?,?,?,?,?,?,?)',(i,company,bank,name,raw,hashlib.sha256(raw).hexdigest(),now()));audit(c,u,company,i,'upload',{'name':name,'sha256':hashlib.sha256(raw).hexdigest()})
        return {'id':i,'sheets':list(book.sheets),'name':name}
    @router.get('/api/jobs/{i}/inspect')
    def inspect(i,sheet:str,u=Depends(auth)):
        with db() as c:j=job(c,u,i);scope(c,u,j['company'],j['bank']);return Book(j['original']).inspect(sheet)
    @router.post('/api/jobs/{i}/process')
    def process(i,b:dict,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE');j=job(c,u,i);bank=scope(c,u,j['company'],j['bank'])['code']
            balance861.legacy_guard(c,j['company']);rs=rules(c,j);mode=b.get('mode');sheet=b.get('sheet');mapping=b.get('mapping',{});header=int(b.get('header',1))
            if j['status'] not in ('uploaded','review') or (ca.shared(c,j['company']) and j['status']=='review'):raise Invalid('Processamento já iniciado ou encerrado. Continue a revisão existente.')
            if mode not in ('learn','write'):raise Invalid('Modo inválido.')
            rows,skipped=Book(j['original']).rows(sheet,header,mapping)
            if not rows:raise Invalid('Nenhuma movimentação válida encontrada.')
            for r in rows:
                r['originalDebit']=r['debit'];r['originalCredit']=r['credit'];s=suggest(r,rs)
                if mode=='learn':
                    try:
                        if r['blocked']:raise Invalid('Fórmula na classificação.')
                        d,cr=pair(bank,r['sign'],r['debit'],r['credit']);exact=[x for x in rs if x['kind']=='similar' and x['normalized']==norm(r['history']) and x['sign']==r['sign']];same=any((x['debit'],x['credit'])==(d,cr) for x in exact);different=any((x['debit'],x['credit'])!=(d,cr) for x in exact)
                        r.update(status='conflict' if different or s.get('status')=='conflict' or (s.get('score',0)>=94 and (s.get('debit'),s.get('credit'))!=(d,cr)) else 'known' if same else 'candidate',score=s.get('score',0),origin=s.get('origin',''),rule=s.get('rule'))
                    except Invalid:r.update(status='blocked',score=0)
                elif r['debit'] or r['credit']:
                    try:pair(bank,r['sign'],r['debit'],r['credit']);r.update(status='existing',score=0)
                    except Invalid:r.update(status='blocked',score=0)
                else:r.update(s)
                # In write mode, prefill the bank side even when no counter-account
                # was found. This is only a review-screen default: the user must
                # complete the counterpart and approve the row before export.
                # Never alter rows blocked by formulas or pre-existing values.
                if mode=='write' and r['status'] not in ('blocked','existing'):
                    if r['sign']>0 and not r.get('debit'):
                        r['debit']=bank
                    elif r['sign']<0 and not r.get('credit'):
                        r['credit']=bank
            if mode=='learn':
                groups={}
                for r in rows:
                    if r['status'] in ('candidate','conflict','known'):groups.setdefault((norm(r['history']),r['sign']),[]).append(r)
                for group in groups.values():
                    if len({(r['debit'],r['credit']) for r in group})>1:
                        for r in group:r['status']='conflict'
            c.execute("UPDATE jobs SET mode=?,sheet=?,header=?,mapping=?,review=?,status='review' WHERE id=?",(mode,sheet,header,json.dumps(mapping),json.dumps(rows,ensure_ascii=False),i));audit(c,u,j['company'],i,'processed',{'mode':mode,'rows':len(rows),'skipped':skipped,'suggestions':[{k:r.get(k) for k in ('row','status','rule','score')} for r in rows]})
            return {'rows':rows,'skipped':skipped,'bank':bank}
    def create_rule(c,u,j,r,d,cr,action):
        n=norm(r['history']);existing=[x for x in rules(c,j) if x['kind']=='similar' and x['normalized']==n and x['sign']==r['sign']]
        if not n:raise Invalid('Histórico vazio após normalização.')
        if action=='replace':
            # explicit replacement of exact pattern, or the strong rule identified in review
            for x in rules(c,j):
                if x in existing or (x['kind']=='similar' and x['id']==r.get('rule')):
                    c.execute("UPDATE rules SET status='inactive' WHERE id=?",(x['id'],));audit(c,u,j['company'],j['id'],'rule_deactivated',x)
        elif any((x['debit'],x['credit'])!=(d,cr) for x in existing):raise Invalid('Conflito literal: escolha atualizar a regra ou usar somente neste lançamento.')
        elif any((x['debit'],x['credit'])==(d,cr) for x in existing):return
        if any(x['kind']=='similar' and x['normalized']==n and x['sign']==r['sign'] and (x['debit'],x['credit'])==(d,cr) for x in rules(c,j)):return
        rid=uid();c.execute('INSERT INTO rules(id,company,bank,history,normalized,sign,debit,credit,status,created,approved,actor,origin) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',(rid,j['company'],j['bank'],r['history'],n,r['sign'],d,cr,'active',now(),now(),u,f"{j['name']} / linha {r['row']}"));audit(c,u,j['company'],j['id'],'rule_approved',{'id':rid,'history':r['history'],'debit':d,'credit':cr,'action':action})
    @router.post('/api/jobs/{i}/approve')
    def approve(i,b:dict,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE');j=job(c,u,i);bank=scope(c,u,j['company'],j['bank'])['code']
            balance861.legacy_guard(c,j['company'])
            if j['status']!='review':raise Invalid('Importação não está em revisão.')
            rows=json.loads(j['review']); decisions=b.get('decisions',[]); chosen={x['row']:x for x in decisions};mapping=json.loads(j['mapping']);changes={};count=0
            if len(chosen)!=len(decisions) or not set(chosen).issubset({r['row'] for r in rows}):raise Invalid('Decisões inválidas.')
            for r in rows:
                dec=chosen.get(r['row'],{}); action=dec.get('action','skip')
                if action=='skip':
                    if j['mode']=='learn':audit(c,u,j['company'],i,'rule_rejected',{'row':r['row'],'history':r['history']})
                    continue
                if r['status'] in ('blocked','existing','known'):raise Invalid(f"Linha {r['row']} não pode ser alterada.")
                if action not in ('once','learn','replace'):raise Invalid('Ação inválida.')
                d,cr=pair(bank,r['sign'],dec.get('debit'),dec.get('credit'))
                if action in ('learn','replace'):create_rule(c,u,j,r,d,cr,action)
                if j['mode']=='write':
                    changes[mapping['debit']+str(r['row'])]=d;changes[mapping['credit']+str(r['row'])]=cr
                count+=1;audit(c,u,j['company'],i,'classification_approved',{'row':r['row'],'history':r['history'],'debit':d,'credit':cr,'action':action,'source_rule':r.get('rule'),'manual':(d,cr)!=(r.get('debit'),r.get('credit'))})
            result=None
            if j['mode']=='write':
                if hashlib.sha256(j['original']).hexdigest()!=j['sha']:raise Invalid('Original alterado.')
                result=Book(j['original']).export(j['sheet'],changes)
            status='exported' if result is not None else 'learned';c.execute('UPDATE jobs SET status=?,exported=? WHERE id=?',(status,result,i));audit(c,u,j['company'],i,status,{'approved':count,'cells':len(changes),'sha256':hashlib.sha256(result).hexdigest() if result else None})
            return {'approved':count,'status':status,'id':i}
    @router.get('/api/jobs/{i}/download/{kind}')
    def download(i,kind,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN')
            j=job(c,u,i);scope(c,u,j['company'],j['bank']);raw=j['original'] if kind=='original' else j['exported'] if kind=='final' else None
            if kind=='final':balance861.legacy_guard(c,j['company'])
            if raw is None:raise HTTPException(404,'Arquivo não disponível.')
            name=j['name'] if kind=='original' else j['name'][:-5]+'_ESCRITURADO.xlsx';from urllib.parse import quote
            return Response(raw,media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',headers={'Content-Disposition':"attachment; filename*=UTF-8''"+quote(name,safe='')})
    @router.get('/api/rules/{company}/{bank}')
    def list_rules(company,bank,u=Depends(auth)):
        with db() as c:scope(c,u,company,bank);return [dict(x) for x in c.execute('SELECT * FROM rules WHERE company=? AND bank=? ORDER BY created DESC',(company,bank))]
    def insert_custom(c,u,company,bank,r,origin):
        rid=uid();c.execute('INSERT INTO rules(id,company,bank,history,normalized,sign,debit,credit,status,created,approved,actor,origin,kind) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(rid,company,bank,r['history'],r['normalized'],r['sign'],r['debit'],r['credit'],r['status'],now(),now(),u,origin,r['kind']));audit(c,u,company,None,'rule_created',{'id':rid,'bank':bank,'origin':origin,**r});return rid

    def all_rules(c,company,bank):return [dict(x) for x in c.execute('SELECT * FROM rules WHERE company=? AND bank=? ORDER BY created,id',(company,bank))]

    @router.post('/api/rules/{company}/{bank}')
    def manual_rule(company,bank,b:dict,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE');code=scope(c,u,company,bank)['code'];r=validate_rule({**b,'kind':'contains','status':'active'},code)
            state=evaluate(r,all_rules(c,company,bank))
            if state!='ready':raise Invalid('Regra duplicada.' if state=='duplicate' else 'Já existe uma regra ativa conflitante para este critério.')
            return {'id':insert_custom(c,u,company,bank,r,'Cadastro manual')}

    @router.get('/api/rules/{company}/{bank}/export')
    def export_rules(company,bank,u=Depends(auth)):
        with db() as c:
            code=scope(c,u,company,bank)['code'];text=dump_rules(all_rules(c,company,bank));audit(c,u,company,None,'rules_exported',{'bank':bank})
            return Response(text,media_type='text/plain; charset=utf-8',headers={'Content-Disposition':f'attachment; filename="regras_conta_{code}.txt"'})

    def import_preview(text,code,existing):
        rows=parse_rules(text,code);pending={}
        for item in rows:
            if 'rule' in item:
                r=item['rule']
                if r['status']=='active':pending.setdefault(key(r),set()).add(classification(r))
        seen=list(existing)
        for item in rows:
            if 'error' in item:item['state']='invalid';continue
            r=item['rule'];state=evaluate(r,seen)
            if r['status']=='active' and len(pending[key(r)])>1:state='conflict'
            item['state']=state
            if state=='ready':seen.append(r)
        return rows

    @router.post('/api/rules/{company}/{bank}/preview')
    def preview_rules(company,bank,b:dict,u=Depends(auth)):
        with db() as c:
            code=scope(c,u,company,bank)['code'];return {'rows':import_preview(b.get('text'),code,all_rules(c,company,bank))}

    @router.post('/api/rules/{company}/{bank}/import')
    def import_rules(company,bank,b:dict,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE');code=scope(c,u,company,bank)['code'];existing=all_rules(c,company,bank);rows=import_preview(b.get('text'),code,existing);selected=b.get('lines')
            if not isinstance(selected,list) or not selected or any(type(i)!=int for i in selected) or len(set(selected))!=len(selected):raise Invalid('Selecione as linhas a importar.')
            ready={r['line']:r['rule'] for r in rows if r['state']=='ready'}
            if not set(selected).issubset(ready):raise Invalid('Há regras inválidas, duplicadas ou conflitantes. Revise a importação novamente.')
            for line in selected:insert_custom(c,u,company,bank,ready[line],'Importação de texto / linha '+str(line))
            audit(c,u,company,None,'rules_imported',{'bank':bank,'count':len(selected)});return {'imported':len(selected)}

    @router.post('/api/rule/{i}')
    def update_rule(i,b:dict,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE');r=one(c,'SELECT r.* FROM rules r JOIN companies e ON e.id=r.company WHERE r.id=? AND ei_access(e.id,?) AND e.active=1',(i,u));bank=scope(c,u,r['company'],r['bank'])['code']
            updates={k:b[k] for k in ('debit','credit','status') if k in b}
            if r['kind']=='contains':updates.update({k:b[k] for k in ('history','sign') if k in b})
            new=validate_rule({**r,**updates},bank);others=[x for x in all_rules(c,r['company'],r['bank']) if x['id']!=i]
            if new['status']=='active' and evaluate(new,others)!='ready':raise Invalid('Outra regra ativa duplicada ou conflitante.')
            c.execute('UPDATE rules SET history=?,normalized=?,sign=?,debit=?,credit=?,status=?,approved=?,actor=? WHERE id=?',(new['history'],new['normalized'],new['sign'],new['debit'],new['credit'],new['status'],now(),u,i));audit(c,u,r['company'],None,'rule_changed',{'before':r,'after':new})
        return {'ok':True}
    @router.get('/api/audit/{company}')
    def logs(company,u=Depends(auth)):
        with db() as c:own(c,u,company);return [dict(x) for x in c.execute('SELECT * FROM audit WHERE company=? ORDER BY id DESC LIMIT 200',(company,))]

    return router, {'all_rules': all_rules, 'approve': approve, 'banks': banks, 'create_rule': create_rule, 'delete_job': delete_job, 'download': download, 'export_rules': export_rules, 'history': history, 'import_preview': import_preview, 'import_rules': import_rules, 'insert_custom': insert_custom, 'inspect': inspect, 'list_rules': list_rules, 'logs': logs, 'manual_rule': manual_rule, 'preview_rules': preview_rules, 'process': process, 'resume_review': resume_review, 'save_bank': save_bank, 'update_rule': update_rule, 'upload': upload}
