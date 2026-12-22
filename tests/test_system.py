import os
import sys
import time
import socket
import subprocess
import hashlib
from pathlib import Path
import httpx
import pytest

KEY='test-internal-key'
H={'x-internal-key':KEY}
def port():
    with socket.socket() as s:
        s.bind(('127.0.0.1',0)); return s.getsockname()[1]

@pytest.fixture(scope='module')
def cluster(tmp_path_factory):
    root=tmp_path_factory.mktemp('cluster'); names=['auth','metadata','registry','replication','storage-0','storage-1','storage-2']; urls={n:f'http://127.0.0.1:{port()}' for n in names}; procs={}
    try:
        for n in names:
            env={**os.environ,'SERVICE': 'storage' if n.startswith('storage') else n,'DATA_DIR':str(root/n),'NODE_ID':n,'NODE_URL':urls[n],'INTERNAL_KEY':KEY,'JWT_SECRET':'test-secret-at-least-32-characters','CHUNK_SIZE':'1024','HEARTBEAT_SECONDS':'1','NODE_TIMEOUT':'4','DATABASE_URL':f'sqlite:///{root/n}/db.sqlite',**{k.upper()+'_URL':urls[k] for k in names[:4]}}
            procs[n]=subprocess.Popen([sys.executable,'-m','uvicorn','app.main:app','--host','127.0.0.1','--port',urls[n].split(':')[-1]],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,cwd=Path(__file__).resolve().parents[1])
        deadline=time.monotonic()+40
        while time.monotonic()<deadline:
            try:
                if len(httpx.get(urls['registry']+'/nodes',headers=H).json()['data'])==3: break
            except Exception: pass
            time.sleep(.4)
        else: pytest.fail('nodes did not register')
        yield urls,procs
    finally:
        for p in procs.values(): p.terminate()
        for p in procs.values():
            try: p.wait(timeout=5)
            except subprocess.TimeoutExpired: p.kill()

def test_auth_and_recovery(cluster):
    u,p=cluster
    def req(n,m,path,**kw):
        r=httpx.request(m,u[n]+path,timeout=25,**kw); assert r.status_code==200,r.text; return r
    user=req('auth','POST','/auth/register',json={'name':'Test','email':'test@example.com','password':'StrongPass123'}).json()['data']
    h={'authorization':'Bearer '+user['token']}
    assert req('auth','GET','/auth/verify',headers=h).json()['data']['user_id']==user['user_id']
    assert httpx.get(u['auth']+'/auth/verify').status_code==401
    req('auth','POST','/auth/login',json={'email':'test@example.com','password':'StrongPass123'})
    req('auth','POST','/auth/refresh',json={'refresh_token':user['refresh_token']})
    data=os.urandom(16000); fid=req('metadata','POST','/files',headers=h,files={'file':('demo.bin',data)}).json()['data']['file_id']
    assert req('metadata','GET',f'/files/{fid}/download',headers=h).content==data
    detail=req('metadata','GET',f'/files/{fid}',headers=h).json()['data']; assert len(detail['chunks'])==16
    assert all(len(c['replicas'])==2 for c in detail['chunks'])
    down=detail['chunks'][0]['replicas'][0]['node_id']; p[down].terminate(); p[down].wait(timeout=5)
    deadline=time.monotonic()+50
    while time.monotonic()<deadline:
        detail=req('metadata','GET',f'/files/{fid}',headers=h).json()['data']
        if all(len(c['replicas'])==2 and down not in [x['node_id'] for x in c['replicas']] for c in detail['chunks']): break
        time.sleep(1)
    else: pytest.fail('automatic repair timed out')
    assert hashlib.sha256(req('metadata','GET',f'/files/{fid}/download',headers=h).content).digest()==hashlib.sha256(data).digest()
    assert any(t['status']=='DONE' for t in req('replication','GET','/replication/tasks',headers=H).json()['data'])
    live=next(n for n in ['storage-0','storage-1','storage-2'] if n!=down)
    req(live,'POST','/chaos/error-rate',headers=H,json={'value':1})
    assert httpx.get(u[live]+'/objects/'+detail['chunks'][0]['id'],headers=H).status_code==503
    assert req('metadata','GET',f'/files/{fid}/download',headers=h).content==data
    req(live,'DELETE','/chaos',headers=H)
    assert all(x['status']=='OK' for x in req('replication','POST','/integrity/check',headers=H).json()['data'])
    req('metadata','DELETE',f'/files/{fid}',headers=h)
    assert req('metadata','GET','/files',headers=h).json()['data']==[]
