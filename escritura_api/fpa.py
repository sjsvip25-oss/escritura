"""HTTP routes: fpa. Business behavior retained from M.11."""
from fastapi import APIRouter


def build_router(runtime):
    router = APIRouter()
    Depends = runtime.Depends
    FileResponse = runtime.FileResponse
    Invalid = runtime.Invalid
    RedirectResponse = runtime.RedirectResponse
    Request = runtime.Request
    STATIC_DIR = runtime.STATIC_DIR
    auth = runtime.auth
    db = runtime.db
    fpa = runtime.fpa
    own = runtime.own
    session_user = runtime.session_user

    @router.get('/fpa')
    def fpa_page(req:Request):
        return FileResponse(STATIC_DIR/'fpa.html') if session_user(req) else RedirectResponse('/login',status_code=303)

    @router.get('/api/fpa/{company}')
    def fpa_report(company:str,start:str|None=None,end:str|None=None,bank:str|None=None,account:str|None=None,category:str|None=None,metric:str|None=None,page:int=1,view:str|None=None,filter_mode:str="movement",u=Depends(auth)):
        if not 1<=page<=100000: raise Invalid('Página inválida.')
        with db() as c:
            c.execute('BEGIN');own(c,u,company)
            try:return fpa.report(c,u,company,start,end,bank,account,category,metric,page,view=view,filter_mode=filter_mode)
            except fpa.FPAError as exc:raise Invalid(str(exc)) from exc

    @router.put('/api/fpa/{company}/mapping/{chart}/{code}')
    def fpa_mapping(company:str,chart:str,code:str,body:dict,u=Depends(auth)):
        if 'category' not in body:raise Invalid('Informe a natureza ou null para restaurar a sugestão.')
        with db() as c:
            c.execute('BEGIN IMMEDIATE');own(c,u,company)
            try:fpa.save_mapping(c,u,company,chart,code,body['category'])
            except fpa.FPAError as exc:raise Invalid(str(exc)) from exc
        return {'ok':True}

    return router, {'fpa_mapping': fpa_mapping, 'fpa_page': fpa_page, 'fpa_report': fpa_report}
