"""HTTP routes: organizations. Business behavior retained from M.11."""
from fastapi import APIRouter
from pydantic import ValidationError
from validation_models import OrganizationMemberAction


def build_router(runtime):
    router = APIRouter()
    Depends = runtime.Depends
    HTTPException = runtime.HTTPException
    auth = runtime.auth
    db = runtime.db
    org = runtime.org

    @router.get('/api/organizations')
    def organizations_list(u=Depends(auth)):
        with db() as c:return org.listing(c,u)
    @router.post('/api/organizations')
    def organizations_create(body:dict,u=Depends(auth)):
        with db() as c:return org.create(c,u,body.get('name'))
    @router.post('/api/organizations/active')
    def organizations_select(body:dict,u=Depends(auth)):
        if 'organization' not in body:raise HTTPException(400,'Informe a organização ou null.')
        with db() as c:return org.select(c,u,body['organization'])
    @router.post('/api/organizations/invitations/{invite_id}/respond')
    def organizations_respond(invite_id:str,body:dict,u=Depends(auth)):
        with db() as c:org.respond(c,u,invite_id,body.get('accept'))
        return {'ok':True}
    @router.get('/api/organizations/{organization}')
    def organizations_detail(organization:str,u=Depends(auth)):
        with db() as c:return org.detail(c,u,organization)
    @router.post('/api/organizations/{organization}/rename')
    def organizations_rename(organization:str,body:dict,u=Depends(auth)):
        with db() as c:org.rename(c,u,organization,body.get('name'))
        return {'ok':True}
    @router.post('/api/organizations/{organization}/invite')
    def organizations_invite(organization:str,body:dict,u=Depends(auth)):
        with db() as c:return org.invite(c,u,organization,body.get('username'),body.get('role'),body.get('publish_own',False))
    @router.post('/api/organizations/{organization}/invitations/{invite_id}/cancel')
    def organizations_cancel(organization:str,invite_id:str,u=Depends(auth)):
        with db() as c:org.cancel_invite(c,u,organization,invite_id)
        return {'ok':True}
    @router.post('/api/organizations/{organization}/members/{target}')
    def organizations_member(organization:str,target:str,body:dict,u=Depends(auth)):
        try:
            remove = OrganizationMemberAction.model_validate(body).remove
        except ValidationError:
            raise HTTPException(400,'Ação inválida.') from None
        with db() as c:org.change_member(c,u,organization,target,body.get('role'),body.get('publish_own',False),remove)
        return {'ok':True}
    @router.post('/api/organizations/{organization}/transfer')
    def organizations_transfer(organization:str,body:dict,u=Depends(auth)):
        with db() as c:org.transfer_org(c,u,organization,body.get('username'))
        return {'ok':True}
    @router.post('/api/organizations/{organization}/share/{layout_id}/{version}')
    def organizations_share(organization:str,layout_id:str,version:int,u=Depends(auth)):
        with db() as c:return org.share(c,u,organization,layout_id,version)
    @router.post('/api/organizations/{organization}/layouts/{layout_id}/{version}/transfer')
    def organizations_layout_transfer(organization:str,layout_id:str,version:int,body:dict,u=Depends(auth)):
        with db() as c:org.transfer_layout(c,u,organization,layout_id,version,body.get('username'))
        return {'ok':True}

    return router, {'organizations_cancel': organizations_cancel, 'organizations_create': organizations_create, 'organizations_detail': organizations_detail, 'organizations_invite': organizations_invite, 'organizations_layout_transfer': organizations_layout_transfer, 'organizations_list': organizations_list, 'organizations_member': organizations_member, 'organizations_rename': organizations_rename, 'organizations_respond': organizations_respond, 'organizations_select': organizations_select, 'organizations_share': organizations_share, 'organizations_transfer': organizations_transfer}
