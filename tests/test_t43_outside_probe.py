from datetime import datetime,timedelta,timezone
from hashlib import sha256
from io import BytesIO
import json
from types import SimpleNamespace
from unittest import TestCase
from wsgiref.util import setup_testing_defaults
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from foundry_rag.contracts import SourceVersion,SourceState,Modality,Chunk,Citation
from foundry_rag.entra_api import EntraAccessTokens,document_app,Unauthorized
from foundry_rag.staging_recovery import Scope,RecoveryError
from foundry_rag.t43_outside_probe import run_outside_probe


class TestOutside(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key=rsa.generate_private_key(public_exponent=65537,key_size=2048)

    def setUp(self):
        self.scope=Scope.synthetic("c41local1")
        self.tenant="11111111-1111-1111-1111-111111111111"
        self.aud="22222222-2222-2222-2222-222222222222"
        self.client="33333333-3333-3333-3333-333333333333"
        self.owner="44444444-4444-4444-4444-444444444444"
        self.outside="55555555-5555-5555-5555-555555555555"
        self.auth=EntraAccessTokens(self.tenant,self.aud,[self.client],select_key=lambda _:self.key.public_key())
        self.source=SourceVersion(self.tenant,"a"*64,"v1","synthetic-t22",Modality.PDF,state=SourceState.ACTIVE)
        self.chunk=Chunk(Citation(self.source,page=2),0,"Document D score 1.29","fixture","v1")
        self.manifest="b"*64
        self.calls=[];self.provider_calls=[];self.opens=[];self.allow=True;self.grants=True
        def allowed(p,collection,source):return self.allow and (p.object_id,collection,source)==(self.owner,"synthetic-t22",self.source.source_id)
        def open_catalog(tenant,collection,source):
            self.opens.append(source)
            return SimpleNamespace(tenant_id=tenant,source_id=source,
                active_manifest=lambda:(self.source,"fixture",{self.chunk.key}),lookup_preview=lambda _:"fixture-target")
        def forbidden(*args,**kw):
            self.provider_calls.append("generation")
            raise AssertionError("outside denial must never invoke model")
        config=SimpleNamespace(dimensions=2,embedding_version="fixture")
        self.app=document_app(self.auth,allowed=allowed,load_status=lambda *_:"ready",
                 open_catalog=open_catalog,can_read=lambda p,_,v:p.object_id==self.owner and v==self.source,
                 search=SimpleNamespace(config=config,find_evidence=lambda *_ ,**kw:self.chunk,retrieve=forbidden),
                 blob=SimpleNamespace(read=lambda _:self.chunk.text.encode()),
                 models=SimpleNamespace(config=config,embed=forbidden,choose_quotes=forbidden),trace_receipts=True)

    def token(self,oid,**changes):
        now=datetime.now(timezone.utc)
        claims={"iss":self.auth.issuer,"aud":self.aud,"azp":self.client,"tid":self.tenant,
                "oid":oid,"ver":"2.0","scp":"Sources.Read","iat":now-timedelta(minutes=1),
                "nbf":now-timedelta(minutes=1),"exp":now+timedelta(minutes=5)}
        return "Bearer "+jwt.encode({**claims,**changes},self.key,algorithm="RS256",headers={"kid":"fixture"})

    def request(self,scope,method,path,headers,body,timeout):
        self.assertEqual(scope,self.scope)
        self.calls.append((method,path))
        env={"REQUEST_METHOD":method,"PATH_INFO":path,"HTTP_AUTHORIZATION":headers["Authorization"],
             "wsgi.input":BytesIO(body or b""),"CONTENT_LENGTH":str(len(body or b"")),
             "CONTENT_TYPE":headers.get("Content-Type","")}
        setup_testing_defaults(env)
        reply=[]
        raw=b"".join(self.app(env,lambda code,headers:reply.append((int(code.split()[0]),dict(headers)))))
        code,headers=reply[0]
        return code,headers,raw

    def run_probe(self,**changes):
        opts=dict(expected_group=self.scope.resource_group,manifest_sha256=self.manifest,
                  source_id=self.source.source_id,citation_id=self.chunk.key,source_version="v1",
                  preview_sha256=sha256(self.chunk.text.encode()).hexdigest(),question="Document D score?",
                  authenticator=self.auth,owner_bearer=self.token(self.owner),outside_bearer=self.token(self.outside),
                  owner_subject=self.owner,outside_subject=self.outside,request=self.request,
                  gate=lambda *_:{"run":self.scope.run_id,"manifest_sha256":self.manifest,"private_target_verified":True,
                                  "cleanup_armed":True,"fixture_only_approved":True},
                  grant_readback=lambda *_:{"owner_currently_authorized":True,"outside_grant_absent":self.grants,
                                            "acl_sha256":"e"*64},deadline=10,clock=lambda:1)
        return run_outside_probe(self.scope,**{**opts,**changes})

    def test_real_signed_distinct_user_denied_before_catalog_and_model(self):
        receipt=self.run_probe()
        self.assertEqual((receipt["outside_status_http"],receipt["outside_answer_http"],receipt["outside_preview_http"]),(404,404,404))
        self.assertFalse(receipt["staging_validated"])
        self.assertEqual(len(self.calls),5)
        self.assertEqual(len(self.opens),1) # owner control preview only
        self.assertFalse(self.provider_calls)

    def test_anonymous_app_token_wrong_subject_or_same_subject_is_not_proof(self):
        for token in ("",self.token(self.outside,idtyp="app"),self.token(self.owner)):
            with self.assertRaises((RecoveryError,Unauthorized)): self.run_probe(outside_bearer=token)
        self.assertEqual(self.calls,[])

    def test_grant_or_owner_control_failure_never_probes_outside(self):
        self.grants=False
        with self.assertRaises(RecoveryError): self.run_probe()
        self.assertEqual(self.calls,[])
        self.grants=True;self.allow=False
        with self.assertRaisesRegex(RecoveryError,"owner status"): self.run_probe()
        self.assertEqual(len(self.calls),1)

    def test_outside_401_or_trace_header_not_valid_denial(self):
        original=self.request
        for status,header in ((401,{}),(404,{"X-Foundry-Query-Trace":"suspicious"})):
            def request(scope,method,path,headers,body,timeout):
                if self.auth.authenticate(headers["Authorization"]).object_id==self.outside:
                    return status,header,b'{"error":"source_not_found"}'
                return original(scope,method,path,headers,body,timeout)
            with self.assertRaises(RecoveryError): self.run_probe(request=request)
