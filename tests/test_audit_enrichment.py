import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx

from audit_enrichment import SOURCES, collect, configured

HOST = 'audit.example'
URL = f'https://{HOST}/guide'
PSI = 'https://pagespeedonline.googleapis.com/pagespeedonline/v5/runPagespeed'
CRUX = 'https://chromeuxreport.googleapis.com/v1/records:queryRecord'
GSC = 'https://searchconsole.googleapis.com/v1/urlInspection/index:inspect'
YANDEX = f'https://api.webmaster.yandex.net/v4/user/42/hosts/https:{HOST}:443'
AHREFS = 'https://api.ahrefs.com/v3/site-explorer/domain-rating'
ENV = {'PSI_API_KEY': 'fixture-psi-key', 'CRUX_API_KEY': 'fixture-crux-key',
       'GSC_ACCESS_TOKEN': 'fixture-google-token', 'GSC_PROPERTY': f'https://{HOST}',
       'YANDEX_WEBMASTER_ACCESS_TOKEN': 'fixture-yandex-token', 'YANDEX_WEBMASTER_USER_ID': '42',
       'YANDEX_WEBMASTER_HOST_ID': f'https:{HOST}:443', 'AHREFS_API_KEY': 'fixture-ahrefs-token', 'PAID_API_ENABLED': 'true'}


def lab_response(device='mobile'):
    return {'lighthouseResult': {
        'requestedUrl': URL, 'finalUrl': URL, 'fetchTime': '2024-01-30T10:00:00Z',
        'lighthouseVersion': '12.0.0', 'configSettings': {'formFactor': device, 'throttlingMethod': 'simulate'},
        'categories': {'performance': {'score': .9}},
        'audits': {'largest-contentful-paint': {'numericValue': 1200.5}, 'total-blocking-time': {'numericValue': 70},
                   'cumulative-layout-shift': {'numericValue': 0}, 'interaction-to-next-paint': {'numericValue': 100}}},
        'loadingExperience': {'metrics': {'LARGEST_CONTENTFUL_PAINT_MS': {'percentile': 9000}}},
        'originLoadingExperience': {'metrics': {'INTERACTION_TO_NEXT_PAINT': {'percentile': 111}}}}


def field_response(form_factor='DESKTOP'):
    return {'record': {'key': {'url': URL, 'formFactor': form_factor},
                       'metrics': {'largest_contentful_paint': {'percentiles': {'p75': 2340}},
                                   'interaction_to_next_paint': {'percentiles': {'p75': 150}},
                                   'cumulative_layout_shift': {'percentiles': {'p75': '0.12'}}},
                       'collectionPeriod': {'firstDate': {'year': 2024, 'month': 1, 'day': 1},
                                            'lastDate': {'year': 2024, 'month': 1, 'day': 28}}}}


def host_detail():
    return {'verified': True, 'host_id': f'https:{HOST}:443', 'ascii_host_url': f'https://{HOST}/'}


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, ENV, clear=True))

    def fetch(self, source, handler, *, url=URL, device='mobile', project_host=HOST):
        with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True, timeout=None,
                          auth=('unexpected-user', 'unexpected-password'), params={'unexpected': 'value'},
                          cookies={'unexpected': 'cookie'}) as http:
            result = collect(source, url, device, http, project_host=project_host)
            self.assertFalse(http.is_closed)
            return result

    def assert_no_request(self, request):
        self.fail(f'Unexpected upstream call to {request.url.host}')

    def test_environment_is_checked_at_invocation_and_absent_config_never_sends(self):
        self.assertEqual(SOURCES, ('psi', 'crux', 'gsc', 'yandex_webmaster', 'yandex_visibility', 'ahrefs_dr'))
        with patch.dict(os.environ, {}, clear=True), patch('audit_enrichment.httpx.Client') as open_client:
            for source in (*SOURCES, 'unsupported'):
                self.assertFalse(configured(source))
                result = collect(source, URL, 'mobile')
                self.assertEqual(result['status'], 'not_configured')
                self.assertIsNone(result['evidence'])
                self.assertIsNone(result['stale'])
            open_client.assert_not_called()
        self.assertTrue(all(configured(source) for source in SOURCES))
        with patch.dict(os.environ, {'GSC_PROPERTY': '', 'YANDEX_WEBMASTER_USER_ID': '42/other'}):
            self.assertFalse(configured('gsc'))
            self.assertFalse(configured('yandex_webmaster'))

    def test_psi_has_only_lighthouse_evidence_and_uses_a_header_key(self):
        def handler(request):
            self.assertEqual(request.method, 'GET')
            self.assertEqual(str(request.url.copy_with(query=None)), PSI)
            self.assertEqual(dict(request.url.params), {'url': URL, 'strategy': 'mobile', 'category': 'performance',
                                                        'fields': 'lighthouseResult'})
            self.assertEqual(request.headers['X-Goog-Api-Key'], ENV['PSI_API_KEY'])
            self.assertNotIn('Authorization', request.headers)
            self.assertNotIn('Cookie', request.headers)
            self.assertEqual(request.extensions['timeout']['read'], 45)
            self.assertEqual(request.content, b'')
            return httpx.Response(200, json=lab_response())

        with self.assertLogs('httpx', level='INFO') as output:
            result = self.fetch('psi', handler)
        self.assertNotIn(ENV['PSI_API_KEY'], ' '.join(output.output) + json.dumps(result))
        self.assertEqual(result['status'], 'done')
        evidence = result['evidence']
        self.assertEqual(evidence['kind'], 'lab')
        self.assertEqual(evidence['device'], 'mobile')
        self.assertEqual(evidence['final_url'], URL)
        self.assertEqual(evidence['metrics'], {'lcp_ms': 1200.5, 'tbt_ms': 70, 'cls': 0})
        self.assertEqual(evidence['scores'], {'performance': .9})
        self.assertEqual(result['observed_at'], '2024-01-30T10:00:00+00:00')
        self.assertTrue(result['stale'])

    def test_psi_never_substitutes_field_data_or_wrong_device(self):
        fixture = lab_response('desktop')
        self.assertEqual(self.fetch('psi', lambda _: httpx.Response(200, json=fixture))['status'], 'error')
        for change in ({'audits': {}}, {'runtimeError': {'code': 'NO_FCP'}}, {'requestedUrl': URL + '/other'}):
            with self.subTest(change=change):
                fixture = lab_response()
                fixture['lighthouseResult'].update(change)
                result = self.fetch('psi', lambda _: httpx.Response(200, json=fixture))
                self.assertEqual(result['status'], 'not_measured' if 'audits' in change else 'error')
                self.assertIsNone(result['evidence'])
        fixture = {'loadingExperience': lab_response()['loadingExperience']}
        self.assertIsNone(self.fetch('psi', lambda _: httpx.Response(200, json=fixture))['evidence'])

    def test_crux_url_and_form_factor_contract_and_p75_dates(self):
        def handler(request):
            self.assertEqual((request.method, str(request.url)), ('POST', CRUX))
            self.assertEqual(request.headers['X-Goog-Api-Key'], ENV['CRUX_API_KEY'])
            self.assertEqual(json.loads(request.content), {'url': URL, 'formFactor': 'DESKTOP',
                                                           'metrics': ['largest_contentful_paint', 'interaction_to_next_paint',
                                                                       'cumulative_layout_shift']})
            return httpx.Response(200, json=field_response())

        result = self.fetch('crux', handler, device='desktop')
        self.assertEqual(result['status'], 'done')
        self.assertEqual(result['observed_at'], '2024-01-28')
        self.assertTrue(result['stale'])
        self.assertEqual(result['evidence'], {'kind': 'field', 'scope': 'url', 'url': URL, 'form_factor': 'DESKTOP',
                                              'p75': {'lcp_ms': 2340, 'inp_ms': 150, 'cls': 0.12},
                                              'collection_period': {'first_date': '2024-01-01', 'last_date': '2024-01-28'}})

    def test_crux_partial_data_stays_partial_and_recent_data_is_not_stale(self):
        fixture = field_response('PHONE')
        fixture['record']['metrics'].pop('interaction_to_next_paint')
        fixture['record']['metrics']['cumulative_layout_shift']['percentiles']['p75'] = '0.00'
        end = datetime.now(timezone.utc).date() - timedelta(days=2)
        start = end - timedelta(days=27)
        fixture['record']['collectionPeriod'] = {key: {'year': day.year, 'month': day.month, 'day': day.day}
                                                 for key, day in [('firstDate', start), ('lastDate', end)]}
        result = self.fetch('crux', lambda _: httpx.Response(200, json=fixture))
        self.assertEqual(result['status'], 'done')
        self.assertEqual(result['observed_at'], end.isoformat())
        self.assertFalse(result['stale'])
        self.assertEqual(result['evidence']['p75'], {'lcp_ms': 2340, 'cls': 0.0})

    def test_crux_no_data_is_not_measured_and_never_falls_back_to_origin(self):
        calls = []
        def handler(request):
            calls.append(json.loads(request.content))
            return httpx.Response(404, json={'error': {'code': 404, 'status': 'NOT_FOUND',
                                                      'message': 'chrome ux report data not found'}})
        result = self.fetch('crux', handler)
        self.assertEqual(result['status'], 'not_measured')
        self.assertIsNone(result['evidence'])
        self.assertIsNone(result['observed_at'])
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]['url'], URL)
        self.assertEqual(calls[0]['formFactor'], 'PHONE')
        self.assertNotIn('origin', calls[0])
        fixture = field_response('PHONE')
        fixture['record'].pop('metrics')
        missing = self.fetch('crux', lambda _: httpx.Response(200, json=fixture))
        self.assertEqual(missing['status'], 'not_measured')
        self.assertIsNone(missing['evidence'])

    def test_crux_rejects_wrong_record_scope_or_device(self):
        for key in ({'origin': f'https://{HOST}', 'formFactor': 'PHONE'}, {'url': URL, 'formFactor': 'DESKTOP'},
                    {'url': URL + '/other', 'formFactor': 'PHONE'}):
            with self.subTest(key=key):
                fixture = field_response()
                fixture['record']['key'] = key
                result = self.fetch('crux', lambda _: httpx.Response(200, json=fixture))
                self.assertEqual((result['status'], result['reason']), ('error', 'response_scope_mismatch'))
                self.assertIsNone(result['evidence'])

    def test_gsc_uses_indexed_version_only_and_explicit_same_host_properties(self):
        for property_value, expected in ((f'https://{HOST}', f'https://{HOST}/'), (f'sc-domain:{HOST}', f'sc-domain:{HOST}')):
            with self.subTest(property=property_value), patch.dict(os.environ, {'GSC_PROPERTY': property_value}):
                def handler(request):
                    self.assertEqual((request.method, str(request.url)), ('POST', GSC))
                    self.assertEqual(request.headers['Authorization'], 'Bearer ' + ENV['GSC_ACCESS_TOKEN'])
                    self.assertEqual(json.loads(request.content), {'inspectionUrl': URL, 'siteUrl': expected})
                    return httpx.Response(200, json={'inspectionResult': {'inspectionResultLink': 'ignored',
                        'indexStatusResult': {'verdict': 'PASS', 'coverageState': 'Submitted and indexed',
                                              'lastCrawlTime': '2024-01-01T00:05:00Z', 'referringUrls': ['not retained']}}})
                result = self.fetch('gsc', handler)
                self.assertEqual(result['status'], 'done')
                self.assertTrue(result['stale'])
                self.assertEqual(result['observed_at'], '2024-01-01T00:05:00+00:00')
                self.assertEqual(result['evidence'], {'kind': 'url_inspection', 'url': URL, 'property': expected,
                                                     'verdict': 'PASS', 'coverage_state': 'Submitted and indexed',
                                                     'last_crawl_at': '2024-01-01T00:05:00+00:00'})
        missing = self.fetch('gsc', lambda _: httpx.Response(200, json={'inspectionResult': {'indexStatusResult': {'verdict': 'NEUTRAL'}}}))
        self.assertEqual(missing['status'], 'done')
        self.assertIsNone(missing['observed_at'])
        self.assertIsNone(missing['stale'])

    def test_gsc_other_host_or_non_explicit_properties_never_send(self):
        for prop in ('https://sibling.example/', f'https://{HOST}.evil.example/', 'sc-domain:sibling.example',
                     f'sc-domain:sub.{HOST}', f'http://{HOST}/', f'https://{HOST}/guide/', f'https://u:p@{HOST}/',
                     f'https://{HOST}/?secret=1'):
            with self.subTest(property=prop), patch.dict(os.environ, {'GSC_PROPERTY': prop}):
                self.assertNotEqual(self.fetch('gsc', self.assert_no_request)['status'], 'done')
        self.assertEqual(self.fetch('gsc', self.assert_no_request, url=f'http://{HOST}/guide')['reason'], 'property_scope_mismatch')

    def test_yandex_checks_verified_site_detail_before_getting_host_diagnostics(self):
        requests = []
        def handler(request):
            self.assertEqual(request.method, 'GET')
            self.assertEqual(request.headers['Authorization'], 'OAuth ' + ENV['YANDEX_WEBMASTER_ACCESS_TOKEN'])
            endpoint = str(request.url)
            requests.append(endpoint)
            if endpoint == YANDEX:
                return httpx.Response(200, json=host_detail() | {'main_mirror': {'host_id': 'https:other.example:443'}})
            self.assertEqual(endpoint, YANDEX + '/diagnostics')
            return httpx.Response(200, json={'problems': {'NO_SITEMAPS': {'severity': 'FATAL', 'state': 'PRESENT',
                                                                         'last_state_update': '2024-01-01T00:00:00,000+0300'}}})

        result = self.fetch('yandex_webmaster', handler)
        self.assertEqual(requests, [YANDEX, YANDEX + '/diagnostics'])
        self.assertEqual(result['status'], 'done')
        self.assertIsNone(result['stale'])
        self.assertIsNone(result['observed_at'])
        self.assertEqual(result['evidence'], {'kind': 'host_diagnostics', 'origin': f'https://{HOST}/', 'problems': {
            'NO_SITEMAPS': {'severity': 'FATAL', 'state': 'PRESENT', 'last_state_update': '2023-12-31T21:00:00+00:00'}}})
        empty = self.fetch('yandex_webmaster', lambda request: httpx.Response(200, json=(
            host_detail() if str(request.url) == YANDEX else {'problems': {}})))
        self.assertEqual((empty['status'], empty['evidence']['problems']), ('done', {}))

    def test_yandex_visibility_reads_summary_for_exact_verified_host(self):
        calls = []
        def handler(request):
            self.assertEqual(request.method, 'GET')
            self.assertEqual(request.headers['Authorization'], 'OAuth ' + ENV['YANDEX_WEBMASTER_ACCESS_TOKEN'])
            endpoint = str(request.url)
            calls.append(endpoint)
            if endpoint == YANDEX:
                return httpx.Response(200, json=host_detail() | {'host_data_status': 'OK'})
            self.assertEqual(endpoint, YANDEX + '/summary')
            return httpx.Response(200, json={'sqi': 160, 'searchable_pages_count': 0, 'excluded_pages_count': 98})

        result = self.fetch('yandex_visibility', handler)
        self.assertEqual(calls, [YANDEX, YANDEX + '/summary'])
        self.assertEqual(result['status'], 'done')
        self.assertEqual(result['evidence'], {'kind': 'host_visibility', 'origin': f'https://{HOST}/', 'host_data_status': 'OK',
                                              'sqi': 160, 'searchable_pages_count': 0, 'excluded_pages_count': 98})
        self.assertIsNone(result['observed_at'])
        with patch.dict(os.environ, {'YANDEX_WEBMASTER_HOST_ID': 'https:other.example:443'}):
            self.assertEqual(self.fetch('yandex_visibility', self.assert_no_request)['reason'], 'property_scope_mismatch')

    def test_yandex_visibility_does_not_convert_unavailable_counts_to_zero(self):
        for state in ('NOT_INDEXED', 'NOT_LOADED'):
            with self.subTest(state=state):
                def handler(request):
                    self.assertEqual(str(request.url), YANDEX)
                    return httpx.Response(200, json=host_detail() | {'host_data_status': state})
                result = self.fetch('yandex_visibility', handler)
                self.assertEqual(result['evidence']['host_data_status'], state)
                self.assertNotIn('searchable_pages_count', result['evidence'])
                self.assertNotIn('sqi', result['evidence'])
        def invalid(request):
            return httpx.Response(200, json=host_detail() if str(request.url) == YANDEX else {'sqi': True})
        self.assertEqual(self.fetch('yandex_visibility', invalid)['status'], 'error')

    def test_ahrefs_domain_rating_is_opt_in_exact_and_never_estimated(self):
        with patch.dict(os.environ, {'PAID_API_ENABLED': 'false'}):
            self.assertFalse(configured('ahrefs_dr'))
            self.assertEqual(self.fetch('ahrefs_dr', self.assert_no_request)['status'], 'not_configured')
        self.assertEqual(self.fetch('ahrefs_dr', self.assert_no_request, project_host='other.example')['reason'], 'invalid_target')
        def handler(request):
            self.assertEqual(request.method, 'GET')
            self.assertEqual(str(request.url.copy_with(query=None)), AHREFS)
            self.assertEqual(request.headers['Authorization'], 'Bearer ' + ENV['AHREFS_API_KEY'])
            self.assertEqual(dict(request.url.params), {'target': HOST, 'date': datetime.now(timezone.utc).date().isoformat(), 'output': 'json'})
            return httpx.Response(200, json={'domain_rating': {'domain_rating': 0, 'ahrefs_rank': 10}})
        result = self.fetch('ahrefs_dr', handler)
        self.assertEqual(result['status'], 'done')
        self.assertEqual(result['evidence'], {'kind': 'domain_rating', 'domain': HOST, 'domain_rating': 0, 'as_of': result['observed_at']})
        for rating, status in ((None, 'not_measured'), (-1, 'error'), (101, 'error'), (True, 'error')):
            with self.subTest(rating=rating):
                result = self.fetch('ahrefs_dr', lambda _: httpx.Response(200, json={'domain_rating': {'domain_rating': rating}}))
                self.assertEqual(result['status'], status)
                self.assertIsNone(result['evidence'])

    def test_yandex_never_uses_diagnostics_for_other_or_unverified_site(self):
        for change in ({'host_id': 'https:other.example:443'}, {'ascii_host_url': 'https://other.example/'},
                       {'ascii_host_url': f'http://{HOST}/'}, {'verified': False}, {'verified': 1}):
            with self.subTest(change=change):
                def handler(request):
                    self.assertEqual(str(request.url), YANDEX)
                    return httpx.Response(200, json=host_detail() | change)
                result = self.fetch('yandex_webmaster', handler)
                self.assertEqual(result['status'], 'error')
                self.assertIsNone(result['evidence'])
        for host_id in ('https:other.example:443', f'https:{HOST}:443/diagnostics', f'https:{HOST}%2Fother:443'):
            with self.subTest(host_id=host_id), patch.dict(os.environ, {'YANDEX_WEBMASTER_HOST_ID': host_id}):
                self.assertNotEqual(self.fetch('yandex_webmaster', self.assert_no_request)['status'], 'done')

    def test_unsafe_targets_are_not_sent(self):
        for url in (f'https://u:p@{HOST}/', f'https://{HOST}/?token=secret', 'file:///etc/hosts', 'https://127.0.0.1/',
                    'https://0x7f.0.0.0x1/', 'https://app.localhost/', 'https://sibling.example/', f'https://{HOST}:8080/'):
            with self.subTest(url=url):
                result = self.fetch('psi', self.assert_no_request, url=url)
                self.assertEqual((result['status'], result['reason']), ('error', 'invalid_target'))
        self.assertEqual(self.fetch('psi', self.assert_no_request, device='tablet')['reason'], 'unsupported_device')

    def test_failures_are_bounded_and_do_not_echo_vendor_auth_evidence(self):
        secret = ENV['CRUX_API_KEY']
        responses = ((httpx.Response(302, headers={'Location': 'https://outside.example/'}), 'provider_unavailable'),
                     (httpx.Response(429, json={'error': {'message': secret}}), 'provider_unavailable'),
                     (httpx.Response(403, json={'error': {'message': secret}}), 'provider_unavailable'),
                     (httpx.Response(404, json={'error': {'code': 404, 'status': 'OTHER', 'message': secret}}), 'provider_unavailable'),
                     (httpx.Response(200, content=secret.encode()), 'invalid_response'),
                     (httpx.Response(200, headers={'Content-Length': '300000'}, content=b'{}'), 'payload_too_large'))
        for response, reason in responses:
            with self.subTest(status=response.status_code, reason=reason):
                calls = []
                def handler(request):
                    calls.append(str(request.url))
                    return response
                result = self.fetch('crux', handler)
                self.assertEqual(calls, [CRUX])
                self.assertEqual((result['status'], result['reason'], result['evidence']), ('error', reason, None))
                self.assertNotIn(secret, json.dumps(result))

        def timeout(request):
            self.assertEqual(request.extensions['timeout'], {'connect': 3, 'read': 8, 'write': 3, 'pool': 2})
            raise httpx.ReadTimeout(secret, request=request)
        result = self.fetch('crux', timeout)
        self.assertEqual(result['reason'], 'timeout')
        self.assertNotIn(secret, json.dumps(result))

    def test_streamed_payload_without_length_stops_at_byte_limit_and_closes(self):
        class TooLarge(httpx.SyncByteStream):
            closed = False

            def __iter__(self):
                yield b'x' * (256 * 1024)
                yield b'x'
                raise AssertionError('read beyond limit')

            def close(self):
                self.closed = True

        stream = TooLarge()
        result = self.fetch('crux', lambda _: httpx.Response(200, stream=stream))
        self.assertEqual(result['reason'], 'payload_too_large')
        self.assertTrue(stream.closed)
