"""Opt-in, bounded eight-worker WSGI server for the private combined staging run."""
from concurrent.futures import ThreadPoolExecutor
import re
from threading import BoundedSemaphore, Lock
from wsgiref.simple_server import ServerHandler, WSGIRequestHandler, WSGIServer, make_server

from .staging_names import names_for


class ConcurrentHandler(WSGIRequestHandler):
    # Mirror stdlib request parsing with the correct multithreaded WSGI flag.
    def handle(self):
        self.raw_requestline = self.rfile.readline(65537)
        if len(self.raw_requestline) > 65536:
            self.requestline = self.request_version = self.command = ""
            self.send_error(414)
            return
        if not self.parse_request():
            return
        handler = ServerHandler(self.rfile, self.wfile, self.get_stderr(), self.get_environ(),
                                multithread=True)
        handler.request_handler = self
        handler.run(self.server.get_app())


class BoundedServer(WSGIServer):
    """Eight executing requests and at most eight accepted queued requests.

    No unbounded executor queue: acquire admission before enqueue. Overflow
    gets a small fixed 503, without parsing unauthorized request contents.
    """
    request_queue_size = 8
    _workers = 8
    _capacity = 16

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._pool = ThreadPoolExecutor(max_workers=self._workers, thread_name_prefix="staging-http")
        self._slots = BoundedSemaphore(self._capacity)
        self._lock = Lock()
        self._pending = 0

    @property
    def pending(self):
        with self._lock:
            return self._pending

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            try:
                request.settimeout(.2)
                request.sendall(b"HTTP/1.0 503 Service Unavailable\r\n"
                                b"Connection: close\r\nRetry-After: 1\r\n"
                                b"Content-Length: 0\r\n\r\n")
            except OSError:
                pass
            finally:
                self.shutdown_request(request)
            return
        with self._lock:
            self._pending += 1
        try:
            self._pool.submit(self._serve_request, request, client_address)
        except BaseException:
            self._release(request)
            raise

    def _serve_request(self, request, client_address):
        try:
            # Bound idle headers/body reads in the admitted request.
            request.settimeout(25)
            self.finish_request(request, client_address)
        except Exception:
            self.handle_error(request, client_address)
        finally:
            self._release(request)

    def _release(self, request):
        try:
            self.shutdown_request(request)
        finally:
            with self._lock:
                self._pending -= 1
            self._slots.release()

    def server_close(self):
        super().server_close()
        if hasattr(self, "_pool"):
            self._pool.shutdown(wait=True)


def trace_receipts_enabled(settings, host):
    """Return true only for the exact combined bounded private staging configuration."""
    run = settings.get("FOUNDRY_T42_QUERY_RUN", "")
    if not run:
        return False
    if not re.fullmatch(r"c41[a-z0-9]{5,9}", run):
        raise ValueError("eight-worker mode requires exact private combined staging")
    names = names_for(run)
    if (host != "0.0.0.0" or settings.get("FOUNDRY_LOCAL_BROWSER") == "1"
            or settings.get("FOUNDRY_STAGE_OPERATION_LOGS") != "1"
            or settings.get("FOUNDRY_COSMOS_ENDPOINT") != f"https://{names.cosmos}.documents.azure.com"
            or settings.get("FOUNDRY_SEARCH_ENDPOINT") != f"https://{names.search}.search.windows.net"):
        raise ValueError("eight-worker mode requires exact private combined staging")
    return True


def stage_server(host, port, app, settings):
    """Preserve serial behavior except exact private combined staging opt-in."""
    if trace_receipts_enabled(settings, host):
        return make_server(host, port, app, server_class=BoundedServer, handler_class=ConcurrentHandler)
    return make_server(host, port, app)
