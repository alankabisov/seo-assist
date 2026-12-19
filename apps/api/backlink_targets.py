"""Canonical DNS names and analysis targets shared by link sources."""
import ipaddress
import re
from urllib.parse import urlsplit, urlunsplit

import httpx
import idna
import tldextract

EXTRACT = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None, include_psl_private_domains=True)


def host_name(value):
    name = idna.encode(value.strip().rstrip('.'), uts46=True, std3_rules=True).decode().lower().rstrip('.')
    if '.' not in name or name.rsplit('.', 1)[1].isdigit():
        raise ValueError('invalid DNS name')
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return name
    raise ValueError('IP address is not a domain')


def domain_parts(host):
    parsed = EXTRACT(host)
    if parsed.suffix and parsed.domain:
        return parsed.top_domain_under_public_suffix, parsed.suffix.split('.')[-1]
    return host, host.rsplit('.', 1)[-1]


def page_url(value):
    if not isinstance(value, str) or len(value) > 2048 or re.search(r'[\x00-\x20\x7f\\]', value):
        raise ValueError('invalid URL characters')
    parts = urlsplit(value)
    if parts.scheme not in ('https', 'http') or parts.username is not None or not parts.hostname or parts.port not in (None, 443 if parts.scheme == 'https' else 80):
        raise ValueError('only HTTP(S) URLs on standard ports are supported')
    host = host_name(parts.hostname)
    url = urlunsplit((parts.scheme, host, parts.path or '/', parts.query, ''))
    return str(httpx.URL(url)), host


def query_name(value, kind):
    value = value.strip()
    if kind == 'url':
        return page_url(value)[0]
    host = page_url(value)[1] if '://' in value else host_name(value)
    return domain_parts(host)[0] if kind == 'domain' else host
