"""Organization-scoped layout collaboration. No access to member accounting data."""
import json, uuid, time
from fastapi import HTTPException
import bank_layouts as bl

ROLES=('owner','admin','supervisor','collaborator','viewer')
CONTRIBUTE=ROLES[:-1]
MANAGE=ROLES[:2]
PUBLISH=ROLES[:3]
def fail(message='Acesso organizacional não autorizado.',status=403):
    raise HTTPException(status,message)
def require(ok,message,status=400):
    if not ok:fail(message,status)
def migrate(c):
    c.executescript('''
    CREATE TABLE IF NOT EXISTS ei_organizations(id TEXT PRIMARY KEY,name TEXT NOT NULL,created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS ei_org_members(org TEXT NOT NULL REFERENCES ei_organizations(id),username TEXT NOT NULL REFERENCES users(username),role TEXT NOT NULL CHECK(role IN ('owner','admin','supervisor','collaborator','viewer')),publish_own INTEGER NOT NULL DEFAULT 0 CHECK(publish_own IN(0,1)),joined_at TEXT NOT NULL,PRIMARY KEY(org,username));
    CREATE UNIQUE INDEX IF NOT EXISTS ei_org_single_owner ON ei_org_members(org) WHERE role='owner';
    CREATE TABLE IF NOT EXISTS ei_org_context(username TEXT PRIMARY KEY REFERENCES users(username),org TEXT NOT NULL,FOREIGN KEY(org,username) REFERENCES ei_org_members(org,username) ON DELETE CASCADE);
    CREATE TABLE IF NOT EXISTS ei_org_invites(id TEXT PRIMARY KEY,org TEXT NOT NULL REFERENCES ei_organizations(id),target TEXT NOT NULL,role TEXT NOT NULL CHECK(role IN ('admin','supervisor','collaborator','viewer')),publish_own INTEGER NOT NULL CHECK(publish_own IN(0,1)),actor TEXT NOT NULL REFERENCES users(username),expires INTEGER NOT NULL,created_at TEXT NOT NULL,UNIQUE(org,target));
    CREATE TABLE IF NOT EXISTS ei_org_layout_families(org TEXT NOT NULL REFERENCES ei_organizations(id),layout_id TEXT NOT NULL,owner TEXT NOT NULL REFERENCES users(username),PRIMARY KEY(org,layout_id));
    CREATE TABLE IF NOT EXISTS ei_org_layouts(org TEXT NOT NULL,layout_id TEXT NOT NULL,version INTEGER NOT NULL,spec TEXT NOT NULL,sha256 TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 0 CHECK(active IN(0,1)),author TEXT NOT NULL REFERENCES users(username),created_at TEXT NOT NULL,PRIMARY KEY(org,layout_id,version),FOREIGN KEY(org,layout_id) REFERENCES ei_org_layout_families(org,layout_id));
    CREATE UNIQUE INDEX IF NOT EXISTS ei_org_layout_active ON ei_org_layouts(org,layout_id) WHERE active=1;
    CREATE TABLE IF NOT EXISTS ei_org_layout_tests(id TEXT PRIMARY KEY,org TEXT NOT NULL,layout_id TEXT NOT NULL,version INTEGER NOT NULL,actor TEXT NOT NULL REFERENCES users(username),spec_sha256 TEXT NOT NULL,passed INTEGER NOT NULL,summary TEXT NOT NULL,created_at TEXT NOT NULL,FOREIGN KEY(org,layout_id,version) REFERENCES ei_org_layouts(org,layout_id,version));
    CREATE TABLE IF NOT EXISTS ei_org_events(id TEXT PRIMARY KEY,org TEXT NOT NULL REFERENCES ei_organizations(id),actor TEXT NOT NULL REFERENCES users(username),action TEXT NOT NULL,detail TEXT NOT NULL,created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS ei_org_events_scope ON ei_org_events(org,created_at);
    ''')
def event(c,o,u,action,**detail):
    c.execute('INSERT INTO ei_org_events VALUES(?,?,?,?,?,?)',(uuid.uuid4().hex,o,u,action,bl.canon(detail),bl.now()))
def member(c,u,o,roles=ROLES):
    r=c.execute('SELECT m.* FROM ei_org_members m JOIN users u ON u.username=m.username WHERE m.org=? AND m.username=? AND u.active=1',(o,u)).fetchone()
    if not r or r['role'] not in roles:fail()
    return r
def active_org(c,u):
    r=c.execute('SELECT x.org FROM ei_org_context x JOIN ei_org_members m ON m.org=x.org AND m.username=x.username JOIN users u ON u.username=x.username WHERE x.username=? AND u.active=1',(u,)).fetchone()
    return r[0] if r else None
def listing(c,u):
    rows=c.execute('SELECT o.id,o.name,m.role,m.publish_own FROM ei_org_members m JOIN ei_organizations o ON o.id=m.org WHERE m.username=? ORDER BY o.name,o.id',(u,))
    return {'active':active_org(c,u),'organizations':[dict(r) for r in rows], 'invitations':[dict(r) for r in c.execute('SELECT i.id,o.name,i.role,i.expires FROM ei_org_invites i JOIN ei_organizations o ON o.id=i.org WHERE i.target=? AND i.expires>? ORDER BY i.created_at',(u,int(time.time())))]}
def create(c,u,name):
    name=bl.clean(name,100);c.execute('BEGIN IMMEDIATE');require(c.execute('SELECT 1 FROM users WHERE username=? AND active=1',(u,)).fetchone(),'Conta inativa.',403);require(c.execute('SELECT count(*) FROM ei_org_members WHERE username=?',(u,)).fetchone()[0]<30,'Limite de 30 organizações por usuário.')
    o=uuid.uuid4().hex;c.execute('INSERT INTO ei_organizations VALUES(?,?,?)',(o,name,bl.now()));c.execute('INSERT INTO ei_org_members VALUES(?,?,?,?,?)',(o,u,'owner',0,bl.now()));event(c,o,u,'organization_created');return {'id':o}
def select(c,u,o):
    c.execute('BEGIN IMMEDIATE')
    if o is None:c.execute('DELETE FROM ei_org_context WHERE username=?',(u,))
    else:
        require(isinstance(o,str),'Organização inválida.');member(c,u,o);c.execute('INSERT INTO ei_org_context VALUES(?,?) ON CONFLICT(username) DO UPDATE SET org=excluded.org',(u,o))
    return {'active':o}
def assignable(manager,role,own):
    require(isinstance(role,str) and role in ROLES[1:] and type(own) is bool,'Cargo ou permissão inválidos.')
    if role=='admin' and manager['role']!='owner':fail('Somente o proprietário pode atribuir cargo de administrador.')
    require(not own or role=='collaborator','Publicação própria é uma permissão de colaborador.')
def detail(c,u,o):
    m=member(c,u,o);members=[dict(r) for r in c.execute('SELECT m.username,m.role,m.publish_own,u.active FROM ei_org_members m JOIN users u ON u.username=m.username WHERE m.org=? ORDER BY m.username',(o,))]
    out={'membership':dict(m),'members':members,'name':c.execute('SELECT name FROM ei_organizations WHERE id=?',(o,)).fetchone()[0]}
    if m['role'] in MANAGE:
        out['invitations']=[dict(r) for r in c.execute('SELECT id,target,role,publish_own,expires FROM ei_org_invites WHERE org=? AND expires>? ORDER BY created_at',(o,int(time.time())))]
        out['events']=[{**dict(r),'detail':json.loads(r['detail'])} for r in c.execute('SELECT actor,action,detail,created_at FROM ei_org_events WHERE org=? ORDER BY created_at DESC LIMIT 200',(o,))]
    return out
def rename(c,u,o,name):
    name=bl.clean(name,100);c.execute('BEGIN IMMEDIATE');member(c,u,o,MANAGE);c.execute('UPDATE ei_organizations SET name=? WHERE id=?',(name,o));event(c,o,u,'organization_renamed',name=name)
def invite(c,u,o,target,role,own=False):
    from auth_store import username
    target=username(target);c.execute('BEGIN IMMEDIATE');m=member(c,u,o,MANAGE);assignable(m,role,own)
    c.execute('DELETE FROM ei_org_invites WHERE org=? AND expires<=?',(o,int(time.time())))
    require(not c.execute('SELECT 1 FROM ei_org_members WHERE org=? AND username=?',(o,target)).fetchone(),'Usuário já é membro.')
    previous=c.execute('SELECT role FROM ei_org_invites WHERE org=? AND target=?',(o,target)).fetchone()
    if previous and previous['role']=='admin' and m['role']!='owner':fail()
    require(c.execute('SELECT count(*) FROM ei_org_invites WHERE org=? AND expires>?',(o,int(time.time()))).fetchone()[0]<200,'Limite de convites pendentes.')
    c.execute('DELETE FROM ei_org_invites WHERE org=? AND target=?',(o,target));i=uuid.uuid4().hex;c.execute('INSERT INTO ei_org_invites VALUES(?,?,?,?,?,?,?,?)',(i,o,target,role,int(own),u,int(time.time())+7*86400,bl.now()));event(c,o,u,'invited',target=target,role=role,publish_own=own);return {'id':i}
def respond(c,u,i,accept):
    require(type(accept) is bool,'Decisão inválida.');c.execute('BEGIN IMMEDIATE');r=c.execute('SELECT * FROM ei_org_invites WHERE id=? AND target=? AND expires>?',(i,u,int(time.time()))).fetchone()
    if not r:fail('Convite não encontrado ou expirado.',404)
    if accept:
        require(c.execute('SELECT 1 FROM users WHERE username=? AND active=1',(u,)).fetchone(),'Conta inativa.',403)
        require(c.execute('SELECT count(*) FROM ei_org_members WHERE username=?',(u,)).fetchone()[0]<30,'Limite de organizações.')
        manager=member(c,r['actor'],r['org'],MANAGE);assignable(manager,r['role'],bool(r['publish_own']))
        require(c.execute('SELECT count(*) FROM ei_org_members WHERE org=?',(r['org'],)).fetchone()[0]<500,'Limite de 500 membros.')
        c.execute('INSERT INTO ei_org_members VALUES(?,?,?,?,?)',(r['org'],u,r['role'],r['publish_own'],bl.now()))
    c.execute('DELETE FROM ei_org_invites WHERE id=?',(i,));event(c,r['org'],u,'invite_accepted' if accept else 'invite_declined')
def cancel_invite(c,u,o,i):
    c.execute('BEGIN IMMEDIATE');m=member(c,u,o,MANAGE);r=c.execute('SELECT role FROM ei_org_invites WHERE org=? AND id=?',(o,i)).fetchone()
    if not r or r['role']=='admin' and m['role']!='owner':fail()
    c.execute('DELETE FROM ei_org_invites WHERE org=? AND id=?',(o,i));event(c,o,u,'invite_cancelled',invite=i)
def change_member(c,u,o,target,role,own=False,remove=False):
    c.execute('BEGIN IMMEDIATE');m=member(c,u,o,MANAGE);t=member(c,target,o) if not remove else c.execute('SELECT * FROM ei_org_members WHERE org=? AND username=?',(o,target)).fetchone()
    if not t or t['role']=='owner' or (t['role']=='admin' and m['role']!='owner') or target==u:fail()
    if remove:
        c.execute('DELETE FROM ei_org_invites WHERE org=? AND actor=?',(o,target));c.execute('DELETE FROM ei_org_members WHERE org=? AND username=?',(o,target));event(c,o,u,'member_removed',target=target)
    else:
        assignable(m,role,own);c.execute('UPDATE ei_org_members SET role=?,publish_own=? WHERE org=? AND username=?',(role,int(own),o,target));event(c,o,u,'member_role',target=target,role=role,publish_own=own)
def transfer_org(c,u,o,target):
    require(isinstance(target,str),'Usuário inválido.');c.execute('BEGIN IMMEDIATE');member(c,u,o,('owner',));member(c,target,o);require(target!=u,'Escolha outro membro.')
    c.execute("UPDATE ei_org_members SET role='admin',publish_own=0 WHERE org=? AND username=?",(o,u));c.execute("UPDATE ei_org_members SET role='owner',publish_own=0 WHERE org=? AND username=?",(o,target));event(c,o,u,'ownership_transferred',target=target)
def get(c,u,o,i,v,roles=ROLES):
    member(c,u,o,roles);r=c.execute('SELECT l.*,f.owner FROM ei_org_layouts l JOIN ei_org_layout_families f USING(org,layout_id) WHERE l.org=? AND l.layout_id=? AND l.version=?',(o,i,v)).fetchone()
    if not r:fail('Layout não encontrado.',404)
    return r
def can_publish(m,r):return m['role'] in PUBLISH or (m['role']=='collaborator' and m['publish_own'] and m['username']==r['author'] and m['username']==r['owner'])
def can_deactivate(m,r):return m['role'] in PUBLISH # own publication does not grant withdrawal of shared rules
def save(c,u,o,raw):
    d=bl.validate(raw);s=bl.canon(d);i=d['id'];v=d['version'];c.execute('BEGIN IMMEDIATE');member(c,u,o,CONTRIBUTE)
    require(c.execute('SELECT count(*) FROM ei_org_layouts WHERE org=?',(o,)).fetchone()[0]<1000,'Limite de 1.000 versões por organização.')
    require(not c.execute('SELECT 1 FROM ei_org_layouts WHERE org=? AND layout_id=? AND version=?',(o,i,v)).fetchone(),'Versão já existente; crie nova versão.')
    c.execute('INSERT OR IGNORE INTO ei_org_layout_families VALUES(?,?,?)',(o,i,u));c.execute('INSERT INTO ei_org_layouts VALUES(?,?,?,?,?,0,?,?)',(o,i,v,s,bl.digest(s),u,bl.now()));event(c,o,u,'layout_import',layout=i,version=v);return {'id':i,'version':v}
def share(c,u,o,i,v):
    # Personal version stays private and unchanged; no PDF/test history copied.
    raw=bl.get(c,u,i,v)['spec'];return save(c,u,o,raw)
def list_layouts(c,u,o):
    m=member(c,u,o)
    return [dict(id=r['layout_id'],version=r['version'],bank=json.loads(r['spec'])['bank'],active=bool(r['active']),sha256=r['sha256'],author=r['author'],owner=r['owner'],created_at=r['created_at'],can_publish=bool(can_publish(m,r)),can_deactivate=can_deactivate(m,r),can_edit=m['role'] in CONTRIBUTE) for r in c.execute('SELECT l.*,f.owner FROM ei_org_layouts l JOIN ei_org_layout_families f USING(org,layout_id) WHERE l.org=? ORDER BY layout_id,version DESC',(o,))]
def active_specs(c,u):
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='ei_org_context' AND type='table'").fetchone():return []
    # One statement keeps membership, active context and active versions in a single SQLite read snapshot.
    return [bl.validate(r[0]) for r in c.execute('SELECT l.spec FROM ei_org_context x JOIN ei_org_members m ON m.org=x.org AND m.username=x.username JOIN users u ON u.username=x.username JOIN ei_org_layouts l ON l.org=x.org WHERE x.username=? AND u.active=1 AND l.active=1 ORDER BY l.layout_id',(u,))]
def test_record(c,u,o,i,v,parsed):
    c.execute('BEGIN IMMEDIATE');r=get(c,u,o,i,v,CONTRIBUTE);passed,summary,response=bl.test_result(parsed);t=uuid.uuid4().hex
    # No PDF fingerprint or financial content stored in organizational history.
    stored={k:summary[k] for k in ('transactions','pages','issues','ocr')}
    c.execute('INSERT INTO ei_org_layout_tests VALUES(?,?,?,?,?,?,?,?,?)',(t,o,i,v,u,r['sha256'],int(passed),bl.canon(stored),bl.now()));event(c,o,u,'layout_test',layout=i,version=v,test=t,passed=passed)
    return {'test_id':t,**response}
def activate(c,u,o,i,v,test,confirmed):
    require(confirmed is True and isinstance(test,str),'Confirme a revisão integral e informe o teste.');c.execute('BEGIN IMMEDIATE');r=get(c,u,o,i,v);m=member(c,u,o)
    if not can_publish(m,r):fail()
    require(c.execute('SELECT 1 FROM ei_org_layout_tests WHERE id=? AND org=? AND layout_id=? AND version=? AND actor=? AND spec_sha256=? AND passed=1',(test,o,i,v,u,r['sha256'])).fetchone(),'Teste aprovado do próprio homologador é obrigatório.')
    # V1 stores identification markers at the root; V2 nests them under
    # identification.markers. Keep one accessor so mixed-version profiles
    # can be compared without KeyError during organization activation.
    current_spec=bl.validate(r['spec'])
    markers={bl.norm(x) for x in bl.identification_markers(current_spec)}
    for other in c.execute('SELECT spec FROM ei_org_layouts WHERE org=? AND active=1 AND layout_id<>?',(o,i)):
        other_spec=bl.validate(other['spec'])
        other_markers={bl.norm(x) for x in bl.identification_markers(other_spec)}
        require(markers!=other_markers,'Outro layout ativo usa os mesmos marcadores; desative-o antes de publicar.')
    c.execute('UPDATE ei_org_layouts SET active=0 WHERE org=? AND layout_id=?',(o,i));c.execute('UPDATE ei_org_layouts SET active=1 WHERE org=? AND layout_id=? AND version=?',(o,i,v));event(c,o,u,'layout_activate',layout=i,version=v,test=test)
def deactivate(c,u,o,i,v):
    c.execute('BEGIN IMMEDIATE');r=get(c,u,o,i,v);m=member(c,u,o)
    if not can_deactivate(m,r):fail()
    c.execute('UPDATE ei_org_layouts SET active=0 WHERE org=? AND layout_id=? AND version=?',(o,i,v));event(c,o,u,'layout_deactivate',layout=i,version=v)
def transfer_layout(c,u,o,i,v,target):
    require(isinstance(target,str),'Usuário inválido.');c.execute('BEGIN IMMEDIATE');get(c,u,o,i,v,MANAGE);member(c,target,o,CONTRIBUTE);c.execute('UPDATE ei_org_layout_families SET owner=? WHERE org=? AND layout_id=?',(target,o,i));event(c,o,u,'layout_owner_changed',layout=i,target=target)
def history(c,u,o,i,v):
    get(c,u,o,i,v);return {'tests':[dict(id=r['id'],passed=bool(r['passed']),created_at=r['created_at'],summary=json.loads(r['summary']),actor=r['actor']) for r in c.execute('SELECT * FROM ei_org_layout_tests WHERE org=? AND layout_id=? AND version=? ORDER BY created_at DESC LIMIT 100',(o,i,v))],'events':[dict(action=r['action'],actor=r['actor'],created_at=r['created_at'],test_id=json.loads(r['detail']).get('test')) for r in c.execute("SELECT * FROM ei_org_events WHERE org=? AND json_extract(detail,'$.layout')=? AND (json_extract(detail,'$.version')=? OR action='layout_owner_changed') ORDER BY created_at DESC LIMIT 100",(o,i,v))]}
