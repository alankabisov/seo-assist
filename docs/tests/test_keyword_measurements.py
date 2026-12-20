import unittest
from contextlib import nullcontext
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

import google_console
import main

ENV = {'PAID_API_ENABLED': 'true', 'YANDEX_CLOUD_FOLDER_ID': 'fixture', 'YANDEX_SEARCH_API_KEY': 'fixture',
       'YANDEX_SEARCH_MAX_DAILY_REQUESTS': '100', 'YANDEX_WORDSTAT_API_KEY': 'fixture',
       'YANDEX_WORDSTAT_MAX_DAILY_REQUESTS': '100', 'GSC_ACCESS_TOKEN': 'fixture', 'GSC_PROPERTY': 'sc-domain:example.net'}


class MeasurementsContractTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict('os.environ', ENV, clear=True))
        self.http = self.enterContext(patch('google_console.httpx.stream'))

    def test_estimate_normalizes_phrases_and_limits_the_google_scope(self):
        client = TestClient(main.app)
        payload = {'domain': 'https://example.net/', 'engine': 'google', 'device': 'all', 'region': 'rus', 'keywords': [' Тест ', 'тест', 'б']}
        with patch('main.db') as database:
            good = client.post('/api/v1/keyword-measurements/estimate', json=payload)
            self.assertEqual(good.status_code, 200)
            self.assertEqual(good.json()['calls'], {'google': 2, 'yandex': 0, 'wordstat': 2})
            wrong_property = client.post('/api/v1/keyword-measurements/estimate', json={**payload, 'domain': 'elsewhere.example'})
            self.assertEqual(wrong_property.json()['calls']['google'], 0)
            self.assertTrue(wrong_property.json()['rank_reason'])
            self.assertEqual(client.post('/api/v1/keyword-measurements/estimate', json={**payload, 'region': '1011969'}).status_code, 422)
            database.assert_not_called()
        self.http.assert_not_called()

    def test_google_exact_query_country_and_all_devices(self):
        dates = {'startDate': '2026-11-01', 'endDate': '2026-11-28'}
        self.http.return_value = nullcontext(httpx.Response(200, json={'rows': [{'position': 12.75}]}))
        project = {'domain': 'example.net', 'region': 'rus', 'device': 'all'}
        prop = 'sc-domain:example.net'
        self.assertEqual(google_console.position(project, 'тест', dates, prop), 12.75)
        self.assertEqual(self.http.call_args.args, ('POST', 'https://www.googleapis.com/webmasters/v3/sites/sc-domain%3Aexample.net/searchAnalytics/query'))
        request = self.http.call_args.kwargs['json']
        self.assertEqual(request['dimensionFilterGroups'], [{'filters': [
            {'dimension': 'query', 'operator': 'equals', 'expression': 'тест'},
            {'dimension': 'country', 'operator': 'equals', 'expression': 'rus'},
        ]}])
        self.assertEqual((request['dataState'], request['startDate'], request['endDate']), ('final', *dates.values()))
        self.http.return_value = nullcontext(httpx.Response(200, json={}))
        self.assertIsNone(google_console.position({**project, 'device': 'mobile'}, 'тест', dates, prop))
        self.assertEqual(self.http.call_args.kwargs['json']['dimensionFilterGroups'][0]['filters'][-1]['expression'], 'MOBILE')
        with self.assertRaises(ValueError):
            google_console.position(project, 'тест', dates, 'https://example.net/')
        self.assertEqual(self.http.call_count, 2)

    def test_google_zero_impressions_placeholder_is_no_data(self):
        project = {'domain': 'example.net', 'region': 'rus', 'device': 'all'}
        dates = {'startDate': '2026-11-20', 'endDate': '2026-12-17'}
        prop = 'sc-domain:example.net'
        row = {'clicks': 0, 'impressions': 0, 'ctr': 0, 'position': 0}
        self.http.return_value = nullcontext(httpx.Response(200, json={'rows': [row]}))
        self.assertIsNone(google_console.position(project, 'тест', dates, prop))
        for impressions in (1, False, None):
            with self.subTest(impressions=impressions):
                self.http.return_value = nullcontext(httpx.Response(200, json={'rows': [{**row, 'impressions': impressions}]}))
                with self.assertRaisesRegex(ValueError, 'Некорректный ответ'):
                    google_console.position(project, 'тест', dates, prop)