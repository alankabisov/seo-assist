"""Bounded sitemap discovery over the existing robots-aware fetcher."""
import gzip
import re
from collections import deque
from collections.abc import Iterable
from datetime import datetime
from io import BytesIO
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET
from zlib import error as ZlibError

from backlink_targets import page_url

MAX_MAPS = 8
XML_BYTES = 1 << 20
XML_NS = 'http://www.sitemaps.org/schemas/sitemap/0.9'
LASTMOD = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}(?:T[0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]+)?)?(?:Z|[+-][0-9]{2}:[0-9]{2}))?')


def valid_lastmod(text):
    if not LASTMOD.fullmatch(text):
        return False
    try:
        datetime.fromisoformat(text)
    except ValueError:
        return False
    return True


def inspect(doc, host, cap):
    if doc.get('code') != 200:
        return {'kind': None, 'state': doc['state'] if doc.get('code') is None else 'http_error', 'urls': set(), 'invalid_loc': 0}
    body = doc['body']
    if body.startswith(b'\x1f\x8b') or urlsplit(doc.get('url', '')).path.endswith('.gz'):
        try:
            with gzip.GzipFile(fileobj=BytesIO(body)) as source:
                body = source.read(XML_BYTES + 1)
        except (EOFError, OSError, ZlibError):
            return {'kind': None, 'state': 'invalid_gzip', 'urls': set(), 'invalid_loc': 0}
    if len(body) > XML_BYTES:
        return {'kind': None, 'state': 'xml_budget_exceeded', 'urls': set(), 'invalid_loc': 0}
    try:
        text = body.decode('utf-8-sig')
        if '<!DOCTYPE' in text.upper() or '<!ENTITY' in text.upper():
            raise ValueError('unsafe XML declaration')
        root = ET.fromstring(text)
    except (UnicodeError, ValueError, ET.ParseError):
        return {'kind': None, 'state': 'invalid_xml', 'urls': set(), 'invalid_loc': 0}
    name = root.tag.rsplit('}', 1)[-1]
    child = {'urlset': 'url', 'sitemapindex': 'sitemap'}.get(name)
    if not child:
        return {'kind': None, 'state': 'unsupported_root', 'urls': set(), 'invalid_loc': 0}
    urls, invalid, outside, capped = set(), 0, 0, False
    multiple_loc = invalid_lastmod = duplicate_loc = entries = 0
    for element in root:
        if element.tag.rsplit('}', 1)[-1] != child:
            continue
        entries += 1
        locations = [e.text for e in element if e.tag.rsplit('}', 1)[-1] == 'loc']
        multiple_loc += len(locations) > 1
        invalid_lastmod += any(not valid_lastmod((e.text or '').strip()) for e in element if e.tag.rsplit('}', 1)[-1] == 'lastmod')
        loc = locations[0] if locations else None
        try:
            url, resolved_host = page_url(loc.strip() if loc else None)
        except ValueError:
            invalid += 1
            continue
        if resolved_host != host:
            outside += 1
        elif url in urls:
            duplicate_loc += 1
        else:
            if len(urls) == cap:
                capped = True
                break
            urls.add(url)
    return {'kind': name, 'state': 'url_budget_exceeded' if capped else 'parsed', 'urls': urls,
            'invalid_loc': invalid, 'outside_scope': outside, 'entries': entries, 'namespace_valid': root.tag == f'{{{XML_NS}}}{name}',
            'multiple_loc': multiple_loc, 'invalid_lastmod': invalid_lastmod, 'duplicate_loc': duplicate_loc}


def discover(host, declared: Iterable[str], fetch, max_urls):
    queue, enqueued = deque(), set()
    capped = False
    for raw in declared:
        try:
            url, resolved_host = page_url(raw)
        except ValueError:
            continue
        if resolved_host == host and url not in enqueued:
            if len(enqueued) == MAX_MAPS:
                capped = True
                break
            enqueued.add(url)
            queue.append(url)
    if not queue:
        queue.append(f'https://{host}/sitemap.xml')
        enqueued.update(queue)
    pages, records = set(), []
    while queue:
        url = queue.popleft()
        observed = fetch(url, max_bytes=XML_BYTES, scope=host)
        parsed = inspect(observed, host, max_urls)
        values = parsed.pop('urls')
        records.append({'url': url, 'status': observed.get('code'), **parsed})
        if parsed['kind'] == 'sitemapindex':
            for child in sorted(values):
                if child in enqueued:
                    continue
                if len(enqueued) == MAX_MAPS:
                    capped = True
                    break
                queue.append(child)
                enqueued.add(child)
        else:
            for page in sorted(values - pages):
                if len(pages) == max_urls:
                    capped = True
                    break
                pages.add(page)
    complete = not capped and bool(records) and all(r['state'] == 'parsed' and not r['invalid_loc'] for r in records)
    return pages, records, complete