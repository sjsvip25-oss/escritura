"""HTTP routes: workspace. Business behavior retained from M.11."""
from fastapi import APIRouter


def build_router(runtime):
    router = APIRouter()
    Depends = runtime.Depends
    Invalid = runtime.Invalid
    auth = runtime.auth
    consultation_key = runtime.consultation_key
    db = runtime.db
    overview = runtime.overview
    own = runtime.own
    scope = runtime.scope

    @router.get('/api/workspace/overview')
    def workspace_overview(company_id:str, bank_id:str|None=None, page:int=1, page_size:int=100, status:str|None=None, q:str|None=None, competence:str|None=None, date_from:str|None=None, date_to:str|None=None, u=Depends(auth)):
        if not 1<=page<=100000 or not 1<=page_size<=100 or status not in (None,'uploaded','queued','processing','reconciled','review_required','incomplete','failed') or (q is not None and len(q)>200):raise Invalid('Filtro ou paginação inválidos.')
        with db() as c:
            own(c,u,company_id)
            if bank_id: scope(c,u,company_id,bank_id)
            c.execute('BEGIN')
            return overview(c,u,company_id,bank_id,page,page_size,status,q or None,consultation_key(competence,date_from,date_to))

    return router, {'workspace_overview': workspace_overview}
