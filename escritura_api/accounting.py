"""HTTP routes: accounting. Business behavior retained from M.11."""
from fastapi import APIRouter


def build_router(runtime):
    router = APIRouter()
    AccountingService = runtime.AccountingService
    Depends = runtime.Depends
    File = runtime.File
    FileResponse = runtime.FileResponse
    MAX_PDC = runtime.MAX_PDC
    RedirectResponse = runtime.RedirectResponse
    Request = runtime.Request
    STATIC_DIR = runtime.STATIC_DIR
    UploadFile = runtime.UploadFile
    auth = runtime.auth
    db = runtime.db
    session_user = runtime.session_user

    @router.get('/accounting')
    def accounting_page(req:Request):
        return FileResponse(STATIC_DIR/'accounting.html') if session_user(req) else RedirectResponse('/login',status_code=303)

    @router.get('/api/companies/{company}/charts')
    def accounting_charts(company:str,u=Depends(auth)):
        with db() as c: return AccountingService(c,u).charts(company)

    @router.post('/api/companies/{company}/charts/import-preview')
    def accounting_preview(company:str,file:UploadFile=File(...),encoding:str='utf-8-sig',u=Depends(auth)):
        with db() as c: return AccountingService(c,u).preview(company,file.file.read(MAX_PDC+1),encoding)

    @router.post('/api/companies/{company}/charts/activate')
    def accounting_activate(company:str,sha256:str,encoding:str='utf-8-sig',file:UploadFile=File(...),u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            return AccountingService(c,u).activate(company,file.file.read(MAX_PDC+1),encoding,sha256)

    @router.get('/api/companies/{company}/charts/{chart}/accounts')
    def accounting_accounts(company:str,chart:str,u=Depends(auth)):
        with db() as c:return AccountingService(c,u).accounts(company,chart)

    @router.get('/api/documents/{document}/classifications')
    def accounting_suggestions(document:str,chart_version_id:str,intelligent:bool=False,snapshot:bool=False,balance_version:str|None=None,baseline:bool=False,threshold:float=.80,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN')
            svc=AccountingService(c,u)
            result=svc.suggestions(document,chart_version_id,generate=not snapshot)
            if intelligent and not snapshot:
                from review_intelligence import analyze
                return analyze(svc,document,chart_version_id,result,balance_version,baseline,threshold)
            return result

    @router.post('/api/documents/{document}/classifications')
    def accounting_suggestions_confirm(document:str,chart_version_id:str,intelligent:bool=True,snapshot:bool=False,balance_version:str|None=None,baseline:bool=False,threshold:float=.80,baseline_month:str|None=None,u=Depends(auth)):
        # An explicit click may attest the base; never mutate on a GET.
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            svc=AccountingService(c,u)
            result=svc.suggestions(document,chart_version_id,generate=not snapshot)
            if intelligent and not snapshot:
                from review_intelligence import analyze
                return analyze(svc,document,chart_version_id,result,balance_version,baseline,threshold,persist_baseline=True,baseline_month=baseline_month)
            return result

    @router.post('/api/documents/{document}/decisions')
    def accounting_decisions(document:str,body:dict,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            return AccountingService(c,u).approve(document,body.get('chart_version_id'),body.get('extraction_run_id'),body.get('decisions'))

    @router.post('/api/documents/{document}/group-decisions')
    def accounting_group_decisions(document:str,body:dict,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            return AccountingService(c,u).approve_group(document,body.get('chart_version_id'),body.get('extraction_run_id'),body.get('items'))

    @router.post('/api/documents/{document}/entries/{entry}/revoke')
    def accounting_revoke(document:str,entry:str,body:dict,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE');AccountingService(c,u).revoke(document,entry,body.get('reason'))
        return {'ok':True}

    @router.get('/api/companies/{company}/banks/{bank}/memory')
    def accounting_memory(company:str,bank:str,u=Depends(auth)):
        with db() as c:return AccountingService(c,u).memory(company,bank)

    @router.post('/api/companies/{company}/banks/{bank}/memory/{rule}/deactivate')
    def accounting_deactivate(company:str,bank:str,rule:str,body:dict,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE');AccountingService(c,u).deactivate(company,bank,rule,body.get('reason'))
        return {'ok':True}

    @router.get('/api/companies/{company}/banks/{bank}/managed-rules')
    def managed_rules(company:str,bank:str,u=Depends(auth)):
        with db() as c:return AccountingService(c,u).managed_rules(company,bank)

    @router.post('/api/companies/{company}/banks/{bank}/managed-rules')
    def managed_rule_create(company:str,bank:str,body:dict,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE');return AccountingService(c,u).save_managed_rule(company,bank,body)

    @router.put('/api/companies/{company}/banks/{bank}/managed-rules/{source}/{rule}')
    def managed_rule_edit(company:str,bank:str,source:str,rule:str,body:dict,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE');return AccountingService(c,u).save_managed_rule(company,bank,body,source,rule)

    @router.post('/api/companies/{company}/banks/{bank}/managed-rules/{source}/{rule}/delete')
    def managed_rule_delete(company:str,bank:str,source:str,rule:str,body:dict,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE');AccountingService(c,u).delete_managed_rule(company,bank,source,rule,body.get('reason'))
        return {'ok':True}

    return router, {'accounting_accounts': accounting_accounts, 'accounting_activate': accounting_activate, 'accounting_charts': accounting_charts, 'accounting_deactivate': accounting_deactivate, 'accounting_decisions': accounting_decisions, 'accounting_group_decisions': accounting_group_decisions, 'accounting_memory': accounting_memory, 'accounting_page': accounting_page, 'accounting_preview': accounting_preview, 'accounting_revoke': accounting_revoke, 'accounting_suggestions': accounting_suggestions, 'accounting_suggestions_confirm': accounting_suggestions_confirm, 'managed_rule_create': managed_rule_create, 'managed_rule_delete': managed_rule_delete, 'managed_rule_edit': managed_rule_edit, 'managed_rules': managed_rules}
