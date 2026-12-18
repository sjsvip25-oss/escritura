"""HTTP routes: companies. Business behavior retained from M.11."""
from fastapi import APIRouter
from validation_models import explicit_confirmation


def build_router(runtime):
    router = APIRouter()
    CompanyInput = runtime.CompanyInput
    Depends = runtime.Depends
    HTTPException = runtime.HTTPException
    Invalid = runtime.Invalid
    audit = runtime.audit
    auth = runtime.auth
    ca = runtime.ca
    clean = runtime.clean
    db = runtime.db
    org = runtime.org
    own = runtime.own
    uid = runtime.uid
    valid_cnpj = runtime.valid_cnpj

    @router.get('/api/companies')
    def companies(u=Depends(auth)):
        with db() as c:return ca.list_visible(c,u)
    @router.post('/api/companies')
    def save_company(body:CompanyInput,u=Depends(auth)):
        b=body.model_dump()
        vals=[clean(b.get(k)) for k in ('legal','trade','cnpj','internal')]; i=b.get('id') or uid()
        if not vals[0]:raise Invalid('Razão social obrigatória.')
        if vals[2] and not valid_cnpj(vals[2]):
            raise Invalid('CNPJ inválido. Confira os caracteres e dígitos verificadores ou deixe em branco.')
        vals[2]=vals[2].upper()
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            if b.get('id'):
                previous=own(c,u,i);bound=ca.binding(c,i)
                if bound and b.get('revision')!=ca.revision(previous):raise HTTPException(409,'Cadastro alterado por outro colaborador. Atualize a empresa antes de salvar.')
                if bound:ca.duplicate(c,bound['org'],vals[2],i)
                c.execute('UPDATE companies SET legal=?,trade=?,cnpj=?,internal=? WHERE id=?',(*vals,i))
            else:
                m=ca.active_membership(c,u) if b.get('scope')!='personal' else None
                if b.get('scope')=='organization' and (not m or b.get('organization_id')!=m['org']):raise HTTPException(409,'A organização ativa mudou. Atualize a tela e tente novamente.')
                if m and m['role']=='viewer':raise HTTPException(403,'Perfil de consulta não pode cadastrar empresas na organização ativa.')
                if m:ca.duplicate(c,m['org'],vals[2])
                c.execute('INSERT INTO companies(id,legal,trade,cnpj,internal,owner) VALUES(?,?,?,?,?,?)',(i,*vals,u))
                if m:
                    c.execute('INSERT INTO ei_company_org(company,org) VALUES(?,?)',(i,m['org']))
                    org.event(c,m['org'],u,'company_created',company_id=i)
            audit(c,u,i,None,'company_saved',{'id':i})
        return {'id':i}
    @router.delete('/api/companies/{i}')
    def archive_company(i,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE');own(c,u,i)
            if ca.shared(c,i) and c.execute("SELECT 1 FROM ei_statement_documents WHERE company_id=? AND status='processing'",(i,)).fetchone():raise HTTPException(409,'Aguarde os processamentos em andamento antes de arquivar.')
            c.execute('UPDATE companies SET active=0 WHERE id=?',(i,));audit(c,u,i,None,'company_archived',{})
        return {'ok':True}
    @router.post('/api/companies/{company}/share')
    def share_company(company:str,body:dict,u=Depends(auth)):
        if not explicit_confirmation(body.get('confirmed')):raise HTTPException(400,'Confirme o compartilhamento de todos os dados da empresa.')
        with db() as c:return ca.attach(c,u,company,body.get('organization_id'))

    @router.get('/api/companies/{company}/access')
    def company_policy(company:str,u=Depends(auth)):
        with db() as c:return ca.policy(c,u,company)

    @router.put('/api/companies/{company}/access')
    def change_company_policy(company:str,body:dict,u=Depends(auth)):
        with db() as c:return ca.change_policy(c,u,company,body)

    return router, {'archive_company': archive_company, 'change_company_policy': change_company_policy, 'companies': companies, 'company_policy': company_policy, 'save_company': save_company, 'share_company': share_company}
