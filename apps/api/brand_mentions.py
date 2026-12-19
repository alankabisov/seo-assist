"""Verify brand mentions from existing, real SERP observations, without buying searches."""
import re

from backlink_targets import domain_parts, page_url, query_name
from backlink_verify import SafeCrawler, decode, http_client, page_links, parse_page
from providers import SOURCE

MAX_CANDIDATES = 8


def brand_pattern(brand):
    return re.compile(r'(?<!\w)' + r'\s+'.join(re.escape(word) for word in brand.split()) + r'(?!\w)', re.IGNORECASE)


def saved_candidates(con, domain, brand):
    pattern = brand_pattern(brand)
    rows = con.execute('''SELECT s.keyword,s.results,s.observed_at FROM snapshots s JOIN jobs j ON j.id=s.job_id
        JOIN projects p ON p.id=j.project_id WHERE p.domain=%s AND j.source=%s AND j.status='done' AND s.error IS NULL
        AND strpos(lower(s.keyword), lower(%s))>0 ORDER BY s.observed_at DESC LIMIT 20''', (domain, SOURCE, brand)).fetchall()
    target = query_name(domain, 'domain')
    candidates = {}
    for row in rows:
        if not pattern.search(row['keyword']):
            continue
        for hit in row['results'] or []:
            try:
                url, host = page_url(hit.get('url'))
            except ValueError:
                continue
            if domain_parts(host)[0] != target:
                candidates.setdefault(url, {'source_url': url, 'serp_observed_at': row['observed_at'].isoformat()})
            if len(candidates) == MAX_CANDIDATES:
                return list(candidates.values())
    return list(candidates.values())


def inspect_page(url, content, target, pattern):
    domain = query_name(target, 'domain')
    if query_name(url, 'domain') == domain:
        return 'own_site', None
    parsed = parse_page(url, content, collect_text=True)
    visible = ' '.join(parsed.visible)
    match = pattern.search(visible)
    if not match:
        return 'brand_not_observed', None
    if page_links(url, parsed, domain):
        return 'already_linked', None
    return 'unlinked_mention', visible[max(0, match.start() - 80):match.end() + 80]


def verify_mentions(candidates, target, brand):
    from internal_link_audit import checked
    pattern = brand_pattern(brand)
    results = []
    seen = set()
    with http_client() as client:
        crawler = SafeCrawler(client, seconds=75)
        for candidate in candidates:
            doc = checked(crawler, candidate['source_url'])
            effective = doc['url'] or candidate['source_url']
            if effective in seen:
                continue
            seen.add(effective)
            state, excerpt = 'unverified', None
            content_type = doc.get('headers', {}).get('Content-Type', '')
            if doc.get('code') == 200 and content_type.split(';')[0].strip().lower() == 'text/html':
                try:
                    state, excerpt = inspect_page(effective, decode(doc['body'], content_type), target, pattern)
                except ValueError:
                    pass
            results.append({**candidate, 'effective_url': effective, 'status': state, 'excerpt': excerpt,
                            'domain': query_name(effective, 'host')})
    return {'brand': brand, 'source': SOURCE, 'checked': results, 'has_candidates': bool(candidates)}
