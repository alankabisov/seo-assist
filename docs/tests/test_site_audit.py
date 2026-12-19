import gzip
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from audit_sitemaps import XML_BYTES, discover, inspect
from backlink_verify import parse_page
from internal_link_audit import run_audit
from site_audit import RULES, evaluate
from site_audit_facts import AuditPage, header_noindex

HOST = 'example.test'
ROOT = f'https://{HOST}/'
OTHER = ROOT + 'other'
ABSENT = ROOT + 'not-fetched'
HTML = '<html lang="ru"><head><title>Title</title><meta name="description" content="Description"><meta name="viewport" content="width=device-width"><link rel="canonical" href="/other"></head><body><h1>Heading</h1><img alt=""><script type="application/ld+json">{}</script></body></html>'


def page(url=ROOT, body=HTML, **overrides):
    row = {'url': url, 'status': 200, 'state': 'fetched', 'redirect_chain': [], 'effective_url': url,
           'content_type': 'text/html', 'x_robots': ''}
    if body is not None:
        row['html'] = parse_page(url, body, parser_type=AuditPage).facts()
    return row | overrides


def responses(pages, *, complete=True, sitemap_state='parsed', invalid_loc=0, sitemap=None, targets=(), links=(), external=(), graph=()):
    record = {'url': ROOT + 'sitemap.xml', 'state': sitemap_state, 'invalid_loc': invalid_loc} | (sitemap or {})
    report = evaluate({'scope': HOST, 'checked': pages, 'sitemaps': [record],
                       'sitemap_urls': targets, 'edges': [{'source_url': ROOT, 'target_url': t} for t in links],
                       'coverage_complete': complete, 'outgoing_checks': external, 'pages': graph})
    return {r['id']: r for r in report['rules']}


class SiteAuditTests(unittest.TestCase):
    def test_every_rule_distinguishes_issue_pass_and_missing_or_inapplicable(self):
        ok = page()
        missing = page(body=None, status=None, state='unavailable')
        target = page(OTHER)
        broken = page(OTHER, None, status=404)
        redirected = page(OTHER, None, redirect_chain=[OTHER], effective_url=ROOT)
        noindex = page(OTHER, HTML.replace('<head>', '<head><meta name="robots" content="NOINDEX">'))
        clean_redirect = page(redirect_chain=[ROOT], effective_url=OTHER)
        no_home = responses([missing])
        with_target = responses([ok, target], targets=[OTHER], links=[OTHER])
        with_broken = responses([ok, broken], targets=[OTHER], links=[OTHER])
        with_redirect = responses([ok, redirected], targets=[OTHER], links=[OTHER])
        with_noindex = responses([ok, noindex], targets=[OTHER])
        incomplete = responses([ok], complete=False, sitemap_state='http_error', targets=[ABSENT], links=[ABSENT])
        base = responses([ok])
        cases = {}

        for name, code in {'NOT_FOUND': 410, 'SERVER_ERROR': 503, 'ACCESS_RESTRICTED': 401, 'RATE_LIMITED': 429}.items():
            cases['HTTP.' + name] = (responses([page(body=None, status=code)]), base, no_home)
        for name, state in {'LOOP': 'redirect_loop', 'LIMIT': 'redirect_limit', 'MISSING_LOCATION': 'redirect_missing_location',
                            'INVALID_LOCATION': 'redirect_invalid_location'}.items():
            code = 301 if name.endswith('LOCATION') else None
            cases['HTTP.REDIRECT_' + name] = (responses([page(body=None, status=code, state=state, redirect_chain=[ROOT])]),
                                             responses([clean_redirect]), no_home)
        cases['INDEX.ROBOTS_BLOCKED'] = (responses([missing | {'state': 'blocked', 'reason': 'robots_disallowed'}]), base, no_home)
        cases['INDEX.NOINDEX_OBSERVED'] = (responses([noindex]), base, no_home)
        cases['CANONICAL.INVALID'] = (responses([page(body=HTML.replace('href="/other"', 'href=""'))]), base, no_home)
        cases['CANONICAL.MULTIPLE'] = (responses([page(body=HTML.replace('</head>', '<link rel="canonical" href="/"></head>'))]), base, no_home)
        cases['CANONICAL.CROSS_HOST'] = (responses([page(body=HTML.replace('/other', 'https://external.test/'))]), base, no_home)
        for key, issue in {'HTTP_ERROR': with_broken, 'REDIRECT': with_redirect, 'NOINDEX': with_noindex}.items():
            cases['CANONICAL.TARGET_' + key] = (issue, with_target, incomplete)
            cases['SITEMAP.URL_' + key] = (issue, with_target, incomplete)
        cases['CANONICAL.CHAIN'] = (responses([ok, page(OTHER, HTML.replace('/other', '/third'))]), with_target, incomplete)
        cases['CANONICAL.CYCLE'] = (responses([ok, page(OTHER, HTML.replace('/other', '/'))]), with_target, incomplete)
        cases['SITEMAP.INVALID_DOCUMENT'] = (responses([ok], sitemap_state='invalid_xml'), base, incomplete)
        cases['SITEMAP.INVALID_LOC'] = (responses([ok], invalid_loc=1), base, incomplete)
        ext = 'https://external.test/'
        cases['LINK.BROKEN_EXTERNAL'] = tuple(responses([ok], external=[page(ext, None, status=code)]) for code in (404, 200, None))
        cases['LINK.BROKEN_INTERNAL'] = (with_broken, with_target, incomplete)
        cases['LINK.REDIRECT_INTERNAL'] = (with_redirect, with_target, incomplete)
        for key, before, after in [
            ('ONPAGE.TITLE_MISSING', '<title>Title</title>', ''), ('ONPAGE.TITLE_EMPTY', '>Title<', '>   <'),
            ('ONPAGE.TITLE_MULTIPLE', '</title>', '</title><title>Another</title>'), ('ONPAGE.TITLE_LONG', '>Title<', '>' + 'A' * 66 + '<'),
            ('ONPAGE.DESCRIPTION_MISSING', '<meta name="description" content="Description">', ''),
            ('ONPAGE.DESCRIPTION_EMPTY', 'content="Description"', 'content="  "'),
            ('ONPAGE.DESCRIPTION_MULTIPLE', '</head>', '<meta name="description" content="More"></head>'),
            ('ONPAGE.H1_MISSING', '<h1>Heading</h1>', ''), ('ONPAGE.H1_EMPTY', '>Heading<', '>   <'),
            ('ONPAGE.H1_MULTIPLE', '</h1>', '</h1><h1>More</h1>'), ('ONPAGE.LANG_MISSING', ' lang="ru"', ''),
            ('MOBILE.VIEWPORT_MISSING', 'content="width=device-width"', 'content=""'), ('MEDIA.IMAGE_ALT_MISSING', '<img alt="">', '<img>'),
            ('SCHEMA.JSONLD_INVALID_SYNTAX', '{}', '{"number":NaN}'),
        ]:
            cases[key] = (responses([page(body=HTML.replace(before, after))]), base, no_home)
        for field in ('TITLE', 'DESCRIPTION', 'H1'):
            cases[f'ONPAGE.{field}_DUPLICATE'] = (with_target, base, incomplete)
        cases['HTTP.FINAL_CLEARTEXT'] = (responses([page(effective_url='http://example.test/')]), base, no_home)
        cases['HTTP.EMPTY_BODY'] = (responses([page(body=None, body_bytes=0)]), responses([page(body_bytes=1)]), base)
        cases['HTTP.CONTENT_TYPE_MISSING'] = (responses([page(content_type='')]), base, no_home)
        cases['CANONICAL.HTML_MISSING'] = (responses([page(body=HTML.replace('<link rel="canonical" href="/other">', ''))]), base, no_home)
        cases['CANONICAL.HTTPS_TO_HTTP'] = (responses([page(body=HTML.replace('/other', 'http://example.test/other'))]), base, no_home)
        for rule, bad, good in (
            ('LINK.EMPTY_HREF', '<a href="">Empty</a>', '<a href="/about">About</a>'),
            ('LINK.SCRIPT_HREF', '<a href="javascript:void(0)">Action</a>', '<a href="/about">About</a>'),
            ('ONPAGE.HEADING_LEVEL_SKIP', '<h3>Details</h3>', '<h2>Details</h2>'),
            ('ONPAGE.META_REFRESH', '<meta http-equiv="refresh" content="30">', ''),
            ('MOBILE.VIEWPORT_ZOOM_DISABLED', '<meta name="viewport" content="width=device-width, user-scalable=no">', ''),
            ('INTL.HREFLANG_MALFORMED', '<link rel="alternate" hreflang="en_US" href="/en/">', '<link rel="alternate" hreflang="en-US" href="/en/">'),
            ('INTL.HREFLANG_INVALID_TARGET', '<link rel="alternate" hreflang="en" href="mailto:hello@example.test">', '<link rel="alternate" hreflang="en" href="/en/">'),
        ):
            cases[rule] = tuple(responses([page(body=HTML.replace('</html>', markup + '</html>'))]) for markup in (bad, good)) + (no_home,)
        cases['ONPAGE.LANG_MALFORMED'] = (responses([page(body=HTML.replace('lang="ru"', 'lang="en_US"'))]), base, no_home)
        cases['MEDIA.IMAGE_NO_SOURCE'] = (base, responses([page(body=HTML.replace('<img alt="">', '<img src="/image.png" alt="">'))]), no_home)
        cases['MEDIA.IMAGE_DIMENSIONS_MISSING'] = (base, responses([page(body=HTML.replace('<img alt="">', '<img width="200" height="100" alt="">'))]), no_home)
        og = {key: f'<meta property="og:{key}" content="value">' for key in ('title', 'type', 'image', 'url')}
        for key, markup in og.items():
            good = HTML.replace('</head>', ''.join(og.values()) + '</head>')
            cases['SOCIAL.OG_' + key.upper() + '_MISSING'] = (responses([page(body=good.replace(markup, ''))]), responses([page(body=good)]), base)
        namespace = ' xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'
        entry = f'<url><loc>{OTHER}</loc><lastmod>2026-01-02T20:00:05Z</lastmod></url>'
        sitemap = f'<urlset{namespace}>{entry}</urlset>'
        sitemap_response = lambda xml: responses([ok], sitemap=inspect({'code': 200, 'body': xml.encode()}, HOST, 10))
        for rule, xml in {
            'XML_NAMESPACE': sitemap.replace(namespace, ''), 'EMPTY': sitemap.replace(entry, ''),
            'DUPLICATE_LOC': sitemap.replace(entry, entry * 2), 'MULTIPLE_LOC_PER_ENTRY': sitemap.replace('</loc>', f'</loc><loc>{ROOT}</loc>'),
            'INVALID_LASTMOD': sitemap.replace('2026-01-02T20:00:05Z', '2026-02-30'),
        }.items():
            cases['SITEMAP.' + rule] = (sitemap_response(xml), sitemap_response(sitemap), incomplete)
        alternate = lambda url, lang: f'<link rel="alternate" hreflang="{lang}" href="{url}">'
        local_set = alternate(ROOT, 'en') + alternate(OTHER, 'ru')
        variants = lambda url, links: page(url, HTML.replace('</head>', links + '</head>'))
        ru = variants(ROOT, local_set)
        back = variants(OTHER, local_set)
        cases['INTL.HREFLANG_LOCALE_CONFLICT'] = (
            responses([variants(ROOT, local_set + alternate(ROOT + 'else', 'ru'))]), responses([ru]), base)
        cases['INTL.HREFLANG_MISSING_SELF'] = (responses([variants(ROOT, alternate(OTHER, 'ru'))]), responses([ru]), base)
        cases['INTL.HREFLANG_MISSING_RETURN'] = (responses([ru, target]), responses([ru, back]), responses([ru]))
        cases['LINK.TARGET_SERVER_ERROR'] = (responses([ok, page(OTHER, None, status=503)], links=[OTHER]), with_target, incomplete)
        cases['LINK.TARGET_NOINDEX'] = (responses([ok, noindex], links=[OTHER]), with_target, incomplete)
        cases['LINK.DEEP_CLICK_PATH'] = (responses([ok], graph=[{'url': ROOT, 'depth': 5}]),
                                         responses([ok], graph=[{'url': ROOT, 'depth': 0}]), incomplete)
        cases['LINK.NO_INTERNAL_OUTBOUND'] = (base, responses([ok], links=[OTHER]), responses([page(state='links_capped')]))
        main = HTML.replace('<h1>Heading</h1>', '<main>' + 'Detailed article content. ' * 7 + '</main>')
        one, two = page(ROOT, main), page(OTHER, main.replace('<main>', '<main><nav>Different nav</nav>'))
        cases['CONTENT.EXACT_MAIN_DUPLICATE'] = (responses([one, two]), responses([one]), responses([one], complete=False))
        self.assertEqual(set(cases), {r.id for r in RULES})
        self.assertEqual(len(cases), len(RULES))
        for rule_id, (bad, good, unknown) in cases.items():
            with self.subTest(rule=rule_id):
                rule = bad[rule_id]
                self.assertGreater(rule['counts']['fail'] + rule['counts']['warn'], 0)
                self.assertTrue(rule['findings'][0]['evidence'])
                self.assertGreater(good[rule_id]['counts']['pass'], 0)
                self.assertFalse(good[rule_id]['findings'])
                counts = unknown[rule_id]['counts']
                self.assertGreater(counts['not_measured'] + counts['not_applicable'], 0)
                self.assertEqual(counts['pass'], 0)
                self.assertEqual(counts['error'], 0)

    def test_sitemap_gzip_limits_and_invalid_locations(self):
        def doc(body, suffix=''):
            return {'code': 200, 'url': ROOT + 'sitemap.xml' + suffix, 'body': body}
        body = b'<urlset><url><loc>https://example.test/other</loc></url><url><loc>relative</loc></url></urlset>'
        parsed = inspect(doc(gzip.compress(body), '.gz'), HOST, 1)
        self.assertEqual((parsed['kind'], parsed['state'], parsed['urls'], parsed['invalid_loc']), ('urlset', 'parsed', {OTHER}, 1))
        self.assertEqual(inspect(doc(b'not-gzip', '.gz'), HOST, 8)['state'], 'invalid_gzip')
        self.assertEqual(inspect(doc(gzip.compress(b'x' * (XML_BYTES + 1)), '.gz'), HOST, 8)['state'], 'xml_budget_exceeded')
        self.assertEqual(inspect(doc(b'<!DOCTYPE urlset><urlset/>'), HOST, 8)['state'], 'invalid_xml')
        self.assertEqual(inspect(doc(body), HOST, 0)['state'], 'url_budget_exceeded')
        def cyclic(url, **kwargs):
            return doc(b'<sitemapindex><sitemap><loc>https://example.test/sitemap.xml</loc></sitemap></sitemapindex>')
        pages, records, _ = discover(HOST, [], cyclic, 10)
        self.assertEqual((pages, len(records)), (set(), 1))

    def test_non_html_directives_and_scope(self):
        self.assertTrue(header_noindex('max-image-preview:large, noindex'))
        self.assertFalse(header_noindex('googlebot: noindex, nofollow'))
        self.assertTrue(header_noindex('none'))
        docs = responses([page(body=None, content_type='application/pdf', x_robots='noindex')])
        self.assertEqual(docs['INDEX.NOINDEX_OBSERVED']['counts']['warn'], 1)
        self.assertEqual(docs['ONPAGE.TITLE_MISSING']['counts']['not_applicable'], 1)
        unparsed = responses([page(body=None)])
        self.assertEqual(unparsed['ONPAGE.TITLE_MISSING']['counts']['not_measured'], 1)
        parsed = page(body=HTML.replace('<head>', '<head><template><title>Do not count</title></template><base href="/path/">')
                      .replace('href="/other"', 'href="../other"'))
        self.assertEqual(parsed['html']['counts']['title'], 1)
        self.assertEqual(parsed['html']['canonical'], [OTHER])

    def test_real_crawl_pipeline_with_offline_http_transport(self):
        routes = {
            '/robots.txt': (200, f'User-agent: *\nDisallow: /private\nSitemap: {ROOT}map.xml', {}),
            '/map.xml': (200, f'<sitemapindex><sitemap><loc>{ROOT}map.xml.gz</loc></sitemap></sitemapindex>', {}),
            '/map.xml.gz': (200, gzip.compress(f'<urlset><url><loc>{ROOT}sitemap-only</loc></url></urlset>'.encode()), {}),
            '/': (200, HTML.replace('</body>', '<a href="/other">Other</a><a href="/private">Hidden</a><a href="/gone">Gone</a><a href="/via">Path</a></body>'), {'Content-Type': 'text/html'}),
            '/other': (200, HTML, {'Content-Type': 'text/html'}),
            '/sitemap-only': (200, HTML, {'Content-Type': 'text/html'}),
            '/via': (301, '', {'Location': '/final'}),
            '/final': (200, HTML.replace('</body>', '<a href="/other">Other</a></body>'), {'Content-Type': 'text/html'}),
            '/gone': (404, '', {}),
        }
        calls = []
        def fetch(request):
            self.assertEqual(request.method, 'GET')
            self.assertEqual(request.url.host, '93.184.216.34')
            self.assertEqual(request.headers['Host'], HOST)
            self.assertEqual(request.extensions['sni_hostname'], HOST)
            calls.append(request.url.path)
            code, body, headers = routes[request.url.path]
            return httpx.Response(code, stream=httpx.ByteStream(body.encode() if isinstance(body, str) else body), headers=headers)

        def audit(limit):
            with patch('internal_link_audit.http_client', return_value=httpx.Client(transport=httpx.MockTransport(fetch))), \
                 patch('backlink_verify.socket.getaddrinfo', return_value=[(None, None, None, None, ('93.184.216.34', 443))]), \
                 patch('backlink_verify.time.sleep'), patch('internal_link_audit.MAX_PAGES', limit):
                return run_audit(HOST)

        full = audit(16)
        self.assertNotIn('/private', calls)
        self.assertEqual(calls.count('/final'), 1)
        self.assertEqual(full['orphan_candidates'], [ROOT + 'sitemap-only'])
        self.assertEqual({r['url']: r['depth'] for r in full['pages']}, {ROOT: 0, OTHER: 1, ROOT + 'final': 1, ROOT + 'sitemap-only': None})
        results = {r['id']: r for r in full['technical']['rules']}
        self.assertEqual(results['LINK.BROKEN_INTERNAL']['findings'][0]['evidence']['target'], ROOT + 'gone')
        self.assertEqual(results['INDEX.ROBOTS_BLOCKED']['counts']['warn'], 1)
        self.assertEqual(full['technical'], audit(16)['technical'])
        one = audit(1)
        self.assertFalse(one['coverage_complete'])
        self.assertGreater(one['remaining_known'], 0)
        result = next(r for r in one['technical']['rules'] if r['id'] == 'LINK.BROKEN_INTERNAL')
        self.assertEqual(result['counts']['pass'], 0)
        self.assertGreater(result['counts']['not_measured'], 0)

    def test_throttle_respects_retry_after_without_retrying_early(self):
        from backlink_verify import SafeCrawler
        with patch('backlink_verify.pinned_get', side_effect=[(404, {}, b''), (429, {'Retry-After': '120'}, b'')]) as fetch, \
             patch('backlink_verify.time.sleep'):
            crawler = SafeCrawler(SimpleNamespace(), seconds=10)
            self.assertEqual(crawler.get(ROOT)['code'], 429)
            self.assertEqual(crawler.get(OTHER)['reason'], 'crawl_time_limit')
            self.assertEqual(fetch.call_count, 2)