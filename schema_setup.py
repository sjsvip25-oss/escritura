"""Central schema coordinator; old migrations remain compatible and idempotent."""
from auth_store import initialize
from storage import migrate as migrate_workflow_schema
from ai_recovery import migrate_ai_schema
from accounting import migrate_accounting
import fpa
import exports
import reconciliation
import bank_layouts
import organizations
import company_access
import balance86
import balance861
import balance862
import balance863
import performance_engine

def initialize_database(c, user, initial_password):
    if c.execute("SELECT 1 FROM sqlite_master WHERE name='schema_migrations' AND type='table'").fetchone():
        if c.execute('SELECT 1 FROM schema_migrations WHERE version>20').fetchone():
            raise RuntimeError('Base de versão posterior; atualização incompatível.')
    c.executescript('''CREATE TABLE IF NOT EXISTS companies(id TEXT PRIMARY KEY,legal TEXT NOT NULL,trade TEXT,cnpj TEXT,internal TEXT,active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS banks(id TEXT PRIMARY KEY,company TEXT REFERENCES companies(id),code TEXT NOT NULL,label TEXT,active INTEGER DEFAULT 1,UNIQUE(company,code));
CREATE TABLE IF NOT EXISTS rules(id TEXT PRIMARY KEY,company TEXT REFERENCES companies(id),bank TEXT REFERENCES banks(id),history TEXT,normalized TEXT,sign INTEGER,debit TEXT,credit TEXT,status TEXT,created TEXT,approved TEXT,actor TEXT,origin TEXT);
CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,company TEXT REFERENCES companies(id),bank TEXT REFERENCES banks(id),name TEXT,original BLOB,sha TEXT,created TEXT,mode TEXT,sheet TEXT,header INTEGER,mapping TEXT,review TEXT,exported BLOB,status TEXT DEFAULT 'uploaded');
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,company TEXT,job TEXT,event TEXT,detail TEXT,actor TEXT,at TEXT);''')
    if 'kind' not in {r['name'] for r in c.execute('PRAGMA table_info(rules)')}:
        c.execute("ALTER TABLE rules ADD COLUMN kind TEXT NOT NULL DEFAULT 'similar'")
    initialize(c,user,initial_password)
    migrate_workflow_schema(c)
    migrate_ai_schema(c)
    migrate_accounting(c)
    fpa.migrate(c)
    exports.migrate(c)
    c.execute("INSERT OR IGNORE INTO schema_migrations VALUES(7,datetime('now'))")
    reconciliation.migrate(c)
    c.execute("INSERT OR IGNORE INTO schema_migrations VALUES(8,datetime('now'))")
    c.execute("INSERT OR IGNORE INTO schema_migrations VALUES(9,datetime('now'))")
    bank_layouts.migrate(c)
    c.execute("INSERT OR IGNORE INTO schema_migrations VALUES(10,datetime('now'))")
    organizations.migrate(c)
    c.execute("INSERT OR IGNORE INTO schema_migrations VALUES(11,datetime('now'))")
    company_access.migrate(c)
    c.execute("INSERT OR IGNORE INTO schema_migrations VALUES(12,datetime('now'))")
    balance86.migrate(c)
    c.execute("INSERT OR IGNORE INTO schema_migrations VALUES(13,datetime('now'))")
    balance861.migrate(c)
    c.execute("INSERT OR IGNORE INTO schema_migrations VALUES(14,datetime('now'))")
    balance862.migrate(c)
    c.execute("INSERT OR IGNORE INTO schema_migrations VALUES(15,datetime('now'))")
    balance863.migrate(c)
    c.execute("INSERT OR IGNORE INTO schema_migrations VALUES(16,datetime('now'))")
    performance_engine.migrate(c)
    c.execute("INSERT OR IGNORE INTO schema_migrations VALUES(17,datetime('now'))")
    from security_r2 import migrate
    migrate(c)
    from job_queue import migrate as migrate_queue
    migrate_queue(c)
    c.commit()
    from productivity import migrate as migrate_productivity
    migrate_productivity(c)
