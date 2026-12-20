"""Verified-site search performance; not a public SERP position check."""
import json
import math
import os
from datetime import datetime, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx

SOURCE = 'google_search_console'
ENDPOINT = 'https://www.googleapis.com/webmasters/v3/sites'


def property_name():
    return os.getenv('GSC_PROPERTY', '').strip()


def configured():
    return bool(os.getenv('GSC_ACCESS_TOKEN', '').strip() and property_name())


def unavailable(domain):
    if not configured():
        return 'Не настроены ключ доступа или ресурс Google Search Console.'
    if property_name() not in (f'sc-domain:{domain}', f'https://{domain}/', f'http://{domain}/'):
        return 'Ресурс Google Search Console не соответствует домену профиля.'
    return None


def period():
    end = datetime.now(ZoneInfo('America/Los_Angeles')).date() - timedelta(days=3)
    return {'startDate': (end - timedelta(days=27)).isoformat(), 'endDate': end.isoformat()}


def position(project, keyword, dates, expected_property):
    if reason := unavailable(project['domain']):
        raise ValueError(reason)
    if property_name() != expected_property:
        raise ValueError('Ресурс Search Console изменился. Запустите новый расчёт.')
    prop = quote(expected_property, safe='')
    filters = [{'dimension': 'query', 'operator': 'equals', 'expression': keyword}]
    if project['region']:
        filters.append({'dimension': 'country', 'operator': 'equals', 'expression': project['region']})
    if project['device'] != 'all':
        filters.append({'dimension': 'device', 'operator': 'equals', 'expression': project['device'].upper()})
    body = {**dates, 'type': 'web', 'dataState': 'final', 'rowLimit': 1,
            'dimensionFilterGroups': [{'filters': filters}]}
    try:
        with httpx.stream('POST', f'{ENDPOINT}/{prop}/searchAnalytics/query', json=body,
                          headers={'Authorization': 'Bearer ' + os.environ['GSC_ACCESS_TOKEN'].strip()},
                          timeout=10, trust_env=False) as response:
            if response.status_code in (401, 403):
                raise ValueError('Google Search Console отклонил доступ. Проверьте токен и права на ресурс.')
            if response.status_code != 200:
                raise ValueError(f'Google Search Console вернул HTTP {response.status_code}.')
            raw = bytearray()
            for chunk in response.iter_bytes(chunk_size=16384):
                raw.extend(chunk)
                if len(raw) > 64_000:
                    raise ValueError('Ответ Google Search Console превышает допустимый размер.')
    except httpx.HTTPError:
        raise ValueError('Не удалось связаться с Google Search Console.') from None
    try:
        rows = json.loads(raw).get('rows', [])
        if not isinstance(rows, list) or len(rows) > 1:
            raise ValueError
        if not rows:
            return None
        value = rows[0]['position']
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError
        impressions = rows[0].get('impressions')
        if value == 0 and type(impressions) in (int, float) and impressions == 0:
            return None
        if value < 1:
            raise ValueError
        return value
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
        raise ValueError('Некорректный ответ Google Search Console.') from None
