"""Explicit, domain-scoped refresh and local retention of provider evidence."""
import os
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, StrictBool

from audit_enrichment import HOST_SOURCES, SOURCES, collect, configured
from backlink_service import db
from backlink_targets import page_url, query_name
from backlinks import project

router = APIRouter(prefix='/api/v1/projects/{identifier}/audit-sources', tags=['audit sources'])


class Refresh(BaseModel):
    source: Literal['psi', 'crux', 'gsc', 'yandex_webmaster', 'yandex_visibility', 'ahrefs_dr']
    url: str | None = Field(default=None, max_length=2048)
    device: Literal['mobile', 'desktop'] = 'mobile'
    confirm_paid: StrictBool = False


def enabled():
    return os.getenv('AUDIT_ENRICHMENT_ENABLED') == 'true'


@router.get('')
def saved_observations(identifier: UUID):
    with db() as con:
        item = project(con, identifier)
        rows = con.execute('''SELECT id,source,url,device,status,created_at,finished_at,evidence FROM audit_provider_observations
            WHERE project_id=ANY(%s) ORDER BY id DESC LIMIT 16''', (item['ids'],)).fetchall()
    return {'enabled': enabled(), 'configured': {source: enabled() and configured(source) for source in SOURCES}, 'items': rows}


@router.post('')
def refresh_observation(identifier: UUID, data: Refresh):
    if not enabled() or not configured(data.source):
        raise HTTPException(409, 'Источник не включён или не настроен')
    if data.source == 'ahrefs_dr' and not data.confirm_paid:
        raise HTTPException(422, 'Подтвердите расход API units Ahrefs')
    with db() as con:
        item = project(con, identifier)
        host = query_name(item['domain'], 'host')
        try:
            target, name = page_url(data.url or f'https://{host}/')
            if name != host or '?' in target:
                raise ValueError('wrong host or query parameters')
        except ValueError:
            raise HTTPException(422, 'Укажите HTTP(S) адрес точного хоста проекта без параметров запроса') from None
        device = 'desktop' if data.source == 'gsc' or data.source in HOST_SOURCES else data.device
        if data.source in HOST_SOURCES:
            scheme = 'https' if data.source == 'ahrefs_dr' else urlsplit(target).scheme
            target = f'{scheme}://{host}/'
        con.execute('SELECT pg_advisory_xact_lock(45013)')
        con.execute("UPDATE audit_provider_observations SET status='error', finished_at=now() WHERE status='running' AND created_at<now()-interval '5 minutes'")
        con.execute("DELETE FROM audit_provider_observations WHERE created_at<now()-interval '30 days'")
        prior = con.execute('''SELECT id,source,url,device,status,created_at,finished_at,evidence FROM audit_provider_observations
            WHERE project_id=ANY(%s) AND source=%s AND url=%s AND device=%s
              AND (status='running' OR (status NOT IN ('error','not_configured') AND finished_at>now()-interval '1 day'))
            ORDER BY id DESC LIMIT 1''', (item['ids'], data.source, target, device)).fetchone()
        if prior:
            return prior
        budget = con.execute("""SELECT count(*) AS n,count(*) FILTER (WHERE status='running') AS running
            FROM audit_provider_observations WHERE created_at>now()-interval '1 day'""").fetchone()
        if budget['n'] >= 12 or budget['running'] >= 1:
            raise HTTPException(429, 'Достигнут лимит обновлений источников либо другое обновление ещё выполняется')
        row = con.execute('''INSERT INTO audit_provider_observations(project_id,source,url,device)
            VALUES (%s,%s,%s,%s) RETURNING id''', (item['id'], data.source, target, device)).fetchone()
    evidence = collect(data.source, target, device, project_host=host)
    with db() as con:
        return con.execute('''UPDATE audit_provider_observations SET status=%s,finished_at=now(),evidence=%s
            WHERE id=%s RETURNING id,source,url,device,status,created_at,finished_at,evidence''',
                           (evidence['status'], Jsonb(evidence), row['id'])).fetchone()