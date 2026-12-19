"""Optional read-only evidence from fixed SEO provider endpoints."""
import json
import os
import re
from contextlib import nullcontext
from datetime import date, datetime, timedelta, timezone
from time import monotonic
from urllib.parse import urlsplit

import httpx

from backlink_targets import host_name, page_url
from performance_observations import number, summarize_lhr

PSI_URL = 'https://pagespeedonline.googleapis.com/pagespeedonline/v5/runPagespeed'
CRUX_URL = 'https://chromeuxreport.googleapis.com/v1/records:queryRecord'
GSC_URL = 'https://searchconsole.googleapis.com/v1/urlInspection/index:inspect'
YANDEX_HOST_URL = 'https://api.webmaster.yandex.net/v4/user/{user_id}/hosts/{host_id}'
AHREFS_DR_URL = 'https://api.ahrefs.com/v3/site-explorer/domain-rating'
YANDEX_CREDENTIALS = ('YANDEX_WEBMASTER_ACCESS_TOKEN', 'YANDEX_WEBMASTER_USER_ID', 'YANDEX_WEBMASTER_HOST_ID')
HOST_SOURCES = {'yandex_webmaster', 'yandex_visibility', 'ahrefs_dr'}

ENV = {
    'psi': ('PSI_API_KEY',),
    'crux': ('CRUX_API_KEY',),
    'gsc': ('GSC_ACCESS_TOKEN', 'GSC_PROPERTY'),
    'yandex_webmaster': YANDEX_CREDENTIALS,
    'yandex_visibility': YANDEX_CREDENTIALS,
    'ahrefs_dr': ('AHREFS_API_KEY',),
}
SOURCES = tuple(ENV)
FORM_FACTORS = {'mobile': 'PHONE', 'desktop': 'DESKTOP', 'tablet': 'TABLET'}
CRUX_METRICS = {'largest_contentful_paint': 'lcp_ms', 'interaction_to_next_paint': 'inp_ms', 'cumulative_layout_shift': 'cls'}
PARSE_ERRORS = (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError, httpx.InvalidURL)


class _Unavailable(Exception):
    pass


def _dns_name(value):
    host = host_name(value)
    if (host.endswith(('.localhost', '.local', '.localdomain', '.internal', '.lan', '.home.arpa'))
            or re.fullmatch(r'0x[0-9a-f]*', host.rsplit('.', 1)[-1])):
        raise ValueError('not a public website name')
    return host


def _config(source):
    if source not in SOURCES or (source == 'ahrefs_dr' and os.getenv('PAID_API_ENABLED') != 'true'):
        return ()
    values = tuple(os.getenv(name, '').strip() for name in ENV[source])
    if any(not re.fullmatch(r'[!-~]{1,4096}', value) for value in values):
        return ()
    try:
        if source == 'gsc':
            token, prop = values
            if prop.startswith('sc-domain:'):
                values = token, 'sc-domain:' + _dns_name(prop.removeprefix('sc-domain:'))
            else:
                url, host = page_url(prop)
                if url != f'https://{host}/' or urlsplit(prop).path not in ('', '/') or '?' in prop or '#' in prop:
                    return ()
                values = token, f'https://{_dns_name(host)}/'
        if source in {'yandex_webmaster', 'yandex_visibility'}:
            _, user_id, host_id = values
            if not re.fullmatch(r'[1-9][0-9]{0,18}', user_id) or int(user_id) > 2**63 - 1:
                return ()
            scheme, host, port = host_id.split(':')
            if (scheme, port) not in (('http', '80'), ('https', '443')) or host != _dns_name(host):
                return ()
    except PARSE_ERRORS:
        return ()
    return values


def configured(source):
    """Report whether this provider has usable local configuration (no network)."""
    return bool(_config(source))


def _request(client, method, endpoint, headers, *, timeout=8, limit=256 * 1024, allow_missing=False, **kwargs):
    # Prepare explicitly: injected client defaults must not add auth, cookies, or parameters.
    deadline = monotonic() + timeout
    request = httpx.Request(method, endpoint, headers={'Accept': 'application/json', 'Accept-Encoding': 'identity', **headers},
                            extensions={'timeout': httpx.Timeout(timeout, connect=3, pool=2, write=3).as_dict()}, **kwargs)
    response = client.send(request, stream=True, auth=None, follow_redirects=False)
    try:
        if response.status_code != 200 and not (allow_missing and response.status_code == 404):
            raise _Unavailable('provider_unavailable')
        if response.headers.get('content-encoding', 'identity').lower() != 'identity':
            raise _Unavailable('unsupported_encoding')
        if int(response.headers.get('content-length', '0')) > limit:
            raise _Unavailable('payload_too_large')
        body = bytearray()
        chunks = (response.content,) if response.is_stream_consumed else response.iter_raw()
        for chunk in chunks:
            if monotonic() > deadline:
                raise _Unavailable('timeout')
            if len(body) + len(chunk) > limit:
                raise _Unavailable('payload_too_large')
            body.extend(chunk)
        if monotonic() > deadline:
            raise _Unavailable('timeout')
        data = json.loads(body)
        if not isinstance(data, dict):
            raise ValueError('expected JSON object')
        if response.status_code == 404:
            error = data.get('error', {})
            if error.get('code') == 404 and error.get('status') == 'NOT_FOUND':
                return None
            raise _Unavailable('provider_unavailable')
        return data
    finally:
        response.close()


def _timestamp(value):
    if isinstance(value, str) and len(value) <= 40:
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
            if parsed.tzinfo is not None:
                return parsed.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            pass
    return None


def _psi(client, config, url, device):
    data = _request(client, 'GET', PSI_URL, {'X-Goog-Api-Key': config[0]}, timeout=45, limit=4 * 1024 * 1024,
                    params={'url': url, 'strategy': device, 'category': 'performance', 'fields': 'lighthouseResult'})
    lhr = data['lighthouseResult']
    if page_url(lhr['requestedUrl'])[0] != url:
        raise _Unavailable('response_scope_mismatch')
    lab = summarize_lhr(lhr, device=device, source='psi')
    if lab['runtime_error']:
        raise _Unavailable('lab_runtime_error')
    observed = _timestamp(lab['observed_at'])
    final_url = lhr.get('finalDisplayedUrl') or lhr.get('finalUrl')
    evidence = {key: lab[key] for key in ('device', 'lighthouse_version', 'throttling_method', 'scores', 'metrics')}
    return ({'kind': 'lab', 'url': url, 'final_url': page_url(final_url)[0].split('?', 1)[0] if final_url else None, **evidence}
            if lab['metrics'] else None), observed, timedelta(days=1)


def _crux(client, config, url, device):
    form_factor = FORM_FACTORS[device]
    data = _request(client, 'POST', CRUX_URL, {'X-Goog-Api-Key': config[0]}, allow_missing=True,
                    json={'url': url, 'formFactor': form_factor, 'metrics': list(CRUX_METRICS)})
    if data is None:
        return None, None, None
    record = data['record']
    key = record['key']
    if 'origin' in key or key.get('formFactor') != form_factor or page_url(key['url'])[0] != url:
        raise _Unavailable('response_scope_mismatch')
    p75 = {}
    metrics = record.get('metrics', {})
    for metric, name in CRUX_METRICS.items():
        value = metrics.get(metric, {}).get('percentiles', {}).get('p75')
        if name == 'cls' and isinstance(value, str) and re.fullmatch(r'[0-9]{1,12}(?:\.[0-9]{1,12})?', value):
            value = float(value)
        value = number(value)
        if value is not None:
            p75[name] = value
    if not p75:
        return None, None, None
    period = record['collectionPeriod']
    first, last = (date(**period[bound]) for bound in ('firstDate', 'lastDate'))
    if first > last:
        raise ValueError('reversed collection period')
    return {'kind': 'field', 'scope': 'url', 'url': url, 'form_factor': form_factor, 'p75': p75,
            'collection_period': {'first_date': first.isoformat(), 'last_date': last.isoformat()}}, last, timedelta(days=7)


def _gsc(client, config, url, host):
    token, prop = config
    if prop != f'sc-domain:{host}' and not (prop == f'https://{host}/' and url.startswith(prop)):
        raise _Unavailable('property_scope_mismatch')
    data = _request(client, 'POST', GSC_URL, {'Authorization': f'Bearer {token}'},
                    json={'inspectionUrl': url, 'siteUrl': prop})
    index = data['inspectionResult'].get('indexStatusResult', {})
    fields = {'verdict': 'verdict', 'coverageState': 'coverage_state', 'robotsTxtState': 'robots_txt_state',
              'indexingState': 'indexing_state', 'pageFetchState': 'page_fetch_state', 'crawledAs': 'crawled_as'}
    evidence = {name: index[key][:200] for key, name in fields.items() if isinstance(index.get(key), str) and index[key]}
    observed = _timestamp(index.get('lastCrawlTime'))
    if observed:
        evidence['last_crawl_at'] = observed.isoformat()
    return ({'kind': 'url_inspection', 'url': url, 'property': prop, **evidence} if evidence else None), observed, timedelta(days=30)


def _verified_yandex_host(client, config, url, host):
    token, user_id, host_id = config
    scheme, configured_host, _ = host_id.split(':')
    if configured_host != host or not url.startswith(scheme + '://'):
        raise _Unavailable('property_scope_mismatch')
    endpoint = YANDEX_HOST_URL.format(user_id=user_id, host_id=host_id)
    headers = {'Authorization': f'OAuth {token}'}
    detail = _request(client, 'GET', endpoint, headers)
    origin = f'{scheme}://{host}/'
    if detail['host_id'] != host_id or page_url(detail['ascii_host_url'])[0] != origin:
        raise _Unavailable('property_scope_mismatch')
    if detail['verified'] is not True:
        raise _Unavailable('property_not_verified')
    return endpoint, headers, origin, detail


def _yandex(client, config, url, host):
    endpoint, headers, origin, _ = _verified_yandex_host(client, config, url, host)
    data = _request(client, 'GET', endpoint + '/diagnostics', headers)
    problems = {}
    for code, row in data['problems'].items():
        if not re.fullmatch(r'[A-Z][A-Z0-9_]{0,79}', code):
            raise ValueError('invalid diagnostic identifier')
        severity, state = row['severity'], row['state']
        updated = _timestamp(row.get('last_state_update'))
        if severity not in ('FATAL', 'CRITICAL', 'POSSIBLE_PROBLEM', 'RECOMMENDATION') or state not in ('PRESENT', 'ABSENT', 'UNDEFINED'):
            raise ValueError('unknown diagnostic status')
        problems[code] = {'severity': severity, 'state': state, 'last_state_update': updated.isoformat() if updated else None}
    # Issue changes are dated, but the diagnostics snapshot itself is not.
    return {'kind': 'host_diagnostics', 'origin': origin, 'problems': problems}, None, None


def _yandex_visibility(client, config, url, host):
    endpoint, headers, origin, detail = _verified_yandex_host(client, config, url, host)
    evidence = {'kind': 'host_visibility', 'origin': origin}
    status = detail.get('host_data_status')
    if status in ('NOT_INDEXED', 'NOT_LOADED', 'OK'):
        evidence['host_data_status'] = status
    if status not in ('NOT_INDEXED', 'NOT_LOADED'):
        data = _request(client, 'GET', endpoint + '/summary', headers)
        for key, limit in (('sqi', 2**31), ('searchable_pages_count', 2**63), ('excluded_pages_count', 2**63)):
            value = data.get(key)
            if value is not None:
                if type(value) is not int or not 0 <= value < limit:
                    raise ValueError('invalid Yandex host statistic')
                evidence[key] = value
    # Summary has no provider timestamp; the app records receipt time only.
    return (evidence if len(evidence) > 2 else None), None, None


def _ahrefs_dr(client, config, host):
    as_of = datetime.now(timezone.utc).date()
    data = _request(client, 'GET', AHREFS_DR_URL, {'Authorization': f'Bearer {config[0]}'},
                    params={'target': host, 'date': as_of.isoformat(), 'output': 'json'})
    row = data.get('domain_rating')
    if row is None:
        return None, None, None
    raw = row.get('domain_rating')
    value = number(raw)
    if raw is None:
        return None, None, None
    if value is None or value > 100:
        raise ValueError('invalid Ahrefs Domain Rating')
    return {'kind': 'domain_rating', 'domain': host, 'domain_rating': value, 'as_of': as_of.isoformat()}, as_of, timedelta(days=1)


def collect(source, url, device, client=None, *, project_host=None):
    """Collect one source for a trusted public project URL, optionally checking its host independently.

    Queries are rejected rather than sending potentially sensitive parameters or measuring a different URL.
    Staleness is independent of status, based on provider dates; None means freshness is unknown.
    """
    result = {'source': source if source in SOURCES else None, 'status': 'not_configured', 'evidence': None,
              'checked_at': datetime.now(timezone.utc).isoformat(), 'observed_at': None, 'stale': None}
    config = _config(source)
    if not config:
        return result
    try:
        url, host = page_url(url)
        _dns_name(host)
        if '?' in url or (project_host is not None and _dns_name(project_host) != host):
            raise ValueError('invalid target scope')
    except PARSE_ERRORS:
        return result | {'status': 'error', 'reason': 'invalid_target'}
    if ((source == 'psi' and device not in ('mobile', 'desktop'))
            or (source == 'crux' and (not isinstance(device, str) or device not in FORM_FACTORS))):
        return result | {'status': 'error', 'reason': 'unsupported_device'}
    try:
        with nullcontext(client) if client is not None else httpx.Client(trust_env=False) as http:
            if source == 'psi':
                evidence, observed, max_age = _psi(http, config, url, device)
            elif source == 'crux':
                evidence, observed, max_age = _crux(http, config, url, device)
            elif source == 'gsc':
                evidence, observed, max_age = _gsc(http, config, url, host)
            elif source == 'yandex_webmaster':
                evidence, observed, max_age = _yandex(http, config, url, host)
            elif source == 'yandex_visibility':
                evidence, observed, max_age = _yandex_visibility(http, config, url, host)
            else:
                evidence, observed, max_age = _ahrefs_dr(http, config, host)
    except _Unavailable as exc:
        return result | {'status': 'error', 'reason': exc.args[0]}
    except httpx.TimeoutException:
        return result | {'status': 'error', 'reason': 'timeout'}
    except httpx.HTTPError:
        return result | {'status': 'error', 'reason': 'provider_unavailable'}
    except PARSE_ERRORS:
        return result | {'status': 'error', 'reason': 'invalid_response'}
    now = datetime.now(timezone.utc)
    if observed is not None:
        reference = now if isinstance(observed, datetime) else now.date()
        result.update(observed_at=observed.isoformat(), stale=reference - observed > max_age if observed <= reference else None)
    return result | {'status': 'done' if evidence is not None else 'not_measured', 'evidence': evidence}
