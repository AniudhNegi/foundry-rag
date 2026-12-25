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
        self.headers=Message();self.headers["Retry-After"]="7";self.headers["Content-Length"]=str(len(payload)+(1 if incomplete else 0))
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
        response.headers.replace_header("Content-Length","12")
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

class D12PrivateOnlyModelTransport(TestCase):
    def settings(self, run=None, recovery=False):
        from foundry_rag.staging_names import names_for
        names=names_for(run or "c41f23d11")
        settings={
            "ENTRA_TENANT_ID":"11111111-1111-1111-1111-111111111111",
            "ENTRA_API_CLIENT_ID":"22222222-2222-2222-2222-222222222222",
            "ENTRA_ALLOWED_CLIENT_IDS":"33333333-3333-3333-3333-333333333333",
            "FOUNDRY_COSMOS_ENDPOINT":f"https://{names.cosmos}.documents.azure.com",
            "FOUNDRY_SEARCH_ENDPOINT":f"https://{names.search}.search.windows.net",
            "FOUNDRY_BLOB_ENDPOINT":f"https://{names.storage}.blob.core.windows.net",
            "FOUNDRY_SEARCH_INDEX":"synthetic-t22","FOUNDRY_EMBEDDING_VERSION":"v1",
            "FOUNDRY_OPENAI_ENDPOINT":ENDPOINT,"FOUNDRY_EMBEDDING_DEPLOYMENT":"embed",
            "FOUNDRY_ANSWER_DEPLOYMENT":"answer","FOUNDRY_STAGE_OPERATION_LOGS":"1",
            "FOUNDRY_API_LISTEN":"0.0.0.0" if run else "127.0.0.1"}
        if run:settings["FOUNDRY_T42_QUERY_RUN"]=run
        if recovery:settings.update(FOUNDRY_T43_RECOVERY_RUN=run,FOUNDRY_COSMOS_DATABASE="foundry-recovery-"+run,
                                   FOUNDRY_SEARCH_INDEX="synthetic-t43-"+run)
        return settings

    def test_actual_protected_composition_enables_only_d12_primary(self):
        from foundry_rag import protected_api
        from foundry_rag.staging_names import D12_RUN
        for run,recovery,enabled in ((None,False,False),("c41f23d11",False,False),
                                      (D12_RUN,True,False),(D12_RUN,False,True)):
            with self.subTest(run=run,recovery=recovery):
                with patch.object(protected_api,"container_apps_token_provider",return_value=lambda:"synthetic"), \
                     patch.object(protected_api,"FoundryModels",wraps=FoundryModels) as constructor:
                    protected_api.from_settings(self.settings(run,recovery))
                    self.assertIs(constructor.call_args.kwargs["reuse_connections"],enabled)
        exact=self.settings(D12_RUN)
        self.assertFalse(protected_api._d12_model_connections(exact,recovery=False,developer_ui=True))
        self.assertFalse(protected_api._d12_model_connections(
            {**exact,"FOUNDRY_BLOB_ENDPOINT":"https://wrong.blob.core.windows.net"},
            recovery=False,developer_ui=False))
        self.assertFalse(protected_api._d12_model_connections(
            {**exact,"FOUNDRY_SEARCH_INDEX":"other-index"},recovery=False,developer_ui=False))
        with self.assertRaises(ValueError):
            protected_api._d12_model_connections({**exact,"FOUNDRY_API_LISTEN":"127.0.0.1"},
                                                recovery=False,developer_ui=False)


class StdlibHttpFramingTests(TestCase):
    """Actual stdlib HTTPConnection/HTTPResponse on Unix socketpairs, no TLS/provider."""
    def pool(self, exchanges):
        from http.client import HTTPConnection
        import socket
        from threading import Thread
        clients=[];threads=[];requests=[];errors=[]
        exchanges=iter(exchanges)
        class LocalConnection(HTTPConnection):
            def connect(self):
                parent,peer=socket.socketpair()
                parent.settimeout(2);peer.settimeout(2);self.sock=parent
                scripts=next(exchanges)
                def serve():
                    try:
                        with peer,peer.makefile("rb") as stream:
                            for response,close in scripts:
                                first=stream.readline()
                                if not first:raise RuntimeError("missing local request")
                                fields={}
                                while True:
                                    line=stream.readline()
                                    if line==b"\r\n":break
                                    name,value=line.split(b":",1);fields[name.lower()]=value.strip()
                                body=stream.read(int(fields[b"content-length"]))
                                requests.append((first,fields,json.loads(body)))
                                peer.sendall(response)
                                if close:break
                    except Exception as exc:errors.append(exc)
                thread=Thread(target=serve,daemon=True);threads.append(thread);thread.start()
        def connect(host,timeout):
            assert host=="synthetic.openai.azure.com"
            c=LocalConnection(host,timeout=timeout);clients.append(c);return c
        p=_ModelConnections(ENDPOINT,20,connect=connect)
        def finish():
            p.close()
            for thread in threads:thread.join(timeout=2)
            self.assertFalse(any(t.is_alive() for t in threads))
            self.assertEqual(errors,[])
        self.addCleanup(finish)
        return p,clients,requests

    def response(self, body, *, length=None, close=False):
        return (b"HTTP/1.1 200 OK\r\nContent-Length: "+str(len(body) if length is None else length).encode()
                +b"\r\n"+(b"Connection: close\r\n" if close else b"")+b"\r\n"+body)

    def test_truncated_content_length_even_valid_json_abstains_no_retry(self):
        raw=self.response(b'{"data":[]}',length=30)
        p,clients,requests=self.pool([[(raw,True)]])
        with self.assertRaisesRegex(FoundryError,"incomplete|could not complete"):
            p.post(URL,{"input":["synthetic"]},"opaque",20,{})
        self.assertEqual(len(clients),1);self.assertEqual(len(requests),1)
        self.assertIsNone(clients[0].sock)

    def test_truncated_chunked_body_abstains_no_retry(self):
        raw=b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\nA\r\nabc"
        p,clients,requests=self.pool([[(raw,True)]])
        with self.assertRaisesRegex(FoundryError,"could not complete|incomplete"):
            p.post(URL,{"input":["synthetic"]},"opaque",20,{})
        self.assertEqual(len(clients),1);self.assertEqual(len(requests),1)
        self.assertIsNone(clients[0].sock)

    def test_exact_body_second_response_and_server_close(self):
        first=self.response(b'{"data":[1]}')
        second=self.response(b'{"data":[2]}',close=True)
        third=self.response(b'{"data":[3]}',close=True)
        p,clients,requests=self.pool([[(first,False),(second,True)],[(third,True)]])
        observations=[]
        for i in (1,2,3):
            row={}
            self.assertEqual(p.post(URL,{"input":[i]},"opaque-"+str(i),20,row),{"data":[i]})
            observations.append(row)
        self.assertEqual(len(clients),2)
        self.assertEqual([r["reused"] for r in observations],[0,1,0])
        self.assertEqual([r[1][b"authorization"] for r in requests],
                         [b"Bearer opaque-1",b"Bearer opaque-2",b"Bearer opaque-3"])
        self.assertEqual([r[2]["input"] for r in requests],[[1],[2],[3]])
        self.assertTrue(all(c.sock is None for c in clients))

    def test_chunked_complete_or_missing_terminal_trailer_never_reuses(self):
        head=b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
        malformed=head+b"2\r\n{}\r\n0\r\n"
        ordinary=head+b"2\r\n{}\r\n0\r\n\r\n"
        third=self.response(b'{"data":[3]}',close=True)
        p,clients,requests=self.pool([[(malformed,True)],[(ordinary,True)],[(third,True)]])
        for raw in (malformed,ordinary):
            row={}
            # stdlib may accept the malformed final trailer: the important
            # guarantee is discard rather than allowing another request.
            self.assertEqual(p.post(URL,{},"opaque",20,row),{})
            self.assertEqual(row["reused"],0)
            self.assertIsNone(clients[-1].sock)
        self.assertEqual(p.post(URL,{},"opaque",20,{}),{"data":[3]})
        self.assertEqual(len(clients),3)
