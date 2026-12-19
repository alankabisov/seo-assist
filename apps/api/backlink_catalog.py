"""Common Crawl catalogue and bounded TSV decoding shared by CLI and tests."""
import gzip
import io
import ipaddress
import math
import re
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import json

import idna
import tldextract

CATALOG = 'https://index.commoncrawl.org/graphinfo.json'
DATA = 'https://data.commoncrawl.org/'
PREFIX = '/projects/hyperlinkgraph/'
EXTRACT = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None, include_psl_private_domains=True)
ID = re.compile(r'[a-z0-9][a-z0-9-]{0,99}', re.ASCII)
PATH = re.compile(r'/[A-Za-z0-9_./-]+', re.ASCII)


def host_name(value, reverse=False):
    text = value.strip().rstrip('.')
    if len(text) > 1024 or not text:
        raise ValueError('invalid hostname')
    name = idna.encode(text, uts46=True, std3_rules=True).decode().lower().rstrip('.')
    if reverse:
        name = '.'.join(reversed(name.split('.')))
    try:
        ipaddress.ip_address(name)
    except ValueError:
        if '.' not in name or name.rsplit('.', 1)[1].isdigit():
            raise ValueError('invalid DNS name')
        return name
    raise ValueError('IP address is not a domain')


def domain_parts(host):
    parsed = EXTRACT(host)
    if parsed.suffix and parsed.domain:
        return parsed.top_domain_under_public_suffix, parsed.suffix.split('.')[-1]
    return host, host.rsplit('.', 1)[-1]


def query_name(value, kind):
    if '://' in value:
        url = urlsplit(value.strip())
        if url.scheme not in ('http', 'https') or url.username is not None or not url.hostname:
            raise ValueError('invalid URL')
        value = url.hostname
    host = host_name(value)
    return domain_parts(host)[0] if kind == 'domain' else host


def official(url, release=None):
    parts = urlsplit(url)
    if parts.scheme not in ('http', 'https') or parts.netloc != 'data.commoncrawl.org' or parts.query or parts.fragment:
        raise ValueError('unexpected Common Crawl URL')
    if not PATH.fullmatch(parts.path) or '..' in parts.path.split('/') or not parts.path.startswith(PREFIX):
        raise ValueError('unexpected Common Crawl path')
    if release and not parts.path.startswith(PREFIX + release + '/'):
        raise ValueError('asset outside release')
    return DATA.rstrip('/') + parts.path


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


OPENER = build_opener(NoRedirect())


def fetch(url, headers=None):
    if url != CATALOG:
        url = official(url)
    return OPENER.open(Request(url, headers={'User-Agent': 'SEO-Assist-Index/1.0', 'Accept-Encoding': 'identity', **(headers or {})}), timeout=40)


def small(url, limit=2 << 20):
    with fetch(url) as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('catalogue object exceeds limit')
    return raw


@dataclass(frozen=True)
class Asset:
    url: str
    role: str
    bytes: int | None = None
    transpose: bool = False


class Index(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.row = None
        self.text = []

    def handle_starttag(self, tag, attrs):
        if tag == 'tr':
            self.row = []
            self.text = []
        elif tag == 'a' and self.row is not None:
            href = dict(attrs).get('href')
            if href:
                self.row.append(href)

    def handle_endtag(self, tag):
        if tag == 'tr' and self.row is not None:
            self.rows.append((self.row, ' '.join(self.text)))
            self.row = None

    def handle_data(self, data):
        if self.row is not None:
            self.text.append(data.strip())


def index_assets(html, url, release, host_only=False):
    page = Index()
    page.feed(html)
    out = {'host': [], 'domain': []}
    for links, row in page.rows:
        match = re.search(r'([\d.]+)\s*(Bytes?|[KMGT]i?B)\b', row, re.I)
        size = None
        if match:
            unit = match[2].upper()[0]
            size = round(float(match[1]) * (1024 ** 'BKMGT'.index(unit)))
        for href in links:
            try:
                asset = official(urljoin(url, href), release)
            except ValueError:
                continue
            parent, name = asset.lower().rsplit('/', 1)
            # In early releases levels were named hostgraph/domaingraph, or omitted.
            kind = 'domain' if '/domain' in parent or '-domain-' in name or '-domain.' in name or '-domain-t.' in name else 'host'
            if kind == 'host' and not host_only and not ('/host' in parent or '-host-' in name or '-host.' in name or '-host-t.' in name):
                continue
            transpose = bool(re.search(r'[-.]t\.|transpose', name))
            if match_role := re.search(r'(vertices|edges|ranks)(?:[-.][\w.-]+)?\.gz$', name):
                role = match_role[1] + ('_paths' if name.endswith('.paths.gz') else '')
            elif name.endswith(('.properties', '.stats', '.graph', '.offsets')):
                role = name.rsplit('.', 1)[1]
            else:
                continue
            entry = Asset(asset, role, size, transpose)
            if entry not in out[kind]:
                out[kind].append(entry)
    return out


def discover():
    catalogue = json.loads(small(CATALOG))
    result = []
    for row in catalogue:
        release = row['id']
        if not ID.fullmatch(release):
            raise ValueError('invalid release identifier')
        crawls = row['crawls']
        weeks = [date.fromisocalendar(int(c[8:12]), int(c[13:15]), 1) for c in crawls if re.fullmatch(r'CC-MAIN-\d{4}-\d{2}', c)]
        result.append(dict(id=release, crawls=crawls, period_start=min(weeks) if weeks else None,
                           period_end=(max(weeks) + timedelta(days=6)) if weeks else None,
                           index=official(row['index'], release), stats=row['stats']))
    return sorted(result, key=lambda row: (row['period_end'] or date.min, row['id']), reverse=True)


def manifest(row):
    return index_assets(small(row['index']).decode('utf-8'), row['index'], row['id'], not row['stats'].get('domain', {}).get('nodes'))


def shards(asset, release):
    with gzip.GzipFile(fileobj=io.BytesIO(small(asset.url))) as zipped:
        paths = zipped.read((8 << 20) + 1)
    if len(paths) > 8 << 20:
        raise ValueError('path list exceeds limit')
    urls = [official(urljoin(DATA, p.decode()), release) for p in paths.splitlines() if p.strip()]
    if not urls or len(urls) != len(set(urls)) or any(not url.endswith('.gz') for url in urls):
        raise ValueError('invalid or duplicate graph shards')
    return [Asset(url, asset.role.removesuffix('_paths'), transpose=asset.transpose) for url in urls]


def select(assets, release):
    selected = []
    for role in ('vertices', 'edges', 'ranks'):
        group = [a for a in assets if a.role in (role, role + '_paths')]
        group = [a for a in group if not a.transpose] or group
        paths = [a for a in group if a.role.endswith('_paths')]
        selected.extend([f for a in paths for f in shards(a, release)] if paths else group)
    # Retain useful metadata without downloading equivalent binary graphs.
    selected.extend(a for a in assets if a.role in ('properties', 'stats'))
    return selected


def asset_dict(assets):
    return [asdict(a) for a in assets]


def lines(path, max_bytes):
    total = 0
    with gzip.open(path, 'rb') as stream:
        while line := stream.readline(8193):
            total += len(line)
            if len(line) > 8192 or total > max_bytes:
                raise ValueError('graph entry or inflated file exceeds limit')
            yield line.rstrip(b'\r\n').split(b'\t')


def as_id(value, nodes):
    if not value.isdigit() or len(value) > 20 or int(value) >= nodes:
        raise ValueError('vertex ID outside release range')
    return int(value)


def topology_record(fields, role, nodes, transpose=False):
    if len(fields) not in ((2, 3) if role == 'vertices' else (2,)):
        raise ValueError('unexpected graph columns')
    source = as_id(fields[0], nodes)
    if role == 'edges':
        target = as_id(fields[1], nodes)
        return (target, source) if transpose else (source, target)
    raw = fields[1].decode('utf-8')
    try:
        name = host_name(raw, reverse=True)
        domain, tld = domain_parts(name)
    except (UnicodeError, ValueError):
        # Preserve non-DNS vertices and their IDs so edges and published counts are not altered.
        return source, '', '', '', raw
    return source, name, domain, tld, ''


def rank_record(fields):
    if len(fields) not in (5, 6):
        raise ValueError('unexpected rank columns')
    harmonic_pos, harmonic, pr_pos, pr = int(fields[0]), float(fields[1]), int(fields[2]), float(fields[3])
    if min(harmonic_pos, pr_pos) < 1 or not all(math.isfinite(x) and x >= 0 for x in (harmonic, pr)):
        raise ValueError('invalid graph rank')
    raw = fields[4].decode('utf-8')
    try:
        name = host_name(raw, reverse=True)
    except (UnicodeError, ValueError):
        return '', harmonic_pos, harmonic, pr_pos, pr, raw
    return name, harmonic_pos, harmonic, pr_pos, pr, ''
