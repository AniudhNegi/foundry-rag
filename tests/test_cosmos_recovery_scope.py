from types import SimpleNamespace
import unittest

from foundry_rag.cosmos_scope import PRIMARY, database_from_settings, database_name
from foundry_rag.source_access import CosmosSourceAccess
from foundry_rag.contracts import digest, SourceVersion, Modality
from foundry_rag.blob_ingress import CosmosIngressStore


class RecoveryScopeTests(unittest.TestCase):
    def setUp(self):
        self.run = "c41local1"
        self.base = "https://fdrt40-c41local1.documents.azure.com"
        self.db = "foundry-recovery-" + self.run
        self.settings = {"FOUNDRY_COSMOS_ENDPOINT": self.base,
                         "FOUNDRY_COSMOS_DATABASE": self.db,
                         "FOUNDRY_T43_RECOVERY_RUN": self.run,
                         "FOUNDRY_SEARCH_INDEX": "synthetic-t43-" + self.run,
                         "FOUNDRY_SEARCH_ENDPOINT": "https://fdrt40-c41local1.search.windows.net",
                         "FOUNDRY_BLOB_ENDPOINT": "https://fdrt40c41local1.blob.core.windows.net"}
        self.subject = SimpleNamespace(tenant_id="tenant", object_id="reader")
        self.partition = digest("source", "tenant", "source")
        self.key = digest("reader","tenant","synthetic-t22","reader")
        self.binding = {"id":self.partition,"sourceKey":self.partition,"tenant":"tenant",
                        "collection":"synthetic-t22","source":"source","policy":"synthetic-t22",
                        "status":"ready","current_version":"v1","account":"fdrt40c41local1",
                        "container":"inputs","name":"synthetic-t22/test.pdf"}
        self.grant = {"id": self.key,"sourceKey":self.key,"tenant":"tenant",
                      "collection":"synthetic-t22","subject":"reader","policies":["synthetic-t22"]}
        self.rows = {}
        self.calls = []
        self.rows[(PRIMARY,"sources",self.partition)] = dict(self.binding)
        self.rows[(self.db,"sources",self.partition)] = dict(self.binding)
        self.rows[(PRIMARY,"sources",self.key)] = self.grant
        pub_key = digest("tenant","source")
        self.rows[(PRIMARY,"publication",pub_key)] = {
            "id":pub_key,"sourceKey":pub_key,"revoked":False,"staged":None,"active":{"source":{
                "tenant_id":"tenant","source_id":"source","version":"v1",
                "access_policy_id":"synthetic-t22","modality":"pdf"}},"_etag":'"rev1"'}
        self.access = CosmosSourceAccess(self.base,lambda:"fake-token",request=self.request,database=self.db)

    def request(self, method, url, headers, data):
        self.calls.append((method,url))
        db,coll,key=url.split("/dbs/")[1].replace("/colls/","/").replace("/docs/","/").split("/")
        row=self.rows.get((db,coll,key))
        return (200,row) if row is not None else (404,None)

    def test_scope_settings_exact(self):
        self.assertEqual(database_from_settings(self.settings), self.db)
        self.assertEqual(database_name(self.base), PRIMARY)
        for field, bad in (("FOUNDRY_COSMOS_DATABASE","other-db"),
                           ("FOUNDRY_T43_RECOVERY_RUN","c41other1"),
                           ("FOUNDRY_SEARCH_INDEX","synthetic-t22"),
                           ("FOUNDRY_BLOB_ENDPOINT","https://other.blob.core.windows.net")):
            settings={**self.settings,field:bad}
            with self.assertRaises(ValueError):
                database_from_settings(settings)

    def test_current_grant_and_publication_revocation_override_restored_state(self):
        self.assertTrue(self.access.allowed(self.subject,"synthetic-t22","source"))
        self.rows[(self.db,"sources",self.key)] = self.grant
        del self.rows[(PRIMARY,"sources",self.key)]
        self.assertFalse(self.access.allowed(self.subject,"synthetic-t22","source"))
        self.rows[(PRIMARY,"sources",self.key)] = self.grant
        self.rows[(PRIMARY,"publication",digest("tenant","source"))]["revoked"]=True
        self.assertFalse(self.access.allowed(self.subject,"synthetic-t22","source"))

    def test_only_current_pdf_and_read_only_api_capability(self):
        self.assertTrue(self.access.can_read(self.subject,"synthetic-t22",SourceVersion("tenant","source","v1","synthetic-t22",Modality.PDF)))
        self.assertFalse(self.access.can_read(self.subject,"synthetic-t22",SourceVersion("tenant","source","v0","synthetic-t22",Modality.PDF)))
        self.assertFalse(self.access.can_upload(self.subject,"synthetic-t22","synthetic-t22"))
        self.assertFalse(self.access.can_replay(self.subject,"synthetic-t22","synthetic-t22"))
        self.rows[(PRIMARY,"sources",self.partition)]["current_version"]="v2"
        self.assertFalse(self.access.allowed(self.subject,"synthetic-t22","source"))

    def test_catalog_and_jobs_use_recovery_target(self):
        catalog=self.access.open_catalog("tenant","synthetic-t22","source")
        self.assertEqual(catalog.database,self.db)
        self.assertIsNone(CosmosIngressStore(self.access).lookup_job("a"*64,"b"*64))
        self.assertIn("/dbs/" + self.db + "/colls/jobs/",self.calls[-1][1])


if __name__=="__main__":
    unittest.main()
