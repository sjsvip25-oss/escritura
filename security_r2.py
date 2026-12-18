"""R2 additive security controls. Secrets encrypted with an externally managed key."""
import base64, hashlib, hmac, json, os, re, secrets, struct, time
from datetime import datetime, timezone
from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException

AUDIT_TABLES=('user_audit','audit','ei_audit_events','ei_org_events','ei_bank_layout_events')

def migrate(c):
    c.execute('BEGIN IMMEDIATE') if not c.in_transaction else None
    c.execute('''CREATE TABLE IF NOT EXISTS ei_mfa(username TEXT PRIMARY KEY REFERENCES users(username), secret BLOB NOT NULL, enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)), expires INTEGER NOT NULL, last_step INTEGER NOT NULL DEFAULT -1)''')
    c.execute('''CREATE TABLE IF NOT EXISTS ei_mfa_recovery(username TEXT NOT NULL REFERENCES users(username), digest TEXT NOT NULL, PRIMARY KEY(username,digest))''')
    c.execute('''CREATE TABLE IF NOT EXISTS ei_security_journal(seq INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, operation TEXT NOT NULL, snapshot TEXT NOT NULL, at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
    c.execute('''CREATE TABLE IF NOT EXISTS ei_ai_budget(scope TEXT PRIMARY KEY, max_requests INTEGER NOT NULL CHECK(max_requests>=0), max_cents INTEGER NOT NULL CHECK(max_cents>=0), reserve_cents INTEGER NOT NULL CHECK(reserve_cents>0))''')
    c.execute('''CREATE TABLE IF NOT EXISTS ei_ai_meter(request_id TEXT PRIMARY KEY, scope TEXT NOT NULL, month TEXT NOT NULL, provider TEXT NOT NULL, reserved_cents INTEGER NOT NULL, input_tokens INTEGER, output_tokens INTEGER)''')
    c.execute('CREATE INDEX IF NOT EXISTS ei_ai_meter_scope ON ei_ai_meter(scope,month)')
    for verb in ('UPDATE','DELETE'):
        c.execute(f"CREATE TRIGGER IF NOT EXISTS r2_journal_no_{verb.lower()} BEFORE {verb} ON ei_security_journal BEGIN SELECT RAISE(ABORT,'security journal is append-only'); END")
    for table in AUDIT_TABLES:
        columns=[r[1] for r in c.execute(f'PRAGMA table_info({table})')]
        if not columns: continue
        trigger=f'r2_{table}_insert'
        if not c.execute('SELECT 1 FROM sqlite_master WHERE type=\'trigger\' AND name=?',(trigger,)).fetchone():
            snapshot='json_array('+','.join('"'+x+'"' for x in columns)+')'
            c.execute(f"INSERT INTO ei_security_journal(source,operation,snapshot) SELECT '{table}','baseline',{snapshot} FROM {table}")
        def snap(prefix): return 'json_array('+','.join(prefix+'."'+x+'"' for x in columns)+')'
        c.execute(f"CREATE TRIGGER IF NOT EXISTS {trigger} AFTER INSERT ON {table} BEGIN INSERT INTO ei_security_journal(source,operation,snapshot) VALUES('{table}','insert',{snap('NEW')}); END")
        c.execute(f"CREATE TRIGGER IF NOT EXISTS r2_{table}_update BEFORE UPDATE ON {table} BEGIN SELECT RAISE(ABORT,'audit is append-only'); END")
        if table=='audit': # existing job deletion removes legacy display history; retain shadow copy
            c.execute(f"CREATE TRIGGER IF NOT EXISTS r2_{table}_delete AFTER DELETE ON {table} BEGIN INSERT INTO ei_security_journal(source,operation,snapshot) VALUES('{table}','delete',{snap('OLD')}); END")
        else:
            c.execute(f"CREATE TRIGGER IF NOT EXISTS r2_{table}_delete BEFORE DELETE ON {table} BEGIN SELECT RAISE(ABORT,'audit is append-only'); END")
    # Old sessions predate this release; require a fresh login once, not every startup.
    if not c.execute('SELECT 1 FROM schema_migrations WHERE version=18').fetchone():
        c.execute('DELETE FROM sessions')
        c.execute("INSERT INTO schema_migrations VALUES(18,datetime('now'))")

def cipher():
    try: return Fernet(os.environ['ESCRITURA_MFA_KEY'].encode('ascii'))
    except (KeyError, ValueError, UnicodeError): raise HTTPException(503,'Chave MFA indisponível. Contate o responsável pela instalação.') from None

def totp(secret,step):
    raw=hmac.new(base64.b32decode(secret),struct.pack('>Q',step),hashlib.sha1).digest(); offset=raw[-1]&15
    return f'{(struct.unpack(">I",raw[offset:offset+4])[0]&0x7fffffff)%1000000:06d}'

def match_step(secret,code,last,now=None):
    if not isinstance(code,str) or not re.fullmatch(r'[0-9]{6}',code): return None
    step=int(time.time() if now is None else now)//30
    for i in (step,step-1,step+1):
        if i>last and hmac.compare_digest(totp(secret,i),code): return i
    return None

def decrypt(blob):
    try: return cipher().decrypt(blob).decode('ascii')
    except InvalidToken: raise HTTPException(503,'Chave MFA incompatível. Contate o responsável pela instalação.') from None

def enrollment(c,u):
    secret=base64.b32encode(secrets.token_bytes(20)).decode('ascii')
    c.execute('INSERT INTO ei_mfa VALUES(?,?,0,?,-1) ON CONFLICT(username) DO UPDATE SET secret=excluded.secret,expires=excluded.expires,last_step=-1 WHERE enabled=0',(u,cipher().encrypt(secret.encode('ascii')),int(time.time())+600))
    return secret

def activate(c,u,code):
    r=c.execute('SELECT * FROM ei_mfa WHERE username=? AND enabled=0 AND expires>?',(u,int(time.time()))).fetchone()
    if not r: return None
    step=match_step(decrypt(r['secret']),code,r['last_step'])
    if step is None: return None
    codes=[secrets.token_hex(16) for _ in range(8)]
    c.execute('UPDATE ei_mfa SET enabled=1,last_step=?,expires=0 WHERE username=?',(step,u))
    c.execute('DELETE FROM ei_mfa_recovery WHERE username=?',(u,))
    c.executemany('INSERT INTO ei_mfa_recovery VALUES(?,?)',[(u,hashlib.sha256(x.encode()).hexdigest()) for x in codes])
    c.execute('DELETE FROM sessions WHERE username=?',(u,))
    return codes

def check_factor(c,u,code):
    r=c.execute('SELECT * FROM ei_mfa WHERE username=? AND enabled=1',(u,)).fetchone()
    if not r:return True
    if isinstance(code,str) and re.fullmatch(r'[a-f0-9]{32}',code):
        return c.execute('DELETE FROM ei_mfa_recovery WHERE username=? AND digest=?',(u,hashlib.sha256(code.encode()).hexdigest())).rowcount==1
    step=match_step(decrypt(r['secret']),code,r['last_step'])
    if step is None:return False
    c.execute('UPDATE ei_mfa SET last_step=? WHERE username=?',(step,u));return True

def month(): return datetime.now(timezone.utc).strftime('%Y-%m')

def scope_for(c,company,actor):
    r=c.execute('SELECT org FROM ei_company_org WHERE company=?',(company,)).fetchone()
    return 'org:'+r[0] if r else 'personal:'+actor

def reserve(c,request_id,company,actor,provider):
    # Caller holds BEGIN IMMEDIATE, same transaction as request registration.
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='ei_ai_meter' AND type='table'").fetchone():return True
    scope=scope_for(c,company,actor);m=month()
    policy=c.execute('SELECT * FROM ei_ai_budget WHERE scope=?',(scope,)).fetchone()
    count,total=c.execute('SELECT count(*),coalesce(sum(reserved_cents),0) FROM ei_ai_meter WHERE scope=? AND month=?',(scope,m)).fetchone()
    cents=policy['reserve_cents'] if policy else 0
    if policy and (count>=policy['max_requests'] or total+cents>policy['max_cents']):return False
    c.execute('INSERT INTO ei_ai_meter(request_id,scope,month,provider,reserved_cents) VALUES(?,?,?,?,?)',(request_id,scope,m,provider,cents));return True

def usage(c,request_id,value):
    if not isinstance(value,dict) or not c.execute("SELECT 1 FROM sqlite_master WHERE name='ei_ai_meter' AND type='table'").fetchone():return
    def val(*keys):
        for k in keys:
            v=value.get(k)
            if type(v) is int and 0<=v<2**63:return v
        return None
    c.execute('UPDATE ei_ai_meter SET input_tokens=?,output_tokens=? WHERE request_id=?',(val('input_tokens','promptTokenCount'),val('output_tokens','candidatesTokenCount'),request_id))


def journal_checkpoint(c, through=None):
    """Hash an ordered prefix; compare to a previously saved external checkpoint."""
    if through is None: through=c.execute('SELECT coalesce(max(seq),0) FROM ei_security_journal').fetchone()[0]
    digest=hashlib.sha256(); count=0
    for row in c.execute('SELECT seq,source,operation,snapshot,at FROM ei_security_journal WHERE seq<=? ORDER BY seq',(through,)):
        data=json.dumps(list(row),ensure_ascii=False,separators=(',',':')).encode('utf-8')
        digest.update(len(data).to_bytes(8,'big'));digest.update(data);count+=1
    return {'through':through,'count':count,'sha256':digest.hexdigest()}
