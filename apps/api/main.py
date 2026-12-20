import csv
import os
from contextlib import asynccontextmanager
from io import StringIO
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

import psycopg
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import Response
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, StrictBool, model_validator

import google_console
from analysis import csv_cell, hostname, normalize, report
from backlinks import router as backlink_router
from audit_sources_api import router as audit_sources_router
from lighthouse_api import router as lighthouse_router
from providers import DEPTH, LEGACY_DEPTH, SOURCE, limit, live_unavailable
from search_regions import COUNTRY_WORDSTAT, search_countries, suggest_regions, with_region_name
import wordstat

ReportMode = Literal['demo', 'live', 'archive']
SOURCES = {'demo': 'demo', 'live': SOURCE, 'archive': 'legacy_xmlriver'}


def db():
    return psycopg.connect(os.environ['DATABASE_URL'], row_factory=dict_row, connect_timeout=5)


def migrate():
    with db() as con:
        con.execute('SELECT pg_advisory_xact_lock(45001)')
        con.execute('CREATE TABLE IF NOT EXISTS schema_versions (name text PRIMARY KEY)')
        for file in sorted(Path(__file__).with_name('migrations').glob('*.sql')):
            if not con.execute('SELECT 1 FROM schema_versions WHERE name=%s', (file.name,)).fetchone():
                con.execute(file.read_text())
                con.execute('INSERT INTO schema_versions VALUES (%s)', (file.name,))


@asynccontextmanager
async def lifespan(_app):
    migrate()
    yield


app = FastAPI(title='SEO Assist API', version='1.0', lifespan=lifespan, docs_url='/api/v1/docs', openapi_url='/api/v1/openapi.json', redoc_url=None)
app.include_router(backlink_router)
app.include_router(lighthouse_router)
app.include_router(audit_sources_router)


class Scope(BaseModel):
    domain: str = Field(max_length=2048)
    keywords: list[str] = Field(max_length=100, default_factory=list)
    engine: Literal['yandex', 'google'] = 'yandex'
    device: Literal['all', 'desktop', 'mobile'] = 'desktop'
    region: str = Field(default='', pattern=r'^(?:[0-9]{0,10}|[a-z]{3})$')

    @model_validator(mode='after')
    def check_region(self):
        if self.region.isalpha() and (self.engine != 'google' or self.region not in COUNTRY_WORDSTAT):
            raise ValueError('Unsupported country code')
        return self


class Keywords(BaseModel):
    keywords: list[str] = Field(max_length=100)


class Run(BaseModel):
    mode: Literal['demo', 'live']
    token: UUID
    approved: bool = False
    max_requests: int = Field(default=0, ge=0, le=100)


class MeasurementCalls(BaseModel):
    yandex: int = Field(ge=0, le=100, strict=True)
    google: int = Field(ge=0, le=100, strict=True)
    wordstat: int = Field(ge=0, le=100, strict=True)


class MeasurementRun(Scope):
    approved: StrictBool = False
    calls: MeasurementCalls
    token: UUID


def fail(status, message):
    raise HTTPException(status, message)


def validated(keys):
    if any(len(key) > 240 or '\x00' in key for key in keys):
        fail(422, 'Каждый запрос должен содержать не более 240 символов без NUL')
    normalized = normalize(keys)
    if any(len(key) > 240 for key in normalized):
        fail(422, 'Нормализованный запрос превышает 240 символов')
    return normalized


def project(con, identifier, lock=False):
    row = con.execute('SELECT * FROM projects WHERE id=%s' + (' FOR UPDATE' if lock else ''), (identifier,)).fetchone()
    return row or fail(404, 'Проект не найден')


def add_keywords(con, row, extra):
    keys = list(dict.fromkeys(row['keywords'] + extra))
    if len(keys) > 100:
        fail(422, 'В проекте может быть не более 100 запросов')
    if keys == row['keywords']:
        return row
    return con.execute('UPDATE projects SET keywords=%s WHERE id=%s RETURNING *', (Jsonb(keys), row['id'])).fetchone()


def history_profiles(con, identifier):
    old = con.execute('SELECT id FROM projects WHERE canonical_id=%s', (identifier,)).fetchall()
    return [identifier, *(row['id'] for row in old)]


@app.get('/health')
@app.get('/api/v1/health')
def health():
    with db() as con:
        con.execute('SELECT 1')
    return {'status': 'ok'}


@app.get('/api/v1/integrations')
def integrations():
    reason = live_unavailable('yandex')
    wordstat_reason = wordstat.unavailable()
    return {'yandex_search': reason is None, 'yandex_search_reason': reason, 'daily_request_cap': limit(),
            'google_competitor_reason': live_unavailable('google'), 'google_search_console': google_console.configured(),
            'wordstat': {'available': wordstat_reason is None, 'reason': wordstat_reason,
                         'daily_request_cap': wordstat.daily_cap(), 'batch_limit': wordstat.BATCH_LIMIT}}


def approve_wordstat(data, count, max_requests):
    if reason := wordstat.unavailable():
        fail(409, reason)
    if not data.approved or count != max_requests:
        fail(409, f'Подтвердите расход Wordstat. Требуется вызовов: {count}.')
    with db() as con:
        wordstat.reserve(con, data.token, count)


@app.post('/api/v1/wordstat', tags=['wordstat'])
def research_wordstat(data: wordstat.Research):
    approve_wordstat(data, 1, 1)
    return wordstat.collect(data)


@app.post('/api/v1/wordstat/batch', tags=['wordstat'])
def research_wordstat_batch(data: wordstat.Batch):
    approve_wordstat(data, len(data.phrases), data.max_requests)
    return wordstat.collect_batch(data)


@app.get('/api/v1/search-regions')
def search_regions(q: str = Query(max_length=160)):
    return suggest_regions(q)


@app.get('/api/v1/search-countries')
def countries():
    return search_countries()


@app.get('/api/v1/projects')
def projects():
    with db() as con:
        rows = con.execute('SELECT * FROM projects WHERE canonical_id IS NULL AND NOT hidden ORDER BY created_at DESC, id DESC LIMIT 100').fetchall()
    return [with_region_name(row) for row in rows]


def scope_inputs(data):
    try:
        host = hostname(data.domain)
    except ValueError:
        fail(422, 'Укажите корректное доменное имя')
    return (host, data.engine, data.region, data.device), validated(data.keywords)


def save_scope(con, scope, keys):
    row = con.execute('''INSERT INTO projects (id, keywords, domain, engine, region, device) VALUES (%s,%s,%s,%s,%s,%s)
        ON CONFLICT (domain, engine, region, device) WHERE canonical_id IS NULL DO NOTHING RETURNING *''',
                      (uuid4(), Jsonb(keys), *scope)).fetchone()
    if row is None:
        row = con.execute('''SELECT * FROM projects WHERE (domain,engine,region,device)=(%s,%s,%s,%s)
            AND canonical_id IS NULL FOR UPDATE''', scope).fetchone()
        row = add_keywords(con, row, keys)
        if row['hidden']:
            row = con.execute('UPDATE projects SET hidden=false WHERE id=%s RETURNING *', (row['id'],)).fetchone()
    return row


@app.post('/api/v1/projects', status_code=201)
def create(data: Scope):
    scope, keys = scope_inputs(data)
    with db() as con:
        return with_region_name(save_scope(con, scope, keys))


def measurement_plan(scope, keys):
    host, engine, region, _ = scope
    if engine == 'google' and region and region not in COUNTRY_WORDSTAT:
        fail(422, 'Для Google выберите страну или оставьте все страны. Старый код региона не подходит для Search Console.')
    rank_reason = google_console.unavailable(host) if engine == 'google' else live_unavailable(engine)
    wordstat_reason = wordstat.unavailable()
    return {
        'calls': {'yandex': len(keys) if engine == 'yandex' and not rank_reason else 0,
                  'google': len(keys) if engine == 'google' and not rank_reason else 0,
                  'wordstat': len(keys) if not wordstat_reason else 0},
        'available': bool(keys and not wordstat_reason and (engine == 'google' or not rank_reason)),
        'rank_reason': rank_reason, 'wordstat_reason': wordstat_reason,
    }


@app.post('/api/v1/keyword-measurements/estimate')
def estimate_measurement(data: Scope):
    return measurement_plan(*scope_inputs(data))


@app.post('/api/v1/keyword-measurements', status_code=202)
def create_measurement(data: MeasurementRun):
    scope, keys = scope_inputs(data)
    plan = measurement_plan(scope, keys)
    if not keys:
        fail(422, 'Добавьте хотя бы одну фразу')
    if not plan['available']:
        fail(409, plan['wordstat_reason'] or plan['rank_reason'])
    if not data.approved or data.calls.model_dump() != plan['calls']:
        fail(409, 'Расход изменился. Обновите оценку и подтвердите его ещё раз.')
    rank_calls = plan['calls']['yandex']
    source = SOURCE if data.engine == 'yandex' else google_console.SOURCE
    if plan['calls']['google']:
        plan['google_period'] = google_console.period()
        plan['google_property'] = google_console.property_name()
    plan['wordstat_region'] = COUNTRY_WORDSTAT.get(data.region, '') if data.engine == 'google' else data.region
    with db() as con:
        if rank_calls:
            con.execute('SELECT pg_advisory_xact_lock(45002)')
        item = save_scope(con, scope, keys)
        existing = con.execute('SELECT id,keywords,measurement FROM jobs WHERE project_id=%s AND token=%s', (item['id'], data.token)).fetchone()
        if existing:
            if not existing['measurement'] or existing['keywords'] != keys:
                fail(409, 'Ключ подтверждения уже использован для другого расчёта')
            return {'id': existing['id'], 'project': with_region_name(item)}
        if rank_calls:
            ensure_rank_budget(con, rank_calls)
        wordstat.reserve(con, data.token, plan['calls']['wordstat'])
        job = con.execute('''INSERT INTO jobs (id,project_id,mode,source,requests,keywords,token,requested_depth,measurement)
            VALUES (%s,%s,'live',%s,%s,%s,%s,%s,%s) RETURNING id''',
                          (uuid4(), item['id'], source, rank_calls, Jsonb(keys), data.token, DEPTH if rank_calls else None, Jsonb(plan))).fetchone()
    return {**job, 'project': with_region_name(item)}


@app.get('/api/v1/projects/{identifier}')
def get_project(identifier: UUID):
    with db() as con:
        row = project(con, identifier)
    return with_region_name(row)


@app.post('/api/v1/projects/{identifier}/keywords/import')
def import_keywords(identifier: UUID, data: Keywords):
    with db() as con:
        row = add_keywords(con, project(con, identifier, lock=True), validated(data.keywords))
    return with_region_name(row)


@app.get('/api/v1/projects/{identifier}/estimate')
def estimate(identifier: UUID):
    with db() as con:
        row = project(con, identifier)
    count = len(row['keywords'])
    reason = live_unavailable(row['engine'])
    return {'keywords': count, 'demo_requests': 0, 'live_requests': count if row['engine'] == 'yandex' else None,
            'live_available': reason is None, 'live_reason': reason, 'depth': DEPTH}


def ensure_rank_budget(con, count):
    reserved = con.execute('''SELECT coalesce(sum(requests), 0) AS total FROM jobs WHERE source=%s
        AND (finished_at >= now() - interval '24 hours' OR finished_at IS NULL)''', (SOURCE,)).fetchone()['total']
    if count + reserved > limit():
        fail(409, 'Недостаточно вызовов Yandex Search API в лимите за 24 часа')


@app.post('/api/v1/projects/{identifier}/jobs', status_code=202)
def create_job(identifier: UUID, data: Run):
    with db() as con:
        if data.mode == 'live':
            con.execute('SELECT pg_advisory_xact_lock(45002)')
        row = project(con, identifier, lock=True)
        previous = con.execute('SELECT * FROM jobs WHERE project_id=%s AND token=%s', (identifier, data.token)).fetchone()
        source = SOURCES[data.mode]
        if previous:
            if previous['source'] != source:
                fail(409, 'Ключ уже использован для другого источника')
            return previous
        if not row['keywords']:
            fail(422, 'Добавьте хотя бы один запрос')
        count = len(row['keywords']) if data.mode == 'live' else 0
        if count:
            if reason := live_unavailable(row['engine']):
                fail(409, reason)
            if not data.approved or count > data.max_requests:
                fail(409, 'Подтвердите рассчитанное число платных вызовов')
            ensure_rank_budget(con, count)
        return con.execute('''INSERT INTO jobs (id,project_id,mode,source,requests,keywords,token,requested_depth)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
                           (uuid4(), identifier, data.mode, source, count, Jsonb(row['keywords']), data.token,
                            DEPTH if data.mode == 'live' else None)).fetchone()


@app.get('/api/v1/jobs/{identifier}')
def get_job(identifier: UUID):
    with db() as con:
        row = con.execute('SELECT jobs.*, (SELECT count(*) FROM snapshots WHERE job_id=jobs.id) AS completed FROM jobs WHERE id=%s', (identifier,)).fetchone()
    return row or fail(404, 'Задание не найдено')


@app.post('/api/v1/jobs/{identifier}/cancel')
def cancel(identifier: UUID):
    with db() as con:
        row = con.execute("UPDATE jobs SET cancel_requested=true, status=CASE WHEN status='queued' THEN 'cancelled' ELSE status END, finished_at=CASE WHEN status='queued' THEN now() ELSE finished_at END WHERE id=%s AND status IN ('queued','running') RETURNING status", (identifier,)).fetchone()
    return row or fail(409, 'Задание уже завершено или отсутствует')


@app.get('/api/v1/projects/{identifier}/jobs')
def job_history(identifier: UUID, mode: ReportMode = 'live'):
    with db() as con:
        project(con, identifier)
        return con.execute('''SELECT id, mode, source, status, created_at, finished_at, requested_depth FROM jobs
            WHERE project_id=ANY(%s) AND source=%s ORDER BY created_at DESC, id DESC LIMIT 50''',
                           (history_profiles(con, identifier), SOURCES[mode])).fetchall()


@app.get('/api/v1/projects/{identifier}/measurements')
def project_measurements(identifier: UUID, job_id: UUID | None = None):
    with db() as con:
        item = project(con, identifier)
        profiles = history_profiles(con, identifier)
        fields = 'id, status, source, created_at, finished_at, requested_depth, keywords, measurement, error'
        history = con.execute(f'''SELECT {fields} FROM jobs WHERE project_id=ANY(%s) AND measurement IS NOT NULL
            ORDER BY created_at DESC, id DESC LIMIT 30''', (profiles,)).fetchall()
        if job_id:
            run = con.execute(f'SELECT {fields} FROM jobs WHERE id=%s AND project_id=ANY(%s) AND measurement IS NOT NULL',
                              (job_id, profiles)).fetchone() or fail(404, 'Расчёт не найден в профиле')
        else:
            run = history[0] if history else None
        if not run:
            return {'history': [], 'run': None, 'rows': []}
        snapshots = {snap['keyword']: snap for snap in con.execute('SELECT * FROM snapshots WHERE job_id=%s', (run['id'],))}
    google = run['source'] == google_console.SOURCE
    rows = []
    for rank in report(item['domain'], run['keywords'], snapshots, requested_depth=run['requested_depth'])['rows']:
        key = rank['keyword']
        snapshot = snapshots.get(key, {})
        metrics = snapshot.get('metrics') or {}
        position = metrics.get('google_position') if google else rank['rank']
        state = rank['state']
        if google and state not in ('error', 'no_snapshot'):
            state = 'ranked' if position is not None else 'no_google_data'
        rows.append({'keyword': key, 'position': position, 'position_state': state, 'position_error': snapshot.get('error'),
                     'wordstat_count': metrics.get('wordstat_count'), 'wordstat_error': metrics.get('wordstat_error'),
                     'observed_at': snapshot.get('observed_at')})
    return {'history': [{key: row[key] for key in ('id', 'created_at', 'status')} for row in history], 'run': run, 'rows': rows}


@app.get('/api/v1/projects/{identifier}/report')
def project_report(identifier: UUID, mode: ReportMode = 'live', job_id: UUID | None = None):
    source = SOURCES[mode]
    with db() as con:
        row = project(con, identifier)
        profiles = history_profiles(con, identifier)
        run = None
        if job_id:
            run = con.execute('SELECT id, keywords, requested_depth FROM jobs WHERE id=%s AND project_id=ANY(%s) AND source=%s', (job_id, profiles, source)).fetchone()
            if not run:
                fail(404, 'Срез не найден в выбранном проекте и источнике')
        elif mode == 'live':
            run = con.execute('''SELECT id, keywords, requested_depth FROM jobs WHERE project_id=ANY(%s) AND source=%s AND finished_at IS NOT NULL
                ORDER BY created_at DESC, id DESC LIMIT 1''', (profiles, source)).fetchone()
        keywords = run['keywords'] if run else row['keywords']
        if run:
            snapshots = con.execute('SELECT * FROM snapshots WHERE job_id=%s', (run['id'],)).fetchall()
        elif mode == 'live':
            snapshots = []
        else:
            snapshots = con.execute('''SELECT DISTINCT ON (keyword) s.* FROM snapshots s JOIN jobs j ON s.job_id=j.id
                WHERE j.project_id=ANY(%s) AND j.source=%s ORDER BY keyword, observed_at DESC, job_id DESC''', (profiles, source)).fetchall()
    depth = None
    if mode == 'live':
        depth = (run['requested_depth'] or LEGACY_DEPTH) if run else DEPTH
    return {**report(row['domain'], keywords, {snap['keyword']: snap for snap in snapshots}, requested_depth=depth),
            'mode': mode, 'source': source, 'job_id': run['id'] if run else None, 'requested_depth': depth, 'project': with_region_name(row)}


@app.get('/api/v1/projects/{identifier}/export')
def export(identifier: UUID, mode: ReportMode = 'live', job_id: UUID | None = None):
    data = project_report(identifier, mode, job_id)
    buf = StringIO()
    writer = csv.writer(buf)
    writer.writerow(['domain', 'engine', 'region', 'device', 'mode', 'keyword', 'rank', 'state', 'observed_at', 'source', 'returned_depth', 'requested_depth'])
    item = data['project']
    for row in data['rows']:
        writer.writerow(map(csv_cell, [item['domain'], item['engine'], item['region'], item['device'], mode, row['keyword'], row['rank'], row['state'], row['observed_at'], data['source'], row['returned_depth'], data['requested_depth']]))
    return Response('\ufeff' + buf.getvalue(), media_type='text/csv', headers={'Content-Disposition': 'attachment; filename="seo-assist-rankings.csv"'})


if __name__ == '__main__':
    migrate()
