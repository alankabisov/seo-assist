"""Opt-in keyword demand research through the official Yandex Cloud API."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from uuid import UUID, uuid4

import httpx
from fastapi import HTTPException
from pydantic import AfterValidator, AwareDatetime, BaseModel, Field, FiniteFloat, StrictBool, ValidationError, field_validator, model_validator

from search_regions import region_names

ENDPOINT = 'https://searchapi.api.cloud.yandex.net/v2/wordstat'
BATCH_LIMIT = 10


def clean_phrase(value):
    value = value.strip()
    if not value or not value.isprintable():
        raise ValueError('Expected a nonempty single-line phrase')
    return value


Phrase = Annotated[str, Field(min_length=1, max_length=400), AfterValidator(clean_phrase)]


class Query(BaseModel):
    device: Literal['all', 'desktop', 'phone', 'tablet'] = 'all'
    region: str = Field(default='', pattern=r'^[0-9]{0,10}$')
    approved: StrictBool = False
    token: UUID

    @field_validator('region')
    @classmethod
    def check_region(cls, value):
        if value and not int(value):
            raise ValueError('Region code must be positive')
        return value


class Research(Query):
    phrase: Phrase
    report: Literal['phrases', 'dynamics', 'regions']

    @model_validator(mode='after')
    def check_report_region(self):
        if self.region and self.report == 'regions':
            raise ValueError('Region is invalid for this report')
        return self


class Batch(Query):
    phrases: list[Phrase] = Field(min_length=1, max_length=BATCH_LIMIT)
    max_requests: int = Field(default=0, ge=0, le=BATCH_LIMIT, strict=True)

    @field_validator('phrases')
    @classmethod
    def unique_phrases(cls, values):
        return list(dict.fromkeys(values))


class Term(BaseModel):
    phrase: str = Field(min_length=1, max_length=400)
    count: int = Field(default=0, ge=0)


class Top(BaseModel):
    totalCount: int = Field(default=0, ge=0)
    results: list[Term] = Field(default_factory=list, max_length=50)
    associations: list[Term] = Field(default_factory=list, max_length=20)


class Point(BaseModel):
    date: AwareDatetime
    count: int = Field(default=0, ge=0)
    share: FiniteFloat = Field(default=0, ge=0)


class Distribution(BaseModel):
    region: str = Field(pattern=r'^[0-9]{1,10}$')
    count: int = Field(default=0, ge=0)
    share: FiniteFloat = Field(default=0, ge=0)
    affinityIndex: FiniteFloat = Field(default=0, ge=0)


def daily_cap():
    try:
        return max(0, int(os.getenv('YANDEX_WORDSTAT_MAX_DAILY_REQUESTS', '0')))
    except ValueError:
        return 0


def unavailable():
    if os.getenv('PAID_API_ENABLED', '').lower() != 'true' or not daily_cap():
        return 'Платные вызовы Wordstat отключены или лимит равен нулю.'
    if not (os.getenv('YANDEX_CLOUD_FOLDER_ID', '').strip() and os.getenv('YANDEX_WORDSTAT_API_KEY', '').strip()):
        return 'Не настроен каталог Yandex Cloud или ключ Wordstat.'
    return None


def reserve(con, token, count):
    con.execute('SELECT pg_advisory_xact_lock(45014)')
    con.execute("DELETE FROM wordstat_requests WHERE reserved_at <= now() - interval '24 hours'")
    if con.execute('SELECT 1 FROM wordstat_requests WHERE token=%s', (token,)).fetchone():
        raise HTTPException(409, 'Этот запрос Wordstat уже подтверждён. Для нового запроса подтвердите расход ещё раз.')
    used = con.execute('SELECT count(*) AS n FROM wordstat_requests').fetchone()['n']
    remaining = max(daily_cap() - used, 0)
    if count > remaining:
        raise HTTPException(429, f'Требуется вызовов Wordstat: {count}. Остаток лимита: {remaining}.')
    # Retain the confirmation token for deduplication and one ledger row per provider call.
    tokens = [token, *(uuid4() for _ in range(count - 1))]
    con.execute('INSERT INTO wordstat_requests (token) SELECT unnest(%s::uuid[])', (tokens,))


def request(method, body):
    headers = {'Authorization': 'Api-Key ' + os.environ['YANDEX_WORDSTAT_API_KEY'].strip()}
    try:
        with httpx.stream('POST', f'{ENDPOINT}/{method}', json=body, headers=headers,
                          timeout=httpx.Timeout(10, connect=4), trust_env=False) as response:
            if response.status_code != 200:
                if response.status_code in (401, 403):
                    message = 'Wordstat отклонил доступ. Проверьте ключ, роль и каталог Yandex Cloud.'
                elif response.status_code == 429:
                    message = 'Wordstat исчерпал квоту Yandex Cloud. Повторите позже.'
                elif response.status_code == 400:
                    message = 'Wordstat не принял параметры. Проверьте фразу и код региона.'
                else:
                    message = f'Wordstat вернул HTTP {response.status_code}.'
                raise HTTPException(502, message)
            raw = bytearray()
            for chunk in response.iter_bytes(chunk_size=65536):
                raw.extend(chunk)
                if len(raw) > 2_000_000:
                    raise HTTPException(502, 'Ответ Wordstat превышает допустимый размер.')
    except httpx.TimeoutException:
        raise HTTPException(504, 'Wordstat не ответил вовремя.') from None
    except (httpx.HTTPError, UnicodeError):
        raise HTTPException(502, 'Не удалось связаться с Wordstat.') from None
    try:
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise ValueError
        return value
    except (ValueError, RecursionError):
        raise HTTPException(502, 'Некорректный JSON Wordstat.') from None


def parameters(phrase, device, region):
    body = {'folderId': os.environ['YANDEX_CLOUD_FOLDER_ID'].strip(), 'phrase': phrase,
            'devices': [f'DEVICE_{device.upper()}']}
    if region:
        body['regions'] = [str(int(region))]
    return body


def top_requests(body, count):
    raw = request('topRequests', {**body, 'numPhrases': str(count)})
    if raw and not any(key in raw for key in ('totalCount', 'results', 'associations')):
        raise ValueError('Missing top requests fields')
    return Top.model_validate(raw)


def frequency(phrase, device, region):
    if reason := unavailable():
        raise HTTPException(409, reason)
    try:
        return top_requests(parameters(phrase, device, region), 1).totalCount
    except (ValueError, OverflowError):
        raise HTTPException(502, 'Ответ Wordstat не соответствует формату отчёта.') from None


def collect(data):
    now = datetime.now(timezone.utc)
    body = parameters(data.phrase, data.device, data.region)
    context = {'report': data.report, 'phrase': data.phrase}
    try:
        if data.report == 'phrases':
            top = top_requests(body, 50)
            result = {'total_count': top.totalCount, 'top': top.results, 'similar': top.associations}
        elif data.report == 'dynamics':
            start = now.date().replace(year=now.year - 1, day=1)
            end = now.date().replace(day=1) - timedelta(days=1)
            raw = request('dynamics', {**body, 'period': 'PERIOD_MONTHLY', 'fromDate': f'{start}T00:00:00Z',
                                       'toDate': f'{end}T00:00:00Z'})
            points = {}
            for row in rows(raw):
                point = Point.model_validate(row)
                date = point.date.astimezone(timezone.utc).date()
                if date.day != 1 or not start <= date <= end or date in points:
                    raise ValueError
                points[date] = {'date': date.isoformat(), 'count': point.count, 'share': point.share}
            result = {'points': [points[date] for date in sorted(points)]}
        else:
            raw = request('regions', {**body, 'region': 'REGION_ALL'})
            names = region_names('yandex')
            regions = [Distribution.model_validate(row) for row in rows(raw)]
            result = {'regions': [{'id': row.region, 'name': names.get(row.region), 'count': row.count,
                                   'share': row.share, 'affinity': row.affinityIndex}
                                  for row in sorted(regions, key=lambda row: -row.count)]}
    except (ValidationError, ValueError, OverflowError):
        raise HTTPException(502, 'Ответ Wordstat не соответствует формату отчёта.') from None
    return {**context, **result, 'collected_at': datetime.now(timezone.utc).isoformat()}


def collect_batch(data):
    def collect_phrase(phrase):
        try:
            return collect(Research(phrase=phrase, report='phrases', region=data.region, device=data.device, token=data.token))
        except HTTPException as exc:
            return {'phrase': phrase, 'error': exc.detail}

    with ThreadPoolExecutor(max_workers=5) as pool:
        return {'rows': list(pool.map(collect_phrase, data.phrases))}


def rows(raw):
    results = raw.get('results', [] if not raw else None)
    if not isinstance(results, list):
        raise ValueError
    return results
