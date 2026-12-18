"""HTTP routes: auth. Business behavior retained from M.11."""
from fastapi import APIRouter
from pydantic import ValidationError
import security_r2
from validation_models import UserActivationInput


def build_router(runtime):
    router = APIRouter()
    DATA = runtime.DATA
    DUMMY_HASH = runtime.DUMMY_HASH
    Depends = runtime.Depends
    HTTPException = runtime.HTTPException
    Invalid = runtime.Invalid
    JSONResponse = runtime.JSONResponse
    PasswordChange = runtime.PasswordChange
    Request = runtime.Request
    SECURE_COOKIE = runtime.SECURE_COOKIE
    SESSION_COOKIE = runtime.SESSION_COOKIE
    SESSION_SECONDS = runtime.SESSION_SECONDS
    USER = runtime.USER
    admin = runtime.admin
    admin_console = runtime.admin_console
    auth = runtime.auth
    csrf = runtime.csrf
    db = runtime.db
    encode = runtime.encode
    now = runtime.now
    one = runtime.one
    password = runtime.password
    record = runtime.record
    secrets = runtime.secrets
    sqlite3 = runtime.sqlite3
    time = runtime.time
    token_hash = runtime.token_hash
    username = runtime.username
    verify = runtime.verify

    @router.post('/api/login')
    def login(req:Request,b:dict):
        csrf(req);name=str(b.get('username') or '').strip().lower()[:80];secret=b.get('password');t=int(time.time());ip=req.client.host if req.client else 'local'
        keys=['ip:'+ip,'user:'+name];limits=[30,8];blocked=False;valid=False;token=None
        with db() as c:
            c.execute('BEGIN IMMEDIATE');c.execute('DELETE FROM login_limits WHERE expires<=?',(t,));c.execute('DELETE FROM sessions WHERE expires<=?',(t,))
            for k,limit in zip(keys,limits):
                r=c.execute('SELECT attempts FROM login_limits WHERE key=?',(k,)).fetchone()
                if r and r['attempts']>=limit:blocked=True
            if not blocked:
                r=c.execute('SELECT * FROM users WHERE username=?',(name,)).fetchone()
                matches=verify(secret,r['password_hash'] if r else DUMMY_HASH)
                valid=bool(r and r['active'] and matches)
                if valid and not security_r2.check_factor(c,name,b.get('mfa_code')):
                    valid=False;record(c,name,name,'mfa_failed')
                if valid:
                    c.execute('DELETE FROM login_limits WHERE key=?',(keys[1],))
                    old=req.cookies.get(SESSION_COOKIE,'')
                    if old and len(old)<=128:c.execute('DELETE FROM sessions WHERE token_hash=?',(token_hash(old),))
                    token=secrets.token_urlsafe(32);c.execute('INSERT INTO sessions VALUES(?,?,?)',(token_hash(token),name,t+SESSION_SECONDS));record(c,name,name,'login_success')
                else:
                    for k in keys:c.execute('INSERT INTO login_limits VALUES(?,1,?) ON CONFLICT(key) DO UPDATE SET attempts=attempts+1',(k,t+300))
        if blocked:raise HTTPException(429,'Muitas tentativas. Aguarde alguns minutos antes de tentar novamente.')
        if not valid:raise HTTPException(401,'Usuário ou senha inválidos.')
        res=JSONResponse({'ok':True});res.set_cookie(SESSION_COOKIE,token,max_age=SESSION_SECONDS,httponly=True,samesite='strict',secure=SECURE_COOKIE,path='/');return res
    @router.post('/api/logout')
    def logout(req:Request):
        csrf(req);token=req.cookies.get(SESSION_COOKIE,'')
        if token and len(token)<=128:
            with db() as c:c.execute('DELETE FROM sessions WHERE token_hash=?',(token_hash(token),))
        res=JSONResponse({'ok':True});res.delete_cookie(SESSION_COOKIE,path='/',httponly=True,samesite='strict',secure=SECURE_COOKIE);return res
    @router.get('/api/me')
    def me(u=Depends(auth)):
        with db() as c:return one(c,'SELECT username,role FROM users WHERE username=? AND active=1',(u,))
    @router.post('/api/me/password')
    def change_password(body:PasswordChange,u=Depends(auth)):
        b=body.model_dump()
        new=password(b.get('password'))
        with db() as c:
            c.execute('BEGIN IMMEDIATE');r=one(c,'SELECT password_hash FROM users WHERE username=? AND active=1',(u,))
            if not verify(b.get('current'),r['password_hash']):raise HTTPException(400,'Senha atual incorreta.')
            if new == b.get('current'):raise Invalid('A nova senha deve ser diferente da atual.')
            c.execute('UPDATE users SET password_hash=? WHERE username=?',(encode(new),u));c.execute('DELETE FROM sessions WHERE username=?',(u,));record(c,u,u,'password_changed')
        if u == USER:
            old = DATA/'senha-local.txt'
            try:
                if old.is_file(): old.unlink()
            except OSError:
                import logging
                logging.getLogger(__name__).warning('Não foi possível remover senha-local.txt; remova manualmente após validar a nova senha.')
        res=JSONResponse({'ok':True});res.delete_cookie(SESSION_COOKIE,path='/',httponly=True,samesite='strict',secure=SECURE_COOKIE);return res
    @router.get('/api/users')
    def list_users(u=Depends(admin)):
        with db() as c:return [dict(r) for r in c.execute('SELECT username,role,active,created FROM users ORDER BY username')]
    @router.post('/api/users')
    def add_user(b:dict,u=Depends(admin)):
        name=username(b.get('username'));secret=password(b.get('password'))
        with db() as c:
            c.execute('BEGIN IMMEDIATE');admin_console.require_admin(c,u)
            try:c.execute("INSERT INTO users(username,password_hash,role,created) VALUES(?,?,'user',?)",(name,encode(secret),now()))
            except sqlite3.IntegrityError:raise HTTPException(400,'Este nome de usuário já existe.')
            record(c,u,name,'user_created')
        return {'username':name}
    @router.post('/api/users/{name}/password')
    def reset_user(name,b:dict,u=Depends(admin)):
        secret=password(b.get('password'))
        with db() as c:
            c.execute('BEGIN IMMEDIATE');admin_console.require_admin(c,u);one(c,"SELECT username FROM users WHERE username=? AND role='user'",(name,));c.execute('UPDATE users SET password_hash=? WHERE username=?',(encode(secret),name));c.execute('DELETE FROM sessions WHERE username=?',(name,));c.execute('DELETE FROM login_limits WHERE key=?',('user:'+name,));record(c,u,name,'password_reset')
        return {'ok':True}
    @router.post('/api/users/{name}/active')
    def activate_user(name,b:dict,u=Depends(admin)):
        try:
            active = UserActivationInput.model_validate(b).active
        except ValidationError:
            raise HTTPException(400,'Status inválido.') from None
        with db() as c:
            c.execute('BEGIN IMMEDIATE');admin_console.require_admin(c,u);one(c,"SELECT username FROM users WHERE username=? AND role='user'",(name,));
            if not active and c.execute("SELECT 1 FROM ei_org_members WHERE username=? AND role='owner'",(name,)).fetchone():raise HTTPException(400,'Transfira a propriedade das organizações antes de desativar esta conta.')
            c.execute('UPDATE users SET active=? WHERE username=?',(int(active),name));c.execute('DELETE FROM sessions WHERE username=?',(name,));record(c,u,name,'user_activated' if active else 'user_disabled')
        return {'ok':True}

    return router, {'activate_user': activate_user, 'add_user': add_user, 'change_password': change_password, 'list_users': list_users, 'login': login, 'logout': logout, 'me': me, 'reset_user': reset_user}
