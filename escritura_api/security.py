"""Administrative security and usage controls."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, StrictInt, StrictStr, Field
import security_r2 as sec
import performance_monitor

class Enrollment(BaseModel):
    password: StrictStr = Field(max_length=200)
class Activation(Enrollment):
    code: StrictStr = Field(min_length=6,max_length=6)
class Budget(BaseModel):
    max_requests: StrictInt = Field(ge=0,le=1000000)
    max_cents: StrictInt = Field(ge=0,le=1000000000)
    reserve_cents: StrictInt = Field(ge=1,le=1000000000)

def build_router(runtime):
    router=APIRouter(prefix='/api/security')
    def reauth(c,u,pw):
        r=c.execute('SELECT password_hash FROM users WHERE username=? AND active=1 AND role=\'admin\'',(u,)).fetchone()
        if not r or not runtime.verify(pw,r[0]):raise HTTPException(403,'Senha atual incorreta.')
    @router.get('/mfa')
    def mfa_status(u=Depends(runtime.admin)):
        with runtime.db() as c:
            r=c.execute('SELECT enabled FROM ei_mfa WHERE username=?',(u,)).fetchone()
            return {'enabled':bool(r and r[0]),'recovery_remaining':c.execute('SELECT count(*) FROM ei_mfa_recovery WHERE username=?',(u,)).fetchone()[0]}
    @router.post('/mfa/enroll')
    def mfa_enroll(body:Enrollment,u=Depends(runtime.admin)):
        with runtime.db() as c:
            c.execute('BEGIN IMMEDIATE');reauth(c,u,body.password)
            if c.execute('SELECT 1 FROM ei_mfa WHERE username=? AND enabled=1',(u,)).fetchone():raise HTTPException(409,'MFA já ativo.')
            secret=sec.enrollment(c,u);runtime.record(c,u,u,'mfa_enrollment_started')
            return {'secret':secret,'expires_seconds':600,'issuer':'Escritura Inteligente','algorithm':'SHA1','digits':6,'period':30}
    @router.post('/mfa/activate')
    def mfa_activate(body:Activation,u=Depends(runtime.admin)):
        with runtime.db() as c:
            c.execute('BEGIN IMMEDIATE');reauth(c,u,body.password)
            codes=sec.activate(c,u,body.code)
            if not codes:raise HTTPException(400,'Código inválido ou configuração expirada.')
            runtime.record(c,u,u,'mfa_activated')
            return {'recovery_codes':codes,'login_required':True}
    @router.get('/monitor')
    def monitor(u=Depends(runtime.admin)):
        with runtime.db() as c:
            health=c.execute('SELECT 1').fetchone()[0]==1
            journal=c.execute('SELECT count(*) FROM ei_security_journal').fetchone()[0]
        result=performance_monitor.snapshot(); alerts=[]
        if result['server_errors']:alerts.append('server_errors')
        if result['slow_requests']:alerts.append('slow_requests')
        return {'database_available':health,'audit_records':journal,'metrics':result,'alerts':alerts}
    @router.get('/budgets')
    def budgets(u=Depends(runtime.admin)):
        with runtime.db() as c:
            scopes=[{'scope':'org:'+r[0]} for r in c.execute('SELECT id FROM ei_organizations ORDER BY id')]+[{'scope':'personal:'+r[0]} for r in c.execute('SELECT username FROM users ORDER BY username')]
            for s in scopes:
                p=c.execute('SELECT max_requests,max_cents,reserve_cents FROM ei_ai_budget WHERE scope=?',(s['scope'],)).fetchone()
                a=c.execute('SELECT count(*),coalesce(sum(reserved_cents),0),sum(input_tokens),sum(output_tokens) FROM ei_ai_meter WHERE scope=? AND month=?',(s['scope'],sec.month())).fetchone()
                s.update(policy=dict(p) if p else None,requests=a[0],reserved_cents=a[1],input_tokens=a[2],output_tokens=a[3])
            return {'month':sec.month(),'scopes':scopes,'currency':'BRL','estimated_only':True}
    @router.put('/budgets/{scope}')
    def set_budget(scope:str,body:Budget,u=Depends(runtime.admin)):
        kind,_,key=scope.partition(':')
        with runtime.db() as c:
            c.execute('BEGIN IMMEDIATE')
            sql={'org':'SELECT 1 FROM ei_organizations WHERE id=?','personal':'SELECT 1 FROM users WHERE username=?'}.get(kind)
            if not sql or not c.execute(sql,(key,)).fetchone():raise HTTPException(404,'Escopo inexistente.')
            c.execute('INSERT INTO ei_ai_budget VALUES(?,?,?,?) ON CONFLICT(scope) DO UPDATE SET max_requests=excluded.max_requests,max_cents=excluded.max_cents,reserve_cents=excluded.reserve_cents',(scope,body.max_requests,body.max_cents,body.reserve_cents));runtime.record(c,u,scope,'ai_budget_changed')
        return {'ok':True}
    return router,{}
