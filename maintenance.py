"""Offline backup, non-destructive restore, storage audit and startup preflight."""
import argparse
import json
import os
import shutil
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from backup_phase2 import create_backup, verify_backup, sha256_file
from maintenance_lock import exclusive_data_lock

BASE = Path(__file__).resolve().parent

def paths():
    data = Path(os.environ.get('ESCRITURA_DATA', BASE/'dados')).resolve()
    return data, data/'base.sqlite3', Path(os.environ.get('ESCRITURA_DOCUMENTS', data/'documentos_originais')).resolve(), Path(os.environ.get('ESCRITURA_BACKUP_DIR', Path.home()/'EscrituraInteligenteBackups')).resolve()

def read_db(database):
    return sqlite3.connect(Path(database).resolve().as_uri()+'?mode=ro', uri=True)

def backup_verified(database, storage, root):
    target = create_backup(database, storage, root)
    verify_backup(target)
    report = audit_storage(target/'base.sqlite3', target/'documents')
    if any(report[k] for k in ('missing','corrupt','invalid','conflicts')):
        raise RuntimeError(f"Snapshot preservado em {target}, mas existem inconsistências nos documentos. Execute maintenance.py audit antes de atualizar.")
    return target

def configure_journal_mode(database):
    """Prefer WAL on local storage; retain the existing mode if WAL is unavailable."""
    explicit = 'ESCRITURA_SQLITE_JOURNAL_MODE' in os.environ
    requested = os.environ.get('ESCRITURA_SQLITE_JOURNAL_MODE', 'WAL').strip().upper()
    if requested not in ('WAL', 'DELETE'):
        raise RuntimeError('ESCRITURA_SQLITE_JOURNAL_MODE deve ser WAL ou DELETE.')
    data_path = str(Path(database).resolve())
    if requested == 'WAL' and data_path.startswith('\\') and not explicit:
        requested = 'DELETE'
    with closing(sqlite3.connect(str(Path(database).resolve()), timeout=30)) as conn:
        conn.execute('PRAGMA busy_timeout=30000')
        current = str(conn.execute('PRAGMA journal_mode').fetchone()[0]).upper()
        if current == requested:
            return current
        try:
            actual = str(conn.execute(f'PRAGMA journal_mode={requested}').fetchone()[0]).upper()
        except sqlite3.Error:
            if explicit:
                raise RuntimeError('Não foi possível aplicar o modo SQLite solicitado.')
            return current
        if actual != requested:
            if explicit:
                raise RuntimeError('Não foi possível configurar o modo SQLite solicitado.')
            return current
        return actual


def preflight(database, storage, root):
    """Run under exclusive lock before importing the application."""
    if not database.exists(): return None
    with closing(read_db(database)) as c:
        if c.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
            raise RuntimeError('Integridade SQLite inválida. Não inicie; restaure um backup validado.')
        has_table = c.execute("SELECT 1 FROM sqlite_master WHERE name='schema_migrations' AND type='table'").fetchone()
        versions = {r[0] for r in c.execute('SELECT version FROM schema_migrations')} if has_table else set()
        if any(v > 20 for v in versions): raise RuntimeError('Base de versão posterior. Não utilize esta versão.')
    # Always snapshot before first migration of this release; subsequently once per day on startup.
    # A per-database marker prevents accidentally sharing another database's backup status.
    marker = database.parent/'.escritura-backup-day'
    today = datetime.now(timezone.utc).date().isoformat()
    current_schema = max(versions) if versions else 0
    if 20 in versions and marker.is_file():
        try:
            previous = json.loads(marker.read_text(encoding='utf-8'))
            if previous['day'] == today:
                verify_backup(previous['path'])
                backup_db = Path(previous['path']) / 'base.sqlite3'
                with closing(read_db(backup_db)) as backup_conn:
                    has_migrations = backup_conn.execute("SELECT 1 FROM sqlite_master WHERE name='schema_migrations' AND type='table'").fetchone()
                    backup_versions = {r[0] for r in backup_conn.execute('SELECT version FROM schema_migrations')} if has_migrations else set()
                backup_schema = max(backup_versions) if backup_versions else 0
                if backup_schema == current_schema:
                    configure_journal_mode(database)
                    return None
        except (OSError, ValueError, KeyError, sqlite3.Error):
            pass
    target = backup_verified(database, storage, root)
    temp = marker.with_suffix('.part')
    temp.write_text(json.dumps({'day':today,'path':str(target),'schema_version':current_schema}), encoding='utf-8')
    temp.replace(marker)
    configure_journal_mode(database)
    return target

def restore_new(backup, destination):
    backup = Path(backup).resolve(); dest = Path(destination).resolve()
    verify_backup(backup)
    if backup in dest.parents: raise ValueError("Destino não pode estar dentro do backup.")
    if dest.exists(): raise FileExistsError('Destino já existe. Escolha uma nova pasta de dados.')
    dest.mkdir(mode=0o700, parents=True)
    try:
        shutil.copy2(backup/'base.sqlite3', dest/'base.sqlite3')
        shutil.copytree(backup/'documents', dest/'documentos_originais')
        if sha256_file(dest/'base.sqlite3') != sha256_file(backup/'base.sqlite3'):
            raise ValueError('Cópia do banco divergente.')
        for p in (backup/'documents').rglob('*'):
            if p.is_file() and sha256_file(p) != sha256_file(dest/'documentos_originais'/p.relative_to(backup/'documents')):
                raise ValueError('Cópia de documento divergente.')
        # Old sessions must never become valid again after restore.
        with closing(sqlite3.connect(dest/'base.sqlite3')) as c, c:
            if c.execute("SELECT 1 FROM sqlite_master WHERE name='sessions'").fetchone(): c.execute('DELETE FROM sessions')
        return dest
    except Exception:
        shutil.rmtree(dest, ignore_errors=True); raise

def audit_storage(database, storage):
    expected = {}
    conflicts = []
    with closing(read_db(database)) as c:
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table,key,digest in [('ei_statement_documents','storage_key','content_sha256'),('ei_document_pages','extracted_text_key','extracted_text_sha256'),('ei_extraction_page_results','extracted_text_key','extracted_text_sha256')]:
            if table not in tables: continue
            for k,h in c.execute(f'SELECT {key},{digest} FROM {table} WHERE {key} IS NOT NULL'):
                if k in expected and expected[k]!=h: conflicts.append(k)
                expected[k]=h
    missing=[]; corrupt=[]; invalid=[]
    storage = Path(storage).resolve()
    for k,h in expected.items():
        p=(storage/k).resolve()
        if storage not in p.parents: invalid.append(k)
        elif not p.is_file(): missing.append(k)
        elif not h or sha256_file(p)!=h: corrupt.append(k)
    actual={p.relative_to(storage).as_posix() for folder in ('sha256','derived_text') for p in (storage/folder).rglob('*') if p.is_file()}
    return {'missing':missing,'corrupt':corrupt,'invalid':invalid,'conflicts':conflicts,'unreferenced':sorted(actual-set(expected))}

def compact_database(database, storage, backup_root):
    """Offline-only VACUUM after a verified backup and explicit operator action."""
    database = Path(database).resolve()
    before = database.stat().st_size
    free = shutil.disk_usage(database.parent).free
    required = max(before * 2, 100 * 1024 * 1024)
    if free < required:
        raise RuntimeError('Espaço livre insuficiente para compactação segura; libere espaço ou não execute VACUUM.')
    backup = backup_verified(database, storage, backup_root)
    with closing(sqlite3.connect(str(database), timeout=60)) as conn:
        conn.execute('PRAGMA busy_timeout=60000')
        mode = str(conn.execute('PRAGMA journal_mode').fetchone()[0]).lower()
        if mode == 'wal':
            checkpoint = conn.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
            if checkpoint and int(checkpoint[0]) != 0:
                raise RuntimeError('Não foi possível concluir o checkpoint WAL; VACUUM cancelado.')
        conn.execute('VACUUM')
        if conn.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
            raise RuntimeError('Banco não passou na verificação após VACUUM. Preserve o backup e interrompa o uso.')
    after = database.stat().st_size
    return {'backup': str(backup), 'bytes_before': before, 'bytes_after': after,
            'bytes_reclaimed': max(0, before-after), 'integrity': 'ok'}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='action',required=True)
    sub.add_parser('backup'); sub.add_parser('audit'); sub.add_parser('health')
    run=sub.add_parser('run'); run.add_argument('--dry-run',action='store_true')
    v=sub.add_parser('verify'); v.add_argument('backup')
    r=sub.add_parser('restore'); r.add_argument('backup'); r.add_argument('destination')
    sub.add_parser('compact')
    args=parser.parse_args(argv); data,db,storage,root=paths()
    if args.action=='verify': print(json.dumps(verify_backup(args.backup),ensure_ascii=False,indent=2)); return
    if args.action=='restore': print('Restaurado em:',restore_new(args.backup,args.destination)); return
    if args.action=='health':
        from performance_engine import health_snapshot
        print(json.dumps(health_snapshot(db,storage,data),ensure_ascii=False,indent=2)); return
    with exclusive_data_lock(data):
        if args.action=='backup': print('Backup verificado:',backup_verified(db,storage,root))
        elif args.action=='audit':
            result=audit_storage(db,storage); print(json.dumps(result,ensure_ascii=False,indent=2))
            if any(result[k] for k in ('missing','corrupt','invalid','conflicts')): raise SystemExit(2)
        elif args.action=='run':
            from performance_engine import run_maintenance
            result=run_maintenance(db,storage,trigger='cli',dry_run=args.dry_run)
            print(json.dumps(result,ensure_ascii=False,indent=2))
            if result['status']=='failed': raise SystemExit(2)
        elif args.action=='compact':
            print(json.dumps(compact_database(db,storage,root),ensure_ascii=False,indent=2))

if __name__=='__main__': main()
