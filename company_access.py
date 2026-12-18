"""Explicit company ownership boundary. Organization membership never impersonates an author."""
from contextvars import ContextVar
from fastapi import HTTPException
import re,hashlib,json

operation = ContextVar('company_operation', default='read')
MANAGERS = ('owner','admin')
APPROVERS = ('owner','admin','supervisor')

def migrate(c):
    c.executescript('''
    CREATE TABLE IF NOT EXISTS ei_company_org(company TEXT PRIMARY KEY REFERENCES companies(id), org TEXT NOT NULL REFERENCES ei_organizations(id), restricted INTEGER NOT NULL DEFAULT 0 CHECK(restricted IN (0,1)));
    CREATE INDEX IF NOT EXISTS ei_companies_owner_active ON companies(owner,active);
    CREATE INDEX IF NOT EXISTS ei_company_org_scope ON ei_company_org(org,company);
    CREATE TABLE IF NOT EXISTS ei_company_members(company TEXT NOT NULL REFERENCES ei_company_org(company) ON DELETE CASCADE, username TEXT NOT NULL REFERENCES users(username), PRIMARY KEY(company,username));
    CREATE TABLE IF NOT EXISTS ei_company_approvers(company TEXT NOT NULL REFERENCES ei_company_org(company) ON DELETE CASCADE, username TEXT NOT NULL REFERENCES users(username), PRIMARY KEY(company,username));
    CREATE TRIGGER IF NOT EXISTS ei_company_remove_member AFTER DELETE ON ei_org_members BEGIN
      DELETE FROM ei_company_members WHERE username=OLD.username AND company IN (SELECT company FROM ei_company_org WHERE org=OLD.org);
      DELETE FROM ei_company_approvers WHERE username=OLD.username AND company IN (SELECT company FROM ei_company_org WHERE org=OLD.org);
    END;
    CREATE TRIGGER IF NOT EXISTS ei_company_remove_approval AFTER UPDATE OF role ON ei_org_members WHEN NEW.role!=OLD.role BEGIN
      DELETE FROM ei_company_approvers WHERE username=OLD.username AND company IN (SELECT company FROM ei_company_org WHERE org=OLD.org);
    END;
    ''')

def table_exists(c):
    return bool(c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ei_company_org'").fetchone())

def binding(c,company):
    if not table_exists(c): return None
    return c.execute('SELECT * FROM ei_company_org WHERE company=?',(company,)).fetchone()

def role(c,u,company):
    co=c.execute('SELECT owner FROM companies WHERE id=? AND active=1',(company,)).fetchone()
    if not co: return None
    b=binding(c,company)
    if not b: return 'personal' if co[0]==u else None
    m=c.execute('''SELECT m.role FROM ei_org_members m JOIN ei_org_context x ON x.org=m.org AND x.username=m.username JOIN users u ON u.username=m.username AND u.active=1 WHERE m.org=? AND m.username=?''',(b['org'],u)).fetchone()
    if not m: return None
    if b['restricted'] and m[0] not in MANAGERS and not c.execute('SELECT 1 FROM ei_company_members WHERE company=? AND username=?',(company,u)).fetchone(): return None
    return m[0]

def allowed(c,u,company,*authors,mode=None):
    r=role(c,u,company); mode=mode or operation.get()
    if r is None: return False
    if r=='personal': return all(a==u for a in authors)
    if mode=='manage': return r in MANAGERS
    if mode=='approve': return r in APPROVERS or (r=='collaborator' and bool(c.execute('SELECT 1 FROM ei_company_approvers WHERE company=? AND username=?',(company,u)).fetchone()))
    if mode=='write': return r!='viewer'
    return True

def require(c,u,company,*authors,mode=None):
    if not allowed(c,u,company,*authors,mode=mode): raise HTTPException(404,'Empresa ou registro não encontrado, ou operação sem permissão.')

def shared(c,company): return binding(c,company) is not None

def revision(row):
    return hashlib.sha256(json.dumps([row[k] for k in ('id','legal','trade','cnpj','internal','active')],ensure_ascii=False).encode()).hexdigest()

def list_visible(c,u):
    # Scope in SQL before reading data; organization first, then personal.
    rows=c.execute("""SELECT e.*, b.org organization_id, COALESCE(m.role,'personal') access_role,
        COALESCE(b.restricted,0) restricted,
        CASE WHEN b.org IS NULL OR m.role IN ('owner','admin','supervisor') OR (m.role='collaborator' AND a.username IS NOT NULL) THEN 1 ELSE 0 END can_approve
        FROM companies e LEFT JOIN ei_company_org b ON b.company=e.id
        LEFT JOIN ei_org_context x ON x.org=b.org AND x.username=?
        LEFT JOIN ei_org_members m ON m.org=x.org AND m.username=x.username
        LEFT JOIN users u ON u.username=m.username AND u.active=1
        LEFT JOIN ei_company_members p ON p.company=e.id AND p.username=x.username
        LEFT JOIN ei_company_approvers a ON a.company=e.id AND a.username=x.username
        WHERE e.active=1 AND ((b.org IS NULL AND e.owner=?) OR (u.username IS NOT NULL AND (b.restricted=0 OR m.role IN ('owner','admin') OR p.username IS NOT NULL)))
        ORDER BY b.org IS NULL,e.legal,e.id""",(u,u))
    return [{**dict(row),'restricted':bool(row['restricted']),'can_approve':bool(row['can_approve']),'revision':revision(row)} for row in rows]

def normalized_cnpj(v): return re.sub(r'[^A-Z0-9]','',str(v or '').upper())
def duplicate(c,o,cnpj,exclude=None):
    n=normalized_cnpj(cnpj)
    if not n:return
    for r in c.execute('SELECT e.id,e.cnpj FROM companies e JOIN ei_company_org b ON b.company=e.id WHERE b.org=?',(o,)):
        if r['id']!=exclude and normalized_cnpj(r['cnpj'])==n:raise HTTPException(409,'CNPJ já cadastrado nesta organização (inclusive empresas arquivadas).')

def active_membership(c,u):
    return c.execute('''SELECT m.org,m.role FROM ei_org_members m JOIN ei_org_context x ON x.org=m.org AND x.username=m.username JOIN users u ON u.username=m.username AND u.active=1 WHERE m.username=?''',(u,)).fetchone()

def attach(c,u,company,expected_org):
    from organizations import event
    c.execute('BEGIN IMMEDIATE')
    co=c.execute('SELECT * FROM companies WHERE id=? AND active=1 AND owner=?',(company,u)).fetchone()
    m=active_membership(c,u)
    if not co or not m or m['org']!=expected_org or m['role']=='viewer' or binding(c,company):raise HTTPException(403,'Somente o proprietário pessoal pode compartilhar uma empresa com sua organização ativa.')
    # Do not change scope while an extraction or external AI request is running.
    if c.execute("SELECT 1 FROM ei_statement_documents WHERE company_id=? AND status='processing'",(company,)).fetchone() or c.execute("SELECT 1 FROM ei_ai_recovery_requests r JOIN ei_statement_documents d ON d.id=r.document_id WHERE d.company_id=? AND r.status IN ('submitted','response_received','validating')",(company,)).fetchone():raise HTTPException(409,'Aguarde os processamentos em andamento.')
    duplicate(c,m['org'],co['cnpj'],company)
    c.execute('INSERT INTO ei_company_org(company,org) VALUES(?,?)',(company,m['org']))
    event(c,m['org'],u,'company_shared',company_id=company)
    return {'organization_id':m['org']}

def policy(c,u,company):
    require(c,u,company,mode='manage'); b=binding(c,company)
    if not b:raise HTTPException(400,'Empresa pessoal.')
    members=[dict(r) for r in c.execute('SELECT m.username,m.role FROM ei_org_members m JOIN users u ON u.username=m.username AND u.active=1 WHERE m.org=? ORDER BY m.username',(b['org'],))]
    data={'restricted':bool(b['restricted']),'members':members,'allowed':[r[0] for r in c.execute('SELECT username FROM ei_company_members WHERE company=? ORDER BY username',(company,))], 'approvers':[r[0] for r in c.execute('SELECT username FROM ei_company_approvers WHERE company=? ORDER BY username',(company,))]}
    data['token']=hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()
    return data

def change_policy(c,u,company,body):
    from organizations import event
    c.execute('BEGIN IMMEDIATE'); p=policy(c,u,company); b=binding(c,company)
    if body.get('token')!=p['token']:raise HTTPException(409,'As permissões mudaram. Reabra a configuração.')
    restricted=body.get('restricted'); users=body.get('allowed');approvers=body.get('approvers',[])
    if type(restricted) is not bool or not isinstance(users,list) or len(users)>500 or any(not isinstance(v,str) for v in users) or not set(users)<={r['username'] for r in p['members']}:raise HTTPException(400,'Permissões inválidas.')
    if not isinstance(approvers,list) or len(approvers)>500 or any(not isinstance(v,str) for v in approvers) or not set(approvers)<={r['username'] for r in p['members'] if r['role']=='collaborator'} or (restricted and not set(approvers)<=set(users)):raise HTTPException(400,'Permissões de aprovação inválidas.')
    c.execute('UPDATE ei_company_org SET restricted=? WHERE company=?',(int(restricted),company));c.execute('DELETE FROM ei_company_members WHERE company=?',(company,))
    c.executemany('INSERT INTO ei_company_members VALUES(?,?)',[(company,v) for v in sorted(set(users))] if restricted else [])
    c.execute('DELETE FROM ei_company_approvers WHERE company=?',(company,));c.executemany('INSERT INTO ei_company_approvers VALUES(?,?)',[(company,v) for v in sorted(set(approvers))])
    event(c,b['org'],u,'company_access_changed',company_id=company,restricted=restricted,allowed=sorted(set(users)) if restricted else [],approvers=sorted(set(approvers)))
    return policy(c,u,company)
