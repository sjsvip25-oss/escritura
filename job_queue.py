"""R3 durable local PDF extraction queue. One cooperative worker per data root."""
import json
import logging
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
import company_access as ca
from document_engine import DocumentEngine, DocumentEngineError
from extrato_engine.parser import PROFILE_BANK_NAMES
from maintenance_lock import exclusive_data_lock

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 3


def now():
    return datetime.now(timezone.utc).isoformat()


def migrate(c):
    c.executescript('''BEGIN IMMEDIATE;
    CREATE TABLE IF NOT EXISTS ei_work_queue(
      id TEXT PRIMARY KEY, actor TEXT NOT NULL REFERENCES users(username),
      document_id TEXT NOT NULL REFERENCES ei_statement_documents(id),
      org_scope TEXT, request_key TEXT NOT NULL, payload TEXT NOT NULL,
      status TEXT NOT NULL CHECK(status IN ('queued','running','completed','failed')),
      attempts INTEGER NOT NULL DEFAULT 0, run_id TEXT REFERENCES ei_extraction_runs(id),
      error_code TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
      UNIQUE(actor,request_key));
    CREATE UNIQUE INDEX IF NOT EXISTS ei_work_one_active_document ON ei_work_queue(document_id)
       WHERE status IN ('queued','running');
    CREATE INDEX IF NOT EXISTS ei_work_pending ON ei_work_queue(status,created_at,id);
    INSERT OR IGNORE INTO schema_migrations VALUES(19,datetime('now'));
    COMMIT;''')


def scope(c, engine, document_id, actor):
    if not c.execute('SELECT 1 FROM users WHERE username=? AND active=1',(actor,)).fetchone():
        raise DocumentEngineError('Documento não encontrado.')
    doc = engine._authorized_document(document_id, actor, allow_processing=True)
    binding = ca.binding(c,doc['company_id'])
    return doc, binding['org'] if binding else None


def visible(c, engine, row, actor):
    if not row or row['actor'] != actor:
        raise DocumentEngineError('Trabalho não encontrado.')
    _, org = scope(c,engine,row['document_id'],actor)
    if org != row['org_scope']:
        raise DocumentEngineError('Trabalho não encontrado.')
    return row


def public(row, c=None):
    result={k:row[k] for k in ('id','document_id','status','attempts','run_id','error_code','created_at','updated_at')}
    if c is not None:
        doc=c.execute('SELECT original_filename,company_id,bank_id,status FROM ei_statement_documents WHERE id=?',(row['document_id'],)).fetchone()
        if doc:
            result.update(document_name=doc['original_filename'],company_id=doc['company_id'],bank_id=doc['bank_id'],document_status=doc['status'])
    return result


def enqueue(c, engine, document_id, actor, key, pages, profile):
    c.execute('BEGIN IMMEDIATE')
    doc, org = scope(c, engine, document_id, actor)
    if doc['media_type'] != 'application/pdf':
        raise DocumentEngineError('A fila aceita somente PDF.',409)
    if profile is not None and profile not in PROFILE_BANK_NAMES:
        raise DocumentEngineError('Perfil bancário inválido.',400)
    if any(type(p) is not int or not 1 <= p <= doc['page_count'] for p in pages):
        raise DocumentEngineError('Páginas de OCR inválidas.',400)
    payload = json.dumps({'force_ocr_pages': sorted(set(pages)), 'profile_override':profile},sort_keys=True)
    old = c.execute('SELECT * FROM ei_work_queue WHERE actor=? AND request_key=?',(actor,key)).fetchone()
    if old:
        if old['document_id'] != document_id or old['payload'] != payload or old['org_scope'] != org:
            raise DocumentEngineError('Chave de solicitação já utilizada com outros parâmetros.',409)
        return public(old,c)
    if doc['status']=='processing' or c.execute("SELECT 1 FROM ei_work_queue WHERE document_id=? AND status IN ('queued','running')",(document_id,)).fetchone():
        raise DocumentEngineError('Já existe processamento ativo para este documento.',409)
    # Bound backlog, not historical records.
    if c.execute("SELECT count(*) FROM ei_work_queue WHERE status IN ('queued','running')").fetchone()[0] >= 1000:
        raise DocumentEngineError('Fila cheia. Tente novamente mais tarde.',429)
    ident=uuid.uuid4().hex; stamp=now()
    c.execute("INSERT INTO ei_work_queue(id,actor,document_id,org_scope,request_key,payload,status,created_at,updated_at) VALUES(?,?,?,?,?,?,'queued',?,?)",(ident,actor,document_id,org,key,payload,stamp,stamp))
    return public(c.execute('SELECT * FROM ei_work_queue WHERE id=?',(ident,)).fetchone(),c)


def finish(c, ident, status, error=None):
    c.execute("UPDATE ei_work_queue SET status=?,error_code=?,updated_at=? WHERE id=? AND status='running'",(status,error,now(),ident))


def recover(c):
    """Called only while holding worker lock: running jobs have no live worker."""
    if not c.execute("SELECT 1 FROM ei_work_queue WHERE status='running' LIMIT 1").fetchone(): return
    c.execute('BEGIN IMMEDIATE')
    for row in c.execute("SELECT * FROM ei_work_queue WHERE status='running'").fetchall():
        run=c.execute('SELECT status FROM ei_extraction_runs WHERE id=?',(row['run_id'],)).fetchone()
        if run and run['status'] in ('completed','failed'):
            finish(c,row['id'],'completed' if run['status']=='completed' else 'failed',None if run['status']=='completed' else 'extraction_failed')
        elif row['attempts'] >= MAX_ATTEMPTS:
            finish(c,row['id'],'failed','interrupted_limit')
        else:
            c.execute("UPDATE ei_work_queue SET status='queued',updated_at=? WHERE id=?",(now(),row['id']))


def claim(c):
    if not c.execute("SELECT 1 FROM ei_work_queue WHERE status='queued' LIMIT 1").fetchone(): return None
    c.execute('BEGIN IMMEDIATE')
    row=c.execute("SELECT * FROM ei_work_queue WHERE status='queued' ORDER BY created_at,id LIMIT 1").fetchone()
    if not row: return None
    c.execute("UPDATE ei_work_queue SET status='running',attempts=attempts+1,updated_at=? WHERE id=?",(now(),row['id']))
    return dict(row)


def tick(db, storage, data):
    # Separate cooperative OS lock from launcher. Never recover another live worker.
    with exclusive_data_lock(Path(data)/'.queue-worker'):
        with db() as c: recover(c)
        with db() as c: row=claim(c)
        if not row: return False
        error=None; status='completed'
        try:
            with db() as c:
                engine=DocumentEngine(c,storage)
                _, org=scope(c,engine,row['document_id'],row['actor'])
                if org != row['org_scope']:
                    raise DocumentEngineError('Escopo alterado.',403)
                engine.queue_job_id=row['id']
                engine.extract(row['document_id'],row['actor'],**json.loads(row['payload']))
                run=c.execute('SELECT r.status FROM ei_work_queue q JOIN ei_extraction_runs r ON r.id=q.run_id WHERE q.id=?',(row['id'],)).fetchone()
                if not run or run['status'] != 'completed': status,error='failed','extraction_failed'
        except DocumentEngineError as exc:
            status,error='failed','access_or_conflict' if exc.status_code in (403,404,409) else 'invalid_request'
        except Exception:
            # Do not log exception text/payload from accounting data.
            log.error('queue_processing_error')
            status,error='failed','processing_error'
        with db() as c:
            # If extraction was committed before an exception, do not execute it again.
            run=c.execute('SELECT r.status FROM ei_work_queue q JOIN ei_extraction_runs r ON r.id=q.run_id WHERE q.id=?',(row['id'],)).fetchone()
            if run and run['status']=='completed': status,error='completed',None
            finish(c,row['id'],status,error)
        return True


class Worker:
    def __init__(self, db, storage, data):
        self.db,self.storage,self.data=db,storage,data
        self.stop_event=threading.Event(); self.thread=None
    def start(self):
        if self.thread and self.thread.is_alive(): return
        self.stop_event.clear()
        self.thread=threading.Thread(target=self.loop,name='escritura-queue',daemon=True)
        self.thread.start()
    def loop(self):
        while not self.stop_event.is_set():
            try:
                if tick(self.db,self.storage,self.data): continue
            except RuntimeError:
                pass # another cooperative worker holds the lock
            except Exception:
                log.error('queue_worker_error')
            self.stop_event.wait(1)
    def stop(self):
        self.stop_event.set()
        if self.thread: self.thread.join()
