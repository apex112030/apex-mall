#!/usr/bin/env python3
"""EPMS V34 secure central API (stdlib only)."""
import os, json, sqlite3, hashlib, hmac, secrets, time, threading
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
from pathlib import Path

APP_DIR=Path(__file__).resolve().parent
DB=Path(os.environ.get('EPMS_DB','/data/epms_v34.sqlite3'))
DB.parent.mkdir(parents=True,exist_ok=True)
BOOT_USER=os.environ.get('EPMS_ADMIN_USER','admin')
BOOT_PASS=os.environ.get('EPMS_ADMIN_PASSWORD','')
BOOT_COMPANY=os.environ.get('EPMS_BOOTSTRAP_COMPANY','Benaa Misr')
TOKEN_TTL=8*3600

def conn():
 c=sqlite3.connect(DB,timeout=20); c.row_factory=sqlite3.Row; c.execute('PRAGMA foreign_keys=ON'); return c

def init():
 with conn() as c:
  c.executescript('''CREATE TABLE IF NOT EXISTS companies(id INTEGER PRIMARY KEY, name TEXT NOT NULL, code TEXT UNIQUE, active INTEGER DEFAULT 1, created_at INTEGER);
  CREATE TABLE IF NOT EXISTS branches(id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), name TEXT NOT NULL, code TEXT, created_at INTEGER);
  CREATE TABLE IF NOT EXISTS projects(id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), branch_id INTEGER, name TEXT NOT NULL, code TEXT, status TEXT DEFAULT 'active', created_at INTEGER);
  CREATE TABLE IF NOT EXISTS partners(id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), name TEXT NOT NULL, kind TEXT NOT NULL, email TEXT, phone TEXT, active INTEGER DEFAULT 1, created_at INTEGER);
  CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL, salt TEXT NOT NULL, role TEXT NOT NULL, company_id INTEGER, partner_id INTEGER, active INTEGER DEFAULT 1, created_at INTEGER);
  CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires_at INTEGER NOT NULL);
  CREATE TABLE IF NOT EXISTS records(id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL, project_id INTEGER, partner_id INTEGER, contract_id INTEGER, kind TEXT NOT NULL, number TEXT, status TEXT DEFAULT 'draft', data TEXT NOT NULL, created_by INTEGER, created_at INTEGER, updated_at INTEGER);
  CREATE TABLE IF NOT EXISTS approvals(id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL, record_id INTEGER NOT NULL REFERENCES records(id), step_no INTEGER NOT NULL, approver_role TEXT NOT NULL, decision TEXT DEFAULT 'pending', comment TEXT, decided_by INTEGER, decided_at INTEGER);
  CREATE TABLE IF NOT EXISTS sequences(company_id INTEGER NOT NULL, prefix TEXT NOT NULL, year INTEGER NOT NULL, last_no INTEGER NOT NULL, PRIMARY KEY(company_id,prefix,year));
  CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, user_id INTEGER, company_id INTEGER, action TEXT, entity TEXT, entity_id INTEGER, details TEXT, created_at INTEGER);
  CREATE TABLE IF NOT EXISTS app_state(company_id INTEGER NOT NULL, state_key TEXT NOT NULL, value_json TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1, updated_by INTEGER, updated_at INTEGER NOT NULL, PRIMARY KEY(company_id,state_key));
  CREATE INDEX IF NOT EXISTS ix_records_scope ON records(company_id,project_id,kind);
  CREATE INDEX IF NOT EXISTS ix_approvals_record ON approvals(record_id,step_no);''')
  if BOOT_PASS and not c.execute('SELECT 1 FROM users WHERE username=?',(BOOT_USER,)).fetchone():
   salt=secrets.token_bytes(16); ph=hashlib.pbkdf2_hmac('sha256',BOOT_PASS.encode(),salt,240000).hex()
   c.execute('INSERT INTO companies(name,code,created_at) VALUES(?,?,?)',(BOOT_COMPANY,'MAIN',int(time.time())))
   cid=c.execute('SELECT last_insert_rowid()').fetchone()[0]
   c.execute('INSERT INTO users(username,password_hash,salt,role,company_id,created_at) VALUES(?,?,?,?,?,?)',(BOOT_USER,ph,salt.hex(),'admin',cid,int(time.time())))

def audit(c,u,company,action,entity,eid,details=''):
 c.execute('INSERT INTO audit(user_id,company_id,action,entity,entity_id,details,created_at) VALUES(?,?,?,?,?,?,?)',(u['id'],company,action,entity,eid,details[:2000],int(time.time())))

def clean_user(r): return {k:r[k] for k in ('id','username','role','company_id','partner_id')}

class API(BaseHTTPRequestHandler):
 server_version='EPMS-V35'
 def log_message(self,*a): pass
 def sendj(self,status,obj):
  b=json.dumps(obj,ensure_ascii=False).encode(); self.send_response(status); self.send_header('Content-Type','application/json; charset=utf-8'); self.send_header('Content-Length',str(len(b))); self.send_header('Access-Control-Allow-Origin',os.environ.get('EPMS_CORS_ORIGIN','http://localhost:8080')); self.send_header('Vary','Origin'); self.send_header('Access-Control-Allow-Headers','Content-Type, Authorization'); self.send_header('Access-Control-Allow-Methods','GET, POST, PUT, DELETE, OPTIONS'); self.end_headers();
  try:self.wfile.write(b)
  except (BrokenPipeError,ConnectionResetError):pass
 def body(self):
  n=int(self.headers.get('Content-Length','0'));
  if n>15_000_000: raise ValueError('حجم الطلب يتجاوز 15 ميجابايت')
  return json.loads(self.rfile.read(n) or b'{}')
 def auth(self,c):
  token=self.headers.get('Authorization','').removeprefix('Bearer ').strip()
  if not token:return None
  row=c.execute('SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires_at>? AND u.active=1',(hashlib.sha256(token.encode()).hexdigest(),int(time.time()))).fetchone()
  return dict(row) if row else None
 def scope(self,u): return u['company_id']
 def do_OPTIONS(self): self.sendj(204,{})
 def do_GET(self): self.dispatch('GET')
 def do_POST(self): self.dispatch('POST')
 def do_PUT(self): self.dispatch('PUT')
 def do_DELETE(self): self.dispatch('DELETE')
 def dispatch(self,method):
  try:
   p=urlparse(self.path); path=p.path.strip('/').split('/'); q=parse_qs(p.query); data=self.body() if method in ('POST','PUT') else {}
   with conn() as c:
    if path==['health']: return self.sendj(200,{'ok':True,'service':'EPMS V35 Central API','database':'sqlite','features':['app-state','revision-control','migration','static-pwa']})
    if method=='GET' and (self.path=='/' or self.path=='/index.html' or self.path.startswith('/icons/') or self.path in ('/manifest.webmanifest','/sw.js')):
     rel='index.html' if self.path in ('/','/index.html') else self.path.lstrip('/')
     target=(APP_DIR/rel).resolve()
     if APP_DIR.resolve() not in target.parents and target!=APP_DIR.resolve(): return self.sendj(403,{'error':'غير مصرح'})
     if not target.is_file(): return self.sendj(404,{'error':'الملف غير موجود'})
     raw=target.read_bytes(); ctype='text/html; charset=utf-8' if target.suffix=='.html' else ('application/manifest+json' if target.suffix=='.webmanifest' else ('application/javascript; charset=utf-8' if target.suffix=='.js' else 'image/png'))
     self.send_response(200); self.send_header('Content-Type',ctype); self.send_header('Content-Length',str(len(raw))); self.send_header('Cache-Control','no-cache'); self.end_headers();
     try:self.wfile.write(raw)
     except (BrokenPipeError,ConnectionResetError):pass
     return
    if path==['api','v1','auth','login'] and method=='POST':
     r=c.execute('SELECT * FROM users WHERE username=? AND active=1',(str(data.get('username','')),)).fetchone()
     if not r or not hmac.compare_digest(hashlib.pbkdf2_hmac('sha256',str(data.get('password','')).encode(),bytes.fromhex(r['salt']),240000).hex(),r['password_hash']): return self.sendj(401,{'error':'بيانات الدخول غير صحيحة'})
     token=secrets.token_urlsafe(36); c.execute('INSERT INTO sessions VALUES(?,?,?)',(hashlib.sha256(token.encode()).hexdigest(),r['id'],int(time.time())+TOKEN_TTL)); return self.sendj(200,{'token':token,'expires_in':TOKEN_TTL,'user':clean_user(r)})
    u=self.auth(c)
    if not u:return self.sendj(401,{'error':'يلزم تسجيل الدخول'})
    if path==['api','v1','auth','me']: return self.sendj(200,{'user':clean_user(u)})
    if path==['api','v1','auth','logout'] and method=='POST':
     tok=self.headers.get('Authorization','').removeprefix('Bearer ').strip(); c.execute('DELETE FROM sessions WHERE token_hash=?',(hashlib.sha256(tok.encode()).hexdigest(),)); return self.sendj(200,{'ok':True})
    if u['role']=='partner' and path[0:2]!=['api','v1']: return self.sendj(403,{'error':'غير مصرح'})
    if len(path)>=3 and path[:2]==['api','v1']:
     resource=path[2]; company=u['company_id']; rid=int(path[3]) if len(path)>3 and path[3].isdigit() else None
     if u['role']=='partner' and resource in ('branches','users','audit'): return self.sendj(403,{'error':'غير مصرح'})
     if resource=='companies' and method=='GET':
      rows=c.execute('SELECT * FROM companies WHERE id=?' if u['role']!='superadmin' else 'SELECT * FROM companies',(company,) if u['role']!='superadmin' else ()).fetchall(); return self.sendj(200,[dict(x) for x in rows])
     if resource in ('branches','projects','partners'):
      table=resource; allowed={'admin','manager','superadmin'}
      if method in ('POST','PUT','DELETE') and u['role'] not in allowed:return self.sendj(403,{'error':'صلاحيات غير كافية'})
      if method=='GET':
       if u['role']=='partner' and table=='partners': rows=c.execute('SELECT * FROM partners WHERE id=? AND company_id=?',(u['partner_id'],company)).fetchall()
       elif u['role']=='partner' and table=='projects': rows=c.execute('SELECT DISTINCT p.* FROM projects p JOIN records r ON r.project_id=p.id WHERE r.partner_id=? AND p.company_id=?',(u['partner_id'],company)).fetchall()
       else: rows=c.execute(f'SELECT * FROM {table} WHERE company_id=? ORDER BY id DESC',(company,)).fetchall()
       return self.sendj(200,[dict(x) for x in rows])
      if method=='POST':
       fields={'branches':['name','code'],'projects':['name','code','branch_id','status'],'partners':['name','kind','email','phone']}[table]; vals=[data.get(k) for k in fields]; cols=','.join(['company_id']+fields); marks=','.join(['?']*(len(fields)+1)); cur=c.execute(f'INSERT INTO {table}({cols},created_at) VALUES({marks},?)',[company]+vals+[int(time.time())]); eid=cur.lastrowid; audit(c,u,company,'create',table,eid); return self.sendj(201,{'id':eid})
      if method=='PUT' and rid:
       fields={'branches':['name','code'],'projects':['name','code','branch_id','status'],'partners':['name','kind','email','phone']}[table]; sets=','.join(k+'=?' for k in fields); cur=c.execute(f'UPDATE {table} SET {sets} WHERE id=? AND company_id=?',[data.get(k) for k in fields]+[rid,company]); audit(c,u,company,'update',table,rid); return self.sendj(200,{'updated':cur.rowcount})
      if method=='DELETE' and rid:
       cur=c.execute(f'DELETE FROM {table} WHERE id=? AND company_id=?',(rid,company)); audit(c,u,company,'delete',table,rid); return self.sendj(200,{'deleted':cur.rowcount})
     if resource=='users':
      if u['role'] not in ('admin','superadmin'): return self.sendj(403,{'error':'صلاحيات غير كافية'})
      if method=='GET':
       rows=c.execute('SELECT id,username,role,company_id,partner_id,active,created_at FROM users WHERE company_id=? ORDER BY id DESC',(company,)).fetchall(); return self.sendj(200,[dict(x) for x in rows])
      if method=='POST':
       username=str(data.get('username','')).strip(); password=str(data.get('password','')); role=str(data.get('role','viewer'))
       if not username or len(password)<12 or role not in ('admin','manager','engineer','finance','procurement','viewer','partner'): return self.sendj(400,{'error':'اسم المستخدم مطلوب وكلمة المرور 12 حرفاً على الأقل ودور صالح'})
       salt=secrets.token_bytes(16); ph=hashlib.pbkdf2_hmac('sha256',password.encode(),salt,240000).hex()
       cur=c.execute('INSERT INTO users(username,password_hash,salt,role,company_id,partner_id,created_at) VALUES(?,?,?,?,?,?,?)',(username,ph,salt.hex(),role,company,data.get('partner_id'),int(time.time()))); audit(c,u,company,'create','users',cur.lastrowid,username); return self.sendj(201,{'id':cur.lastrowid})
     if resource=='state':
      if u['role']=='partner': return self.sendj(403,{'error':'بوابة الشريك لا تتيح مخزن بيانات النظام'})
      if len(path)==3 and method=='GET':
       rows=c.execute('SELECT state_key,revision,updated_at FROM app_state WHERE company_id=? ORDER BY state_key',(company,)).fetchall()
       return self.sendj(200,[dict(x) for x in rows])
      if len(path)>=4:
       key='/'.join(path[3:])
       if not key or len(key)>240 or any(ord(ch)<32 for ch in key): return self.sendj(400,{'error':'مفتاح بيانات غير صالح'})
       if method=='GET':
        row=c.execute('SELECT value_json,revision,updated_at FROM app_state WHERE company_id=? AND state_key=?',(company,key)).fetchone()
        if not row:return self.sendj(200,{'found':False,'key':key,'revision':0,'value':None})
        return self.sendj(200,{'found':True,'key':key,'revision':row['revision'],'updated_at':row['updated_at'],'value':json.loads(row['value_json'])})
       if method=='PUT':
        raw=json.dumps(data.get('value'),ensure_ascii=False,separators=(',',':'))
        if len(raw.encode('utf-8'))>12_000_000:return self.sendj(413,{'error':'حجم البيانات أكبر من الحد المسموح'})
        old=c.execute('SELECT revision FROM app_state WHERE company_id=? AND state_key=?',(company,key)).fetchone()
        current=old['revision'] if old else 0
        expected=data.get('expected_revision')
        if expected is not None and int(expected)!=current:return self.sendj(409,{'error':'تعارض تحديث: توجد نسخة أحدث على الخادم','current_revision':current})
        rev=current+1; now=int(time.time())
        c.execute('INSERT INTO app_state(company_id,state_key,value_json,revision,updated_by,updated_at) VALUES(?,?,?,?,?,?) ON CONFLICT(company_id,state_key) DO UPDATE SET value_json=excluded.value_json,revision=excluded.revision,updated_by=excluded.updated_by,updated_at=excluded.updated_at',(company,key,raw,rev,u['id'],now))
        audit(c,u,company,'state_write','app_state',None,key[:500])
        return self.sendj(200,{'ok':True,'key':key,'revision':rev,'updated_at':now})
     if resource=='records':
      if method=='GET':
       rows=c.execute('SELECT * FROM records WHERE company_id=? AND (? IS NULL OR partner_id=?) ORDER BY id DESC',(company,None if u['role']!='partner' else u['partner_id'],None if u['role']!='partner' else u['partner_id'])).fetchall(); out=[]
       for r in rows:
        d=dict(r); d['data']=json.loads(d['data']); out.append(d)
       return self.sendj(200,out)
      if method=='POST':
       if u['role']=='partner' and (not u['partner_id'] or int(data.get('partner_id') or 0)!=u['partner_id']): return self.sendj(403,{'error':'لا يمكن إنشاء معاملة لشريك آخر'})
       kind=str(data.get('kind','')); prefix={'contract':'CON','request':'REQ','certificate':'IPC','invoice':'INV','material_approval':'MAT','drawing_approval':'DRW'}.get(kind,'DOC'); year=time.localtime().tm_year
       row=c.execute('SELECT last_no FROM sequences WHERE company_id=? AND prefix=? AND year=?',(company,prefix,year)).fetchone(); num=(row['last_no'] if row else 0)+1
       c.execute('INSERT INTO sequences(company_id,prefix,year,last_no) VALUES(?,?,?,?) ON CONFLICT(company_id,prefix,year) DO UPDATE SET last_no=excluded.last_no',(company,prefix,year,num))
       number=f'{prefix}-{year}-{num:05d}'; cur=c.execute('INSERT INTO records(company_id,project_id,partner_id,contract_id,kind,number,status,data,created_by,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)',(company,data.get('project_id'),data.get('partner_id'),data.get('contract_id'),kind,number,'draft',json.dumps(data.get('data',{}),ensure_ascii=False),u['id'],int(time.time()),int(time.time()))); eid=cur.lastrowid; audit(c,u,company,'create','records',eid,number); return self.sendj(201,{'id':eid,'number':number})
     if resource=='approvals':
      if method=='GET':
       rows=c.execute('SELECT a.*,r.kind,r.number,r.project_id FROM approvals a JOIN records r ON r.id=a.record_id WHERE a.company_id=? AND (? IS NULL OR r.partner_id=?) ORDER BY a.record_id,a.step_no',(company,None if u['role']!='partner' else u['partner_id'],None if u['role']!='partner' else u['partner_id'])).fetchall(); return self.sendj(200,[dict(x) for x in rows])
      if method=='POST' and u['role'] in ('admin','manager'):
       rid=int(data['record_id']); steps=data.get('steps',[])
       if not c.execute('SELECT 1 FROM records WHERE id=? AND company_id=?',(rid,company)).fetchone(): return self.sendj(404,{'error':'المعاملة غير موجودة'})
       for i,s in enumerate(steps,1): c.execute('INSERT INTO approvals(company_id,record_id,step_no,approver_role) VALUES(?,?,?,?)',(company,rid,i,s['role']))
       audit(c,u,company,'route','approvals',rid); return self.sendj(201,{'steps':len(steps)})
     if resource=='approvals' and rid and method=='PUT':
      a=c.execute('SELECT * FROM approvals WHERE id=? AND company_id=?',(rid,company)).fetchone()
      if not a:return self.sendj(404,{'error':'الاعتماد غير موجود'})
      if a['decision']!='pending':return self.sendj(409,{'error':'تم اتخاذ قرار مسبقاً'})
      earlier=c.execute("SELECT 1 FROM approvals WHERE record_id=? AND step_no<? AND decision!='approved' LIMIT 1",(a['record_id'],a['step_no'])).fetchone()
      if earlier:return self.sendj(409,{'error':'يجب إكمال مراحل الاعتماد السابقة أولاً'})
      if u['role'] not in ('admin','manager') and u['role']!=a['approver_role']:return self.sendj(403,{'error':'غير مصرح لهذه المرحلة'})
      decision=data.get('decision');
      if decision not in ('approved','rejected'):return self.sendj(400,{'error':'قرار غير صالح'})
      c.execute('UPDATE approvals SET decision=?,comment=?,decided_by=?,decided_at=? WHERE id=?',(decision,str(data.get('comment','')),u['id'],int(time.time()),rid)); audit(c,u,company,decision,'approvals',rid); return self.sendj(200,{'ok':True})
     if resource=='audit' and method=='GET' and u['role'] in ('admin','manager','superadmin'):
      rows=c.execute('SELECT * FROM audit WHERE company_id=? ORDER BY id DESC LIMIT 500',(company,)).fetchall(); return self.sendj(200,[dict(x) for x in rows])
    return self.sendj(404,{'error':'المسار غير موجود'})
  except Exception as e:
   self.sendj(400,{'error':'تعذر تنفيذ الطلب','detail':str(e)[:300]})

if __name__=='__main__':
 if not BOOT_PASS: raise SystemExit('Set EPMS_ADMIN_PASSWORD before starting; refusing insecure default.')
 init(); host=os.environ.get('EPMS_HOST','0.0.0.0'); port=int(os.environ.get('EPMS_PORT','8080')); print(f'EPMS V35 API listening on {host}:{port}; DB={DB}'); ThreadingHTTPServer((host,port),API).serve_forever()
