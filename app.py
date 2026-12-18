# SONE SOURCE WATERMARK | Escritura 2.0
import os, sqlite3, json, uuid, hashlib, secrets, time, sys
from pathlib import Path
REPO_BASE=Path(__file__).resolve().parent
LEGACY_APP_DIR=REPO_BASE/'Escritura_Inteligente'
if str(LEGACY_APP_DIR) not in sys.path:
    sys.path.insert(0, str(LEGACY_APP_DIR))
from contextlib import contextmanager
# Route factories consume these imports through the runtime module.
from datetime import datetime,timezone
from fastapi import FastAPI, Request, UploadFile, File, Form, Depends, HTTPException
from fastapi.responses import FileResponse, Response, JSONResponse, RedirectResponse
from static_safety import LocalStaticFiles as StaticFiles
from fastapi.exceptions import RequestValidationError
from auth_store import (SESSION_COOKIE, SESSION_SECONDS, username, password, encode, verify, token_hash, record)
from engine import Book, Invalid, account, pair, norm, suggest, MAX

from rule_text import validate_rule, dump_rules, parse_rules, evaluate, key, classification
from orchestration import BatchService, WorkflowError
from document_storage import DocumentStorage, DocumentStorageError
from document_engine import DocumentEngine, DocumentEngineError
from ai_recovery import AIRecoveryService, AIRecoveryError
from workspace import overview, layout_catalog, consultation_key, consultation_bounds
import fpa
import exports
import reconciliation, structured_import, automation8, bank_layouts, organizations as org
import admin_console
import performance_engine
import performance_monitor
import company_access as ca
from accounting import AccountingService, AccountingError, MAX_PDC

BASE=REPO_BASE; STATIC_DIR=LEGACY_APP_DIR/'static'; DATA=Path(os.environ.get('ESCRITURA_DATA',BASE/'dados')); DATA.mkdir(mode=0o700,parents=True,exist_ok=True)
DB=DATA/'base.sqlite3'; USER=username(os.environ.get('ESCRITURA_USER','contador'))
PDF_STORAGE=DocumentStorage(
    os.environ.get('ESCRITURA_DOCUMENTS', DATA/'documentos_originais'),
    max_bytes=int(os.environ.get('ESCRITURA_PDF_MAX_BYTES', 25*1024*1024)),
    max_pages=int(os.environ.get('ESCRITURA_PDF_MAX_PAGES', 500)),
)
SECURE_COOKIE=os.environ.get('ESCRITURA_SECURE_COOKIE')=='1'


from request_limits import UploadBodyLimitMiddleware
from security_local import initial_password as setup_password
from schema_setup import initialize_database
from validation_models import CompanyInput, BankInput, PasswordChange
from company_identifiers import valid_cnpj

def initial_password():
    return setup_password(DATA, password)
PRODUCT = json.loads((STATIC_DIR/'product.json').read_text(encoding='utf-8'))
app=FastAPI(title='Escritura',version=PRODUCT['version'],docs_url=None,redoc_url=None,openapi_url=None)
if os.environ.get('ESCRITURA_ALLOW_NETWORK')=='1':
    from starlette.middleware.trustedhost import TrustedHostMiddleware
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=['escritura.local',os.environ.get('ESCRITURA_HOST','127.0.0.1')])
app.add_middleware(UploadBodyLimitMiddleware, max_bytes=PDF_STORAGE.max_bytes, pdc_bytes=MAX_PDC, excel_bytes=MAX)
def csrf(req):
    if req.method not in ('GET','HEAD') and req.headers.get('x-escritura')!='1':raise HTTPException(403,'Requisição não autorizada.')
def session_user(req):
    token=req.cookies.get(SESSION_COOKIE,'')
    if not token or len(token)>128:return None
    with db() as c:
        r=c.execute('SELECT u.username,u.role FROM sessions s JOIN users u ON u.username=s.username WHERE s.token_hash=? AND s.expires>? AND u.active=1',(token_hash(token),int(time.time()))).fetchone()
        return dict(r) if r else None
def auth(req:Request):
    csrf(req);u=session_user(req)
    if not u:raise HTTPException(401,'Faça login para continuar.')
    return u['username']
def admin(u=Depends(auth)):
    with db() as c:
        if not c.execute("SELECT 1 FROM users WHERE username=? AND role='admin' AND active=1",(u,)).fetchone():raise HTTPException(403,'Acesso exclusivo do administrador.')
    return u

@app.middleware('http')
async def headers(req,call):
    path=req.url.path
    mode='read' if req.method in ('GET','HEAD') else 'write'
    if mode=='write' and (path.startswith('/api/exports/') or path.endswith(('/decisions','/group-decisions','/approve','/revoke','/confirm-review','/rule-activate','/charts/activate','/bulk'))):mode='approve'
    if mode=='write' and (path.startswith('/api/rules/') or path.startswith('/api/rule/') or '/managed-rules' in path or '/memory/' in path or path.endswith('/ai-recovery/confirm')):mode='approve'
    if req.method=='GET' and ((path.startswith('/api/exports/') and '/download/' in path) or (path.startswith('/api/jobs/') and path.endswith('/download/final'))):mode='approve'
    if mode=='write' and path.startswith('/api/automation/recovery/'):mode='approve'
    if req.method=='DELETE':mode='manage'
    token=ca.operation.set(mode)
    started=time.perf_counter()
    try:
        res=await call(req)
    except Exception:
        route=req.scope.get('route')
        performance_monitor.record_request(req.method, getattr(route,'path','unmatched'), 500, (time.perf_counter()-started)*1000)
        raise
    finally:
        ca.operation.reset(token)
    route=req.scope.get('route')
    performance_monitor.record_request(req.method, getattr(route,'path','unmatched'), res.status_code, (time.perf_counter()-started)*1000)
    res.headers['Cache-Control']='no-store';res.headers['X-Content-Type-Options']='nosniff';res.headers['X-Frame-Options']='DENY';res.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'";return res
@contextmanager
def db():
    c=sqlite3.connect(DB,timeout=15);c.row_factory=sqlite3.Row;c.execute('PRAGMA foreign_keys=ON');c.execute('PRAGMA recursive_triggers=ON');c.execute('PRAGMA busy_timeout=15000');c.create_function('ei_access',-1,lambda company,u,*authors:int(ca.allowed(c,u,company,*authors)))
    try:
        with c:yield c
    finally:c.close()
with db() as c:
    initialize_database(c, USER, initial_password)
try:DB.chmod(0o600)
except OSError:pass
uid=lambda:uuid.uuid4().hex
now=lambda:datetime.now(timezone.utc).isoformat()
def audit(c,u,company,job,event,detail):c.execute('INSERT INTO audit(company,job,event,detail,actor,at) VALUES(?,?,?,?,?,?)',(company,job,event,json.dumps(detail,ensure_ascii=False),u,now()))
def one(c,sql,args):
    r=c.execute(sql,args).fetchone()
    if not r:raise HTTPException(404,'Registro não encontrado.')
    return dict(r)
def own(c,u,company):return one(c,'SELECT * FROM companies WHERE id=? AND ei_access(id,?) AND active=1',(company,u))
def scope(c,u,company,bank):return one(c,'SELECT b.* FROM banks b JOIN companies e ON e.id=b.company WHERE b.id=? AND b.company=? AND b.active=1 AND e.active=1 AND ei_access(e.id,?)',(bank,company,u))
def job(c,u,j):return one(c,'SELECT j.* FROM jobs j JOIN companies e ON e.id=j.company WHERE j.id=? AND ei_access(e.id,?) AND e.active=1',(j,u))
def rules(c,j):return [dict(x) for x in c.execute("SELECT * FROM rules WHERE company=? AND bank=? AND status='active'",(j['company'],j['bank']))]
def public(j):return {k:v for k,v in j.items() if k not in ('original','exported')}
def clean(s,n=200):return str(s or '').strip()[:n]

# Domain registration preserves legacy names and route precedence.
import balance86, balance861, balance862, balance863
from escritura_api import pages as routes_pages, workspace as routes_workspace, exports as routes_exports, fpa as routes_fpa, organizations as routes_organizations, layouts as routes_layouts, workspace_catalog as routes_workspace_catalog, reconciliation as routes_reconciliation, companies as routes_companies, documents as routes_documents, ai_recovery as routes_ai_recovery, accounting as routes_accounting, automation as routes_automation, excel as routes_excel, auth as routes_auth, admin as routes_admin, balances as routes_balances
from escritura_api.errors import install_error_handlers

DUMMY_HASH=encode(secrets.token_urlsafe(32))
globals().update(install_error_handlers(app, sys.modules[__name__]))

def _include_domain(module):
    router, endpoints = module.build_router(sys.modules[__name__])
    app.include_router(router)
    # Compatibility for existing imports of app endpoint/helper names.
    globals().update(endpoints)

_include_domain(routes_pages)
app.mount('/static',StaticFiles(directory=STATIC_DIR),name='static')
_include_domain(routes_workspace)
_include_domain(routes_exports)
_include_domain(routes_fpa)
_include_domain(routes_organizations)
_include_domain(routes_layouts)
_include_domain(routes_workspace_catalog)
_include_domain(routes_reconciliation)
_include_domain(routes_companies)
_include_domain(routes_documents)
_include_domain(routes_ai_recovery)
_include_domain(routes_accounting)
_include_domain(routes_automation)
_include_domain(routes_excel)
_include_domain(routes_auth)
_include_domain(routes_admin)
_include_domain(routes_balances)

from escritura_api import security as routes_security
_include_domain(routes_security)

from escritura_api import queue as routes_queue
_include_domain(routes_queue)
from job_queue import Worker
_queue_worker=Worker(db,PDF_STORAGE,DATA)
app.add_event_handler('startup',_queue_worker.start)
app.add_event_handler('shutdown',_queue_worker.stop)

from escritura_api import productivity as routes_productivity
_include_domain(routes_productivity)

from escritura_api import evolution as routes_evolution
_include_domain(routes_evolution)
