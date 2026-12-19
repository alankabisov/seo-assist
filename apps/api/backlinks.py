"""Project link reports, explicit refresh, CSV and independent live evidence."""
import csv
import hashlib
import io
import json
import os
from collections import Counter
from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from psycopg.types.json import Jsonb

from analysis import csv_cell
from backlink_analytics import STAGES, anchor_class, audit, gap
from backlink_providers import REPORTS, Mode, ProviderError, setting
from backlink_service import BacklinkRepository, BacklinkService, current_provider, db, domain_profiles, make_query, provider_name
from backlink_targets import domain_parts, page_url, query_name

router = APIRouter(prefix='/api/v1', tags=['backlinks'])
ROOT = '/projects/{identifier}/links'
Report = Literal[*REPORTS]
Target = Annotated[str, Field(max_length=2048)]
ERRORS = {
    'provider_disabled': 'Источник выключен. Проверьте настройки ссылочного API, бюджет и срок хранения.',
    'provider_config': 'Проверьте серверный ключ и базовый адрес провайдера.',
    'unsupported': 'Провайдер не поддерживает этот отчёт для выбранного режима.',
    'busy': 'Лимит очереди или этот сбор уже выполняется. Повторите позже.',
    'budget': 'Недостаточно кредитов в локальном месячном бюджете.',
    'approval': 'Подтвердите актуальную верхнюю границу кредитов.',
    'token_conflict': 'Этот ключ подтверждения уже использован для другого запроса.',
    'authorization': 'SE Ranking отклонил ключ API.', 'access_denied': 'SE Ranking запретил доступ. Проверьте ключ, подписку и квоту.',
    'no_credits': 'Недостаточно кредитов в SE Ranking.', 'rate_limit': 'Достигнут лимит частоты SE Ranking.',
    'upstream': 'SE Ranking временно недоступен.', 'network': 'Не удалось получить ответ от провайдера.',
    'request_rejected': 'Провайдер отклонил запрос.', 'invalid_response': 'Ответ провайдера не соответствует контракту или лимитам.',
    'interrupted': 'Worker прервал запрос. Автоматический повтор отключён.', 'expired': 'Срок действия задания истёк.',
}


def project(con, identifier):
    profiles = domain_profiles(con, identifier)
    if not profiles:
        raise HTTPException(404, 'Проект не найден')
    return {'id': profiles[0]['id'], 'domain': profiles[0]['domain'], 'ids': [row['id'] for row in profiles],
            'keywords': list(dict.fromkeys(key for row in profiles for key in row['keywords']))}


def domain_stages(con, item, target):
    return {row['donor']: row['stage'] for row in con.execute('''SELECT DISTINCT ON (donor) donor,stage FROM link_opportunity_stages
        WHERE project_id=ANY(%s) AND target=%s ORDER BY donor,updated_at DESC,project_id''', (item['ids'], target))}


def error(exc):
    return HTTPException(429 if exc.code == 'busy' else 409, ERRORS.get(exc.code, 'Запрос недоступен'))


def query_for(item, report, target='', mode='domain', records=None, start=None, end=None):
    try:
        return make_query(report, target or item['domain'], mode, records, start, end)
    except ValueError as exc:
        raise HTTPException(422, 'Проверьте адрес, период и лимит строк. ' + (str(exc) if str(exc).startswith(('Допустимый', 'Лимит')) else '')) from None


@router.get(ROOT + '/capabilities')
def capabilities(identifier: UUID):
    with db() as con:
        item = project(con, identifier)
        name = provider_name()
        reason, reports = None, {}
        try:
            reports = current_provider().get_capabilities()
        except ProviderError as exc:
            reason = ERRORS[exc.code]
        balance = BacklinkRepository.cached(con, item['ids'], name, make_query('balance', item['domain'], 'domain'))
        return {'provider': name, 'reason': reason, 'reports': reports, 'usage': BacklinkRepository.usage(con, item['ids']),
                'provider_balance': ({'fetched_at': balance['fetched_at'], **balance['result']['items'][0]} if balance else None),
                'verification_enabled': verification_enabled(),
                'unlinked_mentions': 'Проверяются только страницы из сохранённых отчётов Yandex Search API по запросам с брендом. Новые платные поиски не запускаются.',
                'ai': 'Генерация рекомендаций не подключена; доступны объяснимые правила.'}


class ReportInput(BaseModel):
    report: Report
    target: Target = ''
    mode: Mode = 'domain'
    records: int | None = Field(None, ge=1, le=1000)
    start: date | None = None
    end: date | None = None


class Refresh(ReportInput):
    token: UUID
    approved: bool = False
    max_credits: int = Field(ge=0, le=100_000_000)


def input_query(item, data):
    return query_for(item, data.report, data.target, data.mode, data.records, data.start, data.end)


@router.post(ROOT + '/estimate')
def estimate(identifier: UUID, data: ReportInput):
    with db() as con:
        item = project(con, identifier)
        query = input_query(item, data)
        try:
            provider = BacklinkService.provider(query)
        except ProviderError as exc:
            raise error(exc) from None
        cached = BacklinkRepository.cached(con, item['ids'], provider.name, query)
        return {'max_credits': 0 if cached and cached['fresh'] else provider.estimate(query),
                'usage': BacklinkRepository.usage(con, item['ids']), 'target': query.target, 'mode': query.mode, 'report': query.report,
                'records': query.limit, 'start': query.start, 'end': query.end,
                'cache_hit': bool(cached and cached['fresh'])}


@router.post(ROOT + '/refresh', status_code=202)
def refresh(identifier: UUID, data: Refresh):
    if not data.approved:
        raise error(ProviderError('approval'))
    with db() as con:
        item = project(con, identifier)
        query = input_query(item, data)
        try:
            return BacklinkService.enqueue(con, item['ids'], query, data.token, data.max_credits)
        except ProviderError as exc:
            raise error(exc) from None


@router.get(ROOT + '/jobs/{job_id}')
def job(identifier: UUID, job_id: UUID):
    with db() as con:
        item = project(con, identifier)
        row = con.execute('''SELECT id,status,error,created_at,finished_at,attempts,charged FROM link_report_jobs
            WHERE project_id=ANY(%s) AND id=%s''', (item['ids'], job_id)).fetchone()
        if not row:
            raise HTTPException(404, 'Задание не найдено')
        return {**row, 'message': ERRORS.get(row['error'])}


def matches(row, search, follow, authority, state, target_url, found_since):
    if search and not any(search in str(row.get(k) or '').casefold() for k in ('source_url', 'source_domain', 'target_url', 'anchor_text', 'domain', 'url', 'ip')):
        return False
    rank = row.get('source_domain_authority', row.get('domain_authority'))
    return (not follow or row.get('is_nofollow') is (follow == 'nofollow')) and (authority is None or rank is not None and rank >= authority) and (
        not state or row.get('status') == state) and (not target_url or row.get('target_url') == target_url) and (
        not found_since or (row.get('first_seen_at') or '') >= found_since)


@router.get(ROOT + '/report')
def report(identifier: UUID, report: Report = 'summary', target: Annotated[str, Query(max_length=2048)] = '', mode: Mode = 'domain',
           records: Annotated[int | None, Query(ge=1, le=1000)] = None, start: date | None = None, end: date | None = None,
           offset: Annotated[int, Query(ge=0, le=1000)] = 0, limit: Annotated[int, Query(ge=1, le=100)] = 25,
           q: Annotated[str, Query(max_length=200)] = '', follow: Literal['follow', 'nofollow'] | None = None,
           authority: Annotated[int | None, Query(ge=0, le=100)] = None, state: Literal['new', 'lost', 'indexed_active'] | None = None,
           target_url: Annotated[str, Query(max_length=2048)] = '', found_since: date | None = None,
           sort: Literal['default', 'authority', 'recent', 'links'] = 'default', group: bool = False, review: bool = False,
           format: Literal['json', 'csv'] = 'json'):
    if target_url:
        try:
            target_url = page_url(target_url)[0]
        except ValueError:
            raise HTTPException(422, 'Некорректный URL назначения') from None
    with db() as con:
        item = project(con, identifier)
        query = query_for(item, report, target, mode, records, start, end)
        name = provider_name()
        cached = BacklinkRepository.cached(con, item['ids'], name, query)
        history = BacklinkRepository.history(con, item['ids'], name, query) if report == 'summary' else []
    meta = {'target': query.target, 'mode': mode, 'provider': name, 'report': report, 'requested': query.limit, 'start': query.start, 'end': query.end}
    if not cached:
        if format == 'csv':
            raise HTTPException(404, 'Нет сохранённой выборки для экспорта')
        return {**meta, 'status': 'not_fetched', 'items': [], 'loaded': 0}
    result = cached['result']
    all_rows = result['items']
    if report == 'anchors':
        own = query_name(item['domain'], 'domain') == query_name(query.target, 'domain')
        all_rows = [{**row, 'category': anchor_class(row['anchor_text'], query.target, item['keywords'] if own else ())} for row in all_rows]
    if report in ('backlinks', 'raw', 'changes'):
        all_rows = [{**row, 'id': hashlib.sha256(json.dumps([row.get(k) for k in (
            'source_url','target_url','anchor_text','link_type','status','is_nofollow')] + [row['metadata'].get('event_at')]).encode()).hexdigest(),
                     'project_id': item['id'], 'provider': name, 'fetched_at': cached['fetched_at']} for row in all_rows]
    if review and report in ('backlinks', 'raw', 'changes'):
        all_rows = audit(all_rows, query.target, item['keywords'])
    rows = [row for row in all_rows if matches(row, q.casefold(), follow, authority, state, target_url, found_since.isoformat() if found_since else None)]
    if sort == 'authority':
        rows.sort(key=lambda r: -(r.get('source_domain_authority', r.get('domain_authority')) if r.get('source_domain_authority', r.get('domain_authority')) is not None else -1))
    elif sort == 'recent':
        rows.sort(key=lambda r: r.get('first_seen_at') or '', reverse=True)
    elif sort == 'links':
        rows.sort(key=lambda r: r.get('backlinks') or 0, reverse=True)
    if group and report in ('backlinks', 'raw', 'changes'):
        donors = Counter(row['source_domain'] for row in rows)
        rows = [{'domain': donor, 'backlinks': n} for donor, n in donors.most_common()]
    shown = rows[offset:offset + limit]
    if format == 'csv':
        columns = list(shown[0]) if shown else []
        columns = [col for col in columns if col not in ('metadata', 'reasons', 'rel_attributes')]
        columns = [*dict.fromkeys(['provider', 'fetched_at', *columns])]
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(columns)
        writer.writerows([csv_cell(str(values[k])) if values.get(k) is not None else '' for k in columns]
                         for entry in shown for values in [{**entry, 'provider': name, 'fetched_at': cached['fetched_at']}])
        return Response('\ufeff' + output.getvalue(), media_type='text/csv', headers={'Content-Disposition': 'attachment; filename=seo-assist-links.csv'})
    return {**meta, 'status': 'partial' if result['partial'] else 'saved', 'fetched_at': cached['fetched_at'], 'fresh': cached['fresh'],
            'loaded': len(result['items']), 'received': result['received'], 'filtered': len(rows), 'items': shown,
            'next_offset': offset + limit if offset + limit < len(rows) else None,
            'metric_names': result['metric_names'], 'snapshots': history}


class Comparison(BaseModel):
    target: Target = ''
    competitors: list[Target] = Field(min_length=1, max_length=4)
    records: int | None = Field(None, ge=1, le=1000)
    opportunities: bool = False
    offset: int = Field(0, ge=0, le=5000)


@router.post(ROOT + '/gap')
def compare(identifier: UUID, data: Comparison):
    with db() as con:
        item = project(con, identifier)
        name = provider_name()
        own = query_for(item, 'referring_domains', data.target, records=data.records)
        others = [query_for(item, 'referring_domains', target, records=data.records) for target in data.competitors if target.strip()]
        if not others or len(set(q.target for q in [own, *others])) != 1 + len(others):
            raise HTTPException(422, 'Укажите различные домены сайта и конкурентов')
        profiles = {}
        total_rows = 0
        for request in [own, *others]:
            cached = BacklinkRepository.cached(con, item['ids'], name, request)
            summary = BacklinkRepository.cached(con, item['ids'], name, make_query('summary', request.target, 'domain'))
            rows = cached['result']['items'] if cached else []
            unique = len({row['domain'] for row in rows})
            total_rows += len(rows)
            if total_rows > setting('BACKLINK_MAX_RECORDS_PER_ANALYSIS', 1000, 1, 5000):
                raise HTTPException(422, 'Суммарная выборка превышает лимит анализа; задайте меньший объём для каждого домена')
            same_period = cached and summary and abs((cached['fetched_at'] - summary['fetched_at']).total_seconds()) <= 86400
            stats = summary['result']['items'] if same_period else []
            reported_total = stats[0].get('referring_domains') if stats else None
            complete = bool(cached and unique == len(rows) == cached['result']['received'] == reported_total)
            profiles[request.target] = {'rows': rows, 'complete': complete, 'loaded': unique, 'total': reported_total,
                                        'fetched_at': cached['fetched_at'] if cached else None}
        result = gap(profiles)
        stages = domain_stages(con, item, own.target)
    items = [row for row in result['items'] if not data.opportunities or row['shared'] is not True]
    return {**result, 'provider': name, 'total': len(items), 'items': [{**row, 'stage': stages.get(row['domain'], 'discovered')}
                                                                    for row in items[data.offset:data.offset + 50]]}


class Stage(BaseModel):
    target: Target = ''
    donor: Target
    stage: Literal[*STAGES]


@router.post(ROOT + '/opportunities')
def save_stage(identifier: UUID, data: Stage):
    with db() as con:
        item = project(con, identifier)
        target = query_for(item, 'referring_domains', data.target).target
        try:
            donor = query_name(data.donor, 'host')
        except ValueError:
            raise HTTPException(422, 'Укажите домен донора') from None
        con.execute('''INSERT INTO link_opportunity_stages(project_id,target,donor,stage) VALUES (%s,%s,%s,%s)
            ON CONFLICT (project_id,target,donor) DO UPDATE SET stage=excluded.stage,updated_at=now()''',
                    (item['id'], target, donor, data.stage))
        return {'stage': data.stage}


def verification_enabled():
    return os.getenv('BACKLINK_VERIFY_ENABLED') == 'true'


class Monitor(BaseModel):
    source_url: Target
    target_url: Target
    interval_hours: int | None = Field(None, ge=1, le=720)


@router.post(ROOT + '/monitors', status_code=202)
def monitor(identifier: UUID, data: Monitor):
    if not verification_enabled():
        raise HTTPException(409, 'Локальная проверка URL выключена')
    try:
        source, host = page_url(data.source_url)
        target, target_host = page_url(data.target_url)
    except ValueError:
        raise HTTPException(422, 'Укажите два корректных HTTP(S) URL') from None
    with db() as con:
        item = project(con, identifier)
        domain = query_name(item['domain'], 'domain')
        if domain_parts(target_host)[0] != domain or domain_parts(host)[0] == domain:
            raise HTTPException(422, 'Страница назначения должна относиться к проекту, донор должен быть внешним')
        con.execute('SELECT pg_advisory_xact_lock(45005)')
        existing = con.execute('''SELECT id,project_id FROM link_monitors WHERE project_id=ANY(%s) AND source_url=%s AND target_url=%s
            ORDER BY id LIMIT 1''', (item['ids'], source, target)).fetchone()
        limits = con.execute('''SELECT count(*) FILTER (WHERE status IN ('queued','running')) AS pending,
            count(*) FILTER (WHERE queued_at>now()-interval '1 hour') AS recent FROM backlink_verifications
            WHERE source='crawler' AND (queued_at>now()-interval '1 hour' OR status IN ('queued','running'))''').fetchone()
        count = con.execute('SELECT count(DISTINCT (source_url,target_url)) AS n FROM link_monitors WHERE project_id=ANY(%s)',
                            (item['ids'],)).fetchone()['n']
        if limits['pending'] >= 30 or limits['recent'] >= 60 or (not existing and count >= 100):
            raise HTTPException(429, 'Достигнут лимит мониторинга URL')
        row = con.execute('''INSERT INTO link_monitors(project_id,source_url,source_host,target_url,interval_hours,next_due)
            VALUES (%s,%s,%s,%s,%s,now()+make_interval(hours=>%s))
            ON CONFLICT (project_id,source_url,target_url) DO UPDATE SET interval_hours=excluded.interval_hours,next_due=excluded.next_due
            RETURNING id''', (existing['project_id'] if existing else item['id'], source, host, target,
                              data.interval_hours, data.interval_hours)).fetchone()
        con.execute('''INSERT INTO backlink_verifications(domain,source_url,source_host,monitor_id)
            SELECT %s,%s,%s,%s WHERE NOT EXISTS (SELECT 1 FROM backlink_verifications WHERE monitor_id=%s AND queued_at>now()-interval '10 minutes')
            ON CONFLICT DO NOTHING''', (domain, source, host, row['id'], row['id']))
        return row


@router.get(ROOT + '/monitors')
def monitors(identifier: UUID, before: Annotated[int | None, Query(ge=1)] = None):
    with db() as con:
        item = project(con, identifier)
        domain = query_name(item['domain'], 'domain')
        rows = con.execute('''SELECT v.id,v.source_url,v.http_status,v.source,v.status,v.error,v.queued_at,v.checked_at,v.observed_at,
            v.evidence,v.events,v.crawl_details,m.id AS monitor_id,m.target_url,m.interval_hours,m.next_due FROM backlink_verifications v
            LEFT JOIN link_monitors m ON v.monitor_id=m.id
            WHERE (m.project_id=ANY(%s) OR (v.monitor_id IS NULL AND v.domain=%s)) AND (%s::bigint IS NULL OR v.id<%s)
            ORDER BY v.id DESC LIMIT 26''', (item['ids'], domain, before, before)).fetchall()
        return {'items': rows[:25], 'next_cursor': rows[24]['id'] if len(rows) > 25 else None}


def enqueue_crawl(identifier, kind, brand=None):
    if not verification_enabled():
        raise HTTPException(409, 'Локальный краулер выключен')
    with db() as con:
        item = project(con, identifier)
        con.execute('SELECT pg_advisory_xact_lock(45005)')
        previous = con.execute('''SELECT id,status,brand FROM internal_link_audits WHERE project_id=ANY(%s) AND kind=%s
            AND (status IN ('queued','running') OR created_at>now()-interval '1 hour') ORDER BY id DESC LIMIT 1''', (item['ids'], kind)).fetchone()
        if previous:
            if previous['brand'] != brand:
                raise HTTPException(429, 'Предыдущий обход выполняется или был запущен менее часа назад')
            return previous
        if con.execute("SELECT count(*) AS n FROM internal_link_audits WHERE status IN ('queued','running') OR created_at>now()-interval '1 hour'").fetchone()['n'] >= 10:
            raise HTTPException(429, 'Достигнут лимит обходов')
        return con.execute('INSERT INTO internal_link_audits(project_id,kind,brand) VALUES (%s,%s,%s) RETURNING id,status',
                           (item['id'], kind, brand)).fetchone()


def latest_crawl(identifier, kind, run_id=None):
    with db() as con:
        item = project(con, identifier)
        row = con.execute('''SELECT id,status,created_at,finished_at,result FROM internal_link_audits
            WHERE project_id=ANY(%s) AND kind=%s AND (%s::bigint IS NULL OR id=%s)
            ORDER BY id DESC LIMIT 1''', (item['ids'], kind, run_id, run_id)).fetchone()
    if not row and run_id is not None:
        raise HTTPException(404, 'Обход не найден')
    return row or {'status': 'not_fetched'}


@router.post(ROOT + '/internal-audit', status_code=202)
def start_audit(identifier: UUID):
    return enqueue_crawl(identifier, 'internal')


@router.get(ROOT + '/internal-audit')
def last_audit(identifier: UUID, run_id: Annotated[int | None, Query(ge=1, le=2**63-1)] = None):
    return latest_crawl(identifier, 'internal', run_id)


@router.get(ROOT + '/internal-audit/history')
def audit_history(identifier: UUID, before: Annotated[int | None, Query(ge=1, le=2**63-1)] = None):
    with db() as con:
        item = project(con, identifier)
        return con.execute('''SELECT id,status,created_at,finished_at,result->'technical'->'version' AS rule_version
            FROM internal_link_audits WHERE project_id=ANY(%s) AND kind='internal' AND (%s::bigint IS NULL OR id<%s)
            ORDER BY id DESC LIMIT 25''', (item['ids'], before, before)).fetchall()


@router.get(ROOT + '/internal-audit/compare')
def compare_audits(identifier: UUID, run_id: Annotated[int, Query(ge=1, le=2**63-1)],
                   baseline_id: Annotated[int | None, Query(ge=1, le=2**63-1)] = None):
    from site_audit_diff import compare_site_audits

    if baseline_id is not None and baseline_id >= run_id:
        raise HTTPException(422, 'Исходный запуск должен предшествовать сравниваемому')
    current = latest_crawl(identifier, 'internal', run_id)
    if current['status'] != 'done':
        raise HTTPException(409, 'Сравниваемый обход ещё не завершён')
    with db() as con:
        item = project(con, identifier)
        previous = con.execute('''SELECT id,result FROM internal_link_audits WHERE project_id=ANY(%s) AND kind='internal' AND status='done'
            AND id<%s AND (%s::bigint IS NULL OR id=%s) ORDER BY id DESC LIMIT 1''',
                               (item['ids'], run_id, baseline_id, baseline_id)).fetchone()
    if baseline_id is not None and not previous:
        raise HTTPException(404, 'Исходный обход не найден')
    return {'run_id': run_id, 'baseline_id': previous['id'] if previous else None,
            'comparison': compare_site_audits(previous['result'], current['result']) if previous else None}


class AuditSchedule(BaseModel):
    interval_hours: int | None = Field(ge=24, le=720)


@router.get(ROOT + '/internal-audit/schedule')
def read_audit_schedule(identifier: UUID):
    with db() as con:
        item = project(con, identifier)
        return con.execute('''SELECT interval_hours,next_due FROM site_audit_schedules WHERE project_id=ANY(%s) LIMIT 1''',
                           (item['ids'],)).fetchone() or {'interval_hours': None, 'next_due': None}


@router.post(ROOT + '/internal-audit/schedule')
def save_audit_schedule(identifier: UUID, data: AuditSchedule):
    if data.interval_hours and not verification_enabled():
        raise HTTPException(409, 'Локальный краулер выключен')
    with db() as con:
        item = project(con, identifier)
        con.execute('SELECT pg_advisory_xact_lock(45005)')
        con.execute('DELETE FROM site_audit_schedules WHERE project_id=ANY(%s)', (item['ids'],))
        if data.interval_hours is None:
            return {'interval_hours': None, 'next_due': None}
        return con.execute('''INSERT INTO site_audit_schedules(project_id,interval_hours,next_due)
            VALUES (%s,%s,now()+make_interval(hours=>%s)) RETURNING interval_hours,next_due''',
                           (item['id'], data.interval_hours, data.interval_hours)).fetchone()


@router.get(ROOT + '/internal-audit/export')
def audit_export(identifier: UUID, run_id: Annotated[int, Query(ge=1, le=2**63-1)], format: Literal['csv', 'json'] = 'json'):
    report = latest_crawl(identifier, 'internal', run_id)
    technical = (report['result'] or {}).get('technical')
    if not technical or report['status'] != 'done':
        raise HTTPException(409, 'В этом обходе нет сохранённого технического аудита')
    headers = {'Content-Disposition': f'attachment; filename="seo-assist-audit-{run_id}-v{technical["version"]}.{format}"',
               'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'}
    if format == 'json':
        return Response(json.dumps(report, ensure_ascii=False, default=str), media_type='application/json', headers=headers)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(('run_id', 'finished_at', 'source', 'coverage_complete', 'rule_id', 'rule_version', 'status', 'severity',
                     'url', 'evidence', 'recommendation', 'reference'))
    for rule in technical['rules']:
        for row in rule['findings']:
            writer.writerow(tuple(map(csv_cell, (run_id, report['finished_at'], technical['source'], report['result']['coverage_complete'],
                                                 rule['id'], rule['version'], 'fail' if rule['kind'] == 'hard' else 'warn', rule['severity'],
                                                 row['url'], json.dumps(row['evidence'], ensure_ascii=False), rule['fix'], rule['source']))))
    return Response(buf.getvalue(), media_type='text/csv', headers=headers)


class Brand(BaseModel):
    brand: str = Field(min_length=2, max_length=80)


@router.post(ROOT + '/mentions', status_code=202)
def start_mentions(identifier: UUID, data: Brand):
    brand = ' '.join(data.brand.split())
    if len(brand) < 2 or not any(c.isalnum() for c in brand) or any(ord(c) < 32 for c in brand):
        raise HTTPException(422, 'Укажите название бренда')
    return enqueue_crawl(identifier, 'mentions', brand)


@router.get(ROOT + '/mentions')
def last_mentions(identifier: UUID):
    with db() as con:
        item = project(con, identifier)
        own = query_name(item['domain'], 'domain')
        stages = domain_stages(con, item, own)
    report = latest_crawl(identifier, 'mentions')
    if report.get('result'):
        for row in report['result']['checked']:
            row['stage'] = stages.get(row['domain'], 'discovered')
    return report
