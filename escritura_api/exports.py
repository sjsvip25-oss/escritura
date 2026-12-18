"""HTTP routes: exports. Business behavior retained from M.11."""
from fastapi import APIRouter
from validation_models import explicit_confirmation


def build_router(runtime):
    router = APIRouter()
    Depends = runtime.Depends
    FileResponse = runtime.FileResponse
    HTTPException = runtime.HTTPException
    RedirectResponse = runtime.RedirectResponse
    Request = runtime.Request
    Response = runtime.Response
    STATIC_DIR = runtime.STATIC_DIR
    audit = runtime.audit
    auth = runtime.auth
    balance861 = runtime.balance861
    db = runtime.db
    exports = runtime.exports
    json = runtime.json
    own = runtime.own
    session_user = runtime.session_user

    @router.get('/exports')
    def exports_page(req:Request):
        return FileResponse(STATIC_DIR/'exports.html') if session_user(req) else RedirectResponse('/login',status_code=303)


    @router.get('/api/exports/{company}/preview')
    def export_preview(company:str,start:str,end:str,bank:str|None=None,u=Depends(auth)):
        with db() as c:
            own(c,u,company);c.execute('BEGIN')
            return exports.preview(c,u,company,start,end,bank)

    @router.post('/api/exports/{company}')
    def export_create(company:str,body:dict,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE');own(c,u,company)
            batch=exports.create(c,u,company,body)
            audit(c,u,company,None,'accounting_export_generated',{'batch_id':batch})
            return {'id':batch}

    @router.get('/api/exports/{company}')
    def export_history(company:str,u=Depends(auth)):
        with db() as c:return exports.list_batches(c,u,company)

    @router.get('/api/exports/{company}/{batch}/details')
    def export_details(company:str,batch:str,u=Depends(auth)):
        with db() as c:
            r=exports.get_batch(c,u,company,batch)
            return {'status':r['status'],'snapshot':json.loads(r['snapshot'])}

    @router.get('/api/exports/{company}/{batch}/download/{kind}')
    def export_download(company:str,batch:str,kind:str,u=Depends(auth)):
        if kind not in ('txt','xlsx'):raise HTTPException(404,'Formato indisponível.')
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            r=exports.get_batch(c,u,company,batch)
            if r['status']=='cancelled':raise exports.ExportError('Lote cancelado; download desabilitado para evitar importação indevida.')
            guard=balance861.Guard(c,u,company)
            for item in json.loads(r['snapshot'])['rows']:
                if len(item['pairs'])!=1 or c.execute('SELECT count(*) FROM ei_accounting_entry_lines WHERE entry_id=?',(item['entry_id'],)).fetchone()[0]!=2:raise exports.ExportError('Lote histórico com desmembramento: revise antes de exportar novamente.')
                guard.export_check(item)
            raw=r[kind]
            if exports.digest(raw)!=r[kind+'_sha']:raise exports.ExportError('Arquivo armazenado não passou na verificação de integridade.')
            audit(c,u,company,None,'accounting_export_downloaded',{'batch_id':batch,'format':kind})
            filename=f"escritura_{r['cnpj']}_{batch[:10]}.{kind}"
            return Response(raw,media_type='application/octet-stream' if kind=='txt' else 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',headers={'Content-Disposition':f'attachment; filename="{filename}"'})

    @router.post('/api/exports/{company}/{batch}/status')
    def export_status(company:str,batch:str,body:dict,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE');own(c,u,company)
            if body.get('action')=='cancel' and not explicit_confirmation(body.get('confirmed_external_reversal')):raise exports.ExportError('Confirme que o arquivo não foi importado ou foi estornado no Domínio.')
            status=exports.transition(c,u,company,batch,body.get('action'),body.get('reason'))
            audit(c,u,company,None,'accounting_export_'+status,{'batch_id':batch,'reason':body.get('reason')})
            return {'status':status}

    return router, {'export_create': export_create, 'export_details': export_details, 'export_download': export_download, 'export_history': export_history, 'export_preview': export_preview, 'export_status': export_status, 'exports_page': exports_page}
