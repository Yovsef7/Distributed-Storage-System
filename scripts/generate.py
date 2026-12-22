from pathlib import Path
import json
services=['auth','metadata','registry','replication','storage']
root=Path(__file__).resolve().parents[1]
# JSON is valid YAML; keep manifests dependency-free.
def write(p, obj): (root/p).write_text(json.dumps(obj,indent=2)+'\n')
def resource(kind,name,spec=None,**kw):
    return {'apiVersion':'apps/v1' if kind in ['Deployment','StatefulSet'] else 'v1','kind':kind,'metadata':{'name':name},**({'spec':spec} if spec is not None else {}),**kw}
def svc(name,port=8000,headless=False): return resource('Service',name,{'selector':{'app':name},'ports':[{'port':port,'targetPort':port}],**({'clusterIP':'None'} if headless else {'type':'ClusterIP'})})
def env(n,v): return {'name':n,'value':v}
def container(s):
    e=[env('SERVICE',s),env('DATA_DIR','/data')]
    if s!='storage': e.append(env('DATABASE_URL',f'postgresql+psycopg://cloud:cloudpass@{s}-db:5432/cloud'))
    return {'name':s,'image':'cloudstore:local','imagePullPolicy':'IfNotPresent','ports':[{'containerPort':8000}], 'env':e,'envFrom':[{'configMapRef':{'name':s}},{'secretRef':{'name':s}}], 'volumeMounts':[{'name':'data','mountPath':'/data'}], 'livenessProbe':{'httpGet':{'path':'/health','port':8000},'periodSeconds':5},'readinessProbe':{'httpGet':{'path':'/ready','port':8000},'periodSeconds':2},'startupProbe':{'httpGet':{'path':'/health','port':8000},'failureThreshold':60,'periodSeconds':2}}
def workload(name,c,rep=2,state=False,vol=True):
    pod={'containers':[c],'securityContext':{'fsGroup':10001}}
    spec={'replicas':rep,'selector':{'matchLabels':{'app':name}},'template':{'metadata':{'labels':{'app':name}},'spec':pod}}
    if state: spec.update(serviceName=name,volumeClaimTemplates=[{'metadata':{'name':'data'},'spec':{'accessModes':['ReadWriteOnce'],'resources':{'requests':{'storage':'1Gi'}}}}])
    elif vol: pod['volumes']=[{'name':'data','emptyDir':{}}]
    return resource('StatefulSet' if state else 'Deployment',name,spec)
compose={'services':{},'volumes':{}}
for s in services:
    (root/'k8s'/s).mkdir(exist_ok=True)
    write(f'k8s/{s}/configmap.yaml',resource('ConfigMap',s,data={'CHUNK_SIZE':'1048576','REPLICATION_FACTOR':'2','HEARTBEAT_SECONDS':'5','NODE_TIMEOUT':'15'}))
    write(f'k8s/{s}/secret.yaml',resource('Secret',s,stringData={'JWT_SECRET':'demo-jwt-secret-at-least-32-characters','INTERNAL_KEY':'demo-internal-key-change-me'}))
    write(f'k8s/{s}/service.yaml',svc(s,headless=s=='storage'))
    write(f'k8s/{s}/deployment.yaml',workload(s,container(s),3 if s=='storage' else 2,s=='storage'))
    if s!='storage':
        db=s+'-db'; c={'name':'postgres','image':'postgres:16-alpine','ports':[{'containerPort':5432}],'env':[env('POSTGRES_USER','cloud'),env('POSTGRES_PASSWORD','cloudpass'),env('POSTGRES_DB','cloud'),env('PGDATA','/data/pgdata')],'volumeMounts':[{'name':'data','mountPath':'/data'}]}
        write(f'k8s/{s}/database.yaml',{'apiVersion':'v1','kind':'List','items':[svc(db,5432,True),workload(db,c,1,True)]})
        compose['services'][db]={'image':'postgres:16-alpine','environment':{'POSTGRES_USER':'cloud','POSTGRES_PASSWORD':'cloudpass','POSTGRES_DB':'cloud'},'volumes':[f'{db}:/var/lib/postgresql/data']}; compose['volumes'][db]={}
    for n in ([f'storage-{i}' for i in range(3)] if s=='storage' else [s]):
        e={'SERVICE':s,'DATA_DIR':'/data','JWT_SECRET':'demo-jwt-secret-at-least-32-characters','INTERNAL_KEY':'demo-internal-key-change-me'}
        if s=='storage': e.update(NODE_ID=n,NODE_URL=f'http://{n}:8000')
        else: e['DATABASE_URL']=f'postgresql+psycopg://cloud:cloudpass@{s}-db:5432/cloud'
        compose['services'][n]={'build':'.','image':'cloudstore:local','environment':e,'volumes':[f'{n}-data:/data']}; compose['volumes'][n+'-data']={}
        if n in ['auth','metadata']: compose['services'][n]['ports']=[f'{8001 if n=="auth" else 8002}:8000']
        if s=='storage': compose['services'][n]['ports']=[f'{8010+int(n[-1])}:8000']
compose['services']['prometheus']={'image':'prom/prometheus:v3.5.0','ports':['9090:9090'],'volumes':['./monitoring/prometheus.yml:/etc/prometheus/prometheus.yml:ro']}
compose['services']['grafana']={'image':'grafana/grafana:12.1.0','ports':['3000:3000'],'volumes':['./monitoring/grafana:/etc/grafana/provisioning:ro']}
write('compose.yaml',compose)
