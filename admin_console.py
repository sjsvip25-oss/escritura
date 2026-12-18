"""Server administration metadata only. Never grants access to tenant contents."""
import time
from fastapi import HTTPException
from auth_store import verify, record


def require_admin(c, actor):
    if not c.execute("SELECT 1 FROM users WHERE username=? AND role='admin' AND active=1", (actor,)).fetchone():
        raise HTTPException(403, 'Acesso exclusivo do administrador do servidor.')


def target_user(c, name):
    row = c.execute('SELECT username,role,active FROM users WHERE username=?', (name,)).fetchone()
    if row is None:
        raise HTTPException(404, 'Usuário não encontrado.')
    return row


def page_args(page, size, q):
    if not 1 <= page <= 100000 or not 1 <= size <= 100 or len(q) > 100:
        raise HTTPException(400, 'Pesquisa ou paginação inválida.')
    return (page - 1) * size, q.strip().lower()


def summary(c, actor):
    require_admin(c, actor)
    t = int(time.time())
    def count(sql, params=()):
        return c.execute(sql, params).fetchone()[0]
    return {
        'users': count('SELECT count(*) FROM users'),
        'active_users': count('SELECT count(*) FROM users WHERE active=1'),
        'active_admins': count("SELECT count(*) FROM users WHERE role='admin' AND active=1"),
        'sessions': count('SELECT count(*) FROM sessions s JOIN users u USING(username) WHERE s.expires>? AND u.active=1', (t,)),
        'organizations': count('SELECT count(*) FROM ei_organizations'),
        'pending_invites': count('SELECT count(*) FROM ei_org_invites WHERE expires>?', (t,)),
        'personal_layouts': count('SELECT count(*) FROM ei_bank_layouts WHERE active=1'),
        'shared_layouts': count('SELECT count(*) FROM ei_org_layouts WHERE active=1'),
        'documents': {r['status']: r['n'] for r in c.execute('SELECT status,count(*) n FROM ei_statement_documents GROUP BY status')},
        'schema_version': count('SELECT max(version) FROM schema_migrations'),
    }


def users(c, actor, page, size, q, role, status, primary):
    require_admin(c, actor)
    offset, q = page_args(page, size, q)
    if role not in ('', 'admin', 'user') or status not in ('', 'active', 'disabled'):
        raise HTTPException(400, 'Filtro inválido.')
    where = 'WHERE instr(lower(u.username),?)>0' if q else 'WHERE 1=1'
    args = [q] if q else []
    if role:
        where += ' AND u.role=?'; args.append(role)
    if status:
        where += ' AND u.active=?'; args.append(int(status == 'active'))
    total = c.execute('SELECT count(*) FROM users u '+where, args).fetchone()[0]
    rows = c.execute('''SELECT u.username,u.role,u.active,u.created,
        (SELECT count(*) FROM sessions s WHERE s.username=u.username AND s.expires>? AND u.active=1) sessions,
        (SELECT count(*) FROM ei_org_members m WHERE m.username=u.username) organizations,
        (SELECT count(*) FROM ei_org_members m WHERE m.username=u.username AND m.role='owner') owned_organizations,
        (SELECT max(a.at) FROM user_audit a WHERE a.target=u.username AND a.event='login_success') last_login,
        coalesce((SELECT attempts FROM login_limits l WHERE l.key='user:'||u.username AND l.expires>?),0) failed_attempts
        FROM users u '''+where+' ORDER BY u.username LIMIT ? OFFSET ?', [int(time.time()), int(time.time()), *args, size, offset])
    return {'total':total,'page':page,'size':size,'items':[dict(r, protected=(r['username']==primary)) for r in rows]}


def organizations(c, actor, page, size, q):
    require_admin(c, actor)
    offset, q = page_args(page, size, q)
    where = ' WHERE instr(lower(o.name),?)>0' if q else ''
    args = [q] if q else []
    total = c.execute('SELECT count(*) FROM ei_organizations o'+where,args).fetchone()[0]
    rows = c.execute('''SELECT o.id,o.name,o.created_at,
        (SELECT username FROM ei_org_members m WHERE m.org=o.id AND m.role='owner') owner,
        (SELECT count(*) FROM ei_org_members m WHERE m.org=o.id) members,
        (SELECT count(*) FROM ei_org_members m JOIN users u USING(username) WHERE m.org=o.id AND u.active=1) active_members,
        (SELECT count(*) FROM ei_org_layouts l WHERE l.org=o.id AND l.active=1) active_layouts,
        (SELECT count(*) FROM ei_org_invites i WHERE i.org=o.id AND i.expires>?) pending_invites
        FROM ei_organizations o'''+where+' ORDER BY o.name,o.id LIMIT ? OFFSET ?', [int(time.time()), *args, size, offset])
    return {'total':total,'page':page,'size':size,'items':[dict(r) for r in rows]}


def audit_events(c, actor, page, size, q, event):
    require_admin(c, actor)
    offset, q = page_args(page, size, q)
    if len(event)>80:
        raise HTTPException(400,'Evento inválido.')
    where = 'WHERE 1=1'; args=[]
    if q:
        where += ' AND (instr(lower(actor),?)>0 OR instr(lower(target),?)>0)'; args += [q,q]
    if event:
        where += ' AND event=?'; args.append(event)
    total = c.execute('SELECT count(*) FROM user_audit '+where,args).fetchone()[0]
    rows = c.execute('SELECT id,actor,target,event,at FROM user_audit '+where+' ORDER BY id DESC LIMIT ? OFFSET ?',[*args,size,offset])
    return {'total':total,'page':page,'size':size,'items':[dict(r) for r in rows]}


def reauthenticate(c, actor, body):
    """Called first inside a write transaction; persist only failed auth throttle."""
    require_admin(c, actor)
    if body.get('confirmed') is not True:
        raise HTTPException(400,'Confirme a operação.')
    key = 'admin-reauth:'+actor; t=int(time.time())
    limit=c.execute('SELECT attempts FROM login_limits WHERE key=? AND expires>?',(key,t)).fetchone()
    if limit and limit['attempts']>=5:
        raise HTTPException(429,'Muitas tentativas de confirmação. Aguarde alguns minutos.')
    encoded=c.execute('SELECT password_hash FROM users WHERE username=?',(actor,)).fetchone()[0]
    if not verify(body.get('current'),encoded):
        c.execute('DELETE FROM login_limits WHERE key=? AND expires<=?',(key,t))
        c.execute('INSERT INTO login_limits VALUES(?,1,?) ON CONFLICT(key) DO UPDATE SET attempts=attempts+1',(key,t+300))
        c.commit()  # no business mutation has happened yet
        raise HTTPException(400,'Sua senha atual está incorreta.')
    c.execute('DELETE FROM login_limits WHERE key=?',(key,))


def change_role(c, actor, name, body, primary):
    c.execute('BEGIN IMMEDIATE'); reauthenticate(c,actor,body)
    row=target_user(c,name); role=body.get('role')
    if role not in ('admin','user'):
        raise HTTPException(400,'Perfil inválido.')
    if name in (actor,primary):
        raise HTTPException(400,'Não é possível alterar seu próprio perfil ou o perfil da conta principal configurada.')
    if not row['active']:
        raise HTTPException(400,'Reative a conta antes de alterar o perfil.')
    if role==row['role']:
        raise HTTPException(400,'A conta já possui este perfil.')
    if role=='user' and c.execute("SELECT count(*) FROM users WHERE role='admin' AND active=1").fetchone()[0]<=1:
        raise HTTPException(400,'Mantenha pelo menos um administrador ativo.')
    c.execute('UPDATE users SET role=? WHERE username=?',(role,name))
    c.execute('DELETE FROM sessions WHERE username=?',(name,))
    record(c,actor,name,'admin_granted' if role=='admin' else 'admin_revoked')
    return {'ok':True}


def revoke_sessions(c, actor, name, body):
    c.execute('BEGIN IMMEDIATE'); reauthenticate(c,actor,body); target_user(c,name)
    if name==actor:
        raise HTTPException(400,'Para encerrar sua sessão, utilize Sair.')
    t=int(time.time()); revoked=c.execute('SELECT count(*) FROM sessions WHERE username=? AND expires>?',(name,t)).fetchone()[0]
    c.execute('DELETE FROM sessions WHERE username=?',(name,)); record(c,actor,name,'sessions_revoked')
    return {'revoked':revoked}


def unlock(c, actor, name, body):
    c.execute('BEGIN IMMEDIATE'); reauthenticate(c,actor,body); target_user(c,name)
    c.execute('DELETE FROM login_limits WHERE key=?',('user:'+name,)); record(c,actor,name,'login_unlocked')
    return {'ok':True}

# Explicit server-admin operations; no impersonation or accounting grants.
import organizations as org
import bank_layouts as bl

def org_members(c, actor, oid):
    require_admin(c, actor)
    if not c.execute('SELECT 1 FROM ei_organizations WHERE id=?',(oid,)).fetchone():
        raise HTTPException(404,'Organização não encontrada.')
    return [dict(r) for r in c.execute('SELECT m.username,m.role,m.publish_own,u.active FROM ei_org_members m JOIN users u USING(username) WHERE org=? ORDER BY m.username',(oid,))]

def set_member(c, actor, oid, body):
    c.execute('BEGIN IMMEDIATE'); reauthenticate(c,actor,body); org_members(c,actor,oid)
    name=body.get('username'); role=body.get('role'); own=body.get('publish_own',False); remove=body.get('remove',False)
    if not isinstance(name,str) or type(remove) is not bool: raise HTTPException(400,'Dados inválidos.')
    user=target_user(c,name)
    old=c.execute('SELECT role FROM ei_org_members WHERE org=? AND username=?',(oid,name)).fetchone()
    if old and old['role']=='owner': raise HTTPException(400,'Proprietário protegido.')
    if remove:
        if not old: raise HTTPException(404,'Membro não encontrado.')
        c.execute('DELETE FROM ei_org_context WHERE org=? AND username=?',(oid,name))
        c.execute('DELETE FROM ei_org_invites WHERE org=? AND actor=?',(oid,name))
        c.execute('DELETE FROM ei_org_members WHERE org=? AND username=?',(oid,name))
    else:
        org.assignable({'role':'owner'},role,own)
        if not user['active']: raise HTTPException(400,'Conta inativa.')
        if not old:
            org.require(c.execute('SELECT count(*) FROM ei_org_members WHERE username=?',(name,)).fetchone()[0]<30,'Limite de organizações.')
            org.require(c.execute('SELECT count(*) FROM ei_org_members WHERE org=?',(oid,)).fetchone()[0]<500,'Limite de membros.')
        c.execute('INSERT INTO ei_org_members VALUES(?,?,?,?,?) ON CONFLICT(org,username) DO UPDATE SET role=excluded.role,publish_own=excluded.publish_own',(oid,name,role,int(own),bl.now()))
    c.execute('DELETE FROM ei_org_invites WHERE org=? AND target=?',(oid,name))
    action='admin_member_removed' if remove else 'admin_member_assigned'
    org.event(c,oid,actor,action,target=name,role=None if remove else role,publish_own=False if remove else own)
    record(c,actor,name,action)
    return {'ok':True}

_LAYOUT_UNION="""SELECT 'personal' scope,owner container,owner author,layout_id,version,spec,sha256,active,created_at FROM ei_bank_layouts UNION ALL SELECT 'organization',org,author,layout_id,version,spec,sha256,active,created_at FROM ei_org_layouts"""
def all_layouts(c,actor,page,size,q):
    require_admin(c,actor); offset,q=page_args(page,size,q)
    sql=' FROM ('+_LAYOUT_UNION+') WHERE instr(lower(layout_id||\' \'||container||\' \'||author||\' \'||json_extract(spec,\'$.bank\')),?)>0 OR ?=\'\''
    total=c.execute('SELECT count(*)'+sql,(q,q)).fetchone()[0]
    rows=c.execute("SELECT scope,container,author,layout_id,version,sha256,active,created_at,json_extract(spec,'$.bank') bank"+sql+' ORDER BY scope,container,layout_id,version DESC LIMIT ? OFFSET ?',(q,q,size,offset))
    return {'total':total,'page':page,'size':size,'items':[dict(r) for r in rows]}

def layout_rule(c,actor,scope,container,i,v):
    require_admin(c,actor)
    r=c.execute('SELECT * FROM ('+_LAYOUT_UNION+') WHERE scope=? AND container=? AND layout_id=? AND version=?',(scope,container,i,v)).fetchone()
    if not r: raise HTTPException(404,'Layout não encontrado.')
    record(c,actor,container,'admin_layout_read')
    return {'spec':bl.validate(r['spec']),'active':bool(r['active'])}

def disable_layout(c,actor,scope,container,i,v,body):
    c.execute('BEGIN IMMEDIATE');reauthenticate(c,actor,body)
    if scope not in ('personal','organization'):raise HTTPException(400,'Escopo inválido.')
    table,key=('ei_bank_layouts','owner') if scope=='personal' else ('ei_org_layouts','org')
    if not c.execute(f'SELECT 1 FROM {table} WHERE {key}=? AND layout_id=? AND version=?',(container,i,v)).fetchone():raise HTTPException(404,'Layout não encontrado.')
    c.execute(f'UPDATE {table} SET active=0 WHERE {key}=? AND layout_id=? AND version=?',(container,i,v))
    if scope=='organization':org.event(c,container,actor,'admin_layout_disabled',layout=i,version=v)
    else:bl.event(c,container,i,v,'admin_deactivate')
    record(c,actor,container,'admin_layout_disabled');return {'ok':True}
