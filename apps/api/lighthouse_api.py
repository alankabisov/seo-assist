"""Domain-scoped lab jobs and retained Lighthouse attachments."""
import gzip
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, HTTPException, Path, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from backlink_service import db
from backlink_targets import page_url, query_name
from backlinks import project
from lighthouse_jobs import PROFILE, enabled
from performance_observations import aggregate, lab_delta

router = APIRouter(prefix='/api/v1/projects/{identifier}/lighthouse', tags=['lighthouse'])
COLUMNS = 'id,url,device,profile,samples,status,created_at,finished_at,error,crawl_id'
MAX_DAILY_SAMPLES = 36
JobId = Annotated[int, Path(ge=1, le=2**63-1)]


class LabRequest(BaseModel):
    device: Literal['mobile', 'desktop'] = 'mobile'
    sampling: Literal['homepage', 'path_groups', 'all_crawled'] = 'homepage'
    url: str | None = Field(default=None, max_length=2048)
    crawl_id: int | None = Field(default=None, ge=1, le=2**63-1)
    samples: int = Field(default=1, ge=1, le=3)
    refresh: bool = False


def select_targets(host, mode, report):
    if mode == 'homepage':
        return [f'https://{host}/']
    pages = sorted(report['pages'], key=lambda p: (p['depth'] is None, p['depth'] or 0, p['url']))
    if mode == 'all_crawled':
        return [p['url'] for p in pages[:16]]
    groups = {}
    for page in pages:
        groups.setdefault(urlsplit(page['url']).path.split('/', 2)[1], page['url'])
    return list(groups.values())[:5]


def domain_jobs(con, ids, job_id):
    row = con.execute(f'SELECT {COLUMNS} FROM lighthouse_jobs WHERE project_id=ANY(%s) AND id=%s', (ids, job_id)).fetchone()
    if not row:
        raise HTTPException(404, 'Замер Lighthouse не найден')
    return row


@router.post('', status_code=202)
def start_lighthouse(identifier: UUID, data: LabRequest):
    if not enabled():
        raise HTTPException(409, 'Локальный Lighthouse выключен')
    with db() as con:
        item = project(con, identifier)
        host = query_name(item['domain'], 'host')
        raw = con.execute("""SELECT id,result FROM internal_link_audits WHERE project_id=ANY(%s) AND kind='internal' AND status='done'
            AND (%s::bigint IS NULL OR id=%s) ORDER BY id DESC LIMIT 1""", (item['ids'], data.crawl_id, data.crawl_id)).fetchone()
        if data.crawl_id and not raw:
            raise HTTPException(404, 'Сохранённый обход не найден')
        if data.url:
            try:
                target, candidate = page_url(data.url)
                if candidate != host:
                    raise ValueError('wrong host')
            except ValueError:
                raise HTTPException(422, 'Укажите HTTP(S) адрес точного хоста проекта') from None
            urls = [target]
        else:
            urls = select_targets(host, data.sampling, raw['result'] if raw else {'pages': []})
        if not urls:
            raise HTTPException(409, 'Сначала выполните обход с доступными HTML страницами')
        con.execute('SELECT pg_advisory_xact_lock(45012)')
        consumed = con.execute("SELECT coalesce(sum(samples),0) AS n FROM lighthouse_jobs WHERE created_at>now()-interval '1 day' OR status IN ('queued','running')").fetchone()['n']
        rows = []
        for url in dict.fromkeys(urls):
            recent = con.execute(f"""SELECT {COLUMNS} FROM lighthouse_jobs WHERE project_id=ANY(%s) AND url=%s AND device=%s AND profile=%s
                AND (status IN ('queued','running') OR (NOT %s AND status='done' AND samples=%s AND finished_at>now()-interval '15 minutes'))
                ORDER BY status IN ('queued','running') DESC, id DESC LIMIT 1""",
                                 (item['ids'], url, data.device, PROFILE, data.refresh, data.samples)).fetchone()
            if recent:
                rows.append(recent)
                continue
            if consumed + data.samples > MAX_DAILY_SAMPLES:
                raise HTTPException(429, 'Достигнут суточный лимит локальных замеров')
            rows.append(con.execute(f"""INSERT INTO lighthouse_jobs(project_id,crawl_id,url,device,profile,samples)
                VALUES (%s,%s,%s,%s,%s,%s) RETURNING {COLUMNS}""",
                                    (item['id'], raw['id'] if raw else None, url, data.device, PROFILE, data.samples)).fetchone())
            consumed += data.samples
    return {'items': rows}


@router.get('')
def lighthouse_history(identifier: UUID, before: Annotated[int | None, Query(ge=1, le=2**63-1)] = None):
    with db() as con:
        item = project(con, identifier)
        rows = con.execute(f'SELECT {COLUMNS} FROM lighthouse_jobs WHERE project_id=ANY(%s) AND (%s::bigint IS NULL OR id<%s) ORDER BY id DESC LIMIT 25',
                           (item['ids'], before, before)).fetchall()
    return {'enabled': enabled(), 'items': rows}


def sample_rows(con, job_id):
    return con.execute('SELECT number,summary,report_gzip IS NOT NULL AS download FROM lighthouse_samples WHERE job_id=%s ORDER BY number', (job_id,)).fetchall()


@router.get('/{job_id}')
def lighthouse_report(identifier: UUID, job_id: JobId):
    with db() as con:
        item = project(con, identifier)
        job = domain_jobs(con, item['ids'], job_id)
        samples = sample_rows(con, job_id)
        summary = aggregate([row['summary'] for row in samples])
        baseline = con.execute("""SELECT id FROM lighthouse_jobs WHERE project_id=ANY(%s) AND status='done' AND id<%s
            AND url=%s AND device=%s AND profile=%s AND samples=%s ORDER BY id DESC LIMIT 1""",
                               (item['ids'], job_id, job['url'], job['device'], job['profile'], job['samples'])).fetchone()
        comparison = None
        if job['status'] == 'done' and baseline and samples:
            earlier = sample_rows(con, baseline['id'])
            fields = ('final_url', 'browser_version', 'lighthouse_version', 'throttling_method', 'device')
            signatures = {tuple(row['summary'].get(key) for key in fields) for row in samples + earlier}
            if len(signatures) == 1:
                old = aggregate([row['summary'] for row in earlier])
                comparison = {'baseline_id': baseline['id'], **lab_delta(old, summary)}
    return {**job, 'observations': samples, 'median': summary, 'comparison': comparison}


@router.get('/{job_id}/report/{number}')
def lighthouse_attachment(identifier: UUID, job_id: JobId, number: Annotated[int, Path(ge=1, le=3)]):
    with db() as con:
        item = project(con, identifier)
        domain_jobs(con, item['ids'], job_id)
        row = con.execute('SELECT report_gzip FROM lighthouse_samples WHERE job_id=%s AND number=%s', (job_id, number)).fetchone()
        if not row:
            raise HTTPException(404, 'Отчёт не найден')
        if not row['report_gzip']:
            raise HTTPException(410, 'Срок хранения полного отчёта истёк')
    return Response(gzip.decompress(row['report_gzip']), media_type='application/json', headers={
        'Content-Disposition': f'attachment; filename="seo-assist-lighthouse-{job_id}-{number}.json"',
        'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})
