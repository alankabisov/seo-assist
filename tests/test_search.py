import base64
import json
import unittest
from unittest.mock import patch

import httpx

from analysis import csv_cell, fixture, hostname, normalize, report
from providers import ENDPOINT, MOBILE_UA, collect, parse

CONFIG = {'YANDEX_CLOUD_FOLDER_ID': 'folder-fixture', 'YANDEX_SEARCH_API_KEY': 'key-fixture',
          'PAID_API_ENABLED': 'true', 'YANDEX_SEARCH_MAX_DAILY_REQUESTS': '2'}
XML = b'''<?xml version="1.0" encoding="UTF-8"?>
<yandexsearch><response><found priority="all">100</found><results>
<grouping mode="flat"><page first="1" last="2">0</page>
<group><doc><url>https://edumaia.ru/a?q=1</url><title>Text <hlword>word</hlword></title>
<passages><passage>A <hlword>phrase</hlword></passage></passages></doc></group>
<group><doc><url>https://other.example/</url></doc></group>
</grouping><ads><doc><url>https://ads.example/</url></doc></ads></results></response></yandexsearch>'''


class SearchTests(unittest.TestCase):
    def test_domain_and_terms(self):
        self.assertEqual(hostname('https://EDUMAIA.RU/abc?utm_source=example'), 'edumaia.ru')
        self.assertEqual(normalize([' Тренажёр   ЕГЭ ', 'тренажер егэ', ' ']), ['тренажер егэ'])
        for value in ('ftp://edumaia.ru', 'https://user@edumaia.ru', 'localhost', 'https://edumaia.ru:80'):
            with self.assertRaises(ValueError):
                hostname(value)

    def test_official_rest_contract(self):
        captured = []

        def respond(request):
            captured.append(json.loads(request.content))
            self.assertEqual((request.method, str(request.url)), ('POST', ENDPOINT))
            self.assertEqual(request.headers['authorization'], 'Api-Key key-fixture')
            return httpx.Response(200, json={'rawData': base64.b64encode(XML).decode()})

        with httpx.Client(transport=httpx.MockTransport(respond)) as client, patch.dict('os.environ', CONFIG, clear=True), patch('providers.httpx.stream', side_effect=lambda *a, **kw: client.stream(*a, **{k: v for k, v in kw.items() if k != 'trust_env'})):
            rows = collect({'engine': 'yandex', 'region': '213', 'device': 'mobile'}, 'математика', 'live')
            default = collect({'engine': 'yandex', 'region': '', 'device': 'desktop'}, 'математика', 'live')
        self.assertEqual(captured[0], {'query': {'searchType': 'SEARCH_TYPE_RU', 'queryText': 'математика', 'page': '0',
                                                'fixTypoMode': 'FIX_TYPO_MODE_OFF', 'familyMode': 'FAMILY_MODE_MODERATE'},
                                       'groupSpec': {'groupMode': 'GROUP_MODE_FLAT', 'groupsOnPage': '100', 'docsInGroup': '1'},
                                       'folderId': 'folder-fixture', 'responseFormat': 'FORMAT_XML',
                                       'region': '213', 'userAgent': MOBILE_UA})
        self.assertEqual(captured[1], {k: v for k, v in captured[0].items() if k not in ('region', 'userAgent')})
        self.assertEqual(rows, default)
        self.assertEqual([(row['host'], row['rank'], row['group_rank']) for row in rows], [('edumaia.ru', 1, 1), ('other.example', 2, 2)])
        self.assertEqual((rows[0]['title'], rows[0]['url'], rows[0]['snippet']), ('Text word', 'https://edumaia.ru/a?q=1', 'A phrase'))

    def test_rejects_malformed_or_different_provider_xml(self):
        for xml in (b'<yandexsearch>', b'<!DOCTYPE yandexsearch><yandexsearch/>', b'<yandexsearch><response><error code="32"/></response></yandexsearch>',
                    b'<response><results/></response>', XML.replace(b'mode="flat"', b'mode="deep"'),
                    XML.replace(b'>0</page>', b'>1</page>'), XML.replace(b'</doc></group>', b'</doc><doc/></group>', 1),
                    XML.replace(b'https://other.example/', b'javascript:alert()')):
            with self.subTest(xml=xml), self.assertRaises(ValueError):
                parse(xml)

    def test_explicit_empty_is_valid(self):
        self.assertEqual(parse(b'<yandexsearch><response><found priority="all">0</found></response></yandexsearch>'), [])
        self.assertEqual(parse(b'<yandexsearch><response><error code="15"/></response></yandexsearch>'), [])

    def test_response_errors_are_bounded_and_do_not_echo_provider_body(self):
        project = {'engine': 'yandex', 'region': '', 'device': 'desktop'}
        for status, content, expected in ((429, b'raw provider message', 'HTTP 429'), (200, b'{"rawData": "!"}', 'JSON/Base64'),
                                          (200, b'x' * 2_000_001, 'превышает допустимый размер')):
            with self.subTest(status=status, expected=expected), patch.dict('os.environ', CONFIG, clear=True), patch('providers.httpx.stream') as stream:
                stream.return_value.__enter__.return_value = httpx.Response(status, content=content)
                with self.assertRaisesRegex(ValueError, expected):
                    collect(project, 'егэ', 'live')
                stream.assert_called_once()

    def test_coverage_does_not_infer_top10_absence_from_short_response(self):
        a, b = 'егэ математика профиль', 'решение задач егэ по математике'
        full = [{'host': f'site{i}.example', 'rank': i} for i in range(1, 11)]
        observed = {a: {'results': fixture(a)}, b: {'results': fixture(b)}, 'bad': {'error': 'quota'},
                    'empty': {'results': []}, 'full': {'results': full}}
        data = report('edumaia.ru', [a, b, 'missing', 'bad', 'empty', 'full'], observed, requested_depth=10)
        self.assertEqual([row['state'] for row in data['rows']], ['ranked', 'not_in_returned_depth', 'no_snapshot', 'error', 'no_results', 'outside_top_10'])
        self.assertEqual([row['returned_depth'] for row in data['rows']], [3, 3, None, None, 0, 10])
        self.assertEqual((data['covered'], data['top3'], data['top10']), (4, 1, 1))
        self.assertEqual(data['competitors'][0]['coverage'], 2)
        self.assertEqual(data['competitors'][0]['overlap'], 1)

    def test_one_call_finds_rank_23_without_changing_top10_metrics(self):
        groups = b''.join(f'<group><doc><url>https://{host}/</url></doc></group>'.encode() for host in (
            'target.example' if rank == 23 else f'rival{rank}.example' for rank in range(1, 101)))
        xml = b'<yandexsearch><response><results><grouping mode="flat"><page>0</page>' + groups + b'</grouping></results></response></yandexsearch>'
        with patch.dict('os.environ', CONFIG, clear=True), patch('providers.httpx.stream') as stream:
            stream.return_value.__enter__.return_value = httpx.Response(200, json={'rawData': base64.b64encode(xml).decode()})
            rows = collect({'engine': 'yandex', 'region': '', 'device': 'desktop'}, 'keyword', 'live')
            stream.assert_called_once()
        data = report('target.example', ['found', 'full', 'short'], {
            'found': {'results': rows}, 'full': {'results': [dict(row, host='other.example') for row in rows]},
            'short': {'results': rows[:20]},
        }, requested_depth=100)
        self.assertEqual([(row['rank'], row['state'], row['returned_depth']) for row in data['rows']],
                         [(23, 'ranked', 100), (None, 'outside_requested_depth', 100), (None, 'not_in_returned_depth', 20)])
        self.assertEqual((data['top3'], data['top10']), (0, 0))
        self.assertEqual({row['domain'] for row in data['competitors']}, {'other.example', *(f'rival{i}.example' for i in range(1, 11))})
        self.assertTrue(all(row['overlap'] == 0 for row in data['competitors']))
        with self.assertRaises(ValueError):
            parse(xml, depth=10)

    def test_csv_escapes_formulas(self):
        for value in ('=1+1', ' +123', '-a', '@x', '\tvalue'):
            self.assertEqual(csv_cell(value), "'" + value)
        self.assertEqual(csv_cell('normal'), 'normal')

    def test_no_paid_calls_if_disabled_invalid_cap_or_google(self):
        for engine, overrides in (('yandex', {'PAID_API_ENABLED': 'false'}), ('yandex', {'YANDEX_SEARCH_MAX_DAILY_REQUESTS': 'broken'}),
                                  ('yandex', {'YANDEX_SEARCH_API_KEY': ''}), ('google', {})):
            with self.subTest(engine=engine, overrides=overrides), patch.dict('os.environ', {**CONFIG, **overrides}, clear=True), patch('providers.httpx.stream') as stream:
                with self.assertRaises(ValueError):
                    collect({'engine': engine}, 'егэ', 'live')
                stream.assert_not_called()
        with self.assertRaises(ValueError):
            collect({}, 'unknown', 'demo')
