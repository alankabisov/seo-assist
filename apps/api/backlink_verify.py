"""Opt-in, single-worker verification of explicit source pages. No graph URL guessing."""
import ipaddress
import os
import re
import socket
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx
from protego import Protego
from psycopg.types.json import Jsonb

from backlink_targets import domain_parts, page_url

# Keep the crawler identity so existing robots.txt rules still apply.
UA = 'SEOAssistBot'
MAX_PAGE = 1 << 20
MAX_ROBOTS = 128 << 10
VOID = set('area base br col embed hr img input link meta param source track wbr'.split())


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


@contextmanager
def pinned_stream(client, url):
    url, host = page_url(url)
    parts = urlsplit(url)
    port = 443 if parts.scheme == 'https' else 80
    ip = public_ip(host, port)
    netloc = f'[{ip}]' if ':' in ip else ip
    pinned = urlunsplit((parts.scheme, netloc, parts.path, parts.query, ''))
    request = client.build_request('GET', pinned, headers={'Host': host}, extensions={'sni_hostname': host})
    request.headers.pop('Cookie', None)
    with_response = client.send(request, auth=None, follow_redirects=False, stream=True)
    try:
        yield with_response
    finally:
        with_response.close()


def bounded_body(response, max_bytes, seconds=20):
    if response.headers.get('Content-Encoding', 'identity').lower() != 'identity':
        raise ValueError('unsupported response compression')
    length = response.headers.get('Content-Length')
    if length and int(length) > max_bytes:
        raise ValueError('source document exceeds limit')
    body = bytearray()
    until = time.monotonic() + seconds
    for chunk in response.iter_raw():
        if len(body) + len(chunk) > max_bytes or time.monotonic() > until:
            raise ValueError('source document exceeds byte or time limit')
        body.extend(chunk)
    return bytes(body)


def pinned_get(client, url, max_bytes):
    with pinned_stream(client, url) as response:
        headers = {k: response.headers.get(k, '') for k in ('Content-Type', 'Location', 'X-Robots-Tag', 'Retry-After')}
        return response.status_code, headers, bounded_body(response, max_bytes) if response.status_code == 200 else b''


class Anchors(HTMLParser):
    def __init__(self, url, collect_text=False):
        super().__init__(convert_charrefs=True)
        self.visible = [] if collect_text else None
        self.url = url
        self.base = None
        self.stack = []
        self.pending = None
        self.links = []
        self.complete = True
        self.canonical = None
        self.robots = None
        self.challenge = False

    def handle_starttag(self, tag, items):
        if len(self.stack) > 512:
            raise ValueError('source document nesting exceeds limit')
        if not set(self.stack).intersection({'script', 'style', 'template', 'noscript'}):
            values = dict(items)
            if tag == 'base' and self.base is None and values.get('href'):
                self.base = urljoin(self.url, values['href'])
            elif tag == 'link' and 'canonical' in (values.get('rel') or '').lower().split() and values.get('href'):
                self.canonical = urljoin(self.url, values['href'])[:2048]
            elif tag == 'meta' and (values.get('name') or '').lower() == 'robots':
                self.robots = (values.get('content') or '')[:500]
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
        if 'title' in self.stack and re.search(r'just a moment|checking your browser|attention required|verify you are human|captcha|access denied', text, re.I):
            self.challenge = True
        if (self.pending or self.visible is not None) and not set(self.stack).intersection({'script', 'style', 'template', 'noscript'}):
            if self.visible is not None and 'head' not in self.stack and text.strip():
                self.visible.append(text.strip())
            if self.pending:
                href, rel, location, kind, anchor = self.pending
                self.pending = href, rel, location, kind, (anchor + text)[:2048]

    def end_anchor(self):
        if self.pending:
            if len(self.links) >= 20_000:
                self.complete = False
            else:
                self.links.append(self.pending)
            self.pending = None


def parse_page(url, text, collect_text=False, *, parser_type=Anchors):
    parser = parser_type(url, collect_text)
    parser.feed(text)
    parser.close()
    parser.end_anchor()
    if not parser.complete or parser.challenge:
        raise ValueError('truncated page or interstitial')
    return parser


def page_links(url, parser, domain=None, exact=None, cap=200):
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
        if (domain and domain_parts(target_host)[0] != domain) or (exact and target != exact) or key in seen:
            continue
        seen.add(key)
        links.append({'source_url': url, 'target_url': target, 'anchor_text': anchor, 'rel': rel, 'location': location,
                      'type': kind, 'nofollow': 'nofollow' in rel, 'sponsored': 'sponsored' in rel, 'ugc': 'ugc' in rel})
        if len(links) > cap:
            raise ValueError('too many matching hyperlinks on source page')
    return links


def parse_html(url, domain, text):
    return page_links(url, parse_page(url, text), domain)


def http_client():
    return httpx.Client(trust_env=False, follow_redirects=False, timeout=6, headers={
        'User-Agent': UA, 'Accept-Encoding': 'identity', 'Connection': 'close'},
        limits=httpx.Limits(max_connections=1, max_keepalive_connections=0))


def decode(data, content_type):
    match = re.search(r'charset\s*=\s*([\w-]{1,32})', content_type, re.I)
    try:
        text = data.decode(match[1] if match else 'utf-8', errors='replace')
    except (LookupError, UnicodeError):
        text = data.decode('utf-8', errors='replace')
    # PostgreSQL JSONB cannot store the NUL character.
    return text.replace('\x00', '\ufffd')


def retry_after(value):
    try:
        if re.fullmatch(r'[0-9]{1,10}', value):
            return int(value)
        return max(0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return 30


class SafeCrawler:
    def __init__(self, client, seconds=70):
        self.client, self.until = client, time.monotonic() + seconds
        self.policies, self.next_at = {}, {}

    def get(self, url, max_bytes=MAX_PAGE, scope=None):
        chain = []
        for _ in range(5):
            url, host = page_url(url)
            if scope and host != scope:
                return {'url': url, 'chain': chain, 'state': 'out_of_scope'}
            if url in chain:
                return {'url': url, 'chain': chain, 'state': 'redirect_loop'}
            parts = urlsplit(url)
            origin = urlunsplit((parts.scheme, parts.netloc, '', '', ''))
            wait = max(0, self.next_at.get(host, 0) - time.monotonic())
            if time.monotonic() + wait >= self.until:
                return {'url': url, 'chain': chain, 'state': 'blocked', 'reason': 'crawl_time_limit'}
            new_origin = origin not in self.policies
            if new_origin:
                time.sleep(wait)
                code, headers, robots = pinned_get(self.client, origin + '/robots.txt', MAX_ROBOTS)
                policy = Protego.parse(robots.decode('utf-8-sig', errors='replace')) if code in (200, 404, 410) else None
                self.policies[origin] = policy
                if code in (429, 503):
                    self.next_at[host] = time.monotonic() + retry_after(headers.get('Retry-After', ''))
            else:
                policy = self.policies[origin]
            if policy is None:
                return {'url': url, 'chain': chain, 'state': 'blocked', 'reason': 'robots_unavailable'}
            if not policy.can_fetch(url, UA):
                return {'url': url, 'chain': chain, 'state': 'blocked', 'reason': 'robots_disallowed'}
            rate = policy.request_rate(UA)
            delay = max(2, policy.crawl_delay(UA) or 0, rate.seconds / max(rate.requests, 1) if rate else 0)
            wait = delay if new_origin else wait
            if delay > 20 or time.monotonic() + wait >= self.until:
                return {'url': url, 'chain': chain, 'state': 'blocked', 'reason': 'crawl_time_limit'}
            time.sleep(wait)
            self.next_at[host] = time.monotonic() + delay
            try:
                code, headers, data = pinned_get(self.client, url, max_bytes)
            except (ValueError, OSError, httpx.HTTPError):
                if not chain:
                    raise
                return {'url': url, 'chain': chain, 'state': 'unavailable'}
            self.next_at[host] = time.monotonic() + max(delay, retry_after(headers.get('Retry-After', '')) if code in (429, 503) else 0)
            if code in (301, 302, 303, 307, 308):
                entry = {'url': url, 'chain': chain, 'code': code, 'headers': headers, 'body': data}
                if not headers['Location'].strip():
                    return {**entry, 'state': 'redirect_missing_location'}
                # Validate before the next hop and before any DNS request.
                try:
                    target, _ = page_url(urljoin(url, headers['Location'].strip()))
                except ValueError:
                    return {**entry, 'state': 'redirect_invalid_location'}
                chain.append(url)
                url = target
                continue
            return {'url': url, 'chain': chain, 'state': 'fetched', 'code': code, 'headers': headers, 'body': data}
        return {'url': url, 'chain': chain, 'state': 'redirect_limit'}


def crawl(url, domain, exact=None):
    with http_client() as client:
        crawler = SafeCrawler(client, seconds=45)
        source = crawler.get(url)
        details = {'effective_url': source['url'], 'redirect_chain': source['chain'], 'source_state': source['state']}
        code = source.get('code')
        if source['state'] == 'blocked':
            return 'blocked', code, [], 'robots.txt или лимит обхода', details
        content_type = source.get('headers', {}).get('Content-Type', '')
        if code != 200 or content_type.lower().split(';')[0].strip() != 'text/html':
            return 'inaccessible', code, [], 'HTML не получен', details
        parser = parse_page(source['url'], decode(source['body'], content_type))
        found = page_links(source['url'], parser, domain, exact)
        details.update(canonical=parser.canonical, robots=parser.robots, x_robots=source['headers']['X-Robots-Tag'])
        if exact and not found:
            details['same_domain_targets'] = sorted({item['target_url'] for item in page_links(source['url'], parser, domain)})[:10]
        if exact and found:
            try:
                destination = crawler.get(exact, max_bytes=MAX_PAGE)
                details.update(target_http_status=destination.get('code'), target_state=destination['state'], target_redirect_chain=destination['chain'])
            except (ValueError, OSError, httpx.HTTPError):
                details['target_state'] = 'inaccessible'
        return ('present' if found else 'not_observed'), code, found, None, details


def monitor_events(previous, last, last_present, status, code, links, details, destination):
    changes = []
    if previous and previous['http_status'] != code and code is not None:
        changes.append({'type': 'http_status_changed', 'before': previous['http_status'], 'after': code})
    if previous and (previous['status'] in ('blocked', 'inaccessible')) != (status in ('blocked', 'inaccessible')):
        changes.append({'type': 'source_access_changed', 'before': previous['status'], 'after': status})
    if status == 'present':
        if not last or last['status'] != 'present':
            changes.append({'type': 'link_observed', 'target_url': destination})
        elif last['evidence']:
            for field in ('anchor_text', 'rel'):
                before = sorted({str(link[field]) for link in last['evidence']})
                after = sorted({str(link[field]) for link in links})
                if before != after:
                    changes.append({'type': field + '_changed', 'before': before, 'after': after})
    elif status == 'not_observed' and previous and previous['status'] == 'not_observed' and last_present:
        if last and not any(event['type'] == 'link_not_observed_twice' for event in last['events']):
            # Keep one loss event per run of consecutive successful negative observations.
            if last.get('checked_at') and last_present['checked_at'] < last['checked_at'] and not last.get('loss_already_reported'):
                changes.append({'type': 'link_not_observed_twice', 'target_url': destination,
                                'possible_alternatives': details.get('same_domain_targets', [])})
    return changes


def schedule(con):
    con.execute('SELECT pg_advisory_xact_lock(45005)')
    loads = con.execute('''SELECT count(*) FILTER (WHERE status IN ('queued','running')) AS pending,
        count(*) FILTER (WHERE queued_at>now()-interval '1 hour') AS recent FROM backlink_verifications
        WHERE source='crawler' AND (queued_at>now()-interval '1 hour' OR status IN ('queued','running'))''').fetchone()
    slots = max(0, min(5, 30 - loads['pending'], 60 - loads['recent']))
    for row in con.execute('''SELECT * FROM link_monitors m WHERE next_due<=now() AND NOT EXISTS (
        SELECT 1 FROM backlink_verifications v WHERE v.monitor_id=m.id AND v.status IN ('queued','running'))
        ORDER BY next_due LIMIT %s''', (slots,)).fetchall():
        con.execute('INSERT INTO backlink_verifications(domain,source_url,source_host,monitor_id) VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING',
                    (domain_parts(page_url(row['target_url'])[1])[0], row['source_url'], row['source_host'], row['id']))
        con.execute('UPDATE link_monitors SET next_due=now()+make_interval(hours=>interval_hours) WHERE id=%s', (row['id'],))


def worker():
    from internal_link_audit import run_next_audit, schedule_audits
    from main import db, migrate
    if os.getenv('BACKLINK_VERIFY_ENABLED') != 'true':
        return
    migrate()
    with db() as lock:
        if not lock.execute('SELECT pg_try_advisory_lock(45004) AS ok').fetchone()['ok']:
            return
        lock.execute("UPDATE backlink_verifications SET status='failed',checked_at=now(),error='Worker interrupted' WHERE status='running'")
        lock.execute("UPDATE internal_link_audits SET status='failed',finished_at=now() WHERE status='running'")
        lock.commit()
        while True:
            schedule(lock)
            schedule_audits(lock)
            row = lock.execute('''UPDATE backlink_verifications SET status='running' WHERE id=(SELECT id FROM backlink_verifications q
                WHERE q.status='queued' AND NOT EXISTS (SELECT 1 FROM backlink_verifications done WHERE done.source_host=q.source_host
                AND done.source='crawler' AND done.checked_at>now()-interval '30 seconds')
                ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING *''').fetchone()
            monitor_id = row['monitor_id'] if row else None
            tracked = lock.execute('SELECT target_url FROM link_monitors WHERE id=%s', (monitor_id,)).fetchone() if monitor_id else None
            lock.commit()
            if row:
                exact = tracked['target_url'] if tracked else None
                try:
                    status, code, links, error, details = crawl(row['source_url'], row['domain'], exact)
                except (ValueError, OSError, httpx.HTTPError):
                    status, code, links, error, details = 'inaccessible', None, [], 'Не удалось безопасно получить HTML', {}
                previous = last = last_present = None
                if monitor_id:
                    previous = lock.execute('''SELECT * FROM backlink_verifications WHERE monitor_id=%s AND checked_at IS NOT NULL
                        ORDER BY id DESC LIMIT 1''', (monitor_id,)).fetchone()
                    last = lock.execute('''SELECT * FROM backlink_verifications WHERE monitor_id=%s AND status IN ('present','not_observed')
                        ORDER BY id DESC LIMIT 1''', (monitor_id,)).fetchone()
                    last_present = lock.execute('''SELECT id,checked_at FROM backlink_verifications WHERE monitor_id=%s AND status='present'
                        ORDER BY id DESC LIMIT 1''', (monitor_id,)).fetchone()
                    if last and last_present and last['status'] == 'not_observed':
                        last['loss_already_reported'] = bool(lock.execute('''SELECT 1 FROM backlink_verifications WHERE monitor_id=%s AND id>%s
                            AND events @> '[{"type":"link_not_observed_twice"}]' LIMIT 1''', (monitor_id, last_present['id'])).fetchone())
                events = monitor_events(previous, last, last_present, status, code, links, details, exact) if monitor_id else []
                lock.execute('''UPDATE backlink_verifications SET status=%s,evidence=%s,previous_id=%s,http_status=%s,error=%s,
                    checked_at=now(),events=%s,crawl_details=%s WHERE id=%s''',
                             (status, Jsonb(links), last_present['id'] if last_present else None, code, error, Jsonb(events), Jsonb(details), row['id']))
                lock.commit()
            did_audit = run_next_audit(lock)
            if not row and not did_audit:
                time.sleep(3)


if __name__ == '__main__':
    worker()
