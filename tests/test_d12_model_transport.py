"""Synthetic isolated TLS lifecycle tests; no sockets, credentials or provider."""
from concurrent.futures import ThreadPoolExecutor
from email.message import Message
from threading import Barrier, Event, Lock
from unittest import TestCase
from unittest.mock import Mock, patch
import json

from foundry_rag.azure_models import _ModelConnections, FoundryConfig, FoundryModels, FoundryError
from foundry_rag.operations import observe_with, operation

ENDPOINT="https://synthetic.openai.azure.com"
URL=ENDPOINT+"/openai/v1/embeddings"

class Response:
    def __init__(self, payload=b'{"data":[]}', status=200, close=False, incomplete=False):
        self.payload,self.status,self.will_close=payload,status,close
        self.headers=Message();self.headers["Retry-After"]="7"
        self.version=11;self.length=1 if incomplete else 0
        self.done=False
    def read(self,n):
        self.done=True
        return self.payload[:n]
    def isclosed(self):return self.done
    def close(self):self.done=True

class Connection:
    def __init__(self, host, timeout, factory):
        self.factory=factory;self.host=host;self.timeout=timeout
        self.sock=None;self.calls=[];self.close_count=0;self.connect_count=0
    def connect(self):
        self.connect_count+=1; self.sock=Mock()
    def request(self, method,path,*,body,headers):
        assert self.sock is not None
        self.calls.append((method,path,json.loads(body),headers))
    def getresponse(self):
        return self.factory()
    def close(self):
        self.sock=None; self.close_count+=1

class D12ModelTransportTests(TestCase):
    def pool(self, factory, clock=lambda: 5):
        connections=[]
        def connect(host,timeout):
            self.assertEqual(host,"synthetic.openai.azure.com")
            c=Connection(host,timeout,factory);connections.append(c);return c
        p=_ModelConnections(ENDPOINT,20,connect=connect,clock=clock)
        self.addCleanup(p.close)
        return p,connections

    def test_reuse_exact_origin_fresh_header_and_content(self):
        response=lambda:Response(b'{"data":[{"index":0,"embedding":[1,2]}]}')
        pool,conns=self.pool(response);first={};second={}
        self.assertEqual(pool.post(URL,{"input":["one"]},"opaque-first",20,first)["data"][0]["embedding"],[1,2])
        pool.post(URL,{"input":["two"]},"opaque-second",20,second)
        self.assertEqual(len(conns),1);self.assertEqual(conns[0].connect_count,1)
        self.assertEqual([c[2]["input"] for c in conns[0].calls],[["one"],["two"]])
        self.assertEqual([c[3]["Authorization"] for c in conns[0].calls],["Bearer opaque-first","Bearer opaque-second"])
        self.assertEqual(first["reused"],0);self.assertEqual(second["reused"],1)
        with self.assertRaises(FoundryError):
            pool.post("https://other.openai.azure.com/openai/v1/embeddings",{},"unshared",20,{})
        self.assertEqual(len(conns[0].calls),2)

    def test_invalid_incomplete_redirect_and_http_status_close_no_retry(self):
        for response in (Response(status=307),Response(status=429),Response(incomplete=True),
                         Response(b"not json"),Response(b"x"*(4*1024*1024+1))):
            with self.subTest(status=response.status):
                pool,conns=self.pool(lambda:response)
                with self.assertRaises(FoundryError) as cm:
                    pool.post(URL,{},"opaque",20,{})
                if response.status==429:
                    self.assertEqual((cm.exception.status,cm.exception.retry_after),(429,7))
                self.assertEqual(len(conns),1);self.assertEqual(len(conns[0].calls),1)
                self.assertEqual(conns[0].close_count,1)

    def test_conflicting_http_framing_discards_socket(self):
        response=Response()
        response.headers.add_header("Content-Length","12")
        response.headers.add_header("Transfer-Encoding","chunked")
        pool,conns=self.pool(lambda:response)
        with self.assertRaisesRegex(FoundryError,"framing was ambiguous"):
            pool.post(URL,{},"opaque",20,{})
        self.assertEqual(conns[0].close_count,1)
        self.assertEqual(len(conns[0].calls),1)

    def test_idle_age_will_close_and_ambiguous_failure(self):
        now=[0]; responses=[Response(),Response(close=True),Response()]
        pool,conns=self.pool(lambda:responses.pop(0),clock=lambda:now[0])
        pool.post(URL,{},"opaque",20,{})
        now[0]=6
        pool.post(URL,{},"opaque",20,{})
        self.assertEqual(len(conns),2)
        self.assertEqual([c.close_count for c in conns],[1,1])
        pool.post(URL,{},"opaque",20,{})
        self.assertEqual(len(conns),3)
        conns[-1].factory=lambda:(_ for _ in ()).throw(OSError("private response"))
        with self.assertRaisesRegex(FoundryError,"could not complete"):
            pool.post(URL,{},"opaque",20,{})
        self.assertEqual(len(conns),3);self.assertEqual(len(conns[-1].calls),2)
        self.assertEqual(conns[-1].close_count,1)

    def test_eight_exclusive_inflight_reject_ninth_and_release(self):
        gate=Barrier(9,timeout=3);finish=Event()
        def response():
            gate.wait()
            if not finish.wait(3):raise TimeoutError
            return Response()
        pool,conns=self.pool(response)
        with ThreadPoolExecutor(max_workers=8) as executor:
            futures=[executor.submit(pool.post,URL,{"input":[str(i)]},"opaque",20,{}) for i in range(8)]
            try:
                gate.wait()
                self.assertEqual(len(conns),8)
                self.assertEqual([len(c.calls) for c in conns],[1]*8)
                with self.assertRaisesRegex(FoundryError,"capacity exhausted"):
                    pool.post(URL,{},"opaque",20,{})
            finally:
                finish.set()
            for f in futures:f.result(timeout=3)
        self.assertEqual(len(conns),8)
        conns[-1].factory=lambda:Response()
        pool.close()
        with self.assertRaisesRegex(FoundryError,"closed"):
            pool.post(URL,{},"opaque",20,{})

    def test_numeric_observation_keeps_original_span_no_secrets(self):
        p,conns=self.pool(lambda:Response(b'{"data":[{"index":0,"embedding":[1,2]}],"usage":{"prompt_tokens":3}}'))
        config=FoundryConfig(ENDPOINT,"embed","answer",2)
        with patch("foundry_rag.azure_models._ModelConnections",return_value=p):
            models=FoundryModels(config,lambda:"synthetic-private-token",reuse_connections=True)
        rows=[]
        with observe_with(rows.append):
            with operation("query"):
                with operation("embed"):
                    self.assertEqual(models.embed(["synthetic-private-evidence"]),[[1,2]])
        metric=next(r for r in rows if r["kind"]=="model_transport")
        span=next(r for r in rows if r["kind"]=="span" and r["stage"]=="embed")
        self.assertEqual((metric["trace_id"],metric["span_id"]),(span["trace_id"],span["span_id"]))
        self.assertEqual(metric["metrics"]["completed"],1)
        self.assertTrue(all(type(v) is int for v in metric["metrics"].values()))
        self.assertNotIn("synthetic-private",str(rows))
        self.assertEqual(sum(r["kind"]=="span" and r["stage"]=="embed" for r in rows),1)
