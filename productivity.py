"""R4: additive guided work, scoped assignments and local usage indicators."""
from datetime import date, datetime, timezone, timedelta
import uuid
from fastapi import HTTPException
import company_access as ca
from workspace import overview, competence_bounds
from engine import Invalid

STAGES = {'documents':'Receber e importar extratos','reconciliation':'Conferir saldos e conciliação',
          'review':'Revisar e aprovar lançamentos','exports':'Conferir e exportar lote','closing':'Conferir fechamento mensal'}
MODULES = ('productivity','companies','documents','reconciliation','review','exports','closing','chart')
MANAGERS = ('personal','owner','admin','supervisor')
STATUSES = ('pending','in_progress','done')


def migrate(c):
    c.executescript('''BEGIN IMMEDIATE;
    CREATE TABLE IF NOT EXISTS ei_productivity_preferences(
      username TEXT PRIMARY KEY REFERENCES users(username), mode TEXT NOT NULL CHECK(mode IN ('simple','expert')),
      usage_opt_in INTEGER NOT NULL CHECK(usage_opt_in IN (0,1)));
    CREATE TABLE IF NOT EXISTS ei_productivity_tasks(
      id TEXT PRIMARY KEY, company TEXT NOT NULL REFERENCES companies(id), scope TEXT NOT NULL,
      competence TEXT NOT NULL, stage TEXT NOT NULL CHECK(stage IN ('documents','reconciliation','review','exports','closing')),
      assignee TEXT NOT NULL REFERENCES users(username), due_date TEXT NOT NULL,
      status TEXT NOT NULL CHECK(status IN ('pending','in_progress','done')),
      revision INTEGER NOT NULL DEFAULT 1 CHECK(revision>=1), created_by TEXT NOT NULL REFERENCES users(username),
      updated_by TEXT NOT NULL REFERENCES users(username), created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
      UNIQUE(company,scope,competence,stage));
    CREATE INDEX IF NOT EXISTS ei_productivity_tasks_scope ON ei_productivity_tasks(company,scope,competence);
    CREATE TABLE IF NOT EXISTS ei_productivity_usage(
      company TEXT NOT NULL REFERENCES companies(id), scope TEXT NOT NULL, actor TEXT NOT NULL REFERENCES users(username),
      day TEXT NOT NULL, module TEXT NOT NULL CHECK(module IN ('productivity','companies','documents','reconciliation','review','exports','closing','chart')),
      PRIMARY KEY(company,scope,actor,day,module));
    CREATE INDEX IF NOT EXISTS ei_productivity_usage_scope ON ei_productivity_usage(company,scope,day);
    INSERT OR IGNORE INTO schema_migrations VALUES(20,datetime('now'));
    COMMIT;''')


def fail(code, msg): raise HTTPException(code,msg)
def stamp(): return datetime.now(timezone.utc).isoformat()
def today(): return datetime.now(timezone.utc).date().isoformat()


def month_bounds(month):
    try: return competence_bounds(month)
    except (Invalid, ValueError, TypeError): fail(400,'Competência inválida. Use AAAA-MM.')


def scope(c,u,company):
    role=ca.role(c,u,company)
    if role is None: fail(404,'Empresa não encontrada no contexto atual.')
    binding=ca.binding(c,company)
    return role, ('org:'+binding['org'] if binding else 'personal:'+u)


def eligible(c,u,company,role,sc):
    if role=='personal': return [u]
    if role not in MANAGERS: return []
    b=ca.binding(c,company)
    return [r[0] for r in c.execute('''SELECT m.username FROM ei_org_members m JOIN users a ON a.username=m.username AND a.active=1
       WHERE m.org=? AND m.role!='viewer' AND (?=0 OR m.role IN ('owner','admin') OR EXISTS
       (SELECT 1 FROM ei_company_members p WHERE p.company=? AND p.username=m.username)) ORDER BY m.username''',
       (b['org'],b['restricted'],company))]


def preferences(c,u):
    r=c.execute('SELECT mode,usage_opt_in FROM ei_productivity_preferences WHERE username=?',(u,)).fetchone()
    return {'mode':r['mode'] if r else 'simple','usage_opt_in':bool(r['usage_opt_in']) if r else False}


def set_preferences(c,u,mode,usage_opt_in):
    c.execute('INSERT INTO ei_productivity_preferences VALUES(?,?,?) ON CONFLICT(username) DO UPDATE SET mode=excluded.mode,usage_opt_in=excluded.usage_opt_in',(u,mode,int(usage_opt_in)))
    return preferences(c,u)


def get_tasks(c,u,company,sc,role,month):
    if role=='viewer': return []
    rows=c.execute('''SELECT id,stage,assignee,due_date,status,revision,updated_at FROM ei_productivity_tasks
        WHERE company=? AND scope=? AND competence=? AND (? OR assignee=?) ORDER BY due_date,stage''',
        (company,sc,month,int(role in MANAGERS),u))
    return [{**dict(r),'overdue':r['status']!='done' and r['due_date']<today()} for r in rows]


def save_task(c,u,company,month,body,audit):
    month_bounds(month)
    c.execute('BEGIN IMMEDIATE')
    role,sc=scope(c,u,company)
    if role not in MANAGERS: fail(403,'Somente responsáveis pela gestão podem distribuir atividades.')
    if body.assignee not in eligible(c,u,company,role,sc): fail(400,'Funcionário sem acesso de trabalho a esta empresa.')
    try:
        if date.fromisoformat(body.due_date).isoformat()!=body.due_date: raise ValueError()
    except ValueError: fail(400,'Prazo inválido.')
    old=c.execute('SELECT * FROM ei_productivity_tasks WHERE company=? AND scope=? AND competence=? AND stage=?',(company,sc,month,body.stage)).fetchone()
    t=stamp()
    if old:
        if body.revision!=old['revision']: fail(409,'Atividade alterada. Atualize o painel.')
        if old['status']=='done': fail(409,'Reabra a atividade antes de alterar a distribuição.')
        i=old['id']; c.execute('UPDATE ei_productivity_tasks SET assignee=?,due_date=?,revision=revision+1,updated_by=?,updated_at=? WHERE id=?',(body.assignee,body.due_date,u,t,i))
    else:
        if body.revision is not None: fail(409,'Atividade alterada. Atualize o painel.')
        i=uuid.uuid4().hex
        c.execute('INSERT INTO ei_productivity_tasks(id,company,scope,competence,stage,assignee,due_date,status,created_by,updated_by,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(i,company,sc,month,body.stage,body.assignee,body.due_date,'pending',u,u,t,t))
    audit(c,u,company,None,'productivity_assignment',{'task':i,'stage':body.stage,'competence':month,'assignee':body.assignee,'due_date':body.due_date})
    return {'id':i}


def change_status(c,u,company,task_id,body,audit):
    c.execute('BEGIN IMMEDIATE')
    role,sc=scope(c,u,company)
    row=c.execute('SELECT * FROM ei_productivity_tasks WHERE id=? AND company=? AND scope=?',(task_id,company,sc)).fetchone()
    if not row or role=='viewer' or (role not in MANAGERS and row['assignee']!=u): fail(404,'Atividade não encontrada ou sem permissão.')
    if row['revision']!=body.revision: fail(409,'Atividade alterada. Atualize o painel.')
    if row['status']!=body.status:
        c.execute('UPDATE ei_productivity_tasks SET status=?,revision=revision+1,updated_by=?,updated_at=? WHERE id=?',(body.status,u,stamp(),task_id))
        audit(c,u,company,None,'productivity_status',{'task':task_id,'previous':row['status'],'status':body.status})
    return {'ok':True}


def dashboard(c,u,company,month):
    start,end=month_bounds(month); role,sc=scope(c,u,company)
    data=overview(c,u,company,competence=month,page_size=1)
    totals=data['totals']
    banks=c.execute('SELECT count(*) FROM banks WHERE company=? AND active=1',(company,)).fetchone()[0]
    chart=bool(c.execute('SELECT 1 FROM ei_chart_versions WHERE company_id=? AND active=1',(company,)).fetchone())
    uncertain=data['scope']['uncertain_documents']
    # Export counts are evidence of batch confirmation only, not proof of complete export.
    exp=dict(c.execute('''SELECT count(CASE WHEN status='generated' THEN 1 END) generated,
        count(CASE WHEN status='confirmed' THEN 1 END) confirmed FROM ei_export_batches
        WHERE company_id=? AND (? OR actor=?) AND start_date>=? AND end_date<=?''',
        (company,int(ca.shared(c,company)),u,start,end)).fetchone())
    tasks=get_tasks(c,u,company,sc,role,month)
    return {'company':company,'competence':month,'role':role,'can_assign':role in MANAGERS,
        'assignees':eligible(c,u,company,role,sc),'stages':STAGES,'tasks':tasks,
        'task_scope':'all' if role in MANAGERS else 'mine',
        'setup':{'company':True,'active_banks':banks,'active_chart':chart},
        'closing':{**totals,'uncertain_documents':uncertain,'exports':exp},
        'basis':'document_period','formal_close':False}


def track(c,u,company,module):
    c.execute('BEGIN IMMEDIATE'); _,sc=scope(c,u,company)
    if not preferences(c,u)['usage_opt_in']: return {'recorded':False}
    c.execute('INSERT OR IGNORE INTO ei_productivity_usage VALUES(?,?,?,?,?)',(company,sc,u,today(),module))
    return {'recorded':True}


def metrics(c,u,company,month):
    start,end=month_bounds(month); role,sc=scope(c,u,company)
    if role not in ('personal','owner','admin'): fail(403,'Indicadores de utilização exclusivos da gestão.')
    prior_end=(date.fromisoformat(start)-timedelta(days=1)).isoformat() if start!='0001-01-01' else None
    prior_start=prior_end[:7]+'-01' if prior_end else None
    args=(company,sc,start,end)
    current=c.execute('SELECT count(DISTINCT actor) FROM ei_productivity_usage WHERE company=? AND scope=? AND day BETWEEN ? AND ?',args).fetchone()[0]
    previous=0; returning=0
    if prior_start:
        previous=c.execute('SELECT count(DISTINCT actor) FROM ei_productivity_usage WHERE company=? AND scope=? AND day BETWEEN ? AND ?',(company,sc,prior_start,prior_end)).fetchone()[0]
        returning=c.execute('''SELECT count(*) FROM (SELECT DISTINCT actor FROM ei_productivity_usage WHERE company=? AND scope=? AND day BETWEEN ? AND ? INTERSECT SELECT DISTINCT actor FROM ei_productivity_usage WHERE company=? AND scope=? AND day BETWEEN ? AND ?)''',args+(company,sc,prior_start,prior_end)).fetchone()[0]
    first_use=c.execute('''SELECT count(*) FROM (SELECT actor,min(day) first_day FROM ei_productivity_usage WHERE company=? AND scope=? GROUP BY actor HAVING first_day BETWEEN ? AND ?)''',args).fetchone()[0]
    modules=[dict(r) for r in c.execute('SELECT module,count(*) actor_days FROM ei_productivity_usage WHERE company=? AND scope=? AND day BETWEEN ? AND ? GROUP BY module ORDER BY module',args)]
    return {'active_users':current,'prior_active_users':previous,'returning_users':returning,'first_use_users':first_use,'modules':modules,'scope':'company','basis':'opt_in_daily_module_visits_utc'}
