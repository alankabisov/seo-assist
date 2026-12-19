import os
import unittest
from threading import Thread
from time import monotonic
from unittest.mock import patch
from uuid import uuid4

import httpx
import psycopg
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

import main
from browser_gateway import GatewayServer
from lighthouse_jobs import measure, work_once
from test_lighthouse import fixture_report


@unittest.skipUnless(os.getenv('TEST_DATABASE_URL'), 'requires TEST_DATABASE_URL (isolated schema)')
class LighthouseDatabaseTests(unittest.TestCase):
    def setUp(self):
        dsn, schema = os.environ['TEST_DATABASE_URL'], 'lighthouse_test_' + uuid4().hex
        with psycopg.connect(dsn, autocommit=True) as con:
            con.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
        self.addCleanup(self.drop, dsn, schema)
        env = patch.dict(os.environ, {'DATABASE_URL': make_conninfo(dsn, options=f'-csearch_path={schema}'), 'LIGHTHOUSE_ENABLED': 'true'})
        env.start()
        self.addCleanup(env.stop)
        main.migrate()
        self.client = TestClient(main.app)
        self.own, self.outside = (f"/api/v1/projects/{main.create(main.Scope(domain=domain))['id']}/lighthouse"
                                  for domain in ('audit.example', 'outside.example'))

    @staticmethod
    def drop(dsn, schema):
        with psycopg.connect(dsn, autocommit=True) as con:
            con.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))

    def enqueue(self, **request):
        response = self.client.post(self.own, json=request)
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()['items'][0]['id']

    @staticmethod
    def observe(_url, device):
        return {'lhr': fixture_report(device), 'browser_version': 'Chrome/156', 'gateway_attempted': 2, 'gateway_blocked': 1}

    def test_cache_and_retry_and_owner_scoping(self):
        with patch.dict(os.environ, {'LIGHTHOUSE_ENABLED': 'false'}):
            self.assertEqual(self.client.post(self.own, json={}).status_code, 409)
        self.assertEqual(self.client.post(self.own, json={'url': 'https://outside.example/'}).status_code, 422)
        self.assertEqual(self.client.post(self.own, json={'sampling': 'all_crawled'}).status_code, 409)
        job = self.enqueue(samples=3)
        self.assertEqual(self.enqueue(samples=3), job)
        with main.db() as con:
            calls = iter([self.observe('', 'mobile'), None])
            def first(url, device):
                sample = next(calls)
                if sample is None:
                    raise OSError('fixture retry')
                return sample
            self.assertTrue(work_once(con, first))
            self.assertFalse(work_once(con, self.observe))
            con.execute('UPDATE lighthouse_jobs SET due_at=now() WHERE id=%s', (job,))
            con.commit()
            self.assertTrue(work_once(con, self.observe))
        result = self.client.get(f'{self.own}/{job}').json()
        self.assertEqual((result['status'], len(result['observations']), result['median']['metrics']['lcp_ms']), ('done', 3, 1500))
        self.assertEqual(self.enqueue(samples=3), job)
        self.assertNotEqual(self.enqueue(samples=3, refresh=True), job)
        self.assertEqual(self.client.get(f'{self.outside}/{job}').status_code, 404)
        self.assertEqual(self.client.get(f'{self.outside}/{job}/report/1').status_code, 404)
        saved = self.client.get(f'{self.own}/{job}/report/1')
        self.assertIn('attachment', saved.headers['Content-Disposition'])
        self.assertEqual(saved.json(), fixture_report())

    @unittest.skipUnless(os.getenv('TEST_LIGHTHOUSE_SOCKET'), 'requires separately running isolated lighthouse-browser')
    def test_native_workflow_over_unix_gateway(self):
        job = self.enqueue()
        paths = []
        def fetch(req):
            self.assertEqual(req.url.host, '93.184.216.34')
            self.assertEqual(req.headers['Host'], 'audit.example')
            paths.append(req.url.path)
            table = {'/robots.txt': (200, 'User-agent: *\nDisallow: /blocked', 'text/plain'),
                     '/': (200, '<!doctype html><html lang="en"><head><title>Raw title</title><meta name="viewport" content="width=device-width"></head><body><h1>Native fixture</h1><script src="/script.js"></script><img alt="blocked" src="/blocked"><img alt="external" src="https://outside.example/asset"></body></html>', 'text/html'),
                     '/script.js': (200, 'document.title = "Rendered title"', 'text/javascript')}
            code, content, mime = table.get(req.url.path, (404, '', 'text/plain'))
            return httpx.Response(code, headers={'Content-Type': mime}, stream=httpx.ByteStream(content.encode()))
        with GatewayServer('/ipc/fetch.sock') as gate, httpx.Client(transport=httpx.HTTPTransport(uds=os.environ['TEST_LIGHTHOUSE_SOCKET']),
                                                                   base_url='http://lighthouse', timeout=85) as browser:
            thread = Thread(target=gate.serve_forever, daemon=True)
            thread.start()
            start = monotonic()
            try:
                with main.db() as con, patch('lighthouse_jobs.http_client', side_effect=lambda: httpx.Client(transport=httpx.MockTransport(fetch))), \
                     patch('backlink_verify.public_ip', return_value='93.184.216.34'):
                    self.assertTrue(work_once(con, lambda url, device: measure(gate, url, device, browser)))
            finally:
                gate.shutdown()
                thread.join(timeout=3)
        result = self.client.get(f'{self.own}/{job}').json()
        self.assertEqual(result['status'], 'done', result)
        summary = result['observations'][0]['summary']
        self.assertEqual(summary['rendered']['observed']['title'], 'Rendered title')
        self.assertIn('/script.js', paths)
        self.assertNotIn('/blocked', paths)
        self.assertGreaterEqual(summary['gateway']['blocked'], 2)
        self.assertEqual(set(self.client.get(f'{self.own}/{job}/report/1').json()['categories']),
                         {'performance', 'seo', 'accessibility', 'best-practices'})
        print(f'Native IPC fixture: {summary["browser_version"]}, Lighthouse {summary["lighthouse_version"]}, {monotonic()-start:.2f}s')
