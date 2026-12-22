import os
import time
import uuid
import hashlib
import hmac
import json
import threading
import random
from pathlib import Path
from contextlib import asynccontextmanager

import httpx
import jwt
from fastapi import FastAPI, Request, HTTPException, UploadFile, File, Response
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine, text, event
from prometheus_client import Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST

S = os.getenv('SERVICE', 'auth')
NODE = os.getenv('NODE_ID', os.getenv('HOSTNAME', 'storage-0'))
ROOT = Path(os.getenv('DATA_DIR', '/tmp/cloudstore'))
ROOT.mkdir(parents=True, exist_ok=True)
DB = create_engine(os.getenv('DATABASE_URL', f'sqlite:///{ROOT}/{S}.db'), pool_pre_ping=True)
if DB.dialect.name == 'sqlite':
    @event.listens_for(DB, 'connect')
    def sqlite_pragmas(connection, _):
        connection.execute('PRAGMA foreign_keys=ON')
        connection.execute('PRAGMA busy_timeout=5000')
SECRET = os.getenv('JWT_SECRET', 'local-demo-secret-change-me')
INTERNAL = os.getenv('INTERNAL_KEY', 'local-internal-change-me')
URL = {s: os.getenv(s.upper()+'_URL', 'http://'+s+':8000') for s in ['auth','metadata','registry','replication']}
FACTOR = int(os.getenv('REPLICATION_FACTOR','2'))
CHUNK = int(os.getenv('CHUNK_SIZE','1048576'))
HEARTBEAT = int(os.getenv('HEARTBEAT_SECONDS','5'))
TIMEOUT = int(os.getenv('NODE_TIMEOUT','15'))
MAX_FILE = int(os.getenv('MAX_FILE_BYTES','52428800'))
REQ = Counter('cloudstore_requests_total','HTTP requests',['service','method','status'])
LAT = Histogram('cloudstore_request_seconds','Request latency',['service'])
REPAIR = Counter('cloudstore_repairs_total','Repair results',['result'])
SCHEMAS = {
'auth': ['CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,name TEXT NOT NULL,email TEXT UNIQUE NOT NULL,password_hash TEXT NOT NULL,role TEXT NOT NULL,created_at DOUBLE PRECISION NOT NULL)', 'CREATE TABLE IF NOT EXISTS refresh_tokens(id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),token_hash TEXT UNIQUE NOT NULL,expires_at DOUBLE PRECISION NOT NULL)'],
'metadata': ['CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,filename TEXT NOT NULL,size BIGINT NOT NULL,status TEXT NOT NULL,created_at DOUBLE PRECISION NOT NULL)', 'CREATE TABLE IF NOT EXISTS chunks(id TEXT PRIMARY KEY,file_id TEXT NOT NULL REFERENCES files(id) ON DELETE CASCADE,chunk_no INTEGER NOT NULL,hash TEXT NOT NULL,size BIGINT NOT NULL,UNIQUE(file_id,chunk_no))', 'CREATE TABLE IF NOT EXISTS chunk_locations(id TEXT PRIMARY KEY,chunk_id TEXT NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,node_id TEXT NOT NULL,UNIQUE(chunk_id,node_id))','CREATE INDEX IF NOT EXISTS locations_node ON chunk_locations(node_id)','CREATE INDEX IF NOT EXISTS files_owner ON files(owner_id)'],
'storage': ['CREATE TABLE IF NOT EXISTS objects(chunk_id TEXT PRIMARY KEY,path TEXT NOT NULL,size BIGINT NOT NULL,hash TEXT NOT NULL)','CREATE TABLE IF NOT EXISTS chaos_rules(id TEXT PRIMARY KEY,type TEXT UNIQUE NOT NULL,value DOUBLE PRECISION NOT NULL,enabled INTEGER NOT NULL)'],
'registry': ['CREATE TABLE IF NOT EXISTS nodes(id TEXT PRIMARY KEY,name TEXT NOT NULL,base_url TEXT NOT NULL,last_seen DOUBLE PRECISION NOT NULL,status TEXT NOT NULL,used_bytes BIGINT NOT NULL)'],
'replication': ['CREATE TABLE IF NOT EXISTS replication_policies(id TEXT PRIMARY KEY,default_factor INTEGER NOT NULL)','CREATE TABLE IF NOT EXISTS replication_tasks(id TEXT PRIMARY KEY,chunk_id TEXT NOT NULL,source_node TEXT NOT NULL,target_node TEXT NOT NULL,status TEXT NOT NULL,attempts INTEGER NOT NULL,created_at DOUBLE PRECISION NOT NULL,UNIQUE(chunk_id,target_node))']}

def run(sql, **p):
    with DB.begin() as c:
        r=c.execute(text(sql),p)
        return [dict(x) for x in r.mappings()] if r.returns_rows else r.rowcount

def one(sql, **p):
    rows=run(sql,**p)
    return rows[0] if rows else None

def uid(): return str(uuid.uuid4())
def digest(b): return hashlib.sha256(b).hexdigest()
def fail(status, code): raise HTTPException(status,code)
def internal(r):
    if not hmac.compare_digest(r.headers.get('x-internal-key',''), INTERNAL): fail(403,'FORBIDDEN')
def call(base,method,path,**kw):
    headers=kw.pop('headers',{})
    headers['x-internal-key']=INTERNAL
    try:
        r=httpx.request(method, URL.get(base,base)+path,headers=headers,timeout=8,**kw)
        r.raise_for_status()
        return r
    except httpx.HTTPError as e: raise HTTPException(503,'DEPENDENCY_UNAVAILABLE') from e

def api(base,method,path,**kw): return call(base,method,path,**kw).json()['data']
def actor(r): return api('auth','GET','/auth/verify',headers={'authorization':r.headers.get('authorization','')})['user_id']
def password(p,salt): return hashlib.pbkdf2_hmac('sha256',p.encode(),bytes.fromhex(salt),310000).hex()
def issue(user):
    token=jwt.encode({'sub':user['id'],'role':user['role'],'exp':int(time.time())+900},SECRET,algorithm='HS256')
    refresh=uid()+uid()
    run('INSERT INTO refresh_tokens VALUES(:id,:u,:h,:e)',id=uid(),u=user['id'],h=digest(refresh.encode()),e=time.time()+604800)
    return {'user_id':user['id'],'token':token,'refresh_token':refresh}

def init():
    for _ in range(40):
        try:
            with DB.begin() as c:
                if DB.dialect.name=='postgresql': c.execute(text('SELECT pg_advisory_xact_lock(747474)'))
                for sql in SCHEMAS[S]: c.execute(text(sql))
                if S=='replication': c.execute(text("INSERT INTO replication_policies VALUES('default',:f) ON CONFLICT(id) DO NOTHING"),{'f':FACTOR})
            return
        except Exception:
            time.sleep(1)
    raise RuntimeError('Database initialization failed')

stop=threading.Event()
def background():
    while not stop.is_set():
        try:
            if S=='storage':
                payload={'id':NODE,'name':NODE,'base_url':os.getenv('NODE_URL',f'http://{NODE}.storage:8000'),'used_bytes':one('SELECT COALESCE(SUM(size),0) AS n FROM objects')['n']}
                api('registry','POST','/nodes/register',json=payload)
                while not stop.wait(HEARTBEAT):
                    payload['used_bytes']=one('SELECT COALESCE(SUM(size),0) AS n FROM objects')['n']
                    api('registry','POST',f'/nodes/{NODE}/heartbeat',json=payload)
            elif S=='registry':
                run("UPDATE nodes SET status='DOWN' WHERE last_seen<:t AND status='UP'",t=time.time()-TIMEOUT)
                for n in run("SELECT id FROM nodes WHERE status='DOWN'"):
                    try: api('replication','POST','/replication/node-down',json={'node_id':n['id']})
                    except Exception: pass
        except Exception as e: print(json.dumps({'service':S,'background_error':str(e)}),flush=True)
        stop.wait(2 if S=='registry' else HEARTBEAT)

@asynccontextmanager
async def lifespan(app):
    init(); stop.clear()
    if S in ('storage','registry') and os.getenv('DISABLE_BACKGROUND')!='1': threading.Thread(target=background,daemon=True).start()
    yield
    stop.set()
app=FastAPI(title='CloudStore '+S,lifespan=lifespan)

@app.middleware('http')
async def observe(r, next_call):
    start=time.monotonic(); r.state.rid=r.headers.get('x-request-id',uid())
    try: resp=await next_call(r)
    except Exception: resp=JSONResponse({'success':False,'error':{'code':'INTERNAL_ERROR','message':'Internal error','details':{}},'meta':{'service':S,'request_id':r.state.rid}},500)
    REQ.labels(S,r.method,str(resp.status_code)).inc(); LAT.labels(S).observe(time.monotonic()-start)
    resp.headers['x-request-id']=r.state.rid
    print(json.dumps({'service':S,'request_id':r.state.rid,'method':r.method,'path':r.url.path,'status':resp.status_code,'duration_ms':round((time.monotonic()-start)*1000,2)}),flush=True)
    return resp

def ok(r,data): return {'success':True,'data':data,'meta':{'service':S,'request_id':r.state.rid}}
@app.exception_handler(HTTPException)
async def errors(r,e): return JSONResponse({'success':False,'error':{'code':str(e.detail),'message':str(e.detail),'details':{}},'meta':{'service':S,'request_id':r.state.rid}},e.status_code)
from fastapi.exceptions import RequestValidationError
@app.exception_handler(RequestValidationError)
async def validation(r,e): return JSONResponse({'success':False,'error':{'code':'VALIDATION_ERROR','message':'Invalid request','details':{}},'meta':{'service':S,'request_id':r.state.rid}},422)
@app.get('/health')
def health(r:Request): return ok(r,{'status':'UP'})
@app.get('/ready')
def ready(r:Request):
    if (ROOT/'not-ready').exists(): fail(503,'NOT_READY')
    try: run('SELECT 1')
    except Exception: fail(503,'DB_UNAVAILABLE')
    return ok(r,{'status':'READY'})
@app.get('/metrics')
def metrics(): return Response(generate_latest(),media_type=CONTENT_TYPE_LATEST)

if S=='auth':
    @app.post('/auth/register')
    def register(r:Request,b:dict):
        email=str(b.get('email','')).strip().lower(); p=str(b.get('password','')); name=str(b.get('name','')).strip()
        if '@' not in email or len(p)<8 or not name: fail(400,'INVALID_REGISTRATION')
        if one('SELECT id FROM users WHERE email=:e',e=email): fail(409,'EMAIL_EXISTS')
        salt=os.urandom(16).hex(); user={'id':uid(),'role':'user'}
        from sqlalchemy.exc import IntegrityError
        try: run('INSERT INTO users VALUES(:id,:n,:e,:p,:role,:t)',id=user['id'],n=name,e=email,p=salt+':'+password(p,salt),role='user',t=time.time())
        except IntegrityError: fail(409,'EMAIL_EXISTS')
        return ok(r,issue(user))
    @app.post('/auth/login')
    def login(r:Request,b:dict):
        u=one('SELECT * FROM users WHERE email=:e',e=str(b.get('email','')).lower())
        if not u: fail(401,'INVALID_CREDENTIALS')
        salt,h=u['password_hash'].split(':')
        if not hmac.compare_digest(h,password(str(b.get('password','')),salt)): fail(401,'INVALID_CREDENTIALS')
        return ok(r,issue(u))
    @app.get('/auth/verify')
    def verify(r:Request):
        try:
            scheme,token=r.headers.get('authorization','').split(' ',1)
            if scheme.lower()!='bearer': raise ValueError()
            c=jwt.decode(token,SECRET,algorithms=['HS256'],options={'require':['exp','sub']})
            return ok(r,{'user_id':c['sub'],'role':c['role']})
        except (ValueError,jwt.PyJWTError,KeyError): fail(401,'INVALID_TOKEN')
    @app.post('/auth/refresh')
    def refresh(r:Request,b:dict):
        h=digest(str(b.get('refresh_token','')).encode())
        with DB.begin() as c:
            row=c.execute(text('DELETE FROM refresh_tokens WHERE token_hash=:h AND expires_at>:t RETURNING user_id'),{'h':h,'t':time.time()}).mappings().first()
        if not row: fail(401,'INVALID_REFRESH')
        return ok(r,issue(one('SELECT * FROM users WHERE id=:id',id=row['user_id'])))

if S=='storage':
    def chaos():
        for rule in run('SELECT * FROM chaos_rules WHERE enabled=1'):
            if rule['type']=='latency': time.sleep(rule['value']/1000)
            if rule['type']=='error-rate' and random.random()<rule['value']: fail(503,'CHAOS_INJECTED')
    def path_for(cid):
        try: return ROOT/str(uuid.UUID(cid))
        except ValueError: fail(400,'INVALID_CHUNK_ID')
    @app.put('/objects/{cid}')
    def put(r:Request,cid:str,b:bytes=__import__('fastapi').Body(...,media_type='application/octet-stream')):
        internal(r); chaos(); p=path_for(cid); h=digest(b)
        if len(b)>CHUNK: fail(413,'CHUNK_TOO_LARGE')
        if r.headers.get('x-chunk-hash')!=h: fail(422,'HASH_MISMATCH')
        tmp=ROOT/(uid()+'.tmp'); tmp.write_bytes(b); os.replace(tmp,p)
        run('INSERT INTO objects VALUES(:i,:p,:s,:h) ON CONFLICT(chunk_id) DO UPDATE SET path=excluded.path,size=excluded.size,hash=excluded.hash',i=cid,p=str(p),s=len(b),h=h)
        return ok(r,{'chunk_id':cid,'hash':h})
    @app.get('/objects/{cid}')
    def get(r:Request,cid:str):
        internal(r); chaos(); p=path_for(cid); obj=one('SELECT * FROM objects WHERE chunk_id=:i',i=cid)
        if not obj or not p.exists(): fail(404,'CHUNK_NOT_FOUND')
        b=p.read_bytes()
        if digest(b)!=obj['hash']: fail(422,'CORRUPT_CHUNK')
        return Response(b,media_type='application/octet-stream',headers={'x-chunk-hash':obj['hash']})
    @app.delete('/objects/{cid}')
    def delete(r:Request,cid:str):
        internal(r); chaos(); path_for(cid).unlink(missing_ok=True); run('DELETE FROM objects WHERE chunk_id=:i',i=cid); return ok(r,{})
    @app.post('/chaos/{kind}')
    def inject(r:Request,kind:str,b:dict):
        internal(r)
        if kind not in ('latency','error-rate'): fail(404,'INVALID_RULE')
        v=float(b.get('value',-1))
        if not 0<=v<=(5000 if kind=='latency' else 1): fail(400,'INVALID_VALUE')
        run('INSERT INTO chaos_rules VALUES(:i,:k,:v,1) ON CONFLICT(type) DO UPDATE SET value=excluded.value,enabled=1',i=uid(),k=kind,v=v); return ok(r,{'type':kind,'value':v})
    @app.delete('/chaos')
    def clear(r:Request): internal(r); run('DELETE FROM chaos_rules'); return ok(r,{})

if S=='registry':
    @app.post('/nodes/register')
    def register_node(r:Request,b:dict):
        internal(r); run("INSERT INTO nodes VALUES(:i,:n,:u,:t,'UP',:s) ON CONFLICT(id) DO UPDATE SET name=excluded.name,base_url=excluded.base_url,last_seen=excluded.last_seen,status='UP',used_bytes=excluded.used_bytes",i=b['id'],n=b['name'],u=b['base_url'],t=time.time(),s=b.get('used_bytes',0)); return ok(r,{})
    @app.post('/nodes/{nid}/heartbeat')
    def heartbeat(r:Request,nid:str,b:dict):
        internal(r)
        if not run("UPDATE nodes SET last_seen=:t,status='UP',used_bytes=:s WHERE id=:i",t=time.time(),s=b.get('used_bytes',0),i=nid): fail(404,'UNKNOWN_NODE')
        return ok(r,{})
    @app.get('/nodes')
    def nodes(r:Request,status:str='UP'):
        internal(r); return ok(r,run('SELECT * FROM nodes WHERE status=:s ORDER BY used_bytes,id',s=status) if status!='ALL' else run('SELECT * FROM nodes ORDER BY id'))

def healthy(): return {n['id']:n for n in api('registry','GET','/nodes?status=UP')}
def locations(cid): return run('SELECT node_id FROM chunk_locations WHERE chunk_id=:i',i=cid)
def owned(fid,owner):
    f=one('SELECT * FROM files WHERE id=:i AND owner_id=:o',i=fid,o=owner)
    if not f: fail(404,'FILE_NOT_FOUND')
    return f

def copy_to(node,cid,b,h): return api(node['base_url'],'PUT',f'/objects/{cid}',content=b,headers={'content-type':'application/octet-stream','x-chunk-hash':h})
def read_from(node,cid,h):
    b=call(node['base_url'],'GET',f'/objects/{cid}').content
    if digest(b)!=h: fail(422,'HASH_MISMATCH')
    return b

if S=='metadata':
    @app.post('/files')
    def upload(r:Request,file:UploadFile=File(...)):
        owner=actor(r); fid=uid(); total=0; count=0; written=[]
        run("INSERT INTO files VALUES(:i,:o,:n,0,'UPLOADING',:t)",i=fid,o=owner,n=Path(file.filename or 'file').name,t=time.time())
        try:
            while b:=file.file.read(CHUNK):
                total+=len(b)
                if total>MAX_FILE: fail(413,'FILE_TOO_LARGE')
                cid=uid(); h=digest(b); nodes=healthy(); plan=api('replication','POST','/replication/plan',json={'chunk_id':cid,'size':len(b)})['target_nodes']
                run('INSERT INTO chunks VALUES(:i,:f,:n,:h,:s)',i=cid,f=fid,n=count,h=h,s=len(b))
                for nid in plan:
                    copy_to(nodes[nid],cid,b,h); written.append((nodes[nid],cid)); run('INSERT INTO chunk_locations VALUES(:i,:c,:n)',i=uid(),c=cid,n=nid)
                count+=1
            run("UPDATE files SET size=:s,status='AVAILABLE' WHERE id=:i",s=total,i=fid)
        except Exception:
            for n,c in written:
                try: call(n['base_url'],'DELETE',f'/objects/{c}')
                except Exception: pass
            run("UPDATE files SET status='FAILED' WHERE id=:i",i=fid); raise
        return ok(r,{'file_id':fid,'chunks':count,'replication_factor':FACTOR,'status':'AVAILABLE'})
    @app.get('/files')
    def listing(r:Request): return ok(r,run('SELECT * FROM files WHERE owner_id=:o ORDER BY created_at DESC',o=actor(r)))
    @app.get('/files/{fid}')
    def detail(r:Request,fid:str):
        f=owned(fid,actor(r)); f['chunks']=run('SELECT * FROM chunks WHERE file_id=:f ORDER BY chunk_no',f=fid)
        for c in f['chunks']: c['replicas']=locations(c['id'])
        return ok(r,f)
    @app.get('/files/{fid}/download')
    def download(r:Request,fid:str):
        f=owned(fid,actor(r))
        if f['status']!='AVAILABLE': fail(409,'FILE_NOT_AVAILABLE')
        nodes=healthy(); output=bytearray()
        for c in run('SELECT * FROM chunks WHERE file_id=:f ORDER BY chunk_no',f=fid):
            for loc in locations(c['id']):
                try:
                    if loc['node_id'] in nodes: output.extend(read_from(nodes[loc['node_id']],c['id'],c['hash'])); break
                except Exception: continue
            else: fail(503,'NO_HEALTHY_REPLICA')
        from urllib.parse import quote
        return Response(bytes(output),media_type='application/octet-stream',headers={'content-disposition':"attachment; filename*=UTF-8''"+quote(f['filename'])})
    @app.delete('/files/{fid}')
    def delete_file(r:Request,fid:str):
        owned(fid,actor(r)); run("UPDATE files SET status='DELETING' WHERE id=:i",i=fid); nodes={n['id']:n for n in api('registry','GET','/nodes?status=ALL')}
        for c in run('SELECT * FROM chunks WHERE file_id=:f',f=fid):
            for loc in locations(c['id']):
                n=nodes.get(loc['node_id'])
                if not n: fail(503,'NODE_UNKNOWN')
                call(n['base_url'],'DELETE',f"/objects/{c['id']}")
                run('DELETE FROM chunk_locations WHERE chunk_id=:c AND node_id=:n',c=c['id'],n=n['id'])
        with DB.begin() as conn:
            conn.execute(text('DELETE FROM chunks WHERE file_id=:f'),{'f':fid}); conn.execute(text('DELETE FROM files WHERE id=:f'),{'f':fid})
        return ok(r,{})
    @app.get('/chunks')
    def chunks(r:Request,node_id:str=''):
        internal(r); q="SELECT c.* FROM chunks c JOIN files f ON f.id=c.file_id WHERE f.status='AVAILABLE'"
        rows=run(q+(' AND EXISTS(SELECT 1 FROM chunk_locations l WHERE l.chunk_id=c.id AND l.node_id=:n)' if node_id else ''),**({'n':node_id} if node_id else {}))
        for c in rows: c['replicas']=[x['node_id'] for x in locations(c['id'])]
        return ok(r,rows)
    @app.get('/chunks/{cid}/replicas')
    def replicas(r:Request,cid:str): internal(r); return ok(r,locations(cid))
    @app.put('/chunks/{cid}/replicas')
    def update(r:Request,cid:str,b:dict):
        internal(r)
        with DB.begin() as c:
            f=c.execute(text("SELECT f.status FROM files f JOIN chunks k ON k.file_id=f.id WHERE k.id=:i"),{'i':cid}).first()
            if not f or f[0]!='AVAILABLE': fail(409,'CHUNK_NOT_AVAILABLE')
            if b.get('add'): c.execute(text('INSERT INTO chunk_locations VALUES(:i,:c,:n) ON CONFLICT(chunk_id,node_id) DO NOTHING'),{'i':uid(),'c':cid,'n':b['add']})
            if b.get('remove'): c.execute(text('DELETE FROM chunk_locations WHERE chunk_id=:c AND node_id=:n'),{'c':cid,'n':b['remove']})
        return ok(r,{})

if S=='replication':
    @app.post('/replication/plan')
    def plan(r:Request,b:dict):
        internal(r); nodes=list(healthy()); f=one("SELECT default_factor FROM replication_policies WHERE id='default'")['default_factor']
        if len(nodes)<f: fail(503,'INSUFFICIENT_NODES')
        offset=int(digest(str(b['chunk_id']).encode()),16)%len(nodes); nodes=nodes[offset:]+nodes[:offset]
        return ok(r,{'chunk_id':b['chunk_id'],'target_nodes':nodes[:f]})
    def repair(down):
        nodes=healthy(); results=[]
        for c in api('metadata','GET','/chunks',params={'node_id':down}):
            live=[n for n in c['replicas'] if n in nodes and n!=down]; candidates=[n for n in nodes if n not in c['replicas'] and n!=down]
            if len(live)>=FACTOR:
                api('metadata','PUT',f"/chunks/{c['id']}/replicas",json={'remove':down}); continue
            if not live or not candidates: REPAIR.labels('blocked').inc(); continue
            target=candidates[0]; cid=c['id']; task=uid()
            run("INSERT INTO replication_tasks VALUES(:i,:c,:s,:n,'RUNNING',1,:t) ON CONFLICT(chunk_id,target_node) DO UPDATE SET source_node=excluded.source_node,status='RUNNING',attempts=replication_tasks.attempts+1",i=task,c=cid,s=live[0],n=target,t=time.time())
            try:
                for source in live:
                    try: b=read_from(nodes[source],cid,c['hash']); break
                    except Exception: continue
                else: fail(503,'NO_VALID_SOURCE')
                copy_to(nodes[target],cid,b,c['hash']); api('metadata','PUT',f'/chunks/{cid}/replicas',json={'add':target,'remove':down}); status='DONE'; REPAIR.labels('done').inc()
            except Exception: status='FAILED'; REPAIR.labels('failed').inc()
            run('UPDATE replication_tasks SET status=:s WHERE chunk_id=:c AND target_node=:n',s=status,c=cid,n=target); results.append({'chunk_id':cid,'status':status})
        return results
    @app.post('/replication/node-down')
    def node_down(r:Request,b:dict):
        internal(r)
        # Serialize repair across replicas using a PostgreSQL transaction advisory lock.
        with DB.begin() as lock:
            if DB.dialect.name=='postgresql' and not lock.execute(text('SELECT pg_try_advisory_xact_lock(747475)')).scalar(): return ok(r,{'busy':True})
            return ok(r,repair(b['node_id']))
    @app.get('/replication/tasks')
    def tasks(r:Request): internal(r); return ok(r,run('SELECT * FROM replication_tasks ORDER BY created_at DESC'))
    @app.post('/integrity/check')
    def integrity(r:Request):
        internal(r); nodes=healthy(); results=[]
        for c in api('metadata','GET','/chunks'):
            for n in c['replicas']:
                try: read_from(nodes[n],c['id'],c['hash']); status='OK'
                except Exception: status='UNAVAILABLE_OR_CORRUPT'
                results.append({'chunk_id':c['id'],'node_id':n,'status':status})
        return ok(r,results)
