from hashlib import sha256
import json
from types import SimpleNamespace
from unittest import TestCase

from foundry_rag.azure_blob import BlobSlice
from foundry_rag.contracts import Modality, SourceVersion, digest
from foundry_rag.cosmos_publication import CosmosPublicationCatalog
from foundry_rag.document_flow import ingest_document
from foundry_rag.pdf_ingestion import extract_pdf, publish_uploaded_pdf
from foundry_rag.publication import publish
from foundry_rag.search_schema import index_schema
from foundry_rag.staging_job_restore import JobPin
from foundry_rag.staging_pdf_recovery import recover_pdf
from foundry_rag.staging_recovery import RecoveryError, Scope
from pdf_browser_fixture import make_pdf


class MemoryIndex:
    def __init__(self):
        self.ids = set()

    def present_ids(self, source_key, embedding_version):
        return set(self.ids)

    def upsert(self, rows):
        self.ids.update(row.chunk.key for row in rows)
        return {row.chunk.key:True for row in rows}


class RecoveryFixture(TestCase):
    def setUp(self):
        self.scope=Scope.synthetic("c41local1")
        self.pin=JobPin("12345678-1234-1234-1234-123456789012",
                        "synthetic-t22/"+"a"*32+".pdf","2026-12-23T00:00:00Z",
                        "etag1","synthetic-t41-media-v1",2)
        self.raw=make_pdf("Document D score: 1.29")
        source,partition,key=self.pin.identity(self.scope)
        self.source=SourceVersion(self.pin.tenant,source,self.pin.version,"synthetic-t22",Modality.PDF)
        self.binding=dict(id=partition,sourceKey=partition,tenant=self.pin.tenant,
                          collection="synthetic-t22",source=source,policy="synthetic-t22",
                          account="fdrt40c41local1",container="inputs",name=self.pin.name,
                          reconciled=True,reconcile_epoch=2,current_version=self.pin.version,
                          current_etag=self.pin.etag,status="ready")
        job={**self.binding,"id":key,"version":self.pin.version,"etag":self.pin.etag,
             "pipeline":self.pin.pipeline,"ttl":-1,"reconciliation_reason":"current"}
        desired=dict(tenant_id=self.pin.tenant,source_id=source,version=self.pin.version,
                     access_policy_id="synthetic-t22",modality="pdf",input_etag=self.pin.etag,
                     pipeline=self.pin.pipeline,epoch=2)
        pub_key=digest(self.pin.tenant,source)
        chunks=extract_pdf(self.raw,self.source)
        self.original_ids={c.key for c in chunks}
        active={"source":{k:desired[k] for k in ("tenant_id","source_id","version","access_policy_id","modality")},
                "embeddingVersion":"text-embedding-3-small","manifestIds":sorted(self.original_ids),
                "previews":{}}
        self.rows={("foundry-operations","sources",partition):self.binding,
                   ("foundry-operations","jobs",key):job,
                   ("foundry-operations","publication",pub_key):{"id":pub_key,"sourceKey":pub_key,
                   "revoked":False,"active":active,"staged":None,"epoch":2,"desired":desired}}
        self.initial={k:json.dumps(v,sort_keys=True) for k,v in self.rows.items()}
        self.indexes={"synthetic-t22":index_schema("synthetic-t22",1536)}
        self.index=MemoryIndex()
        self.props=SimpleNamespace(version_id=self.pin.version,etag='"etag1"',size=len(self.raw))
        self.blobs=SimpleNamespace(account_name=self.binding["account"],url="https://fdrt40c41local1.blob.core.windows.net",get_blob_client=self.blob)
        self.settings={"FOUNDRY_COSMOS_ENDPOINT":"https://fdrt40-c41local1.documents.azure.com",
                       "FOUNDRY_COSMOS_DATABASE":"foundry-recovery-c41local1",
                       "FOUNDRY_T43_RECOVERY_RUN":"c41local1",
                       "FOUNDRY_SEARCH_INDEX":"synthetic-t43-c41local1",
                       "FOUNDRY_SEARCH_ENDPOINT":"https://fdrt40-c41local1.search.windows.net",
                       "FOUNDRY_BLOB_ENDPOINT":"https://fdrt40c41local1.blob.core.windows.net",
                       "FOUNDRY_PIPELINE_VERSION":self.pin.pipeline,"FOUNDRY_EMBEDDING_DIMENSIONS":"1536",
                       "FOUNDRY_EMBEDDING_VERSION":"text-embedding-3-small",
                       "FOUNDRY_OPENAI_ENDPOINT":"https://fixture.openai.azure.com",
                       "FOUNDRY_EMBEDDING_DEPLOYMENT":"foundry-rag-embedding-dev",
                       "FOUNDRY_ANSWER_DEPLOYMENT":"foundry-rag-answer-dev"}
        self.writes=[]
        self.acl="a"*64
        self.gate=True
        self.bad_preview=False
        self.etag=0

    def blob(self,container,name,*,version_id):
        self.assertEqual((container,name,version_id),("inputs",self.pin.name,self.pin.version))
        return SimpleNamespace(get_blob_properties=lambda:self.props,
                               download_blob=lambda **kw: SimpleNamespace(readall=lambda:self.raw))

    def cosmos(self,method,url,headers,data):
        path=url.split("/dbs/")[1].split("/")
        db,_,container,_=path[:4]
        if method=="GET":
            key=tuple((db,container,path[4]))
            row=self.rows.get(key)
            return (200,{**row,"_etag":row.get("_etag",'"v0"')}) if row is not None else (404,None)
        self.assertEqual(db,self.scope.recovery_database)
        self.writes.append((method,db,container))
        row=json.loads(data)
        key=(db,container,row["id"])
        if method=="POST" and key in self.rows:
            return 409,None
        if method=="PUT":
            self.assertEqual(headers["If-Match"],self.rows[key]["_etag"])
        self.etag+=1
        row["_etag"]=f'"v{self.etag}"'
        self.rows[key]=row
        return (201 if method=="POST" else 200),row

    def search(self,method,url,headers,data):
        index=url.split("/indexes/")[1].split("?")[0]
        if method=="GET":
            return (200,self.indexes[index]) if index in self.indexes else (404,None)
        self.assertEqual(method,"PUT")
        self.assertEqual(index,self.scope.rebuilt_index)
        self.assertEqual(headers["If-None-Match"],"*")
        self.writes.append(("PUT","search",index))
        self.indexes[index]=json.loads(data)
        return 201,self.indexes[index]

    def processor_factory(self,settings,blobs,access,*,token_for):
        def catalog(source):
            return CosmosPublicationCatalog(access.endpoint,source.tenant_id,source.source_id,
                access.get_token,request=access.request,database=access.database)

        def save(cite,data):
            return BlobSlice(cite.key,"derived" if self.bad_preview else "derived-t43",
                             "previews/"+cite.key,"2026-12-23T00:00:00.0000000Z",'"0x1"',0,len(data))

        def write(source,chunks,cat):
            def index_publish(source,chunks,*,batch_size,embed,publication,expected_revision):
                return publish(source,chunks,dimensions=2,embedding_version="text-embedding-3-small",
                               batch_size=batch_size,embed=embed,index=self.index,publication=publication,
                               expected_revision=expected_revision)
            ingest_document(source,chunks,catalog=cat,blob_writer=SimpleNamespace(save=save),
                            search_writer=SimpleNamespace(publish=index_publish),
                            embed=lambda texts:[[1.0,0.0] for _ in texts],expected_revision=cat.revision())

        return lambda entry,job:publish_uploaded_pdf(job,entry,blobs=blobs,catalog_for=catalog,publish=write)

    def run_recovery(self,**changes):
        args=dict(expected_group=self.scope.resource_group,fixture_sha256=sha256(self.raw).hexdigest(),
                  approved_model_endpoint="https://fixture.openai.azure.com",settings=self.settings,blobs=self.blobs,token_for=lambda _:lambda:"fake-token",
                  cosmos_request=self.cosmos,search_request=self.search,write_gate=lambda _:self.gate,
                  target_grant_verified=lambda *_:True,current_acl_hash=lambda:self.acl,
                  processor_factory=self.processor_factory)
        args.update(changes)
        return recover_pdf(self.scope,self.pin,**args)

    def test_rebuild_real_pdf_with_isolated_mocks(self):
        receipt=self.run_recovery()
        self.assertEqual(self.index.ids,self.original_ids)
        self.assertEqual(receipt["chunk_count"],len(self.original_ids))
        self.assertFalse(receipt["staging_validated"])
        self.assertFalse(receipt["pitr_proved"])
        self.assertTrue(receipt["requires_authenticated_rollback_probe"])
        for k,v in self.initial.items():
            self.assertEqual(json.dumps(self.rows[k],sort_keys=True),v)
        self.assertEqual({v[1] for v in self.writes},{"search",self.scope.recovery_database})

    def test_unapproved_model_endpoint_never_writes(self):
        with self.assertRaisesRegex(RecoveryError,"unapproved"):
            self.run_recovery(approved_model_endpoint="https://other.openai.azure.com")
        self.assertEqual(self.writes,[])

    def test_fixture_digest_mismatch_never_writes(self):
        with self.assertRaisesRegex(RecoveryError,"fixture bytes"):
            self.run_recovery(fixture_sha256="b"*64)
        self.assertEqual(self.writes,[])

    def test_original_revoked_never_writes(self):
        self.rows[("foundry-operations","publication",digest(self.pin.tenant,self.source.source_id))]["revoked"]=True
        with self.assertRaisesRegex(RecoveryError,"original current"):
            self.run_recovery()
        self.assertEqual(self.writes,[])

    def test_existing_index_and_bad_gate_never_overwrite(self):
        self.indexes[self.scope.rebuilt_index]={}
        with self.assertRaisesRegex(RecoveryError,"already exists"):
            self.run_recovery()
        self.assertEqual(self.writes,[])
        del self.indexes[self.scope.rebuilt_index]
        self.gate=False
        with self.assertRaisesRegex(RecoveryError,"gate"):
            self.run_recovery()
        self.assertEqual(self.writes,[])

    def test_preview_isolation_mismatch_never_attests(self):
        self.bad_preview=True
        with self.assertRaisesRegex(RecoveryError,"previews"):
            self.run_recovery()
