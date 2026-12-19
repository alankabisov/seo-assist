"""Import selected archived source pages or webmaster-exported URL pairs, offline."""
import argparse
import csv
from datetime import datetime
import gzip
import json
from pathlib import Path

from psycopg.types.json import Jsonb
from warcio.archiveiterator import ArchiveIterator

from backlink_catalog import domain_parts, query_name
from backlink_verify import MAX_PAGE, page_url, parse_html
from main import db, migrate


class Bounded:
    def __init__(self, stream, budget):
        self.stream, self.budget = stream, budget

    def read(self, size):
        if size < 0 or self.budget <= 0:
            raise ValueError('archive scanning limit reached; provide a smaller selection')
        data = self.stream.read(min(size, self.budget))
        self.budget -= len(data)
        return data


def parse_date(text):
    value = datetime.fromisoformat(text.replace('Z', '+00:00'))
    if value.tzinfo is None:
        raise ValueError('observation date must include timezone')
    return value


def wat_links(envelope, source_url, domain):
    meta = envelope['Payload-Metadata']['HTTP-Response-Metadata']
    status = int(meta.get('Response-Message', {}).get('Status', 0))
    if status != 200:
        return None
    rows = []
    for item in (meta.get('HTML-Metadata', {}).get('Links') or []):
        if item.get('path', '').upper() not in ('A@/HREF', 'A@HREF', 'AREA@/HREF', 'AREA@HREF'):
            continue
        try:
            target, host = page_url(item.get('url', ''))
        except ValueError:
            # WAT links normally carry resolved absolute URLs. No base URL is inferred.
            continue
        if domain_parts(host)[0] == domain:
            rows.append({'source_url': source_url, 'target_url': target, 'anchor_text': item.get('text'),
                         'type': 'hyperlink', 'rel': None, 'location': None, 'nofollow': None, 'sponsored': None, 'ugc': None})
            if len(rows) == 200:
                break
    return rows


def record_archive(stream, source_url, domain, source):
    for record in ArchiveIterator(Bounded(stream, 256 << 20)):
        if record.rec_type != ('metadata' if source == 'common_crawl_wat' else 'response'):
            continue
        headers = record.rec_headers
        try:
            candidate, _ = page_url(headers.get_header('WARC-Target-URI').strip('<>'))
        except (AttributeError, ValueError):
            continue
        if candidate != source_url:
            continue
        observed_at = headers.get_header('WARC-Date')
        if source == 'common_crawl_wat':
            data = record.content_stream().read((4 << 20) + 1)
            if len(data) > 4 << 20:
                raise ValueError('WAT record exceeds selection limit')
            envelope = json.loads(data)['Envelope']
            observed_at = envelope['WARC-Header-Metadata'].get('WARC-Date', observed_at)
            evidence = wat_links(envelope, source_url, domain)
        else:
            if not record.http_headers or record.http_headers.get_statuscode() != '200' or 'text/html' not in (record.http_headers.get_header('Content-Type') or '').lower():
                continue
            data = record.content_stream().read(MAX_PAGE + 1)
            if len(data) > MAX_PAGE:
                raise ValueError('WARC page exceeds selection limit')
            evidence = parse_html(source_url, domain, data.decode('utf-8', errors='replace'))
        if evidence:
            yield parse_date(observed_at), evidence


def save(con, domain, url, host, source, observed_at, links):
    con.execute('''INSERT INTO backlink_verifications(domain,source_url,source_host,source,status,observed_at,checked_at,http_status,evidence)
        VALUES (%s,%s,%s,%s,%s,%s,now(),%s,%s) ON CONFLICT DO NOTHING''',
                (domain, url, host, source, 'reported' if source == 'webmaster_export' else 'present',
                 observed_at, None if source == 'webmaster_export' else 200, Jsonb(links)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', choices=('common_crawl_wat', 'common_crawl_warc', 'webmaster_export'))
    parser.add_argument('domain')
    parser.add_argument('path', type=Path)
    parser.add_argument('--source-url', required=True)
    parser.add_argument('--observed-at', help='Required for webmaster exports (ISO 8601 with timezone)')
    args = parser.parse_args()
    domain = query_name(args.domain, 'domain')
    url, host = page_url(args.source_url)
    if domain_parts(host)[0] == domain:
        parser.error('the donor must be outside the target domain')
    migrate()
    with db() as con:
        if args.source == 'webmaster_export':
            if not args.observed_at or args.path.stat().st_size > 10 << 20:
                parser.error('exports require --observed-at and cannot exceed 10 MiB')
            evidence = []
            with args.path.open(encoding='utf-8-sig', newline='') as stream:
                for row in csv.DictReader(stream):
                    try:
                        source, _ = page_url(row['source_url'])
                        target, target_host = page_url(row['target_url'])
                    except ValueError:
                        continue
                    if source == url and domain_parts(target_host)[0] == domain:
                        evidence.append({'source_url': source, 'target_url': target, 'anchor_text': None,
                                         'rel': None, 'type': None, 'location': None})
                    if len(evidence) == 200:
                        break
            observations = [(parse_date(args.observed_at), evidence)] if evidence else []
        else:
            opener = gzip.open if args.path.suffix == '.gz' else open
            with opener(args.path, 'rb') as stream:
                observations = list(record_archive(stream, url, domain, args.source))
        for observed_at, evidence in observations:
            save(con, domain, url, host, args.source, observed_at, evidence)
        print(json.dumps({'matching_observations': len(observations), 'source': args.source}))


if __name__ == '__main__':
    main()
