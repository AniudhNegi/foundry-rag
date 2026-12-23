"""Exercise the protected Sources entrypoint and snapshot-staging worker locally."""

import importlib.util
import json
import os
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler
from wsgiref.simple_server import make_server, WSGIRequestHandler

from foundry_rag.browser_flow import browser_flow
from foundry_rag.entra_api import Unauthorized
from foundry_rag.github_app import GitHubDenied
from foundry_rag.github_snapshot import SnapshotWorkflow
from foundry_rag.github_snapshot_api import snapshot_routes
import test_github_snapshot as fixture


class Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        pass


class Tokens:
    def __init__(self, name):
        self.name = name

    def authenticate(self, value):
        if value != 'Bearer ' + self.name:
            raise Unauthorized()
        return SimpleNamespace(tenant_id='tenant', object_id='fixture-person')


class StatusStore:
    def __init__(self):
        self.rows = {}

    def reserve(self, pin):
        self.rows.setdefault(pin.key, (pin, 'queued'))

    def status(self, key):
        return self.rows.get(key)

    def load_pin(self, key):
        return self.rows[key][0]

    def staged_artifact(self, pin):
        return None

    def cancel(self, pin):
        self.rows[pin.key] = (pin, 'canceled')

    def mark_staged(self, pin, artifact):
        self.rows[pin.key] = (pin, 'staged')


class SnapshotEntryTests(TestCase):
    def test_loopback_connect_to_staged_and_show_head_not_searchable(self):
        source = fixture.SnapshotTests()
        source.setUp()
        original = source.mappings.load.side_effect

        def selection(inst, repo):
            if (inst, repo) != (20, 30):
                raise GitHubDenied('repository not approved')
            return original(inst, repo)

        source.mappings.load.side_effect = selection
        access = Mock()
        access.can_upload.return_value = True
        access.can_read_policy.return_value = True
        access.open_catalog.return_value = None
        catalog, blobs = StatusStore(), Mock()
        workflow = SnapshotWorkflow(access, source.source, catalog, blobs)
        api = snapshot_routes(Mock(side_effect=AssertionError('unexpected route')),
                              readers=Tokens('read'), writers=Tokens('write'), access=access,
                              workflow=workflow)
        with make_server('127.0.0.1', 0, browser_flow(api, snapshots=True), handler_class=Quiet) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f'http://127.0.0.1:{server.server_port}'
            opener = build_opener(ProxyHandler({}))
            path = '/v1/collections/docs/sources/github'

            def call(route, token=None, data=None):
                headers = {'Content-Type': 'application/json'}
                if token:
                    headers['Authorization'] = 'Bearer ' + token
                request = Request(base + route, None if data is None else json.dumps(data).encode(), headers)
                try:
                    with opener.open(request, timeout=4) as response:
                        return response.status, response.read()
                except HTTPError as err:
                    with err:
                        return err.code, err.read()

            try:
                self.assertIn(b'Connect repository', call('/')[1])
                body = {'installation': 20, 'repository': 30, 'branch': 'main', 'policy': 'policy'}
                self.assertEqual(call(path, 'read', body)[0], 401)
                self.assertEqual(call(path, 'write', {**body, 'repository': 31})[0], 403)
                self.assertEqual(catalog.rows, {})
                code, raw = call(path, 'write', body)
                self.assertEqual(code, 202)
                job = json.loads(raw)
                self.assertEqual(job['pinned_sha'], fixture.FIRST)
                source.head = fixture.NEXT
                workflow.process(job['job_id'])
                source.archive.assert_called_once_with('fixture/repo', fixture.FIRST, fixture.TOKEN)
                code, raw = call(path + '/' + job['job_id'], 'read')
                got = json.loads(raw)
                self.assertEqual((code, got['phase'], got['head_sha'], got['pinned_sha'], got['searchable_sha']),
                                 (200, 'staged', fixture.NEXT, fixture.FIRST, None))
                access.can_read_policy.return_value = False
                self.assertEqual(call(path + '/' + job['job_id'], 'read')[0], 404)
            finally:
                server.shutdown()
                thread.join(timeout=5)

    def test_t27_worker_bindings_are_opt_in_and_distinct_from_t26_http(self):
        path = Path(__file__).resolve().parents[2] / 'infra/t26-github/function_app.py'
        for enabled in (False, True):
            spec = importlib.util.spec_from_file_location('foundry_t27_candidate', path)
            module = importlib.util.module_from_spec(spec)
            with patch.dict(os.environ, {'FOUNDRY_T26_GITHUB': '0', 'FOUNDRY_T27_SNAPSHOTS': '1' if enabled else '0'}):
                spec.loader.exec_module(module)
            bindings = {function.get_function_name(): json.loads(function.get_function_json())['bindings']
                        for function in module.app.get_functions()}
            if enabled:
                self.assertEqual(set(bindings), {'github_snapshot_push', 'github_snapshot_initial'})
                trigger, = bindings['github_snapshot_push']
                self.assertEqual((trigger['type'], trigger['queueName']), ('serviceBusTrigger', 'github-sync'))
                timer, = bindings['github_snapshot_initial']
                self.assertEqual(timer['type'], 'timerTrigger')
            else:
                self.assertEqual(bindings, {})
