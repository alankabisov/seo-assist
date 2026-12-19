import base64
import json
import os
from urllib.parse import urlsplit
from xml.etree.ElementTree import ParseError

import httpx
from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import fromstring

from analysis import fixture, hostname

SOURCE = 'public_search_api_yandex'
ENDPOINT = 'https://searchapi.api.cloud.yandex.net/v2/web/search'
DEPTH = 100
LEGACY_DEPTH = 10
MOBILE_UA = 'Mozilla/5.0 (iPhone; CPU iPhone OS 13_2_3 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/13.0.3 Mobile/15E148 Safari/604.1'


def limit():
    try:
        return max(0, int(os.getenv('YANDEX_SEARCH_MAX_DAILY_REQUESTS', '0')))
    except ValueError:
        return 0


def live_unavailable(engine):
    if engine != 'yandex':
        return 'Публичные позиции конкурентов Google недоступны: поддерживаемого официального источника нет.'
    if not (os.getenv('YANDEX_CLOUD_FOLDER_ID', '').strip() and os.getenv('YANDEX_SEARCH_API_KEY', '').strip()):
        return 'Не настроены каталог или ключ Yandex Search API.'
    if os.getenv('PAID_API_ENABLED', '').lower() != 'true' or not limit():
        return 'Платные вызовы отключены или лимит равен нулю.'
    return None


def parse(xml, depth=DEPTH):
    try:
        root = fromstring(xml, forbid_dtd=True)
    except (ParseError, DefusedXmlException, LookupError, ValueError):
        raise ValueError('Некорректный XML Yandex Search API') from None
    response = root.find('response') if root.tag == 'yandexsearch' else None
    if response is None:
        raise ValueError('В ответе Yandex Search API нет блока response')
    grouping = response.find('results/grouping')
    groups = grouping.findall('group') if grouping is not None else []
    if (error := response.find('error')) is not None:
        if error.get('code') == '15' and not groups:
            return []
        raise ValueError('Yandex Search API не вернул выдачу. Проверьте квоту и настройки каталога')
    page = response.findtext('results/grouping/page')
    if (grouping is not None and grouping.get('mode', 'flat') != 'flat') or page not in (None, '0') or len(groups) > depth:
        raise ValueError('Выдача не соответствует запрошенной странице или группировке')
    rows = []
    for rank, group in enumerate(groups, 1):
        docs = group.findall('doc')
        if len(docs) != 1:
            raise ValueError('Ожидался один документ в группе Yandex Search API')
        doc = docs[0]
        url = (doc.findtext('url') or '').strip()
        try:
            if len(url) > 4096 or urlsplit(url).scheme not in ('http', 'https'):
                raise ValueError
            host = hostname(url)
        except ValueError:
            raise ValueError('В выдаче отсутствует корректный URL') from None
        title = doc.find('title')
        rows.append({'rank': rank, 'group_rank': rank, 'host': host, 'url': url,
                     'title': ''.join(title.itertext())[:500] if title is not None else '',
                     'snippet': ' '.join(''.join(p.itertext()) for p in doc.findall('passages/passage'))[:1000]})
    if not rows and (response.findtext('found[@priority="all"]') or '').strip() != '0':
        raise ValueError('Ответ не подтвердил пустую выдачу')
    return rows


def collect(project, keyword, mode, depth=DEPTH):
    if mode == 'demo':
        return fixture(keyword)
    if reason := live_unavailable(project['engine']):
        raise ValueError(reason)
    if len(keyword) > 400:
        raise ValueError('Запрос превышает лимит Yandex Search API')
    body = {
        'query': {'searchType': 'SEARCH_TYPE_RU', 'queryText': keyword, 'page': '0',
                  'fixTypoMode': 'FIX_TYPO_MODE_OFF', 'familyMode': 'FAMILY_MODE_MODERATE'},
        'groupSpec': {'groupMode': 'GROUP_MODE_FLAT', 'groupsOnPage': str(depth), 'docsInGroup': '1'},
        'folderId': os.environ['YANDEX_CLOUD_FOLDER_ID'].strip(), 'responseFormat': 'FORMAT_XML',
    }
    if project['region']:
        body['region'] = project['region']
    if project['device'] == 'mobile':
        body['userAgent'] = MOBILE_UA
    headers = {'Authorization': 'Api-Key ' + os.environ['YANDEX_SEARCH_API_KEY'].strip()}
    try:
        with httpx.stream('POST', ENDPOINT, json=body, headers=headers, timeout=12, trust_env=False) as response:
            if response.status_code != 200:
                raise ValueError(f'Yandex Search API вернул HTTP {response.status_code}')
            chunks = bytearray()
            for chunk in response.iter_bytes(chunk_size=65536):
                chunks.extend(chunk)
                if len(chunks) > 2_000_000:
                    raise ValueError('Ответ Yandex Search API превышает допустимый размер')
    except (httpx.HTTPError, UnicodeError):
        raise ValueError('Не удалось получить ответ Yandex Search API') from None
    try:
        xml = base64.b64decode(json.loads(chunks)['rawData'], validate=True)
    except (KeyError, TypeError, ValueError, RecursionError):
        raise ValueError('Некорректный JSON/Base64 Yandex Search API') from None
    return parse(xml, depth)
