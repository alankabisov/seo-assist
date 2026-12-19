"""Provider-neutral link reports and the SE Ranking Data API adapter."""
import json
import os
import random
import time
from dataclasses import asdict, dataclass, field
from datetime import date
from email.utils import parsedate_to_datetime
from ipaddress import ip_address
from typing import Callable, Literal, Protocol

import httpx

from backlink_targets import domain_parts, host_name, page_url

Mode = Literal['domain', 'host', 'url']
REPORTS = ('summary', 'metrics', 'backlinks', 'raw', 'referring_domains', 'anchors', 'changes', 'domain_changes',
           'history', 'change_counts', 'domain_change_counts', 'ips', 'subnets', 'pages', 'domain_authority',
           'page_authority', 'domain_authority_history', 'page_authority_history', 'balance')


@dataclass(frozen=True)
class LinkQuery:
    report: str
    target: str
    mode: Mode
    limit: int
    start: str | None = None
    end: str | None = None


@dataclass
class Backlink:
    source_url: str
    source_domain: str
    target_url: str
    target_domain: str
    source_title: str | None = None
    anchor_text: str | None = None
    link_type: str | None = None
    rel_attributes: list[str] | None = None
    is_follow: bool | None = None
    is_nofollow: bool | None = None
    is_sponsored: bool | None = None
    is_ugc: bool | None = None
    is_redirect: bool | None = None
    source_domain_authority: int | None = None
    source_page_authority: int | None = None
    source_ip: str | None = None
    source_country: str | None = None
    source_language: str | None = None
    http_status: int | None = None
    first_seen_at: str | None = None
    last_seen_at: str | None = None
    lost_at: str | None = None
    status: str | None = None
    verification_status: str | None = None
    last_verified_at: str | None = None
    metadata: dict = field(default_factory=dict)


@dataclass(frozen=True)
class LinkResult:
    items: list[dict]
    received: int
    partial: bool
    metric_names: dict[str, str] = field(default_factory=dict)


class ProviderError(Exception):
    def __init__(self, code, charged=0):
        self.code = code
        self.charged = charged
        super().__init__(code)


class BacklinkProvider(Protocol):
    name: str

    def get_capabilities(self) -> dict[str, tuple[Mode, ...]]: ...

    def estimate(self, query: LinkQuery) -> int: ...

    def fetch(self, query: LinkQuery, before_attempt: Callable[[], None], credit_cap: int) -> tuple[LinkResult, int]: ...


@dataclass(frozen=True)
class Method:
    path: str
    envelope: str
    fixed: int = 0
    per_record: int = 1
    bounded: bool = False
    dated: bool = False
    modes: tuple[Mode, ...] = ('domain', 'host', 'url')


# SE Ranking Data API: a billable target is a single record for summary/authority/count.
METHODS = {
    'summary': Method('summary', 'summary', per_record=100),
    'metrics': Method('metrics', 'metrics', per_record=10),
    'backlinks': Method('all', 'backlinks', bounded=True),
    'raw': Method('raw', 'backlinks', bounded=True),
    'referring_domains': Method('refdomains', 'refdomains', bounded=True),
    'anchors': Method('anchors', 'anchors', bounded=True),
    'changes': Method('history', 'new_lost_backlinks', bounded=True, dated=True),
    'domain_changes': Method('refdomains/history', 'new_lost_refdomains', bounded=True, dated=True),
    'history': Method('history/cumulative', 'backlinks_count', fixed=10, dated=True),
    'change_counts': Method('history/count', 'new_lost_backlinks_count', fixed=10, dated=True),
    'domain_change_counts': Method('refdomains/history/count', 'new_lost_refdomains_count', fixed=10, dated=True),
    'ips': Method('referring-ips', 'ips', bounded=True),
    'subnets': Method('referring-subnets/count', 'metrics', per_record=2),
    'pages': Method('indexed-pages', 'pages', bounded=True),
    'domain_authority': Method('authority/domain', 'pages', per_record=5, modes=('domain', 'host')),
    'page_authority': Method('authority/page', 'pages', per_record=5, modes=('url',)),
    'domain_authority_history': Method('authority/domain/history', 'ranks', fixed=4, dated=True, modes=('domain',)),
    'page_authority_history': Method('authority/page/history', 'ranks', fixed=4, dated=True, modes=('url',)),
    'balance': Method('/v1/account/subscription', '', per_record=0),
}
METRIC_NAMES = {'domain_authority': 'Domain InLink Rank', 'page_authority': 'InLink Rank',
                'source_domain_authority': 'Domain InLink Rank', 'source_page_authority': 'InLink Rank'}


def setting(name, default, low, high):
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        return low
    return value if low <= value <= high else low


def text(value, limit=2048):
    return value.replace('\x00', '').encode('utf-8', errors='replace').decode()[:limit] if isinstance(value, str) else None


def count(value, maximum=2**53 - 1):
    return value if type(value) is int and 0 <= value <= maximum else None


def day(value):
    try:
        return date.fromisoformat(value).isoformat() if isinstance(value, str) else None
    except ValueError:
        return None


def numeric(row, columns):
    return {out: count(row.get(key)) for out, key in columns.items()}


COUNTS = {'backlinks': 'backlinks', 'referring_domains': 'refdomains', 'follow': 'dofollow_backlinks', 'nofollow': 'nofollow_backlinks'}
DATES = {'first_seen_at': 'first_seen', 'last_seen_at': 'last_visited'}


def normalize_row(report, row):
    status = row.get('new_lost_type')
    event = {'status': status if status in ('new', 'lost') else None, 'event_at': day(row.get('new_lost_date'))}
    if report in ('backlinks', 'raw', 'changes'):
        source, source_host = page_url(row.get('url_from'))
        target, target_host = page_url(row.get('url_to'))
        nofollow = row.get('nofollow') if type(row.get('nofollow')) is bool else None
        kind = row.get('link_type')
        image = row.get('image')
        return asdict(Backlink(
            source, domain_parts(source_host)[0], target, domain_parts(target_host)[0],
            source_title=text(row.get('title')), anchor_text=text(row.get('anchor')),
            link_type=kind if kind in ('href', 'redirect') else ('image' if image is True else None),
            is_redirect=kind == 'redirect' if kind in ('href', 'redirect') else None,
            is_follow=None if nofollow is None else not nofollow, is_nofollow=nofollow,
            source_domain_authority=count(row.get('domain_inlink_rank'), 100),
            source_page_authority=count(row.get('inlink_rank'), 100), first_seen_at=day(row.get('first_seen')),
            last_seen_at=day(row.get('last_visited')), lost_at=event['event_at'] if status == 'lost' else None,
            status=event['status'] if report == 'changes' else 'indexed_active',
            metadata=({'event_at': event['event_at'], 'lost_reason': text(row.get('reason_lost') or row.get('reason-lost'), 100)}
                      if report == 'changes' else {})))
    if report in ('summary', 'metrics', 'subnets'):
        columns = {**COUNTS, 'ips': 'ips', 'subnets': 'subnets', 'linked_pages': 'pages_with_backlinks'}
        item = numeric(row, columns)
        if report == 'summary':
            item.update(domain_authority=count(row.get('domain_inlink_rank'), 100), page_authority=count(row.get('inlink_rank'), 100))
            for out, key, label, metric in (
                ('top_anchors', 'top_anchors_by_backlinks', 'anchor', 'backlinks'),
                ('top_anchor_domains', 'top_anchors_by_refdomains', 'anchor', 'refdomains'),
                ('top_pages', 'top_pages_by_backlinks', 'url', 'backlinks'),
                ('top_tlds', 'top_tlds', 'tld', 'count'), ('top_countries', 'top_countries', 'country', 'count'),
            ):
                values = row.get(key)
                item[out] = [{'label': text(r.get(label)), 'count': count(r.get(metric))}
                             for r in values[:20] if isinstance(r, dict)] if isinstance(values, list) else None
        return item
    if report in ('history', 'change_counts', 'domain_change_counts', 'domain_authority_history', 'page_authority_history'):
        when = day(row.get('date'))
        if not when:
            raise ValueError('invalid date')
        mappings = {'history': {'backlinks': 'backlinks'}, 'domain_authority_history': {'domain_authority': 'domain_inlink_rank'},
                    'page_authority_history': {'page_authority': 'inlink_rank'}}
        return {'date': when, **numeric(row, mappings.get(report, {'new': 'new', 'lost': 'lost'}))}
    if report in ('domain_authority', 'page_authority'):
        key = 'domain_authority' if report == 'domain_authority' else 'page_authority'
        return {key: count(row.get('domain_inlink_rank' if report == 'domain_authority' else 'inlink_rank'), 100)}
    item = {**numeric(row, COUNTS), **{out: day(row.get(key)) for out, key in DATES.items()}}
    if report in ('referring_domains', 'domain_changes'):
        item.update(domain=host_name(row.get('refdomain') or ''), domain_authority=count(row.get('domain_inlink_rank'), 100),
                    linked_pages=None, ip=None, country=None, relevance=None)
        if report == 'domain_changes':
            item.update(event)
    elif report == 'anchors':
        item['anchor_text'] = text(row.get('anchor'))
        if item['anchor_text'] is None:
            raise ValueError('invalid anchor')
    elif report == 'ips':
        item['ip'] = str(ip_address(row.get('ip')))
    elif report == 'pages':
        item['url'] = page_url(row.get('url'))[0]
    return item


def se_result(query, payload):
    method = METHODS[query.report]
    if query.report == 'balance':
        balance = count(payload['subscription_info'].get('units_left'))
        if balance is None:
            raise ValueError('invalid balance')
        return LinkResult([{'remaining_provider_credits': balance}], 1, False)
    rows = payload.get(method.envelope)
    if not isinstance(rows, list):
        raise ValueError('invalid report envelope')
    limit = max_records(query)
    if len(rows) > limit:
        raise ValueError('report exceeds requested size')
    items, seen = [], set()
    identity = {'referring_domains': ('domain',), 'domain_changes': ('domain', 'status', 'event_at'),
                'anchors': ('anchor_text',), 'ips': ('ip',), 'pages': ('url',)}
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            item = normalize_row(query.report, row)
        except (TypeError, ValueError):
            continue
        if 'source_url' in item:
            signature = (item['source_url'], item['target_url'], item['anchor_text'], item['link_type'], item['status'],
                         item['metadata'].get('event_at'), item['is_nofollow'])
        else:
            signature = tuple(item[key] for key in identity.get(query.report, ('date',) if 'date' in item else ()))
        if signature not in seen:
            seen.add(signature)
            items.append(item)
    partial = len(items) != len(rows) or (bool(payload.get('next')) if query.report == 'raw' else method.bounded and len(rows) == limit)
    if method.dated and not method.bounded:
        partial = partial or len(rows) < limit
    return LinkResult(items, len(rows), partial, {key: name for key, name in METRIC_NAMES.items() if any(key in item for item in items)})


def max_records(query):
    method = METHODS[query.report]
    if method.bounded:
        return query.limit
    if method.dated:
        return (date.fromisoformat(query.end) - date.fromisoformat(query.start)).days + 1
    return 1


def retry_delay(response, attempt):
    seconds = 0
    header = response.headers.get('Retry-After') if response is not None else None
    if header:
        try:
            seconds = int(header) if header.isascii() and header.isdecimal() else parsedate_to_datetime(header).timestamp() - time.time()
        except (ValueError, TypeError, OverflowError):
            pass
    return max(seconds, 2**attempt) + random.uniform(0, .3)


class SERankingProvider:
    name = 'se_ranking'

    def __init__(self, key, timeout=8, retries=1, base_url='https://api.seranking.com', transport=None):
        # A configured secret may only reach the documented HTTPS origin.
        if base_url.rstrip('/') != 'https://api.seranking.com' or not key:
            raise ValueError('invalid SE Ranking configuration')
        self.base_url, self.key, self.timeout, self.retries = base_url.rstrip('/'), key, timeout, retries
        self.transport = transport

    def get_capabilities(self):
        return {key: method.modes for key, method in METHODS.items()}

    def estimate(self, query):
        method = METHODS[query.report]
        return (method.fixed + method.per_record * max_records(query)) * (self.retries + 1)

    def fetch(self, query, before_attempt, credit_cap):
        method = METHODS[query.report]
        one = method.fixed + method.per_record * max_records(query)
        if self.estimate(query) > credit_cap:
            raise ProviderError('budget')
        path = method.path if method.path.startswith('/') else '/v1/backlinks/' + method.path
        params = {'output': 'json', 'target': query.target, 'mode': query.mode}
        if query.report in ('domain_authority', 'domain_authority_history', 'page_authority_history'):
            params.pop('mode')
        if query.report == 'history' and query.mode != 'url':
            params['target'] = 'https://' + query.target + '/'
        if method.bounded:
            params['limit'] = query.limit
        if method.dated:
            params.update(date_from=query.start, date_to=query.end)
        if query.report == 'balance':
            params = {}
        spent = 0
        with httpx.Client(base_url=self.base_url, headers={'Authorization': f'Token {self.key}', 'Accept-Encoding': 'identity'}, timeout=self.timeout,
                          follow_redirects=False, trust_env=False, transport=self.transport) as client:
            for attempt in range(self.retries + 1):
                try:
                    before_attempt()
                except ProviderError as exc:
                    raise ProviderError(exc.code, spent) from None
                response = None
                failure = 'network'
                try:
                    with client.stream('GET', path, params=params) as response:
                        status = response.status_code
                        if 200 <= status < 300:
                            if response.headers.get('Content-Encoding', 'identity').lower() != 'identity':
                                raise ProviderError('invalid_response', spent + one)
                            data = bytearray()
                            deadline = time.monotonic() + self.timeout
                            for chunk in response.iter_bytes():
                                data.extend(chunk)
                                if len(data) > 8 << 20 or time.monotonic() > deadline:
                                    raise ProviderError('invalid_response', spent + one)
                            try:
                                result = se_result(query, json.loads(data))
                            except (ValueError, TypeError, AttributeError, KeyError, RecursionError, OverflowError):
                                raise ProviderError('invalid_response', spent + one) from None
                            return result, spent + method.fixed + method.per_record * result.received
                        if status == 429 or 500 <= status < 600:
                            failure = 'rate_limit' if status == 429 else 'upstream'
                        else:
                            code = {401: 'authorization', 403: 'access_denied', 402: 'no_credits'}.get(status, 'request_rejected')
                            if status == 400:
                                try:
                                    chunk = next(response.iter_bytes(chunk_size=4096), b'').lower()
                                except httpx.RequestError:
                                    chunk = b''
                                if b'insufficient funds' in chunk:
                                    code = 'no_credits'
                                elif b'no token' in chunk:
                                    code = 'authorization'
                            raise ProviderError(code, spent)
                except httpx.RequestError:
                    # A timeout may have followed a successful upstream request.
                    spent += one
                delay = retry_delay(response, attempt)
                if attempt == self.retries or delay > 20:
                    raise ProviderError(failure, spent)
                time.sleep(delay)
        raise AssertionError('unreachable')


class MockBacklinkProvider:
    """Injected fixtures only; never selected by the deployable registry."""
    name = 'mock'

    def __init__(self, fixtures):
        self.fixtures = fixtures

    def get_capabilities(self):
        return {report: ('domain', 'host', 'url') for report in REPORTS}

    def estimate(self, query):
        return 0

    def fetch(self, query, before_attempt, credit_cap):
        before_attempt()
        return self.fixtures[query], 0


class BacklinkProviderRegistry:
    providers = {'se_ranking': lambda: SERankingProvider(
        os.getenv('SE_RANKING_API_KEY', ''), setting('SE_RANKING_REQUEST_TIMEOUT', 8, 1, 20),
        setting('SE_RANKING_MAX_RETRIES', 1, 0, 2), os.getenv('SE_RANKING_API_BASE_URL', 'https://api.seranking.com'))}


def provider_factory(name):
    factory = BacklinkProviderRegistry.providers.get(name)
    if factory is None:
        raise ProviderError('provider_disabled')
    try:
        return factory()
    except ValueError:
        raise ProviderError('provider_config') from None
