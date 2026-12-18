"""HTTP routes: reconciliation. Business behavior retained from M.11."""
from fastapi import APIRouter


def build_router(runtime):
    router = APIRouter()
    BatchService = runtime.BatchService
    Depends = runtime.Depends
    File = runtime.File
    FileResponse = runtime.FileResponse
    Form = runtime.Form
    RedirectResponse = runtime.RedirectResponse
    Request = runtime.Request
    STATIC_DIR = runtime.STATIC_DIR
    UploadFile = runtime.UploadFile
    auth = runtime.auth
    db = runtime.db
    reconciliation = runtime.reconciliation
    scope = runtime.scope
    session_user = runtime.session_user
    structured_import = runtime.structured_import

    @router.get('/reconciliation')
    def reconciliation_page(req:Request):
        return FileResponse(STATIC_DIR/'reconciliation.html') if session_user(req) else RedirectResponse('/login',status_code=303)


    @router.get('/api/reconciliation/{company}')
    def reconciliation_overview(company:str,u=Depends(auth)):
        with db() as c:return reconciliation.overview(c,u,company)

    @router.post('/api/reconciliation/{company}/decisions')
    def reconciliation_decide(company:str,body:dict,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            return {'id':reconciliation.decide(c,u,company,body.get('kind'),body.get('left'),body.get('right'),body.get('reason'))}

    @router.post('/api/reconciliation/{company}/decisions/{ident}/revoke')
    def reconciliation_revoke(company:str,ident:str,body:dict,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE');reconciliation.revoke(c,u,company,ident,body.get('reason'))
        return {'ok':True}

    @router.post('/api/reconciliation/{company}/import/preview')
    def structured_preview(company:str,bank:str,kind:str,file:UploadFile=File(...),encoding:str='utf-8-sig',delimiter:str=';',decimal:str='comma',date_format:str='%d/%m/%Y',u=Depends(auth)):
        with db() as c:scope(c,u,company,bank)
        raw=file.file.read(structured_import.MAX_BYTES+1)
        return structured_import.parse(raw,kind,encoding,delimiter,decimal,date_format)

    @router.post('/api/reconciliation/{company}/import/confirm')
    def structured_confirm(company:str,bank:str,kind:str,start:str=Form(...),end:str=Form(...),opening:str=Form(...),closing:str=Form(...),sha256:str=Form(...),confirm:bool=Form(...),file:UploadFile=File(...),encoding:str='utf-8-sig',delimiter:str=';',decimal:str='comma',date_format:str='%d/%m/%Y',u=Depends(auth)):
        if not confirm:raise structured_import.ImportError('Confirme a conta, o período e os saldos do extrato original.')
        raw=file.file.read(structured_import.MAX_BYTES+1); parsed=structured_import.parse(raw,kind,encoding,delimiter,decimal,date_format)
        with db() as c:
            c.execute('BEGIN IMMEDIATE');scope(c,u,company,bank);batch=BatchService(c).create(company,bank,u)
            return {'id':structured_import.persist(c,runtime.PDF_STORAGE,u,batch,raw,file.filename,kind,parsed,start,end,opening,closing,sha256)}

    return router, {'reconciliation_decide': reconciliation_decide, 'reconciliation_overview': reconciliation_overview, 'reconciliation_page': reconciliation_page, 'reconciliation_revoke': reconciliation_revoke, 'structured_confirm': structured_confirm, 'structured_preview': structured_preview}
