"""Run generated-only T24 acceptance on loopback Functions/Azurite, without Service Bus or SQL."""

import argparse
import base64
from datetime import datetime,timedelta,timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.request import Request,build_opener,ProxyHandler
from urllib.error import HTTPError,URLError

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tests')]
from pdf_browser_fixture import make_pdf
from foundry_rag.blob_ingress import source_id
from foundry_rag.contracts import digest


def port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));return sock.getsockname()[1]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--func',default=shutil.which('func'))
    parser.add_argument('--azurite',default=shutil.which('azurite'))
    args=parser.parse_args()
    if not args.func or not args.azurite:parser.error('install the pinned Core Tools and Azurite first')
    children=[]
    with TemporaryDirectory(prefix='foundry-t24-') as folder:
        root=Path(folder);root.chmod(0o700)
        tenant='11111111-1111-1111-1111-111111111111';reader='44444444-4444-4444-4444-444444444444';operator='55555555-5555-5555-5555-555555555555'
        audience='22222222-2222-2222-2222-222222222222';client='33333333-3333-3333-3333-333333333333'
        config={'tenant':tenant,'audience':audience,'client':client,'records':[],'jobs':{}}
        for profile,raw,symbol in [('bad',b'%PDF-1.7\nsynthetic malformed content','a'),('good',make_pdf('Synthetic replay evidence.'),'b')]:
            file='invalid.pdf' if profile=='bad' else 'valid.pdf';(root/file).write_bytes(raw)
            name='manuals/'+symbol*32+'.pdf';source=source_id('fixture',name);partition=digest('source',tenant,source)
            version=hashlib.sha256(raw).hexdigest();key=digest(digest(tenant,source,version),'pipeline1')
            job=dict(id=key,sourceKey=partition,tenant=tenant,collection='manuals',source=source,policy='readers',
                     name=name,account='fixture',container='inputs',version=version,etag=version[:32],pipeline='pipeline1',status='queued')
            config['jobs'][profile]={**job,'fixture':file};config['records'] += [job,{**job,'id':partition}]
        for subject,purposes in [(reader,['reader']),(operator,['reader','operator'])]:
            for purpose in purposes:
                key=digest(purpose,tenant,'manuals',subject)
                config['records'].append(dict(id=key,sourceKey=key,tenant=tenant,collection='manuals',subject=subject,policies=['readers'],record_kind='grant'))
        (root/'fixture.json').write_text(json.dumps(config));(root/'provider-mode').write_text('reject')
        private=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        (root/'public.pem').write_bytes(private.public_key().public_bytes(Encoding.PEM,PublicFormat.SubjectPublicKeyInfo))
        ports=[port() for _ in range(4)];assert len(set(ports))==4
        key=base64.b64encode(b'0123456789abcdef0123456789abcdef').decode()
        conn='DefaultEndpointsProtocol=http;AccountName=foundrylocal;AccountKey='+key+';'+''.join(
            kind+'Endpoint=http://127.0.0.1:'+str(value)+'/foundrylocal;' for kind,value in zip(['Blob','Queue','Table'],ports[:3]))
        settings={'AzureWebJobsStorage':conn,'FUNCTIONS_WORKER_RUNTIME':'python','AzureWebJobsSecretStorageType':'files',
                  'FOUNDRY_T24_LOCAL_PROBE':'1','FOUNDRY_T24_LOCAL_ROOT':str(root)}
        (root/'local.settings.json').write_text(json.dumps({'IsEncrypted':False,'Values':settings}))
        (root/'host.json').write_text(json.dumps({'version':'2.0','extensionBundle':{'id':'Microsoft.Azure.Functions.ExtensionBundle','version':'[4.0.0, 5.0.0)'},
            'extensions':{'http':{'routePrefix':''},'durableTask':{'hubName':'FoundryT24Acceptance','maxConcurrentActivityFunctions':2}},
            'logging':{'logLevel':{'default':'Warning'}}}))
        (root/'function_app.py').write_text('from t24_runtime_fixture import app\n')
        inherited={k:v for k,v in os.environ.items() if not k.lower().startswith((
            'azure','foundry','entra','applicationinsights','appinsights','otel','functions','durabletask'))}
        env={**inherited,**settings,'AZURITE_ACCOUNTS':'foundrylocal:'+key,'FUNCTIONS_CORE_TOOLS_TELEMETRY_OPTOUT':'1',
             'NO_PROXY':'127.0.0.1,localhost','no_proxy':'127.0.0.1,localhost',
             'PYTHONPATH':os.pathsep.join([str(ROOT/'src'),str(ROOT/'tests')]),
             'PATH':str(Path(sys.executable).parent)+os.pathsep+os.environ['PATH']}
        logs=[]
        try:
            for command,name in [([args.azurite,'--silent','--location',str(root/'storage'),'--blobHost','127.0.0.1','--blobPort',str(ports[0]),
                                   '--queueHost','127.0.0.1','--queuePort',str(ports[1]),'--tableHost','127.0.0.1','--tablePort',str(ports[2])],'storage'),
                                 ([args.func,'start','--address','127.0.0.1','--port',str(ports[3])],'host')]:
                log=(root/(name+'.log')).open('w');logs.append(log)
                children.append(subprocess.Popen(command,cwd=root,env=env,stdout=log,stderr=log,start_new_session=True))
            base='http://127.0.0.1:'+str(ports[3])
            opener=build_opener(ProxyHandler({}))
            def request(path,body=None,user=None):
                assert path.startswith('/')
                headers={}
                if body is not None:headers['Content-Type']='application/json'
                if user:
                    now=datetime.now(timezone.utc)
                    token=jwt.encode({'iss':'https://login.microsoftonline.com/'+tenant+'/v2.0','aud':audience,'tid':tenant,'oid':user,
                                      'azp':client,'ver':'2.0','scp':'Sources.Read Sources.Write','iat':now-timedelta(seconds=10),
                                      'nbf':now-timedelta(seconds=10),'exp':now+timedelta(minutes=10)},private,algorithm='RS256',headers={'kid':'synthetic'})
                    headers['Authorization']='Bearer '+token
                try:
                    with opener.open(Request(base+path,data=json.dumps(body).encode() if body is not None else None,headers=headers),timeout=10) as response:
                        raw=response.read();return response.status,json.loads(raw) if raw else {}
                except HTTPError as error:status=error.code;error.close();return status,{}
            for _ in range(120):
                try:
                    if request('/admin/host/status')[0]==200:break
                except (URLError,OSError):pass
                if any(p.poll() is not None for p in children):raise RuntimeError('local acceptance process exited')
                time.sleep(1)
            else:raise RuntimeError('local host startup timed out')
            def path(job):return '/v1/collections/manuals/sources/'+job['source']+'/failures'
            def wait_phase(job,phase):
                for _ in range(80):
                    code,body=request(path(job),user=reader)
                    if code==200 and body['failures'] and body['failures'][0]['phase']==phase:return body['failures'][0]
                    time.sleep(.5)
                raise RuntimeError('expected synthetic job phase was not observed')
            for job in config['jobs'].values():
                ref={'source_key':job['sourceKey'],'job_id':job['id']}
                code,_=request('/runtime/webhooks/durabletask/orchestrators/t23_durable_pdf/'+digest('local',job['id']),ref)
                assert code==202
            bad=wait_phase(config['jobs']['bad'],'failed');assert bad['reason']=='invalid_document'
            job=config['jobs']['good'];failed=wait_phase(job,'failed');assert failed['reason']=='provider_rejected'
            replay=path(job)+'/'+job['id']+'/replay'
            assert request(replay,{'generation':0},reader)[0]==403
            (root/'provider-mode').write_text('ok')
            code,accepted=request(replay,{'generation':0},operator);assert code==202
            assert request(replay,{'generation':0},operator)==(code,accepted)
            assert request('/drain',{})[0]==200
            ready=wait_phase(job,'ready');assert ready['trace_id']==failed['trace_id']
            assert request('/drain',{})[0]==200
            with sqlite3.connect(root/'journal.sqlite') as db:
                assert db.execute('SELECT COUNT(*) FROM publications').fetchone()[0]==1
                assert db.execute('SELECT SUM(n) FROM publications').fetchone()[0]==1
                spans=[json.loads(r[0]) for r in db.execute('SELECT body FROM spans')]
            spans=[s for s in spans if s['job_key']==job['id']]
            assert {s['trace_id'] for s in spans}=={ready['trace_id']}
            assert {'retry','failed','ok'} <= {s['outcome'] for s in spans}
            print('PASS: real Durable/Azurite terminal persistence, viewer denial, operator replay, one publication and shared retry/replay trace.')
        finally:
            for child in reversed(children):
                if child.poll() is None:
                    os.killpg(child.pid,signal.SIGTERM)
                    try:child.wait(timeout=10)
                    except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
            for log in logs:log.close()


if __name__=='__main__':main()
