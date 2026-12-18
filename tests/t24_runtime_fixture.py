"""Synthetic adapters for the opt-in loopback T24 acceptance host; never Azure data."""

from datetime import datetime, timezone
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import azure.durable_functions as df
import azure.functions as func
from cryptography.hazmat.primitives.serialization import load_pem_public_key

from test_job_failures import WireDatabase
from foundry_rag.azure_models import FoundryError
from foundry_rag.blob_ingress import CosmosIngressStore, Enrollment, source_id
from foundry_rag.contracts import digest, SourceVersion, Modality
from foundry_rag.durable_pdf_worker import PdfJobRef, run_publication
from foundry_rag.entra_api import EntraAccessTokens
from foundry_rag.failure_api import failure_routes
from foundry_rag.failure_worker import traced_attempt, tracked_orchestration, drain_replays
from foundry_rag.job_failures import FailureJournal, eligible
from foundry_rag.pdf_ingestion import extract_pdf
from foundry_rag.source_access import CosmosSourceAccess

if os.environ.get('FOUNDRY_T24_LOCAL_PROBE') != '1':
    raise RuntimeError('synthetic host disabled')
storage = dict(part.split('=', 1) for part in os.environ.get('AzureWebJobsStorage', '').split(';') if '=' in part)
for endpoint in ('BlobEndpoint', 'QueueEndpoint', 'TableEndpoint'):
    address = urlsplit(storage.get(endpoint, ''))
    if address.scheme != 'http' or address.hostname != '127.0.0.1':
        raise RuntimeError('synthetic host requires explicit loopback storage')
root = Path(os.environ['FOUNDRY_T24_LOCAL_ROOT'])
config = json.loads((root/'fixture.json').read_text())
wire = WireDatabase(str(root/'journal.sqlite'))
store = CosmosIngressStore(wire)
journal = FailureJournal(store)
access = CosmosSourceAccess(wire.endpoint, wire.get_token, request=wire.request)
entry = Enrollment(config['tenant'], 'manuals', 'manuals/', 'readers')
for row in config['records']:
    store.create('sources' if row.get('record_kind') == 'grant' or row['id']==row['sourceKey'] else 'jobs', row)
with wire.lock:
    wire.db.execute('CREATE TABLE IF NOT EXISTS attempts (job TEXT PRIMARY KEY,n INT)')
    wire.db.execute('CREATE TABLE IF NOT EXISTS publications (job TEXT PRIMARY KEY,n INT)')
    wire.db.execute('CREATE TABLE IF NOT EXISTS spans (body TEXT)')
    wire.db.commit()


def properties(name):
    job = next(j for j in config['jobs'].values() if j['name']==name)
    raw = (root/job['fixture']).read_bytes()
    return SimpleNamespace(version_id=hashlib.sha256(raw).hexdigest(), etag='"'+job['etag']+'"')


blobs = SimpleNamespace(account_name='fixture', get_blob_client=lambda container,name: SimpleNamespace(
    get_blob_properties=lambda: properties(name)))


def allowed(ref):
    return eligible(ref, store=store, access=access, blobs=blobs, entries=(entry,), pipeline='pipeline1')


def report(row):
    with wire.lock:
        wire.db.execute('INSERT INTO spans VALUES (?)', (json.dumps(row),));wire.db.commit()


app = df.DFApp()


@app.orchestration_trigger(context_name='context')
def t23_durable_pdf(context):
    return (yield from tracked_orchestration(context))


@app.orchestration_trigger(context_name='context')
def t24_replay_pdf(context):
    payload = context.get_input()
    class ReferenceContext:
        def get_input(self):return {k:payload[k] for k in ('source_key','job_id')}
        def __getattr__(self,name):return getattr(context,name)
    return (yield from tracked_orchestration(ReferenceContext(),payload['generation']))


@app.activity_trigger(input_name='payload')
def t24_publish_pdf(payload):
    ref = PdfJobRef(payload['source_key'],payload['job_id'])
    def process():
        if not allowed(ref):return {'state':'failed','reason':'job_not_enrolled'}
        def processor(entry,job):
            fixture = next(j for j in config['jobs'].values() if j['id']==job['id'])
            raw=(root/fixture['fixture']).read_bytes()
            assert hashlib.sha256(raw).hexdigest()==job['version']
            chunks=extract_pdf(raw,SourceVersion(job['tenant'],job['source'],job['version'],job['policy'],Modality.PDF))
            if fixture['fixture']=='valid.pdf' and (root/'provider-mode').read_text()=='reject':
                with wire.lock:
                    wire.db.execute('INSERT INTO attempts VALUES (?,1) ON CONFLICT(job) DO UPDATE SET n=n+1',(job['id'],))
                    count=wire.db.execute('SELECT n FROM attempts WHERE job=?',(job['id'],)).fetchone()[0]
                    wire.db.commit()
                raise FoundryError('synthetic provider error',status=429 if count==1 else 401,retry_after=2 if count==1 else 0)
            assert chunks
            with wire.lock:
                wire.db.execute('INSERT INTO publications VALUES (?,1) ON CONFLICT(job) DO UPDATE SET n=n+1',(job['id'],));wire.db.commit()
            return 'published'
        return run_publication(ref,store=store,entries=(entry,),pipeline='pipeline1',
                               source_binding=lambda *_:allowed(ref),processor=processor)
    return traced_attempt(ref,payload['generation'],payload['attempt'],journal,process,report)


@app.activity_trigger(input_name='payload')
def t24_terminal(payload):
    row=journal.finish(PdfJobRef(payload['source_key'],payload['job_id']),payload['generation'],payload['outcome'])
    return {'state':row['phase'],'reason':row['reason'],'trace_id':row['trace_id']}


@app.route(route='drain',methods=['POST'],auth_level=func.AuthLevel.ANONYMOUS)
@app.durable_client_input(client_name='client')
async def drain(req,client):
    await drain_replays(journal,client,allowed)
    return func.HttpResponse('{}',mimetype='application/json')


public=load_pem_public_key((root/'public.pem').read_bytes())
readers=EntraAccessTokens(config['tenant'],config['audience'],[config['client']],select_key=lambda _:public)
writers=EntraAccessTokens(config['tenant'],config['audience'],[config['client']],select_key=lambda _:public,scope='Sources.Write')
api=failure_routes(lambda env,start: [],readers=readers,writers=writers,access=access,journal=journal,replay_allowed=allowed)


@app.route(route='v1/{*path}',methods=['GET','POST'],auth_level=func.AuthLevel.ANONYMOUS)
def failure_http(req):
    body=req.get_body();seen=[]
    result=api({'PATH_INFO':urlsplit(req.url).path,'QUERY_STRING':urlsplit(req.url).query,
                'REQUEST_METHOD':req.method,'HTTP_AUTHORIZATION':req.headers.get('authorization'),
                'CONTENT_TYPE':req.headers.get('content-type'),'CONTENT_LENGTH':str(len(body)),
                'wsgi.input':BytesIO(body)},lambda status,headers:seen.append((status,headers)))
    return func.HttpResponse(b''.join(result),status_code=int(seen[0][0].split()[0]),headers=dict(seen[0][1]))
