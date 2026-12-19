"""Bounded on-demand internal link audit without an external backlinks API."""
from collections import Counter, deque
import re
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

import httpx
from psycopg.types.json import Jsonb

from backlink_targets import page_url, query_name
from backlink_verify import SafeCrawler, decode, http_client, page_links, parse_page

MAX_PAGES = 16
MAX_EXTERNAL = 8
MAX_KNOWN = 300


def checked(crawler, url, **kwargs):
    try:
        return crawler.get(url, **kwargs)
    except (ValueError, OSError, httpx.HTTPError):
        return {'url': url, 'state': 'unavailable', 'chain': []}


def sitemap_urls(doc, host):
    body = doc.get('body', b'')
    if doc.get('code') != 200 or b'<!DOCTYPE' in body.upper() or b'<!ENTITY' in body.upper():
        return set(), False
    try:
        root = ET.fromstring(body.decode('utf-8-sig'))
    except (UnicodeError, ET.ParseError):
        return set(), False
    if root.tag.rsplit('}', 1)[-1] != 'urlset':
        return set(), False
    found = set()
    for element in root.iter():
        if element.tag.rsplit('}', 1)[-1] != 'loc':
            continue
        try:
            url, name = page_url(element.text)
        except ValueError:
            continue
        if name == host:
            found.add(url)
        if len(found) >= MAX_KNOWN:
            return found, False
    return found, True


def graph(pages, edges, known, complete):
    incoming = Counter(e['target_url'] for e in edges)
    anchors = Counter(e['anchor_text'] for e in edges if e['anchor_text'])
    names = set(pages)
    outgoing = {node: set() for node in names}
    for edge in edges:
        if edge['source_url'] in names and edge['target_url'] in names and not edge['nofollow']:
            outgoing[edge['source_url']].add(edge['target_url'])
    weight = {name: 1 / len(names) for name in names}
    for _ in range(16):
        if not names:
            break
        base = (.15 + .85 * sum(weight[name] for name in names if not outgoing[name])) / len(names)
        result = dict.fromkeys(names, base)
        for name, out in outgoing.items():
            for dest in out:
                result[dest] += .85 * weight[name] / len(out)
        weight = result
    tokens = {url: set(re.findall(r'[^\W\d_]{3,}', urlsplit(url).path.casefold())) for url in names}
    suggestions = []
    pairs = {(e['source_url'], e['target_url']) for e in edges}
    for url in sorted(names, key=lambda key: (incoming[key], key)):
        if incoming[url] > 1 or not tokens[url]:
            continue
        suitable = sorted(((-len(tokens[src] & tokens[url]), src) for src in names if src != url and (src, url) not in pairs
                           and tokens[src] & tokens[url]))
        if suitable:
            suggestions.append({'source_url': suitable[0][1], 'target_url': url, 'reason': 'Совпадают слова в пути URL; проверьте релевантность текста.'})
    return {'pages': [{'url': url, 'depth': pages[url], 'incoming': incoming[url], 'relative_weight': round(weight[url], 5)} for url in pages],
            'edges': edges, 'anchors': anchors.most_common(20), 'orphan_candidates': sorted(known - set(incoming) - {next(iter(pages), None)}),
            'suggestions': suggestions, 'coverage_complete': complete}


def run_audit(domain):
    host = query_name(domain, 'host')
    homepage = 'https://' + host + '/'
    pages, edges, checked_urls = {}, [], {}
    external, partial = {}, False
    with http_client() as client:
        crawler = SafeCrawler(client, seconds=100)
        known, sitemap_complete = sitemap_urls(checked(crawler, homepage + 'sitemap.xml', max_bytes=256 << 10, scope=host), host)
        queue, queued = deque([(homepage, 0)]), {homepage}
        while (queue or known - queued) and len(checked_urls) < MAX_PAGES:
            if not queue:
                candidate = min(known - queued)
                queue.append((candidate, None))
                queued.add(candidate)
            url, depth = queue.popleft()
            doc = checked(crawler, url, scope=host)
            code = doc.get('code')
            entry = {'url': url, 'status': code, 'state': doc['state'], 'redirect_chain': doc['chain'], 'effective_url': doc['url']}
            checked_urls[url] = entry
            if code != 200:
                partial |= code not in (404, 410) or doc['state'] != 'fetched'
                continue
            content_type = doc['headers']['Content-Type']
            if content_type.split(';')[0].strip().lower() != 'text/html':
                continue
            try:
                page = parse_page(doc['url'], decode(doc['body'], content_type))
                links = page_links(doc['url'], page, cap=250)
            except ValueError:
                partial = True
                entry['state'] = 'unparsed'
                continue
            if doc['url'] in pages:
                continue
            pages[doc['url']] = depth
            entry.update(canonical=page.canonical, robots=page.robots, x_robots=doc['headers']['X-Robots-Tag'])
            for link in links:
                dest = link['target_url']
                if urlsplit(dest).hostname != host:
                    if len(external) < MAX_EXTERNAL:
                        external.setdefault(dest, None)
                    continue
                edges.append(link)
                if dest not in queued and len(queued) < MAX_KNOWN:
                    queue.append((dest, depth + 1 if depth is not None else None))
                    queued.add(dest)
                elif dest not in queued:
                    partial = True
        for url in external:
            doc = checked(crawler, url)
            external[url] = {'url': url, 'status': doc.get('code'), 'state': doc['state'], 'redirect_chain': doc['chain'], 'effective_url': doc['url']}
    # Even a completed discovered graph can't establish absence outside this host, sitemap and crawl budget.
    data = graph(pages, edges, known, bool(pages and not partial and not queue and not (known - queued) and sitemap_complete))
    return {**data, 'scope': host, 'checked': list(checked_urls.values()), 'outgoing_checks': list(external.values()),
            'sitemap_read': sitemap_complete, 'known_sitemap_urls': len(known), 'max_pages': MAX_PAGES, 'max_external': MAX_EXTERNAL}


def run_next_audit(con):
    row = con.execute('''UPDATE internal_link_audits a SET status='running' FROM projects p WHERE p.id=a.project_id AND a.id=(
        SELECT id FROM internal_link_audits WHERE status='queued' ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1)
        RETURNING a.id,a.project_id,a.kind,a.brand,p.domain''').fetchone()
    if not row:
        con.commit()
        return False
    if row['kind'] == 'mentions':
        from brand_mentions import saved_candidates, verify_mentions
        candidates = saved_candidates(con, row['project_id'], row['domain'], row['brand'])
        con.commit()
        result = verify_mentions(candidates, row['domain'], row['brand'])
    else:
        con.commit()
        result = run_audit(row['domain'])
    status = 'done'
    con.execute('UPDATE internal_link_audits SET status=%s,result=%s,finished_at=now() WHERE id=%s', (status, Jsonb(result), row['id']))
    con.commit()
    return True
