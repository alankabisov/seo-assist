import io
import unittest
from datetime import date
from unittest.mock import patch

import httpx
from warcio.statusandheaders import StatusAndHeaders
from warcio.warcwriter import WARCWriter

from backlink_analytics import anchor_class, audit, gap
from backlink_evidence import record_archive, wat_links
from backlink_providers import LinkQuery, LinkResult, MockBacklinkProvider, ProviderError, SERankingProvider, se_result
from backlink_service import make_query
from backlink_targets import host_name, page_url, query_name
from backlink_verify import SafeCrawler, monitor_events, parse_html, public_ip
from brand_mentions import brand_pattern, inspect_page
from internal_link_audit import graph, sitemap_urls

SRC = 'https://news.example/article'
TARGET = 'https://example.ru/page'
VENDOR = {'url_from': SRC, 'url_to': TARGET, 'nofollow': False, 'anchor': '=example', 'inlink_rank': 0,
          'domain_inlink_rank': 52, 'first_seen': '2025-02-01', 'last_visited': '2025-02-06'}


class LinkTests(unittest.TestCase):
    def test_targets_and_bounds(self):
        self.assertEqual(host_name('Новости.пример.рф.'), 'xn--b1amnebsh.xn--e1afmkfd.xn--p1ai')
        self.assertEqual(query_name('https://News.пример.рф/путь', 'domain'), 'xn--e1afmkfd.xn--p1ai')
        self.assertEqual(query_name('www.blog.blogspot.com', 'domain'), 'blog.blogspot.com')
        self.assertEqual(query_name('news.example.co.uk', 'host'), 'news.example.co.uk')
        self.assertEqual(query_name('https://пример.рф/путь#fragment', 'url'), 'https://xn--e1afmkfd.xn--p1ai/%D0%BF%D1%83%D1%82%D1%8C')
        for value in ('127.0.0.1', 'foo\x00.example', 'https://a@public.example', 'foo.example:20'):
            with self.assertRaises(ValueError):
                query_name(value, 'domain')
        with patch.dict('os.environ', {'BACKLINK_MAX_RECORDS_PER_REQUEST': '20', 'BACKLINK_MAX_RECORDS_PER_ANALYSIS': '10'}):
            self.assertEqual(make_query('backlinks', 'example.ru', 'domain').limit, 10)
            with self.assertRaises(ValueError):
                make_query('backlinks', 'example.ru', 'domain', 11)
            with self.assertRaises(ValueError):
                make_query('history', 'example.ru', 'domain', start=date(2025, 1, 1), end=date(2025, 1, 11))

    def adapter(self, callback, retries=0):
        return SERankingProvider('mock-only', retries=retries, transport=httpx.MockTransport(callback))

    def test_auth_cost_partial_nulls_and_duplicate_rows(self):
        def upstream(request):
            self.assertEqual(request.url.path, '/v1/backlinks/all')
            self.assertEqual(dict(request.url.params), {'target': 'example.ru', 'mode': 'domain', 'output': 'json', 'limit': '3'})
            self.assertEqual(request.headers['Authorization'], 'Token mock-only')
            return httpx.Response(200, json={'backlinks': [VENDOR, VENDOR, VENDOR | {'url_from': 'javascript:bad'}]})

        query = LinkQuery('backlinks', 'example.ru', 'domain', 3)
        provider = self.adapter(upstream)
        self.assertEqual(provider.estimate(query), 3)
        result, spent = provider.fetch(query, lambda: None, 3)
        self.assertEqual((result.received, len(result.items), result.partial, spent), (3, 1, True, 3))
        row = result.items[0]
        self.assertEqual((row['is_follow'], row['source_page_authority'], row['last_seen_at']), (True, 0, '2025-02-06'))
        self.assertIsNone(row['rel_attributes'])
        self.assertIsNone(row['verification_status'])
        self.assertEqual(result.metric_names['source_domain_authority'], 'Domain InLink Rank')

    def test_summary_history_and_other_envelopes(self):
        summary = se_result(LinkQuery('summary', 'example.ru', 'domain', 1), {'summary': [
            {'backlinks': 5, 'dofollow_backlinks': 0, 'top_tlds': [{'tld': 'ru', 'count': 2}], 'domain_inlink_rank': 33}]}).items[0]
        self.assertEqual((summary['backlinks'], summary['follow'], summary['nofollow'], summary['domain_authority']), (5, 0, None, 33))
        self.assertEqual(summary['top_tlds'], [{'label': 'ru', 'count': 2}])
        fixtures = {
            'metrics': ('metrics', {'ips': 2}, 'ips', 2), 'subnets': ('metrics', {'subnets': 5}, 'subnets', 5),
            'referring_domains': ('refdomains', {'refdomain': 'NEWS.пример.рф.'}, 'domain', 'news.xn--e1afmkfd.xn--p1ai'),
            'domain_changes': ('new_lost_refdomains', {'refdomain': 'x.example', 'new_lost_type': 'new'}, 'status', 'new'),
            'changes': ('new_lost_backlinks', VENDOR | {'new_lost_type': 'lost', 'new_lost_date': '2025-01-01'}, 'lost_at', '2025-01-01'),
            'history': ('backlinks_count', {'date': '2025-01-01', 'backlinks': 10}, 'backlinks', 10),
            'domain_change_counts': ('new_lost_refdomains_count', {'date': '2025-01-01', 'lost': 3}, 'lost', 3),
            'change_counts': ('new_lost_backlinks_count', {'date': '2025-01-01', 'new': 3}, 'new', 3),
            'ips': ('ips', {'ip': '1.1.1.1'}, 'ip', '1.1.1.1'), 'pages': ('pages', {'url': TARGET}, 'url', TARGET),
            'anchors': ('anchors', {'anchor': ''}, 'anchor_text', ''),
            'domain_authority': ('pages', {'domain_inlink_rank': 42}, 'domain_authority', 42),
            'page_authority': ('pages', {'inlink_rank': 41}, 'page_authority', 41),
            'domain_authority_history': ('ranks', {'date': '2025-01-01', 'domain_inlink_rank': 42}, 'domain_authority', 42),
            'page_authority_history': ('ranks', {'date': '2025-01-01', 'inlink_rank': 41}, 'page_authority', 41),
        }
        for report, (envelope, data, key, expected) in fixtures.items():
            with self.subTest(report=report):
                query = LinkQuery(report, 'example.ru', 'domain', 5, '2025-01-01', '2025-01-03')
                self.assertEqual(se_result(query, {envelope: [data]}).items[0][key], expected)
        self.assertEqual(se_result(LinkQuery('balance', '', 'domain', 1), {'subscription_info': {'units_left': 93}}).items,
                         [{'remaining_provider_credits': 93}])

    def test_raw_never_follows_cursor_and_daily_cost(self):
        query = LinkQuery('raw', 'example.ru', 'domain', 2)
        def upstream(request):
            self.assertNotIn('next', request.url.params)
            self.assertEqual(request.url.path, '/v1/backlinks/raw')
            return httpx.Response(200, json={'backlinks': [VENDOR], 'next': 'opaque'})
        result, credits = self.adapter(upstream).fetch(query, lambda: None, 2)
        self.assertEqual((result.partial, credits), (True, 1))
        self.assertEqual(self.adapter(upstream, 1).estimate(LinkQuery('history', 'example.ru', 'domain', 1, '2025-01-01', '2025-01-03')), 26)

    def test_error_backoff_and_uncertain_billing(self):
        query = LinkQuery('summary', 'example.ru', 'domain', 1)
        for code, message, expected in ((401, '', 'authorization'), (403, 'License expired', 'access_denied'), (400, 'Insufficient funds', 'no_credits')):
            with self.subTest(code=code):
                calls = []
                provider = self.adapter(lambda request: httpx.Response(code, json={'error': {'message': message}}), 2)
                with self.assertRaises(ProviderError) as exc:
                    provider.fetch(query, lambda: calls.append(1), 300)
                self.assertEqual((exc.exception.code, exc.exception.charged, len(calls)), (expected, 0, 1))
        attempts = iter([429, 503, 'timeout'])
        def upstream(request):
            value = next(attempts)
            if value == 'timeout':
                raise httpx.ReadTimeout('mock timeout')
            return httpx.Response(value, headers={'Retry-After': '2'})
        with patch('backlink_providers.time.sleep') as wait, self.assertRaises(ProviderError) as exc:
            self.adapter(upstream, 2).fetch(query, lambda: None, 300)
        self.assertEqual((exc.exception.code, exc.exception.charged, wait.call_count), ('network', 100, 2))
        self.assertGreaterEqual(wait.call_args_list[0][0][0], 2)
        with self.assertRaises(ProviderError) as exc:
            self.adapter(lambda _: self.fail('unexpected paid call'), 1).fetch(query, lambda: None, 100)
        self.assertEqual(exc.exception.code, 'budget')
        with self.assertRaises(ValueError):
            SERankingProvider('secret', base_url='https://unrelated.example')

    def test_mock_provider_and_sample_gap(self):
        query = LinkQuery('referring_domains', 'example.ru', 'domain', 100)
        data = LinkResult([{'domain': 'a.example'}], 1, False)
        self.assertEqual(MockBacklinkProvider({query: data}).fetch(query, lambda: None, 0), (data, 0))
        result = gap({'example.ru': {'rows': data.items, 'complete': False}, 'rival.ru': {'rows': data.items + [{'domain': 'b.example'}], 'complete': True}})
        self.assertFalse(result['coverage_complete'])
        self.assertEqual(result['matrix'][0]['counts'], [1, 1])
        self.assertIsNone(result['items'][0]['shared'])
        self.assertTrue(result['items'][1]['shared'])
        self.assertEqual(anchor_class('Купить курс', 'example.ru'), 'commercial')
        self.assertEqual(anchor_class('Купить курс', 'example.ru', ['купить курс']), 'exact_keyword')
        self.assertEqual(audit([{'source_domain': 'x.example', 'source_domain_authority': 0, 'anchor_text': None}], 'example.ru', []), [])

    def test_html_and_archive_evidence(self):
        html = '<base href="https://donor.example/"><img src="https://example.ru/image"><nav><a href="https://example.ru/page" rel="nofollow UGC">Текст <b>ссылки</b></a></nav>'
        result = parse_html(SRC, 'example.ru', html)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['anchor_text'], 'Текст ссылки')
        self.assertEqual(result[0]['location'], 'nav')
        self.assertTrue(result[0]['nofollow'] and result[0]['ugc'])
        with self.assertRaises(ValueError):
            parse_html(SRC, 'example.ru', '<title>Just a moment...</title>')
        wat = {'Payload-Metadata': {'HTTP-Response-Metadata': {'Response-Message': {'Status': '200'}, 'HTML-Metadata': {'Links': [
            {'path': 'A@/href', 'url': TARGET}, {'path': 'IMG@/src', 'url': 'https://example.ru/image'}]}}}}
        archived = wat_links(wat, SRC, 'example.ru')
        self.assertEqual([x['target_url'] for x in archived], [TARGET])
        self.assertIsNone(archived[0]['rel'])

    def test_selected_warc_record(self):
        stream = io.BytesIO()
        writer = WARCWriter(stream, gzip=False)
        record = writer.create_warc_record(SRC, 'response', payload=io.BytesIO(b'<a href="https://example.ru/page">Story</a>'),
                                           http_headers=StatusAndHeaders('200 OK', [('Content-Type', 'text/html')], protocol='HTTP/1.1'),
                                           warc_headers_dict={'WARC-Date': '2025-03-01T10:00:00Z'})
        writer.write_record(record)
        record.raw_stream.close()
        stream.seek(0)
        result = list(record_archive(stream, SRC, 'example.ru', 'common_crawl_warc'))
        self.assertEqual((result[0][0].isoformat(), result[0][1][0]['target_url']), ('2025-03-01T10:00:00+00:00', TARGET))

    def test_ssrf_and_redirect_policy(self):
        for url in ('file:///tmp/local', 'https://site.test:999', 'http://site.test\\@other.test', 'http://169.254.169.254/'):
            with self.assertRaises(ValueError):
                page_url(url)
        with patch('socket.getaddrinfo', return_value=[(None,None,None,None,('8.8.8.8', 443)), (None,None,None,None,('10.0.0.3',443))]):
            with self.assertRaises(ValueError):
                public_ip('site.test', 443)
        with patch('backlink_verify.pinned_get', side_effect=[(404, {}, b''), (302, {'Location': 'http://169.254.169.254/'}, b'')]) as network, patch('backlink_verify.time.sleep'):
            self.assertEqual(SafeCrawler(None).get(SRC)['state'], 'redirect_invalid_location')
            self.assertEqual(network.call_count, 2)
        with patch('backlink_verify.pinned_get', side_effect=[(404, {}, b''), (302, {'Location': SRC}, b'')]), patch('backlink_verify.time.sleep'):
            self.assertEqual(SafeCrawler(None).get(SRC)['state'], 'redirect_loop')

    def test_brand_mentions_require_html_text_and_no_link(self):
        brand = brand_pattern('Example Brand')
        self.assertEqual(inspect_page(SRC, '<script>Example Brand</script><p>Other</p>', TARGET, brand), ('brand_not_observed', None))
        self.assertEqual(inspect_page(SRC, '<p>Example Brand</p><a href="https://blog.example.ru/">here</a>', TARGET, brand), ('already_linked', None))
        status, excerpt = inspect_page(SRC, '<p>Try <b>Example</b> Brand</p>', TARGET, brand)
        self.assertEqual((status, excerpt), ('unlinked_mention', 'Try Example Brand'))

    def test_monitor_loss_and_internal_graph(self):
        evidence = [{'anchor_text': 'before', 'rel': []}]
        previous = {'status': 'present', 'http_status': 200, 'evidence': evidence, 'checked_at': 1, 'events': []}
        changes = monitor_events(previous, previous, previous, 'present', 200, [{'anchor_text': 'after', 'rel': ['nofollow']}], {}, TARGET)
        self.assertEqual({event['type'] for event in changes}, {'anchor_text_changed', 'rel_changed'})
        self.assertFalse(any('not_observed' in ev['type'] for ev in monitor_events(previous, previous, previous, 'inaccessible', None, [], {}, TARGET)))
        missing = previous | {'status': 'not_observed', 'checked_at': 2}
        event = monitor_events(missing, missing, previous, 'not_observed', 200, [], {}, TARGET)
        self.assertEqual(event[0]['type'], 'link_not_observed_twice')
        root = 'https://example.ru/'
        known, complete = sitemap_urls({'code': 200, 'body': b'<urlset><url><loc>https://example.ru/hidden</loc></url></urlset>'}, 'example.ru')
        self.assertTrue(complete)
        result = graph({root: 0, TARGET: 1}, [{'source_url': root, 'target_url': TARGET, 'anchor_text': 'Hello', 'nofollow': False}], known, False)
        self.assertEqual(result['orphan_candidates'], ['https://example.ru/hidden'])
        self.assertAlmostEqual(sum(row['relative_weight'] for row in result['pages']), 1)