"""HTTP routes: workspace_catalog. Business behavior retained from M.11."""
from fastapi import APIRouter


def build_router(runtime):
    router = APIRouter()
    Depends = runtime.Depends
    auth = runtime.auth
    ca = runtime.ca
    db = runtime.db
    layout_catalog = runtime.layout_catalog
    own = runtime.own

    @router.get('/api/workspace/layouts')
    def workspace_layouts(u=Depends(auth)):
        return layout_catalog()

    @router.get('/api/workspace/audit/{company}')
    def workspace_audit(company:str,u=Depends(auth)):
        with db() as c:
            own(c,u,company)
            return [dict(r) for r in c.execute("""SELECT event_type event,actor,occurred_at at,detail_json detail
                FROM ei_audit_events WHERE company_id=? AND (actor=? OR ?)
                UNION ALL SELECT event,actor,at,detail FROM audit WHERE company=? AND (actor=? OR ?)
                ORDER BY at DESC LIMIT 200""",(company,u,ca.shared(c,company),company,u,ca.shared(c,company)))]

    return router, {'workspace_audit': workspace_audit, 'workspace_layouts': workspace_layouts}
