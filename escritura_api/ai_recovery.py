"""HTTP routes: ai_recovery. Business behavior retained from M.11."""
from fastapi import APIRouter


def build_router(runtime):
    router = APIRouter()
    AIRecoveryError = runtime.AIRecoveryError
    AIRecoveryService = runtime.AIRecoveryService
    Depends = runtime.Depends
    HTTPException = runtime.HTTPException
    auth = runtime.auth
    clean = runtime.clean
    db = runtime.db

    def _ai_recovery_error(exc: AIRecoveryError):
        raise HTTPException(exc.status_code, {"code": exc.code, "message": str(exc), "request_id": exc.request_id})


    @router.post('/api/v1/documents/{document_id}/ai-recovery/preview')
    @router.post('/api/documents/{document_id}/ai-recovery/preview')
    def preview_ai_recovery(document_id: str, body: dict, u=Depends(auth)):
        try:
            with db() as c:
                return AIRecoveryService(c, runtime.PDF_STORAGE).preview(
                    document_id, u, body.get('provider'), body.get('pages')
                )
        except AIRecoveryError as exc:
            _ai_recovery_error(exc)


    @router.post('/api/v1/documents/{document_id}/ai-recovery/confirm')
    @router.post('/api/documents/{document_id}/ai-recovery/confirm')
    def confirm_ai_recovery(document_id: str, body: dict, u=Depends(auth)):
        try:
            with db() as c:
                return AIRecoveryService(c, runtime.PDF_STORAGE).confirm(
                    document_id=document_id, actor=u,
                    preview_id=body.get('preview_id'),
                    payload_sha256=body.get('payload_sha256'),
                    provider=body.get('provider'),
                    confirmed=body.get('confirmed'),
                    consent_version=body.get('consent_version'),
                    idempotency_key=body.get('idempotency_key'),
                )
        except AIRecoveryError as exc:
            _ai_recovery_error(exc)


    @router.get('/api/v1/ai-recovery/{request_id}')
    @router.get('/api/ai-recovery/{request_id}')
    def get_ai_recovery(request_id: str, u=Depends(auth)):
        try:
            with db() as c:
                return AIRecoveryService(c, runtime.PDF_STORAGE).get_request(request_id, u)
        except AIRecoveryError as exc:
            _ai_recovery_error(exc)


    @router.post('/api/v1/ai-recovery/{request_id}/accept-for-review')
    @router.post('/api/ai-recovery/{request_id}/accept-for-review')
    def accept_ai_recovery_for_review(request_id: str, u=Depends(auth)):
        try:
            with db() as c:
                return AIRecoveryService(c, runtime.PDF_STORAGE).accept_for_review(request_id, u)
        except AIRecoveryError as exc:
            _ai_recovery_error(exc)


    @router.post('/api/v1/ai-recovery/{request_id}/reject')
    @router.post('/api/ai-recovery/{request_id}/reject')
    def reject_ai_recovery(request_id: str, body: dict, u=Depends(auth)):
        try:
            with db() as c:
                return AIRecoveryService(c, runtime.PDF_STORAGE).reject(
                    request_id, u, clean(body.get('reason'), 300)
                )
        except AIRecoveryError as exc:
            _ai_recovery_error(exc)

    return router, {'_ai_recovery_error': _ai_recovery_error, 'accept_ai_recovery_for_review': accept_ai_recovery_for_review, 'confirm_ai_recovery': confirm_ai_recovery, 'get_ai_recovery': get_ai_recovery, 'preview_ai_recovery': preview_ai_recovery, 'reject_ai_recovery': reject_ai_recovery}
