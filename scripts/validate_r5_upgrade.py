"""R4/R5 wire contract and rollback smoke with a synthetic database. Pass extracted R4 root."""
import json, os, subprocess, sys, tempfile, sqlite3
from pathlib import Path
r5=Path(__file__).resolve().parents[1];r4=Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory(prefix='r5-upgrade-') as tmp:
    root=Path(tmp);data=root/'data';backups=root/'backups';restored=root/'restored'
    env=dict(os.environ,ESCRITURA_DATA=str(data),ESCRITURA_PASSWORD='synthetic-only-password',ESCRITURA_USER='contador',ESCRITURA_BACKUP_DIR=str(backups),R5_RESTORED=str(restored));env.pop('ESCRITURA_DOCUMENTS',None)
    def run(base,code,environment=env):
        p=subprocess.run([sys.executable,'-c',code],cwd=base,env=environment,text=True,capture_output=True);assert p.returncode==0,p.stderr;return p.stdout
    contract='''import inspect,re,json
from app import app
from fastapi.routing import APIRoute
from fastapi.openapi.utils import get_openapi
routes=[r for r in app.routes if not r.path.startswith('/api/evolution/')]
print(json.dumps({'routes':[{'path':r.path,'name':r.name,'methods':sorted(getattr(r,'methods',[]) or []),**({'signature':re.sub(r' at 0x[0-9a-f]+','',str(inspect.signature(r.endpoint))),'dependencies':[x.call.__name__ for x in r.dependant.dependencies]} if isinstance(r,APIRoute) else {})} for r in routes],'schema':get_openapi(title='contract',version='baseline',routes=routes)},sort_keys=True))'''
    a=json.loads(run(r4,contract));b=json.loads(run(r5,contract));assert a==b;print('R4/R5 contract preserved:',len(a['routes']),'route objects, including static mount.')
    print(run(r4,"""from app import app,db
from fastapi.testclient import TestClient
c=TestClient(app,headers={'X-Escritura':'1'});assert c.post('/api/login',json={'username':'contador','password':'synthetic-only-password'}).status_code==200
co=c.post('/api/companies',json={'legal':'Empresa sintética R5','cnpj':'11222333000181'}).json()['id'];assert c.post('/api/companies/'+co+'/banks',json={'code':'8'}).status_code==200
assert c.put('/api/productivity/companies/'+co+'/months/2026-12/tasks',json={'stage':'closing','assignee':'contador','due_date':'2026-12-31'}).status_code==200
print('R4: synthetic company, bank, productivity task')"""),end='')
    def snapshot(db):
        with sqlite3.connect(db) as c:return {t:c.execute('SELECT * FROM '+t+' ORDER BY rowid').fetchall() for t in ('companies','banks','ei_productivity_tasks','ei_accounting_entries','ei_security_journal')}
    before=snapshot(data/'base.sqlite3')
    print(run(r5,"""from maintenance import paths,backup_verified,restore_new
import os
_,db,storage,backups=paths();p=backup_verified(db,storage,backups);restore_new(p,os.environ['R5_RESTORED']);print('Verified backup and restore to separate directory')
from app import app,db
from fastapi.testclient import TestClient
c=TestClient(app,headers={'X-Escritura':'1'});assert c.post('/api/login',json={'username':'contador','password':'synthetic-only-password'}).status_code==200
assert c.get('/api/evolution/layout-library').status_code==200
with db() as conn:
 assert conn.execute('SELECT max(version) FROM schema_migrations').fetchone()[0]==20
 assert conn.execute('PRAGMA quick_check').fetchone()[0]=='ok'
 assert not conn.execute('PRAGMA foreign_key_check').fetchall()
print('R5: schema 20, integrity and foreign keys OK')"""),end='')
    after=snapshot(data/'base.sqlite3')
    for table,rows in before.items():
        assert (after[table][:len(rows)] if table=='ei_security_journal' else after[table])==rows,table
    assert snapshot(restored/'base.sqlite3')==before
    print(run(r4,"""from app import app,db
from fastapi.testclient import TestClient
c=TestClient(app,headers={'X-Escritura':'1'});assert c.post('/api/login',json={'username':'contador','password':'synthetic-only-password'}).status_code==200
co=c.get('/api/companies').json()[0]['id'];assert len(c.get('/api/productivity/companies/'+co+'/months/2026-12').json()['tasks'])==1
with db() as conn:assert conn.execute('PRAGMA quick_check').fetchone()[0]=='ok'
print('R4 restored: company and task available')""",dict(env,ESCRITURA_DATA=str(restored))),end='')
    print('PASS R4 -> R5 -> R4 via verified backup; selected earlier records preserved')
