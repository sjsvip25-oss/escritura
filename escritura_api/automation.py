"""HTTP routes: automation. Business behavior retained from M.11."""
from fastapi import APIRouter


def build_router(runtime):
    router = APIRouter()
    AccountingError = runtime.AccountingError
    Depends = runtime.Depends
    DocumentStorageError = runtime.DocumentStorageError
    FileResponse = runtime.FileResponse
    RedirectResponse = runtime.RedirectResponse
    Request = runtime.Request
    STATIC_DIR = runtime.STATIC_DIR
    auth = runtime.auth
    automation8 = runtime.automation8
    db = runtime.db
    session_user = runtime.session_user

    @router.get('/automation')
    def automation_page(req:Request):
        return FileResponse(STATIC_DIR/'automation.html') if session_user(req) else RedirectResponse('/login',status_code=303)

    @router.get('/api/automation/{document}/bulk')
    def automation_bulk_preview(document:str,chart_version_id:str,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN');return automation8.bulk_preview(c,u,document,chart_version_id)

    @router.post('/api/automation/{document}/bulk')
    def automation_bulk_approve(document:str,body:dict,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE');return automation8.bulk_approve(c,u,document,body)

    @router.post('/api/automation/{document}/rule-preview')
    def automation_rule_preview(document:str,body:dict,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN');return automation8.rule_preview(c,u,document,body)

    @router.post('/api/automation/{document}/rule-activate')
    def automation_rule_activate(document:str,body:dict,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE');return automation8.activate_rule(c,u,document,body)

    @router.get('/api/automation/recoveries')
    def automation_pending_recoveries(company_id:str,u=Depends(auth)):
        with db() as c:return automation8.pending_recoveries(c,u,company_id)

    @router.get('/api/automation/recovery/{request_id}')
    def automation_recovery_preview(request_id:str,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN');return automation8.recovery_preview(c,u,request_id)

    @router.post('/api/automation/recovery/{request_id}')
    def automation_recovery_finish(request_id:str,body:dict,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            try:return automation8.finish_recovery(c,u,request_id,body,runtime.PDF_STORAGE)
            except DocumentStorageError as exc:raise AccountingError('Integridade do PDF original não confirmada.') from exc

    return router, {'automation_bulk_approve': automation_bulk_approve, 'automation_bulk_preview': automation_bulk_preview, 'automation_page': automation_page, 'automation_pending_recoveries': automation_pending_recoveries, 'automation_recovery_finish': automation_recovery_finish, 'automation_recovery_preview': automation_recovery_preview, 'automation_rule_activate': automation_rule_activate, 'automation_rule_preview': automation_rule_preview}
