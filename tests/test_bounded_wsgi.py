import http.client
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock, Thread
import time
import unittest
from wsgiref.simple_server import make_server, WSGIServer

from foundry_rag.bounded_wsgi import BoundedServer, ConcurrentHandler, stage_server


class QuietHandler(ConcurrentHandler):
    def log_message(self, *args):
        pass


class BoundedServerTest(unittest.TestCase):
    def test_loopback_eight_active_bounded_queue_and_overload(self):
        mutex, release = Lock(), Event()
        active = peak = 0
        flags = []

        def app(environ, respond):
            nonlocal active, peak
            with mutex:
                active += 1
                peak = max(peak, active)
                flags.append(environ["wsgi.multithread"])
            try:
                if not release.wait(5):
                    raise RuntimeError("test barrier timed out")
                respond("200 OK", [("Content-Type", "text/plain")])
                return [b"ok"]
            finally:
                with mutex:
                    active -= 1

        with make_server("127.0.0.1", 0, app, server_class=BoundedServer,
                         handler_class=QuietHandler) as server:
            thread = Thread(target=server.serve_forever)
            thread.start()

            def get():
                conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=8)
                try:
                    conn.request("GET", "/")
                    result = conn.getresponse()
                    result.read()
                    return result.status
                finally:
                    conn.close()

            def wait_until(predicate):
                until = time.monotonic() + 3
                while not predicate():
                    if time.monotonic() >= until:
                        self.fail("bounded admission did not reach expected state")
                    time.sleep(.01)

            try:
                with ThreadPoolExecutor(max_workers=17) as calls:
                    first = [calls.submit(get) for _ in range(8)]
                    wait_until(lambda: active == 8)
                    queued = [calls.submit(get) for _ in range(8)]
                    wait_until(lambda: server.pending == 16)
                    self.assertEqual(peak, 8)
                    self.assertEqual(calls.submit(get).result(timeout=2), 503)
                    self.assertEqual(server.pending, 16)
                    release.set()
                    self.assertEqual([f.result(timeout=7) for f in first + queued], [200] * 16)
                    wait_until(lambda: server.pending == 0)
                    self.assertEqual(calls.submit(get).result(timeout=2), 200)
                    self.assertEqual(peak, 8)
                    self.assertTrue(all(flags))
            finally:
                release.set()
                server.shutdown()
                thread.join(timeout=3)
                self.assertFalse(thread.is_alive())

    def test_default_unchanged_and_unscoped_threading_rejected(self):
        def app(_env, respond):
            respond("200 OK", [])
            return [b""]
        with stage_server("127.0.0.1", 0, app, {}) as default:
            self.assertIs(type(default), WSGIServer)
        with self.assertRaises(ValueError):
            stage_server("127.0.0.1", 0, app, {"FOUNDRY_T42_QUERY_RUN": "c41abcdef"})
        with self.assertRaises(ValueError):
            stage_server("0.0.0.0", 0, app, {"FOUNDRY_T42_QUERY_RUN": "prod"})
