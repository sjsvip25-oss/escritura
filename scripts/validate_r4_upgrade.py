"""Synthetic R3 -> R4 -> R3 backup/restore. Supply an extracted R3 source root."""
import os,sys,subprocess,tempfile,sqlite3
from pathlib import Path
R4=Path(__file__).resolve().parents[1]
R3=Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory(prefix='r4-upgrade-') as tmp:
    root=Path(tmp);data=root/'data';backups=root/'backups';restored=root/'restored';marker=root/'backup-path'
    env=dict(os.environ,ESCRITURA_DATA=str(data),ESCRITURA_PASSWORD='synthetic-only-password',ESCRITURA_BACKUP_DIR=str(backups),ESCRITURA_USER='contador',R4_BACKUP_MARKER=str(marker),R4_RESTORED=str(restored));env.pop('ESCRITURA_DOCUMENTS',None)
    def run(base,code,environment=env,ok=True):
        p=subprocess.run([sys.executable,'-c',code],cwd=base,env=environment,text=True,capture_output=True);print(p.stdout,end='')
        if ok: assert p.returncode==0,p.stderr
        else: assert p.returncode!=0 and 'versão posterior' in p.stderr,p.stderr
    run(R3,"""from app import app,db
from fastapi.testclient import TestClient
cl=TestClient(app,headers={'X-Escritura':'1'});assert cl.post('/api/login',json={'username':'contador','password':'synthetic-only-password'}).status_code==200
co=cl.post('/api/companies',json={'legal':'Empresa sintética R4 rollback'}).json()['id'];b=cl.post(f'/api/companies/{co}/banks',json={'code':'8'}).json()['id']
with db() as c: assert c.execute('SELECT max(version) FROM schema_migrations').fetchone()[0]==19
print('R3: empresa, banco, schema 19')""")
    def snapshot(path):
        with sqlite3.connect(path) as c:return {k:c.execute('SELECT * FROM '+k+' ORDER BY rowid').fetchall() for k in ('companies','banks','ei_statement_documents','ei_accounting_entries','ei_work_queue','ei_mfa','ei_ai_budget','ei_security_journal')}
    before=snapshot(data/'base.sqlite3')
    run(R4,"""from maintenance import paths,preflight
from pathlib import Path
import os
_,db,storage,backups=paths();b=preflight(db,storage,backups);assert b and b.is_dir();Path(os.environ['R4_BACKUP_MARKER']).write_text(str(b));print('R4: backup verificado antes da migração')
from app import app,db
with db() as c:
 assert c.execute('SELECT max(version) FROM schema_migrations').fetchone()[0]==20
 assert c.execute('PRAGMA quick_check').fetchone()[0]=='ok';assert not c.execute('PRAGMA foreign_key_check').fetchall()
 for t in ('ei_productivity_tasks','ei_productivity_preferences','ei_productivity_usage'):assert c.execute('SELECT count(*) FROM '+t).fetchone()[0]==0
print('R4: schema 20, tabelas novas vazias, integridade e FK aprovadas')""")
    assert snapshot(data/'base.sqlite3')==before
    run(R3,'import app',ok=False);print('R3 recusou schema 20')
    run(R4,"""from app import app,db
from fastapi.testclient import TestClient
cl=TestClient(app,headers={'X-Escritura':'1'});assert cl.post('/api/login',json={'username':'contador','password':'synthetic-only-password'}).status_code==200
co=cl.get('/api/companies').json()[0]['id'];r=cl.put('/api/productivity/companies/'+co+'/months/2026-12/tasks',json={'stage':'closing','assignee':'contador','due_date':'2026-12-31'});assert r.status_code==200,r.text
from maintenance import restore_new
from pathlib import Path
import os
restore_new(Path(os.environ['R4_BACKUP_MARKER']).read_text(),os.environ['R4_RESTORED']);print('R4: tarefa criada; backup R3 restaurado em pasta separada')""")
    assert snapshot(restored/'base.sqlite3')==before
    run(R3,"""from app import app,db
from fastapi.testclient import TestClient
cl=TestClient(app,headers={'X-Escritura':'1'});assert cl.post('/api/login',json={'username':'contador','password':'synthetic-only-password'}).status_code==200
with db() as c:
 assert c.execute('SELECT max(version) FROM schema_migrations').fetchone()[0]==19
 assert c.execute('PRAGMA quick_check').fetchone()[0]=='ok';assert not c.execute('PRAGMA foreign_key_check').fetchall()
 assert not c.execute("SELECT 1 FROM sqlite_master WHERE name='ei_productivity_tasks'").fetchone()
print('R3 restaurada: login, schema 19 e integridade; atividades posteriores não constam no backup')""",dict(env,ESCRITURA_DATA=str(restored)))
    print('PASS: R3 -> R4 -> R3, dados sintéticos e diário anterior preservados')
