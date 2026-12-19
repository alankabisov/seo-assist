import gzip
import io
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from backlink_catalog import Asset, host_name, index_assets, lines, query_name, rank_record, shards, topology_record
from backlink_etl import download, local_path
from backlink_evidence import record_archive, wat_links
from warcio.statusandheaders import StatusAndHeaders
from warcio.warcwriter import WARCWriter
from backlink_verify import page_url, parse_html, public_ip


class BacklinkParsing(unittest.TestCase):
    def test_idna_psl_and_reverse(self):
        self.assertEqual(host_name('рф.пример.Новости.', reverse=True), 'xn--b1amnebsh.xn--e1afmkfd.xn--p1ai')
        self.assertEqual(query_name('https://News.пример.рф/путь', 'domain'), 'xn--e1afmkfd.xn--p1ai')
        self.assertEqual(query_name('news.example.co.uk', 'domain'), 'example.co.uk')
        self.assertEqual(query_name('www.blog.blogspot.com', 'domain'), 'blog.blogspot.com')
        self.assertEqual(query_name('news.example.co.uk', 'host'), 'news.example.co.uk')
        for value in ('127.0.0.1', 'foo\x00.example', 'https://a@public.example', 'foo.example:20'):
            with self.assertRaises(ValueError):
                query_name(value, 'domain')

    def test_manifest_formats_and_bounds(self):
        url = 'https://data.commoncrawl.org/projects/hyperlinkgraph/example/index.html'
        html = '''<tr><td>2.1 GiB</td><td><a href="hostgraph/vertices.paths.gz">v</a></td></tr>
            <tr><td><a href="domaingraph/edges-t.txt.gz">e</a></td></tr>
            <tr><td><a href="domaingraph/bvgraph-t.properties">p</a></td></tr>'''
        assets = index_assets(html, url, 'example')
        self.assertEqual(assets['host'][0].role, 'vertices_paths')
        self.assertTrue(assets['domain'][0].transpose)
        self.assertEqual(assets['domain'][1].role, 'properties')
        with patch('backlink_catalog.small', return_value=gzip.compress(b'projects/hyperlinkgraph/example/hostgraph/shard.gz\n')):
            self.assertEqual(shards(assets['host'][0], 'example')[0].role, 'vertices')
        with patch('backlink_catalog.small', return_value=gzip.compress(b'https://unrelated.example/shard.gz\n')):
            with self.assertRaises(ValueError):
                shards(assets['host'][0], 'example')

    def test_rows(self):
        self.assertEqual(topology_record([b'4294967297', b'uk.co.example', b'3'], 'vertices', 2**33)[:4],
                         (4294967297, 'example.co.uk', 'example.co.uk', 'uk'))
        self.assertEqual(topology_record([b'2', b'5'], 'edges', 6, transpose=True), (5, 2))
        with self.assertRaises(ValueError):
            topology_record([b'2', b'5'], 'edges', 5)
        self.assertEqual(rank_record([b'1', b'5e7', b'2', b'0.002', b'org.example', b'3'])[:5], ('example.org', 1, 5e7, 2, .002))
        with self.assertRaises(ValueError):
            rank_record([b'1', b'NaN', b'2', b'0.002', b'org.example'])
        with TemporaryDirectory() as root:
            path = Path(root) / 'fixture.gz'
            path.write_bytes(gzip.compress(b'a' * 9000))
            with self.assertRaises(ValueError):
                list(lines(path, 10000))
            path.write_bytes(gzip.compress(b'0\torg.example\n')[:-4])
            with self.assertRaises(EOFError):
                list(lines(path, 10000))

    def test_resume_uses_etag_and_range(self):
        asset = Asset('https://data.commoncrawl.org/projects/hyperlinkgraph/example/edges.txt.gz', 'edges')
        with TemporaryDirectory() as root, patch('backlink_etl.ROOT', Path(root)), patch('backlink_etl.check_paused'), patch('backlink_etl.update_file'), patch.dict(os.environ, {'BACKLINK_RESERVE_GIB': '0'}):
            path = local_path(asset)
            path.with_suffix('.partial').write_bytes(b'abc')
            path.with_suffix('.etag').write_text('"old"')

            class Range(io.BytesIO):
                status = 206
                headers = {'Content-Range': 'bytes 3-5/6', 'ETag': '"old"'}

            with patch('backlink_etl.fetch', return_value=Range(b'def')) as fetch:
                self.assertEqual(download(asset, 'unused').read_bytes(), b'abcdef')
                self.assertEqual(fetch.call_args[0][1]['Range'], 'bytes=3-')
                self.assertEqual(fetch.call_args[0][1]['If-Range'], '"old"')

    def test_html_and_archive_evidence(self):
        html = '<base href="https://donor.example/"><img src="https://example.ru/image"><nav><a href="https://example.ru/page" rel="nofollow UGC">Текст <b>ссылки</b></a></nav>'
        result = parse_html('https://donor.example/post', 'example.ru', html)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['anchor_text'], 'Текст ссылки')
        self.assertEqual(result[0]['location'], 'nav')
        self.assertTrue(result[0]['nofollow'] and result[0]['ugc'])
        wat = {'Payload-Metadata': {'HTTP-Response-Metadata': {'Response-Message': {'Status': '200'}, 'HTML-Metadata': {'Links': [
            {'path': 'A@/href', 'url': 'https://example.ru/page'}, {'path': 'IMG@/src', 'url': 'https://example.ru/image'}]}}}}
        archived = wat_links(wat, 'https://donor.example/post', 'example.ru')
        self.assertEqual([x['target_url'] for x in archived], ['https://example.ru/page'])
        self.assertIsNone(archived[0]['rel'])

    def test_selected_warc_record(self):
        stream = io.BytesIO()
        writer = WARCWriter(stream, gzip=False)
        url = 'https://donor.example/article'
        response = StatusAndHeaders('200 OK', [('Content-Type','text/html')], protocol='HTTP/1.1')
        record = writer.create_warc_record(url, 'response', payload=io.BytesIO(b'<a href="https://example.ru/news">Story</a>'),
                                           http_headers=response, warc_headers_dict={'WARC-Date': '2025-03-01T10:00:00Z'})
        writer.write_record(record)
        record.raw_stream.close()
        stream.seek(0)
        result = list(record_archive(stream, url, 'example.ru', 'common_crawl_warc'))
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0][1][0]['target_url'], 'https://example.ru/news')
        self.assertEqual(result[0][0].isoformat(), '2025-03-01T10:00:00+00:00')

    def test_crawler_rejects_mixed_dns_without_connecting(self):
        for url in ('file:///tmp/local', 'https://site.test:999', 'http://site.test\\@other.test', 'http://169.254.169.254/'):
            with self.assertRaises(ValueError):
                page_url(url)
        with patch('socket.getaddrinfo', return_value=[(None,None,None,None,('8.8.8.8', 443)), (None,None,None,None,('10.0.0.3',443))]):
            with self.assertRaises(ValueError):
                public_ip('site.test', 443)


if __name__ == '__main__':
    unittest.main()
