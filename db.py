"""SQLite persistence and per-Telegram-user credit accounting."""
import json, sqlite3, threading, time, uuid, os
SCHEMA='''
CREATE TABLE IF NOT EXISTS users(tg_id INTEGER PRIMARY KEY,username TEXT,first_name TEXT,last_name TEXT,banned INTEGER NOT NULL DEFAULT 0,joined_at REAL NOT NULL,last_seen REAL NOT NULL,basic INTEGER NOT NULL DEFAULT 0,premium INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS roles(tg_id INTEGER PRIMARY KEY,role TEXT NOT NULL DEFAULT 'user',permissions TEXT NOT NULL DEFAULT '[]');
CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY,v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS state(tg_id INTEGER PRIMARY KEY,step TEXT NOT NULL,data TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS ledger(id INTEGER PRIMARY KEY AUTOINCREMENT,tg_id INTEGER NOT NULL,basic_delta INTEGER NOT NULL,premium_delta INTEGER NOT NULL,kind TEXT NOT NULL,note TEXT NOT NULL DEFAULT '',created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS operations(op_id TEXT PRIMARY KEY,tg_id INTEGER NOT NULL,kind TEXT NOT NULL,basic INTEGER NOT NULL,premium INTEGER NOT NULL,status TEXT NOT NULL,detail TEXT NOT NULL DEFAULT '',created_at REAL NOT NULL,updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS packages(id INTEGER PRIMARY KEY AUTOINCREMENT,title TEXT NOT NULL,basic INTEGER NOT NULL,premium INTEGER NOT NULL,price REAL NOT NULL,active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS payments(id INTEGER PRIMARY KEY AUTOINCREMENT,tg_id INTEGER NOT NULL,package_id INTEGER NOT NULL,method TEXT NOT NULL,sender TEXT NOT NULL,txid TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending',created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY AUTOINCREMENT,title TEXT NOT NULL,price REAL NOT NULL,fields TEXT NOT NULL DEFAULT '["UID"]',active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS coupon_records(id INTEGER PRIMARY KEY AUTOINCREMENT,tg_id INTEGER NOT NULL,code TEXT NOT NULL,basic INTEGER NOT NULL,premium INTEGER NOT NULL,kind TEXT NOT NULL,status TEXT NOT NULL,created_at REAL NOT NULL,UNIQUE(tg_id,code,kind));
CREATE TABLE IF NOT EXISTS user_groups(id INTEGER PRIMARY KEY AUTOINCREMENT,tg_id INTEGER NOT NULL,group_id TEXT NOT NULL,details TEXT NOT NULL DEFAULT '{}',created_at REAL NOT NULL,UNIQUE(tg_id,group_id));
'''
class DB:
 def __init__(self,path):
  if path != ':memory:':
   parent=os.path.dirname(os.path.abspath(path))
   os.makedirs(parent,exist_ok=True)
  self.c=sqlite3.connect(path,check_same_thread=False,timeout=30); self.c.row_factory=sqlite3.Row; self.lock=threading.RLock()
  with self.lock:
   self.c.execute('PRAGMA journal_mode=WAL'); self.c.executescript(SCHEMA); self._migrate()
 def _migrate(self):
  cols={r['name'] for r in self.c.execute('PRAGMA table_info(users)')}
  for name in ('basic','premium'):
   if name not in cols: self.c.execute(f'ALTER TABLE users ADD COLUMN {name} INTEGER NOT NULL DEFAULT 0')
  self.c.commit()
 def run(self,q,a=()):
  with self.lock: cur=self.c.execute(q,a); self.c.commit(); return cur
 def one(self,q,a=()):
  with self.lock: return self.c.execute(q,a).fetchone()
 def all(self,q,a=()):
  with self.lock: return self.c.execute(q,a).fetchall()
 def user(self,u): return self.one('SELECT * FROM users WHERE tg_id=?',(u,))
 def upsert(self,f):
  now=time.time()
  with self.lock:
   self.c.execute('''INSERT INTO users(tg_id,username,first_name,last_name,joined_at,last_seen) VALUES(?,?,?,?,?,?) ON CONFLICT(tg_id) DO UPDATE SET username=excluded.username,first_name=excluded.first_name,last_name=excluded.last_name,last_seen=excluded.last_seen''',(int(f['id']),f.get('username'),f.get('first_name'),f.get('last_name'),now,now))
   self.c.execute("INSERT OR IGNORE INTO roles(tg_id,role,permissions) VALUES(?,'user','[]')",(int(f['id']),)); self.c.commit()
 def balance(self,u):
  r=self.one('SELECT basic,premium FROM users WHERE tg_id=?',(u,)); return (int(r['basic']),int(r['premium'])) if r else (0,0)
 def adjust(self,u,b,p,kind,note=''):
  with self.lock:
   self.c.execute('BEGIN IMMEDIATE'); r=self.c.execute('SELECT basic,premium FROM users WHERE tg_id=?',(u,)).fetchone()
   if not r: self.c.rollback(); raise ValueError('User not found')
   nb=r['basic']+int(b); np=r['premium']+int(p)
   if nb<0 or np<0: self.c.rollback(); raise ValueError('Insufficient user credits')
   self.c.execute('UPDATE users SET basic=?,premium=? WHERE tg_id=?',(nb,np,u)); self.c.execute('INSERT INTO ledger(tg_id,basic_delta,premium_delta,kind,note,created_at) VALUES(?,?,?,?,?,?)',(u,b,p,kind,note,time.time())); self.c.commit(); return nb,np
 def reserve(self,u,kind,b,p,detail=''):
  op=uuid.uuid4().hex; now=time.time()
  with self.lock:
   self.c.execute('BEGIN IMMEDIATE'); r=self.c.execute('SELECT basic,premium FROM users WHERE tg_id=?',(u,)).fetchone()
   if not r: self.c.rollback(); raise ValueError('User not found')
   if r['basic']<b or r['premium']<p: self.c.rollback(); raise ValueError('Insufficient bot balance')
   self.c.execute('UPDATE users SET basic=basic-?,premium=premium-? WHERE tg_id=?',(b,p,u)); self.c.execute('INSERT INTO ledger(tg_id,basic_delta,premium_delta,kind,note,created_at) VALUES(?,?,?,?,?,?)',(u,-b,-p,kind+'_reserved',detail,now)); self.c.execute('INSERT INTO operations VALUES(?,?,?,?,?,?,?,?,?)',(op,u,kind,b,p,'pending',detail,now,now)); self.c.commit()
  return op
 def begin_inbound(self,u,kind,detail=''):
  op=uuid.uuid4().hex; now=time.time(); self.run('INSERT INTO operations VALUES(?,?,?,?,?,?,?,?,?)',(op,u,kind,0,0,'pending',detail,now,now)); return op
 def credit_inbound(self,op,b,p,detail='',kind='coupon_redeemed'):
  with self.lock:
   self.c.execute('BEGIN IMMEDIATE'); r=self.c.execute('SELECT * FROM operations WHERE op_id=?',(op,)).fetchone()
   if not r or r['status']!='pending': self.c.rollback(); return False
   self.c.execute('UPDATE users SET basic=basic+?,premium=premium+? WHERE tg_id=?',(b,p,r['tg_id'])); self.c.execute('INSERT INTO ledger(tg_id,basic_delta,premium_delta,kind,note,created_at) VALUES(?,?,?,?,?,?)',(r['tg_id'],b,p,kind,detail,time.time())); self.c.execute('UPDATE operations SET basic=?,premium=?,status="success",detail=?,updated_at=? WHERE op_id=?',(b,p,detail,time.time(),op)); self.c.commit(); return True
 def finish(self,op,status,detail=''): self.run('UPDATE operations SET status=?,detail=?,updated_at=? WHERE op_id=?',(status,detail,time.time(),op))
 def rollback_operation(self,op,detail=''):
  with self.lock:
   self.c.execute('BEGIN IMMEDIATE'); r=self.c.execute('SELECT * FROM operations WHERE op_id=?',(op,)).fetchone()
   if not r or r['status']!='pending': self.c.rollback(); return False
   self.c.execute('UPDATE users SET basic=basic+?,premium=premium+? WHERE tg_id=?',(r['basic'],r['premium'],r['tg_id'])); self.c.execute('INSERT INTO ledger(tg_id,basic_delta,premium_delta,kind,note,created_at) VALUES(?,?,?,?,?,?)',(r['tg_id'],r['basic'],r['premium'],r['kind']+'_rollback',detail,time.time())); self.c.execute('UPDATE operations SET status="failed",detail=?,updated_at=? WHERE op_id=?',(detail,time.time(),op)); self.c.commit(); return True
 def role(self,u):
  r=self.one('SELECT role,permissions FROM roles WHERE tg_id=?',(u,)); return (r['role'],json.loads(r['permissions'])) if r else ('user',[])
 def set_role(self,u,role,perms=None): self.run('INSERT OR REPLACE INTO roles VALUES(?,?,?)',(u,role,json.dumps(perms or [])))
 def allowed(self,u,perm,owner):
  if u==owner and owner: return True
  role,perms=self.role(u); return role in ('admin','reseller') and (perm in perms or '*' in perms)
 def setting(self,k,default=''):
  r=self.one('SELECT v FROM settings WHERE k=?',(k,)); return r['v'] if r else default
 def set_setting(self,k,v): self.run('INSERT OR REPLACE INTO settings VALUES(?,?)',(k,str(v)))
 def state(self,u):
  r=self.one('SELECT step,data FROM state WHERE tg_id=?',(u,)); return (r['step'],json.loads(r['data'])) if r else (None,{})
 def set_state(self,u,s,d=None): self.run('INSERT OR REPLACE INTO state VALUES(?,?,?)',(u,s,json.dumps(d or {})))
 def clear_state(self,u): self.run('DELETE FROM state WHERE tg_id=?',(u,))
 def ledger(self,u,limit=10): return self.all('SELECT * FROM ledger WHERE tg_id=? ORDER BY id DESC LIMIT ?',(u,limit))
 def save_coupon(self,u,code,b,p,kind,status='active'): self.run('INSERT OR IGNORE INTO coupon_records(tg_id,code,basic,premium,kind,status,created_at) VALUES(?,?,?,?,?,?,?)',(u,str(code),int(b),int(p),kind,status,time.time()))
 def coupons_for(self,u): return self.all('SELECT * FROM coupon_records WHERE tg_id=? ORDER BY id DESC LIMIT 50',(u,))
 def coupon_status(self,u,code,kind,status): self.run('UPDATE coupon_records SET status=? WHERE tg_id=? AND code=? AND kind=?',(status,u,str(code),kind))
 def add_group(self,u,gid,details): self.run('INSERT OR IGNORE INTO user_groups(tg_id,group_id,details,created_at) VALUES(?,?,?,?)',(u,str(gid),json.dumps(details,ensure_ascii=False),time.time()))
 def groups_for(self,u): return self.all('SELECT * FROM user_groups WHERE tg_id=? ORDER BY id DESC',(u,))
 def owns_group(self,u,gid): return bool(self.one('SELECT 1 FROM user_groups WHERE tg_id=? AND group_id=?',(u,str(gid))))
 def remove_group(self,u,gid): self.run('DELETE FROM user_groups WHERE tg_id=? AND group_id=?',(u,str(gid)))
 def user_ids(self): return [r['tg_id'] for r in self.all('SELECT tg_id FROM users WHERE banned=0')]
 def ban(self,u,flag): self.run('UPDATE users SET banned=? WHERE tg_id=?',(int(flag),u))
 def operations_pending(self): return self.all("SELECT * FROM operations WHERE status IN ('pending','uncertain') ORDER BY created_at")
