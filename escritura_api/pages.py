"""HTTP routes: pages. Business behavior retained from M.11."""
from fastapi import APIRouter


def build_router(runtime):
    router = APIRouter()
    FileResponse = runtime.FileResponse
    RedirectResponse = runtime.RedirectResponse
    Request = runtime.Request
    STATIC_DIR = runtime.STATIC_DIR
    session_user = runtime.session_user

    @router.get('/')
    def home(req:Request):return FileResponse(STATIC_DIR/'workspace.html') if session_user(req) else RedirectResponse('/login',status_code=303)
    @router.get('/login')
    def login_page(req:Request):return RedirectResponse('/',status_code=303) if session_user(req) else FileResponse(STATIC_DIR/'login.html')
    @router.get('/ai-recovery')
    def ai_recovery_page(req:Request):return FileResponse(STATIC_DIR/'ai-recovery.html') if session_user(req) else RedirectResponse('/login',status_code=303)

    return router, {'ai_recovery_page': ai_recovery_page, 'home': home, 'login_page': login_page}
