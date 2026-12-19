"""Bounded on-demand internal link audit without an external backlinks API."""
from collections import Counter, deque
import re
from urllib.parse import urlsplit

import httpx
from psycopg.types.json import Jsonb

from audit_sitemaps import discover, inspect
from backlink_targets import page_url, query_name
from backlink_verify import SafeCrawler, decode, http_client, page_links, parse_page
from site_audit import evaluate
from site_audit_facts import AuditPage, header_noindex

MAX_PAGES = 16
MAX_EXTERNAL = 8
MAX_KNOWN = 300


def checked(crawler, url, **kwargs):
    try:
        return crawler.get(url, **kwargs)
    except (ValueError, OSError, httpx.HTTPError):
        return {'url': url, 'state': 'unavailable', 'chain': []}


def sitemap_urls(doc, host):
    parsed = inspect(doc, host, MAX_KNOWN)
    return parsed['urls'] if parsed['kind'] == 'urlset' else set(), parsed['kind'] == 'urlset' and parsed['state'] == 'parsed'


def graph(pages, edges, known, complete, root=None):
    incoming = Counter(e['target_url'] for e in edges)
    anchors = Counter(e['anchor_text'] for e in edges if e['anchor_text'])
    names = sorted(pages)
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
            for dest in sorted(out):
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
            'edges': edges, 'anchors': anchors.most_common(20), 'orphan_candidates': sorted(known - set(incoming) - {root}),
            'suggestions': suggestions, 'coverage_complete': complete}


def run_audit(domain):
    host = query_name(domain, 'host')
    homepage = 'https://' + host + '/'
    pages, edges, checked_urls, effective = {}, [], {}, {}
    external, partial, attempted = {}, False, 0
    with http_client() as client:
        crawler = SafeCrawler(client, seconds=100)
        first = checked(crawler, homepage, scope=host)
        policy = crawler.policies.get('https://' + host)
        known, maps, sitemap_complete = discover(host, policy.sitemaps if policy else (),
                                                  lambda *args, **kw: checked(crawler, *args, **kw), MAX_KNOWN)
        queue, queued = deque([homepage]), {homepage}
        candidates = iter(sorted(known))
        while attempted < MAX_PAGES:
            if not queue:
                candidate = next((url for url in candidates if url not in queued and url not in effective), None)
                if candidate is None:
                    break
                queue.append(candidate)
                queued.add(candidate)
            url = queue.popleft()
            if url in effective:
                continue
            attempted += 1
            doc = first if url == homepage else checked(crawler, url, scope=host)
            code = doc.get('code')
            headers = doc.get('headers', {})
            content_type = headers.get('Content-Type', '')
            x_robots = headers.get('X-Robots-Tag', '')
            entry = {'url': url, 'status': code, 'state': doc['state'], 'reason': doc.get('reason'),
                     'redirect_chain': doc['chain'], 'effective_url': doc['url'],
                     'content_type': content_type.split(';')[0].strip().lower()[:100],
                     'x_robots': x_robots[:500], 'header_noindex': header_noindex(x_robots)}
            if doc['state'] == 'fetched' and 'body' in doc:
                entry['body_bytes'] = len(doc['body'])
            checked_urls[url] = entry
            if code is not None and doc['state'] == 'fetched' and doc['chain']:
                entry = effective.setdefault(doc['url'], {**entry, 'url': doc['url'], 'redirect_chain': []})
            if code != 200:
                partial |= code not in (404, 410) or doc['state'] != 'fetched'
                continue
            if entry['content_type'] != 'text/html':
                continue
            if doc['url'] in pages:
                continue
            try:
                page = parse_page(doc['url'], decode(doc['body'], content_type), parser_type=AuditPage)
                entry.update(canonical=page.canonical, robots=page.robots, html=page.facts())
            except ValueError:
                partial = True
                entry['state'] = 'unparsed'
                continue
            pages[doc['url']] = None
            try:
                links = page_links(doc['url'], page, cap=250)
            except ValueError:
                partial = True
                entry['state'] = 'links_capped'
                continue
            for link in links:
                dest = link['target_url']
                if urlsplit(dest).hostname != host:
                    if len(external) < MAX_EXTERNAL:
                        external.setdefault(dest, None)
                    continue
                edges.append(link)
                if dest not in queued and dest not in effective and len(queued) < MAX_KNOWN:
                    queue.append(dest)
                    queued.add(dest)
                elif dest not in queued and dest not in effective:
                    partial = True
            if entry.get('html'):
                for target in entry['html']['canonical']:
                    if target and page_url(target)[1] == host and target not in queued and target not in effective:
                        if len(queued) < MAX_KNOWN:
                            queue.append(target)
                            queued.add(target)
                        else:
                            partial = True
        checked_urls = effective | checked_urls
        for url in external:
            doc = checked(crawler, url)
            external[url] = {'url': url, 'status': doc.get('code'), 'state': doc['state'], 'redirect_chain': doc['chain'], 'effective_url': doc['url']}
    # Recompute click depth: sitemap/canonical discovery paths are not hyperlinks.
    click_targets = {url: set() for url in pages}
    for edge in edges:
        target = checked_urls.get(edge['target_url'], {}).get('effective_url')
        if target in pages:
            click_targets[edge['source_url']].add(target)
    root = checked_urls[homepage]['effective_url']
    if root in pages:
        pages[root] = 0
        reachable = deque([root])
        while reachable:
            source = reachable.popleft()
            for target in sorted(click_targets[source]):
                if pages[target] is None:
                    pages[target] = pages[source] + 1
                    reachable.append(target)
    remaining = len((set(queue) | known) - checked_urls.keys())
    data = graph(pages, edges, known, bool(pages and not partial and not remaining and sitemap_complete), root=root)
    report = {**data, 'scope': host, 'checked': list(checked_urls.values()), 'outgoing_checks': list(external.values()),
              'sitemaps': maps, 'sitemap_urls': sorted(known), 'sitemap_read': sitemap_complete, 'known_sitemap_urls': len(known),
              'max_pages': MAX_PAGES, 'max_external': MAX_EXTERNAL, 'attempted': attempted, 'remaining_known': remaining}
    return {**report, 'technical': evaluate(report)}


def schedule_audits(con):
    # Called while holding the same quota lock as manual crawl enqueue.
    used = con.execute("SELECT count(*) AS n FROM internal_link_audits WHERE status IN ('queued','running') OR created_at>now()-interval '1 hour'").fetchone()['n']
    if used >= 10:
        return
    rows = con.execute('''SELECT s.project_id,s.interval_hours FROM site_audit_schedules s JOIN projects p ON p.id=s.project_id
        WHERE s.next_due<=now() AND NOT EXISTS (SELECT 1 FROM internal_link_audits a JOIN projects q ON a.project_id=q.id
            WHERE q.domain=p.domain AND a.kind='internal' AND (a.status IN ('queued','running') OR a.created_at>now()-interval '1 hour'))
        ORDER BY s.next_due,s.project_id LIMIT %s''', (10 - used,)).fetchall()
    for row in rows:
        con.execute("INSERT INTO internal_link_audits(project_id,kind) VALUES (%s,'internal')", (row['project_id'],))
        con.execute('UPDATE site_audit_schedules SET next_due=now()+make_interval(hours=>interval_hours) WHERE project_id=%s', (row['project_id'],))


def run_next_audit(con):
    row = con.execute('''UPDATE internal_link_audits a SET status='running' FROM projects p WHERE p.id=a.project_id AND a.id=(
        SELECT id FROM internal_link_audits WHERE status='queued' ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1)
        RETURNING a.id,a.kind,a.brand,p.domain''').fetchone()
    if not row:
        con.commit()
        return False
    if row['kind'] == 'mentions':
        from brand_mentions import saved_candidates, verify_mentions
        candidates = saved_candidates(con, row['domain'], row['brand'])
        con.commit()
        result = verify_mentions(candidates, row['domain'], row['brand'])
    else:
        con.commit()
        result = run_audit(row['domain'])
    status = 'done'
    con.execute('UPDATE internal_link_audits SET status=%s,result=%s,finished_at=now() WHERE id=%s', (status, Jsonb(result), row['id']))
    con.commit()
    return True
