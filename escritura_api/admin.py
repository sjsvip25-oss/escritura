"""HTTP routes: admin. Business behavior retained from M.11."""
from fastapi import APIRouter


def build_router(runtime):
    router = APIRouter()
    DATA = runtime.DATA
    DB = runtime.DB
    Depends = runtime.Depends
    HTTPException = runtime.HTTPException
    SECURE_COOKIE = runtime.SECURE_COOKIE
    USER = runtime.USER
    admin = runtime.admin
    admin_console = runtime.admin_console
    db = runtime.db
    performance_engine = runtime.performance_engine

    @router.get('/api/admin/summary')
    def admin_summary(u=Depends(admin)):
        with db() as c:
            c.execute('BEGIN');return {**admin_console.summary(c,u),'secure_cookie':SECURE_COOKIE}

    @router.get('/api/admin/maintenance/health')
    def admin_maintenance_health(u=Depends(admin)):
        return performance_engine.health_snapshot(DB, runtime.PDF_STORAGE.root, DATA)

    @router.post('/api/admin/maintenance/run')
    def admin_maintenance_run(body:dict,u=Depends(admin)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            admin_console.reauthenticate(c,u,body)
            c.commit()
        try:
            return performance_engine.run_maintenance(DB, runtime.PDF_STORAGE.root, actor=u, trigger='manual', force=False)
        except Exception as exc:
            import logging
            logging.getLogger(__name__).warning('Manual maintenance failed: %s', type(exc).__name__)
            raise HTTPException(503,'A manutenção não foi concluída. Consulte o diagnóstico do sistema e tente novamente em uma janela de menor uso.')


    @router.get('/api/admin/users')
    def admin_users(page:int=1,size:int=30,q:str='',role:str='',status:str='',u=Depends(admin)):
        with db() as c:
            c.execute('BEGIN');return admin_console.users(c,u,page,size,q,role,status,USER)

    @router.get('/api/admin/organizations')
    def admin_organizations(page:int=1,size:int=30,q:str='',u=Depends(admin)):
        with db() as c:
            c.execute('BEGIN');return admin_console.organizations(c,u,page,size,q)

    @router.get('/api/admin/audit')
    def admin_audit(page:int=1,size:int=30,q:str='',event:str='',u=Depends(admin)):
        with db() as c:
            c.execute('BEGIN');return admin_console.audit_events(c,u,page,size,q,event)

    @router.post('/api/admin/users/{name}/role')
    def admin_role(name:str,body:dict,u=Depends(admin)):
        with db() as c:return admin_console.change_role(c,u,name,body,USER)

    @router.post('/api/admin/users/{name}/revoke-sessions')
    def admin_revoke(name:str,body:dict,u=Depends(admin)):
        with db() as c:return admin_console.revoke_sessions(c,u,name,body)

    @router.post('/api/admin/users/{name}/unlock')
    def admin_unlock(name:str,body:dict,u=Depends(admin)):
        with db() as c:return admin_console.unlock(c,u,name,body)

    @router.get('/api/admin/organizations/{oid}/members')
    def admin_org_members(oid:str,u=Depends(admin)):
        with db() as c:return admin_console.org_members(c,u,oid)

    @router.post('/api/admin/organizations/{oid}/members')
    def admin_org_assign(oid:str,body:dict,u=Depends(admin)):
        with db() as c:return admin_console.set_member(c,u,oid,body)

    @router.get('/api/admin/layouts')
    def admin_layouts(page:int=1,size:int=30,q:str='',u=Depends(admin)):
        with db() as c:return admin_console.all_layouts(c,u,page,size,q)

    @router.get('/api/admin/layouts/{scope}/{container}/{i}/{v}')
    def admin_layout_rule(scope:str,container:str,i:str,v:int,u=Depends(admin)):
        with db() as c:return admin_console.layout_rule(c,u,scope,container,i,v)

    @router.post('/api/admin/layouts/{scope}/{container}/{i}/{v}/disable')
    def admin_layout_disable(scope:str,container:str,i:str,v:int,body:dict,u=Depends(admin)):
        with db() as c:return admin_console.disable_layout(c,u,scope,container,i,v,body)

    return router, {'admin_audit': admin_audit, 'admin_layout_disable': admin_layout_disable, 'admin_layout_rule': admin_layout_rule, 'admin_layouts': admin_layouts, 'admin_maintenance_health': admin_maintenance_health, 'admin_maintenance_run': admin_maintenance_run, 'admin_org_assign': admin_org_assign, 'admin_org_members': admin_org_members, 'admin_organizations': admin_organizations, 'admin_revoke': admin_revoke, 'admin_role': admin_role, 'admin_summary': admin_summary, 'admin_unlock': admin_unlock, 'admin_users': admin_users}
