"""Opt-in, single-worker verification of explicit source pages. No graph URL guessing."""
import ipaddress
import os
import re
import socket
import time
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx
from protego import Protego
from psycopg.types.json import Jsonb

from backlink_catalog import domain_parts, host_name

UA = 'SEOAssistBot'
MAX_PAGE = 1 << 20
MAX_ROBOTS = 128 << 10
VOID = set('area base br col embed hr img input link meta param source track wbr'.split())


def page_url(value):
    if len(value) > 2048 or re.search(r'[\x00-\x20\x7f\\]', value):
        raise ValueError('invalid URL characters')
    parts = urlsplit(value)
    if parts.scheme not in ('https', 'http') or parts.username is not None or not parts.hostname or parts.port not in (None, 443 if parts.scheme == 'https' else 80):
        raise ValueError('only HTTP(S) URLs on standard ports are supported')
    host = host_name(parts.hostname)
    return urlunsplit((parts.scheme, host, parts.path or '/', parts.query, '')), host


def public_ip(host, port):
    results = list(dict.fromkeys(x[4][0] for x in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)))
    for address in results:
        ip = ipaddress.ip_address(address)
        ip = getattr(ip, 'ipv4_mapped', None) or ip
        if not ip.is_global or ip.is_multicast or ip.is_reserved or getattr(ip, 'is_site_local', False):
            raise ValueError('non-public address')
    if not results:
        raise ValueError('no public address')
    return results[0]


def pinned_get(client, url, max_bytes):
    url, host = page_url(url)
    parts = urlsplit(url)
    port = 443 if parts.scheme == 'https' else 80
    ip = public_ip(host, port)
    netloc = f'[{ip}]' if ':' in ip else ip
    pinned = urlunsplit((parts.scheme, netloc, parts.path, parts.query, ''))
    with client.stream('GET', pinned, headers={'Host': host}, extensions={'sni_hostname': host}) as response:
        if response.status_code != 200:
            return response.status_code, '', b''
        if response.headers.get('Content-Encoding', 'identity').lower() != 'identity':
            raise ValueError('unsupported response compression')
        length = response.headers.get('Content-Length')
        if length and int(length) > max_bytes:
            raise ValueError('source document exceeds limit')
        body = bytearray()
        until = time.monotonic() + 20
        for chunk in response.iter_raw():
            body.extend(chunk)
            if len(body) > max_bytes or time.monotonic() > until:
                raise ValueError('source document exceeds byte or time limit')
        return response.status_code, response.headers.get('Content-Type', ''), bytes(body)


class Anchors(HTMLParser):
    def __init__(self, url):
        super().__init__(convert_charrefs=True)
        self.url = url
        self.base = None
        self.stack = []
        self.pending = None
        self.links = []
        self.complete = True

    def handle_starttag(self, tag, items):
        if len(self.stack) > 512:
            raise ValueError('source document nesting exceeds limit')
        if not set(self.stack).intersection({'script', 'style', 'template', 'noscript'}):
            values = dict(items)
            if tag == 'base' and self.base is None and values.get('href'):
                self.base = urljoin(self.url, values['href'])
            elif tag == 'a' or tag == 'area':
                self.end_anchor()
                href = values.get('href')
                if href:
                    rel = sorted(set((values.get('rel') or '').lower().split()))[:25]
                    location = next((p for p in reversed(self.stack) if p in ('header','nav','main','article','aside','footer')), None)
                    self.pending = (href, rel, location, tag, (values.get('alt') or '') if tag == 'area' else '')
                    if tag == 'area':
                        self.end_anchor()
        if tag not in VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == 'a':
            self.end_anchor()
        if tag in self.stack:
            idx = len(self.stack) - 1 - self.stack[::-1].index(tag)
            del self.stack[idx:]

    def handle_data(self, text):
        if self.pending and not set(self.stack).intersection({'script', 'style', 'template', 'noscript'}):
            href, rel, location, kind, anchor = self.pending
            self.pending = href, rel, location, kind, (anchor + text)[:2048]

    def end_anchor(self):
        if self.pending:
            if len(self.links) >= 20_000:
                self.complete = False
            else:
                self.links.append(self.pending)
            self.pending = None


def parse_html(url, domain, text):
    parser = Anchors(url)
    parser.feed(text)
    parser.close()
    parser.end_anchor()
    if not parser.complete:
        raise ValueError('too many hyperlinks on source page')
    links = []
    seen = set()
    for href, rel, location, kind, anchor in parser.links:
        try:
            # Fragment-only href is an intra-page link; do not resolve through a foreign <base>.
            if not href.strip() or href.strip().startswith('#'):
                continue
            target, target_host = page_url(urljoin(parser.base or url, href.strip()))
        except ValueError:
            continue
        anchor = ' '.join(anchor.split())[:500]
        key = (target, anchor, tuple(rel), location, kind)
        if domain_parts(target_host)[0] != domain or key in seen:
            continue
        seen.add(key)
        links.append({'source_url': url, 'target_url': target, 'anchor_text': anchor, 'rel': rel, 'location': location,
                      'type': kind, 'nofollow': 'nofollow' in rel, 'sponsored': 'sponsored' in rel, 'ugc': 'ugc' in rel})
        if len(links) == 200:
            raise ValueError('too many matching hyperlinks on source page')
    return links


def crawl(url, domain):
    parts = urlsplit(url)
    robots_url = urlunsplit((parts.scheme, parts.netloc, '/robots.txt', '', ''))
    with httpx.Client(trust_env=False, follow_redirects=False, timeout=7, headers={
            'User-Agent': UA, 'Accept-Encoding': 'identity', 'Connection': 'close'}, limits=httpx.Limits(max_connections=1, max_keepalive_connections=0)) as client:
        robots_status, _, robots = pinned_get(client, robots_url, MAX_ROBOTS)
        if robots_status not in (200, 404, 410):
            return 'blocked', None, [], 'robots.txt unavailable or denies access'
        policy = Protego.parse(robots.decode('utf-8-sig', errors='replace'))
        if robots_status == 200 and not policy.can_fetch(url, UA):
            return 'blocked', None, [], 'robots.txt prohibits access'
        rate = policy.request_rate(UA)
        delay = max(2, policy.crawl_delay(UA) or 0, rate.seconds / max(rate.requests, 1) if rate else 0)
        if delay > 20:
            return 'blocked', None, [], 'robots.txt rate limit exceeds this verification budget'
        time.sleep(delay)
        code, content_type, data = pinned_get(client, url, MAX_PAGE)
        if code != 200 or content_type.lower().split(';')[0].strip() != 'text/html':
            return 'inaccessible', code, [], 'expected HTTP 200 text/html; redirects are not followed'
        match = re.search(r'charset\s*=\s*([\w-]{1,32})', content_type, re.I)
        try:
            text = data.decode(match[1] if match else 'utf-8', errors='replace')
        except LookupError:
            text = data.decode('utf-8', errors='replace')
        found = parse_html(url, domain, text)
        return ('present' if found else 'not_observed'), code, found, None


def worker():
    from main import db
    if os.getenv('BACKLINK_VERIFY_ENABLED') != 'true':
        return
    with db() as lock:
        if not lock.execute('SELECT pg_try_advisory_lock(45004) AS ok').fetchone()['ok']:
            return
        lock.execute("UPDATE backlink_verifications SET status='queued' WHERE status='running'")
        lock.commit()
        while True:
            row = lock.execute('''UPDATE backlink_verifications SET status='running' WHERE id=(SELECT id FROM backlink_verifications q
                WHERE q.status='queued' AND NOT EXISTS (SELECT 1 FROM backlink_verifications done WHERE done.source_host=q.source_host
                AND done.checked_at>now()-interval '30 seconds')
                ORDER BY (q.domain ~ '\\.(ru|su|xn--p1ai)$') DESC,id LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING *''').fetchone()
            lock.commit()
            if not row:
                time.sleep(3)
                continue
            try:
                status, code, links, error = crawl(row['source_url'], row['domain'])
            except (ValueError, OSError, httpx.HTTPError):
                status, code, links, error = 'inaccessible', None, [], 'source unavailable within the verification policy'
            previous = lock.execute('''SELECT id FROM backlink_verifications WHERE source_url=%s AND domain=%s
                AND status='present' AND source='crawler' ORDER BY checked_at DESC LIMIT 1''', (row['source_url'], row['domain'])).fetchone()
            lock.execute('''UPDATE backlink_verifications SET status=%s,evidence=%s,previous_id=%s,http_status=%s,error=%s,checked_at=now()
                WHERE id=%s''', (status, Jsonb(links), previous['id'] if previous else None, code, error, row['id']))
            lock.commit()
            time.sleep(2)


if __name__ == '__main__':
    worker()
