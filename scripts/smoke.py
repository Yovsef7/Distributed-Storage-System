import os
import time
import uuid
import httpx

AUTH=os.getenv('AUTH_URL','http://127.0.0.1:8001')
META=os.getenv('METADATA_URL','http://127.0.0.1:8002')

def request(base,method,path,**kwargs):
    r=httpx.request(method,base+path,timeout=90,**kwargs); r.raise_for_status(); return r

def main():
    for _ in range(90):
        try:
            request(AUTH,'GET','/ready'); request(META,'GET','/ready'); break
        except httpx.HTTPError: time.sleep(2)
    else: raise RuntimeError('Services not ready')
    user=request(AUTH,'POST','/auth/register',json={'name':'Smoke','email':f'{uuid.uuid4()}@example.invalid','password':'SmokePass123'}).json()['data']; h={'Authorization':'Bearer '+user['token']}
    data=os.urandom(2500000)
    for attempt in range(30):
        try:
            result=request(META,'POST','/files',headers=h,files={'file':('smoke.bin',data)}).json()['data']; break
        except httpx.HTTPStatusError as e:
            if e.response.status_code!=503 or attempt==29: raise
            time.sleep(2)
    fid=result['file_id']; assert result['chunks']==3
    assert request(META,'GET',f'/files/{fid}/download',headers=h).content==data
    request(META,'DELETE',f'/files/{fid}',headers=h)
    print('PASS: registration, 3-chunk upload, byte-identical download, deletion')
if __name__=='__main__': main()
