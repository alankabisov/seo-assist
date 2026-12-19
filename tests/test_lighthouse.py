import base64
import unittest
from unittest.mock import patch

import httpx

from browser_gateway import BrowserGateway
from lighthouse_api import select_targets
from performance_observations import aggregate, compare_rendered, lab_delta, summarize_lhr
from site_audit_facts import text_key

HOST = 'audit.example'
ROOT = f'https://{HOST}/'
TOKEN = 'c' * 64


def fixture_report(device='mobile', value=1500):
    return {'configSettings': {'formFactor': device, 'throttlingMethod': 'simulate'}, 'lighthouseVersion': '13.9.1',
            'requestedUrl': ROOT, 'finalDisplayedUrl': ROOT, 'fetchTime': '2026-12-01T10:00:00Z',
            'categories': {'performance': {'score': .91, 'auditRefs': [{'id': 'large-layout-shifts'}]},
                           'seo': {'score': .5, 'auditRefs': [{'id': 'document-title'}]}},
            'audits': {'largest-contentful-paint': {'numericValue': value}, 'total-blocking-time': {'numericValue': 80},
                       'cumulative-layout-shift': {'numericValue': 0}, 'interaction-to-next-paint': {'numericValue': 200},
                       'document-title': {'score': 0, 'title': 'Title'}, 'large-layout-shifts': {'score': .5, 'title': 'Shifts'},
                       'network-requests': {'details': {'items': [{'url': ROOT, 'transferSize': 500}]}}}}


class LighthouseTests(unittest.TestCase):
    def test_gateway_only_releases_robots_permitted_same_host_content(self):
        bodies = {'/robots.txt': (200, b'User-agent: *\nDisallow: /blocked', {}),
                  '/': (200, b'<title>Test</title>', {'Content-Type': 'text/html', 'Set-Cookie': 'fixture=1'}),
                  '/asset': (200, b'body{}', {'Content-Type': 'text/css'}),
                  '/next': (302, b'', {'Location': '/asset'}), '/outside': (302, b'', {'Location': 'https://out.example/'})}
        paths = []
        def fetch(request):
            self.assertEqual(request.method, 'GET')
            self.assertEqual(request.url.host, '93.184.216.34')
            self.assertEqual(request.headers['Host'], HOST)
            self.assertNotIn('Cookie', request.headers)
            self.assertEqual(request.extensions['sni_hostname'], HOST)
            paths.append(request.url.path)
            code, body, headers = bodies[request.url.path]
            return httpx.Response(code, headers=headers, stream=httpx.ByteStream(body))
        with httpx.Client(transport=httpx.MockTransport(fetch)) as client, \
             patch('backlink_verify.public_ip', return_value='93.184.216.34') as resolve, patch('browser_gateway.time.sleep'):
            gate = BrowserGateway(client, HOST, TOKEN)
            self.assertIsNone(gate.fetch(ROOT, 'f' * 64))
            self.assertIsNone(gate.fetch('https://out.example/', TOKEN))
            self.assertIsNone(gate.fetch('file:///proc/self/env', TOKEN))
            self.assertFalse(resolve.called)
            doc = gate.fetch(ROOT, TOKEN)
            self.assertEqual(base64.b64decode(doc['body']), bodies['/'][1])
            self.assertNotIn('set-cookie', doc['headers'])
            self.assertIsNone(gate.fetch(ROOT + 'blocked', TOKEN))
            self.assertEqual(gate.fetch(ROOT + 'next', TOKEN)['headers']['location'], ROOT + 'asset')
            self.assertEqual(gate.fetch(ROOT + 'asset', TOKEN)['status'], 200)
            self.assertIsNone(gate.fetch(ROOT + 'outside', TOKEN))
            gate.stop()
            self.assertIsNone(gate.fetch(ROOT, TOKEN))
            self.assertEqual(paths, ['/robots.txt', '/', '/next', '/asset', '/outside'])
            self.assertEqual(resolve.call_count, 5)

    def test_gateway_fails_closed_and_charges_budget(self):
        with httpx.Client() as client, patch('browser_gateway.pinned_get', side_effect=OSError('unavailable')) as robots, \
             patch('browser_gateway.pinned_stream') as resource:
            gate = BrowserGateway(client, HOST, TOKEN)
            self.assertIsNone(gate.fetch(ROOT, TOKEN))
            self.assertIsNone(gate.fetch(ROOT + 'asset', TOKEN))
            robots.assert_called_once()
            resource.assert_not_called()
        with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(429, headers={'Retry-After': '90'}))) as client, \
             patch('backlink_verify.public_ip', return_value='93.184.216.34'), patch('browser_gateway.pinned_get', return_value=(404, {}, b'')):
            gate = BrowserGateway(client, HOST, TOKEN)
            self.assertEqual(gate.fetch(ROOT, TOKEN)['status'], 429)
            self.assertIsNone(gate.fetch(ROOT + 'asset', TOKEN))
            self.assertEqual(gate.requests, 1)

    def test_lab_median_metadata_dedupe_and_no_inp_from_tbt(self):
        def summary(value):
            return summarize_lhr(fixture_report(value=value), device='mobile', source='local_lighthouse', browser_version='Chrome/156')
        one, two, three = map(summary, (2000, 1500, 1000))
        self.assertEqual(one['metrics']['tbt_ms'], 80)
        self.assertNotIn('inp_ms', one['metrics'])
        self.assertEqual([row['id'] for row in one['opportunities']], ['large-layout-shifts'])
        self.assertEqual(aggregate([one, two, three])['metrics']['lcp_ms'], 1500)
        self.assertEqual(lab_delta(aggregate([two] * 3), aggregate([one] * 3))['possible_regressions'], ['lcp_ms'])
        self.assertEqual(lab_delta(aggregate([two]), aggregate([one]))['possible_regressions'], [])
        self.assertEqual(lab_delta(aggregate([two] * 3), aggregate([summary(1550)] * 3))['possible_regressions'], [])
        self.assertEqual(aggregate([one, two | {'browser_version': 'Chrome/155'}])['reason'], 'incompatible_samples')
        failed = summarize_lhr(fixture_report() | {'runtimeError': {'code': 'NO_FCP'}}, device='mobile', source='local_lighthouse')
        self.assertEqual((failed['metrics'], failed['runtime_error']), ({}, 'NO_FCP'))

    def test_crawl_sampling_and_compatible_rendered_comparison(self):
        report = {'pages': [{'url': ROOT, 'depth': 0}, {'url': ROOT + 'shop/a', 'depth': 1}, {'url': ROOT + 'shop/b', 'depth': 2}]}
        self.assertEqual(select_targets(HOST, 'path_groups', report), [ROOT, ROOT + 'shop/a'])
        self.assertEqual(len(select_targets(HOST, 'all_crawled', report)), 3)
        raw = [{'url': ROOT, 'html': {'counts': {'h1': 1, 'title': 1}, 'canonical': [], 'noindex': False,
                                      'markup': {'anchor_href': 2}, 'duplicate_keys': {'title': text_key('raw')}}}]
        observed = {'url': ROOT, 'title': 'rendered', 'h1_count': 1, 'title_count': 1, 'description_count': 0,
                    'canonical_count': 0, 'jsonld_count': 1, 'meta_noindex': 1, 'href_count': 4}
        self.assertEqual(compare_rendered(raw, observed)['changed'],
                         {'title': True, 'description': False, 'h1_count': False, 'canonical': False, 'title_count': False,
                          'description_count': False, 'canonical_count': False, 'jsonld_count': True, 'meta_noindex': True, 'href_count': True})
        self.assertNotIn('title', compare_rendered(raw, observed | {'title_count': 2})['changed'])
        self.assertEqual(compare_rendered(raw, {'url': ROOT})['changed'], {})
        self.assertFalse(compare_rendered(raw, {'url': ROOT + 'other'})['raw_comparable'])
