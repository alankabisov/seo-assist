import unittest
from contextlib import nullcontext
from datetime import datetime, timezone
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi import HTTPException
from fastapi.testclient import TestClient

import main
import wordstat

ENV = {'PAID_API_ENABLED': 'true', 'YANDEX_CLOUD_FOLDER_ID': 'fixture-folder',
       'YANDEX_WORDSTAT_API_KEY': 'fixture-key', 'YANDEX_WORDSTAT_MAX_DAILY_REQUESTS': '10'}


class WordstatTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict('os.environ', ENV, clear=True))
        self.stream = self.enterContext(patch('wordstat.httpx.stream'))

    def payload(self, report='phrases', **fields):
        return {'phrase': ' теннис ', 'report': report, 'token': str(uuid4()), **fields}

    def response(self, **kwargs):
        self.stream.return_value = nullcontext(httpx.Response(**kwargs))

    def collect(self, report='phrases', **fields):
        return wordstat.collect(wordstat.Research(**self.payload(report, **fields)))

    def assert_endpoint(self, method, body, device='DEVICE_ALL'):
        args, kwargs = self.stream.call_args
        self.assertEqual(args, ('POST', f'https://searchapi.api.cloud.yandex.net/v2/wordstat/{method}'))
        self.assertEqual(kwargs['json'], {'phrase': 'теннис', 'folderId': 'fixture-folder', 'devices': [device], **body})
        self.assertEqual(kwargs['headers'], {'Authorization': 'Api-Key fixture-key'})
        self.assertIs(kwargs['trust_env'], False)

    def test_paid_opt_in_and_validation(self):
        client = TestClient(main.app)
        with patch('main.db') as database:
            self.assertTrue(client.get('/api/v1/integrations').json()['wordstat']['available'])
            self.assertEqual(client.post('/api/v1/wordstat', json=self.payload()).status_code, 409)
            for invalid in ({'phrase': '   '}, {'phrase': 'a\nb'}, {'region': '000'}, {'device': 'mobile'},
                            {'report': 'regions', 'region': '213'}, {'approved': 'true'}):
                self.assertEqual(client.post('/api/v1/wordstat', json=self.payload(**invalid)).status_code, 422)
            for disabled in ({'YANDEX_WORDSTAT_MAX_DAILY_REQUESTS': 'invalid'}, {'PAID_API_ENABLED': 'false'},
                             {'YANDEX_WORDSTAT_API_KEY': ''}, {'YANDEX_CLOUD_FOLDER_ID': ''}):
                with patch.dict('os.environ', disabled):
                    self.assertFalse(client.get('/api/v1/integrations').json()['wordstat']['available'])
                    response = client.post('/api/v1/wordstat', json=self.payload(approved=True))
                    self.assertEqual(response.status_code, 409)
            database.assert_not_called()
        self.stream.assert_not_called()

    def test_batch_validation_and_confirmation_precede_reservation(self):
        client = TestClient(main.app)
        payload = {'phrases': [' a ', 'a', '+b'], 'approved': True, 'max_requests': 2, 'token': str(uuid4())}
        with patch('main.db') as database:
            for invalid in ({'phrases': []}, {'phrases': [' ']}, {'phrases': ['a\nb']}, {'phrases': ['x' * 401]},
                            {'phrases': list(map(str, range(11)))}, {'max_requests': True}):
                response = client.post('/api/v1/wordstat/batch', json={**payload, **invalid})
                self.assertEqual(response.status_code, 422)
            for unapproved in ({'approved': False}, {'max_requests': 1}, {'max_requests': 3}):
                response = client.post('/api/v1/wordstat/batch', json={**payload, **unapproved})
                self.assertEqual(response.status_code, 409)
            database.assert_not_called()
        self.stream.assert_not_called()

    def test_batch_preserves_order_and_successful_details_when_a_phrase_fails(self):
        client = TestClient(main.app)
        token = uuid4()
        payload = {'phrases': [' теннис ', 'теннис', 'ошибка', '+сквош'], 'device': 'tablet', 'region': '213',
                   'approved': True, 'max_requests': 3, 'token': str(token)}

        def provider(method, body):
            self.assertEqual(method, 'topRequests')
            self.assertEqual((body['regions'], body['devices']), (['213'], ['DEVICE_TABLET']))
            if body['phrase'] == 'ошибка':
                raise HTTPException(502, 'Ошибка источника')
            if body['phrase'] == '+сквош':
                return {}
            return {'totalCount': '75', 'results': [{'phrase': 'большой теннис', 'count': '45'}],
                    'associations': [{'phrase': 'теннисные корты', 'count': '30'}]}

        with patch('main.db'), patch('wordstat.reserve') as reserve, patch('wordstat.request', side_effect=provider) as send:
            response = client.post('/api/v1/wordstat/batch', json=payload)
            self.assertEqual(reserve.call_args.args[1:], (token, 3))
            self.assertEqual(send.call_count, 3)
        self.assertEqual(response.status_code, 200)
        first, failed, last = response.json()['rows']
        self.assertEqual((first['phrase'], first['total_count']), ('теннис', 75))
        self.assertEqual(first['top'], [{'phrase': 'большой теннис', 'count': 45}])
        self.assertEqual(first['similar'], [{'phrase': 'теннисные корты', 'count': 30}])
        self.assertEqual(failed, {'phrase': 'ошибка', 'error': 'Ошибка источника'})
        self.assertEqual((last['phrase'], last['total_count']), ('+сквош', 0))

    def test_top_contract_preserves_operators_and_loads_both_lists(self):
        self.response(status_code=200, json={'totalCount': '428', 'results': [{'phrase': 'теннис', 'count': '120'}],
                                             'associations': [{'phrase': 'теннисные корты', 'count': '65'}]})
        client = TestClient(main.app)
        payload = {**self.payload(device='phone', region='00213', approved=True), 'phrase': ' !теннис '}
        with patch('main.db'), patch('wordstat.reserve') as reserve:
            response = client.post('/api/v1/wordstat', json=payload)
        self.assertEqual(response.status_code, 200)
        reserve.assert_called_once()
        data = response.json()
        self.assertEqual((data['phrase'], data['total_count']), ('!теннис', 428))
        self.assertEqual(data['top'], [{'phrase': 'теннис', 'count': 120}])
        self.assertEqual(data['similar'][0]['count'], 65)
        self.assertEqual(self.stream.call_args.kwargs['json']['phrase'], '!теннис')
        self.assertEqual(self.stream.call_args.kwargs['json']['regions'], ['213'])
        self.assertEqual(self.stream.call_args.kwargs['json']['numPhrases'], '50')
        self.assertEqual(self.stream.call_args.kwargs['json']['devices'], ['DEVICE_PHONE'])

    def test_dynamics_uses_full_months_and_does_not_invent_missing_data(self):
        self.response(status_code=200, json={'results': [
            {'date': '2024-02-01T00:00:00Z', 'count': '105', 'share': 0.002},
            {'date': '2023-03-01T00:00:00Z', 'count': '0', 'share': '0.0'},
        ]})
        with patch('wordstat.datetime', wraps=datetime) as clock:
            clock.now.return_value = datetime(2024, 3, 1, tzinfo=timezone.utc)
            result = self.collect('dynamics', region='213')
        self.assert_endpoint('dynamics', {'period': 'PERIOD_MONTHLY', 'fromDate': '2023-03-01T00:00:00Z',
                                         'toDate': '2024-02-29T00:00:00Z', 'regions': ['213']})
        self.assertEqual(result['points'], [{'date': '2023-03-01', 'count': 0, 'share': 0},
                                            {'date': '2024-02-01', 'count': 105, 'share': 0.002}])

    def test_regions_sort_by_count_and_keep_unknown_ids(self):
        self.response(status_code=200, json={'results': [
            {'region': '99999999', 'count': '25', 'share': '0.05', 'affinityIndex': '88'},
            {'region': '213', 'count': '428', 'share': 0.08, 'affinityIndex': 125},
        ]})
        result = self.collect('regions', device='desktop')
        self.assert_endpoint('regions', {'region': 'REGION_ALL'}, 'DEVICE_DESKTOP')
        self.assertEqual([(row['id'], row['name'], row['affinity']) for row in result['regions']],
                         [('213', 'Москва', 125), ('99999999', None, 88)])

    def test_empty_results_and_safe_provider_errors(self):
        self.response(status_code=200, json={})
        self.assertEqual(self.collect()['top'], [])
        for report, kwargs in (
            ('phrases', {'status_code': 403, 'text': 'provider-private-detail'}),
            ('phrases', {'status_code': 200, 'json': {'totalCount': 'invalid'}}),
            ('dynamics', {'status_code': 200, 'json': {'results': [{'date': '2020-01-01T00:00:00Z'}]}}),
            ('regions', {'status_code': 200, 'json': {'results': [{'region': '213', 'share': 'Infinity'}]}}),
            ('regions', {'status_code': 200, 'content': b' ' * 2_000_001}),
        ):
            self.response(**kwargs)
            with self.subTest(kwargs=kwargs.keys()), self.assertRaises(HTTPException) as error:
                self.collect(report)
            self.assertEqual(error.exception.status_code, 502)
            self.assertNotIn('provider-private-detail', error.exception.detail)
        self.stream.side_effect = httpx.ReadTimeout('provider-private-detail')
        with self.assertRaises(HTTPException) as error:
            self.collect()
        self.assertEqual(error.exception.status_code, 504)
        self.assertNotIn('provider-private-detail', error.exception.detail)
