"""Read-only graph analytics and a bounded, opt-in URL verification queue."""
import csv
import io
import math
import os
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import BoundedSemaphore
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from analysis import csv_cell
from backlink_catalog import domain_parts, query_name
from backlink_verify import page_url
from backlink_store import IndexUnavailable, adjacent_members, anomalous_vertices, degree, ids_to_names, names_to_ids, neighbors, present_sources, ranks, snapshots

router = APIRouter(prefix='/api/v1/backlinks', tags=['backlinks'])
Kind = Literal['domain', 'host']
Name = Annotated[str, Field(min_length=1, max_length=253)]
DomainInput = Annotated[str, Query(min_length=1, max_length=2048)]
Release = Annotated[str | None, Query(pattern=r'^[a-z0-9][a-z0-9-]{0,99}$')]
SEM = BoundedSemaphore(4)
PROFILE_CAP = 3000
VERSION = 'seo-assist-authority/1.0'


def db():
    from main import db as connect
    return connect()


@contextmanager
def query_slot():
    if not SEM.acquire(blocking=False):
        raise HTTPException(429, 'Лимит параллельных запросов к ссылочному индексу')
    try:
        yield
    except IndexUnavailable as exc:
        raise HTTPException(503, str(exc)) from None
    finally:
        SEM.release()


def valid(value, kind='domain'):
    try:
        return query_name(value, kind)
    except ValueError:
        raise HTTPException(422, 'Укажите корректное доменное имя') from None


def available(kind, release=None):
    with db() as con:
        result = snapshots(con, kind, release)
    if release and not result:
        raise HTTPException(404, 'Этот уровень релиза не опубликован')
    return result


def provenance(snap, kind):
    return {'source': 'common_crawl_web_graph', 'granularity': kind, 'verification': 'graph_only',
            'status': 'published' if snap else 'not_imported', 'snapshot': snap}


def entity_ids(snap, name, kind, *, domain_hosts=False):
    return names_to_ids(snap, [name], 'registered' if kind == 'host' and domain_hosts else 'name')


def rank_strength(metrics, n):
    if not metrics:
        return None
    # Full-release positions give a fixed reference distribution without an external seed list.
    return max(0., min(1., 1 - (math.log1p(int(metrics['pagerank_pos'])) + math.log1p(int(metrics['harmonic_pos']))) / (2 * math.log1p(n))))


def bounded_map(snap, ids, outgoing=False, cap=PROFILE_CAP):
    adjacent = neighbors(snap, ids, outgoing, limit=cap + 1)
    if len(adjacent) > cap:
        return None
    return {row['name']: row for row in ids_to_names(snap, adjacent).values()}


def authority(snap, name, ids, inbound, outbound, base, prev):
    score_parts = {}
    if base is not None:
        score_parts['cc_centrality'] = (base, 0.50)
    if inbound is not None:
        score_parts['referring_entities'] = (min(1., math.log1p(inbound) / math.log1p(100_000)), 0.23)
    if ids and inbound is not None and inbound <= PROFILE_CAP:
        donors = bounded_map(snap, ids)
        if donors is not None:
            metrics = ranks(snap, list(donors))
            strengths = [rank_strength(m, snap['vertices']) for m in metrics.values()]
            if strengths:
                score_parts['donor_strength'] = (sum(strengths) / len(strengths), 0.13)
            zones = Counter(item['tld'] for item in donors.values())
            if zones:
                hhi = sum((n / len(donors)) ** 2 for n in zones.values())
                diversity = min(1., math.log1p(len(zones)) / math.log1p(20))
                score_parts['tld_diversity'] = (0.7 * diversity + 0.3 * (1 - hhi), 0.06)
    if inbound is not None and prev is not None:
        old_ids = names_to_ids(prev, [name])
        old = degree(prev, old_ids)
        if old is not None:
            score_parts['degree_stability'] = (1 - min(1., abs(math.log1p(old) - math.log1p(inbound)) / math.log(8)), 0.08)
    applicable_weight = sum(weight for _, weight in score_parts.values())
    # Do not call a popularity-only or low-coverage reading an authority score.
    flagged = inbound is not None and outbound is not None and outbound > 100 and outbound > 20 * max(1, inbound)
    value = round((97 if flagged else 100) * sum(v * w for v, w in score_parts.values()) / applicable_weight, 1) if base is not None else None
    return {'version': VERSION, 'score': value, 'coverage': round(applicable_weight, 2),
            'baseline_topology': prev['topology'] if prev else None,
            'features': {key: v for key, (v, _) in score_parts.items()},
            'flags': ['unusually_outbound_heavy'] if flagged else []}


def summary(snap, name, kind, prev=None):
    ids = entity_ids(snap, name, kind)
    metric = ranks(snap, [name]).get(name)
    incoming, outgoing = degree(snap, ids), degree(snap, ids, True)
    estimate = authority(snap, name, ids, incoming, outgoing, rank_strength(metric, snap['vertices']), prev)
    return {'name': name, 'observed': bool(ids), 'incoming': incoming, 'outgoing': outgoing,
            'pagerank': metric['pagerank'] if metric else None, 'harmonic_centrality': metric['harmonic'] if metric else None,
            'authority': estimate, **provenance(snap, kind)}


@router.get('/overview')
@router.get('/authority')
def overview(domain: DomainInput, kind: Kind = 'domain', release: Release = None):
    name = valid(domain, kind)
    snaps = available(kind)
    if not snaps and not release:
        return {'name': name, **provenance(None, kind)}
    idx = next((i for i, row in enumerate(snaps) if not release or row['release_id'] == release), None)
    if idx is None:
        raise HTTPException(404, 'Этот уровень релиза не опубликован')
    with query_slot():
        return summary(snaps[idx], name, kind, snaps[idx + 1] if idx + 1 < len(snaps) else None)


@router.get('/history')
def history(domain: DomainInput, kind: Kind = 'domain', limit: Annotated[int, Query(ge=1, le=56)] = 12, include_authority: bool = False):
    name = valid(domain, kind)
    available_snaps = available(kind)
    snaps = available_snaps[:min(6, limit) if include_authority else limit]
    following = {current['topology']: previous for current, previous in zip(available_snaps, available_snaps[1:])}
    # History uses lightweight point lookups; the full score is available per release.
    def point(snap):
        if include_authority:
            return summary(snap, name, kind, following.get(snap['topology']))
        ids = entity_ids(snap, name, kind)
        metric = ranks(snap, [name]).get(name)
        return {**provenance(snap, kind), 'observed': bool(ids), 'incoming': degree(snap, ids),
                'outgoing': degree(snap, ids, True), 'pagerank': metric['pagerank'] if metric else None,
                'harmonic_centrality': metric['harmonic'] if metric else None}
    with query_slot(), ThreadPoolExecutor(max_workers=2) as pool:
        return {'name': name, **provenance(snaps[0] if snaps else None, kind), 'items': list(pool.map(point, reversed(snaps)))}


def change_rows(snap, previous, name, ids, changes):
    current = bounded_map(snap, ids)
    old = bounded_map(previous, names_to_ids(previous, [name]))
    if old is None or current is None:
        raise HTTPException(422, 'Сравнение срезов превышает лимит соседей')
    main, other = (old, current) if changes == 'lost' else (current, old)
    return [row for neighbor, row in main.items() if neighbor not in other]


def listing(report, domain, kind, release, limit, after, zone, only_reciprocal, sort, risk_only, csv_format):
    kind = 'host' if report == 'referring-hosts' else 'domain' if report == 'referring-domains' else kind
    name = valid(domain, 'domain' if report == 'referring-hosts' and kind == 'host' else kind)
    snaps = available(kind)
    idx = next((i for i, row in enumerate(snaps) if not release or row['release_id'] == release), None)
    if idx is None:
        if release:
            raise HTTPException(404, 'Этот уровень релиза не опубликован')
        return {'items': [], **provenance(None, kind)}
    snap = snaps[idx]
    previous = snaps[idx + 1] if idx + 1 < len(snaps) else None
    compare = report in ('new', 'lost')
    if compare and not previous:
        return {'items': [], 'comparison_available': False, **provenance(snap, kind)}
    outgoing = report == 'outgoing'
    value_snap = previous if report == 'lost' else snap
    with query_slot():
        ids = entity_ids(snap, name, kind, domain_hosts=report == 'referring-hosts')
        endpoint_ids = entity_ids(value_snap, name, kind, domain_hosts=report == 'referring-hosts') if compare else ids
        if compare:
            rows = change_rows(snap, previous, name, ids, report)
        elif sort == 'authority' or zone or only_reciprocal or risk_only:
            full = bounded_map(snap, ids, outgoing)
            if full is None:
                raise HTTPException(422, 'Сортировка и фильтры доступны для профилей до 3000 соседей')
            rows = list(full.values())
        else:
            adjacent = neighbors(snap, ids, outgoing, after=after - 1, limit=limit + 1)
            present = ids_to_names(snap, adjacent[:limit])
            more = len(adjacent) > limit
            next_cursor = str(adjacent[limit - 1] + 1) if more else None
            rows = [present[i] for i in adjacent[:limit] if i in present]
        if zone:
            rows = [row for row in rows if row['tld'] == zone.lower()]
        lookup_ids = [int(row['id']) for row in rows]
        mutual = adjacent_members(value_snap, endpoint_ids, lookup_ids, outgoing=not outgoing)
        if only_reciprocal:
            rows = [row for row in rows if int(row['id']) in mutual]
        if risk_only:
            if len(rows) > 500:
                raise HTTPException(422, 'Фильтр признаков доступен до 500 доноров. Уточните зону.')
            anomalies = anomalous_vertices(value_snap, [int(r['id']) for r in rows])
            rows = [r for r in rows if int(r['id']) in anomalies]
        rank_data = ranks(value_snap, [row['name'] for row in rows])
        entries = [{'entity_id': row['name'], 'name': row['name'], 'registered_domain': row['registered'], 'tld': row['tld'],
                    'centrality_score': rank_strength(rank_data.get(row['name']), value_snap['vertices']),
                    'reciprocal': int(row['id']) in mutual, 'anomaly': 'unusually_outbound_heavy' if risk_only else None,
                    'status': 'not_observed_in_snapshot' if report == 'lost' else 'new_since_previous_snapshot' if report == 'new' else 'observed_in_snapshot'} for row in rows]
        if compare or sort == 'authority' or zone or only_reciprocal or risk_only:
            entries.sort(key=lambda row: (-(row['centrality_score'] if row['centrality_score'] is not None else -1), row['name']) if sort == 'authority' else (row['name'],))
            more = len(entries) > after + limit
            next_cursor = str(after + limit) if more else None
            entries = entries[after:after + limit]
    if csv_format:
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(('name', 'registered_domain', 'tld', 'centrality_score', 'reciprocal', 'status', 'release_id', 'source'))
        writer.writerows([csv_cell(str(item[k])) if item[k] is not None else '' for k in ('name', 'registered_domain', 'tld', 'centrality_score', 'reciprocal', 'status')]
                         + [value_snap['release_id'], 'common_crawl_web_graph'] for item in entries)
        return Response('\ufeff' + output.getvalue(), media_type='text/csv; charset=utf-8', headers={'Content-Disposition': 'attachment; filename=graph-links.csv'})
    return {'name': name, 'items': entries, 'next_cursor': next_cursor, 'comparison_available': previous is not None,
            'previous_release': previous['release_id'] if previous else None, **provenance(snap, kind)}


def add_listing(report):
    @router.get('/' + report, name=report)
    def endpoint(domain: DomainInput, kind: Kind = 'domain', release: Release = None,
                 limit: Annotated[int, Query(ge=1, le=200)] = 50,
                 after: Annotated[int, Query(ge=0, le=2**64 - 1)] = 0,
                 zone: Annotated[str, Query(pattern=r'^[a-zA-Z0-9-]{0,63}$')] = '',
                 reciprocal: bool = False, risk_only: bool = False,
                 sort: Literal['graph', 'authority'] = 'graph', format: Literal['json','csv'] = 'json'):
        return listing(report, domain, kind, release, limit, after, zone, reciprocal, sort, risk_only, format == 'csv')


for report in ('referring-domains', 'referring-hosts', 'outgoing', 'new', 'lost'):
    add_listing(report)


@router.get('/edge-history')
def edge_history(domain: DomainInput, donor: DomainInput, kind: Kind = 'domain'):
    target, source = valid(domain, kind), valid(donor, kind)
    snaps = available(kind)
    with query_slot(), ThreadPoolExecutor(max_workers=2) as pool:
        observed = list(pool.map(lambda snap: source in present_sources(snap, target, [source]), reversed(snaps)))
    state, first, last = [], None, None
    for snap, present in zip(reversed(snaps), observed):
        if present:
            if first is None:
                first = snap['release_id']
                status = 'first_in_imported_snapshots'
            elif not state[-1]['present']:
                status = 'reobserved'
            else:
                status = 'observed_in_snapshot'
            last = snap['release_id']
        else:
            status = 'not_observed_in_snapshot'
        state.append({'release_id': snap['release_id'], 'period_end': snap['period_end'], 'status': status, 'present': present})
    return {**provenance(snaps[0] if snaps else None, kind), 'source_entity': source, 'target_entity': target,
            'first_observed_release': first, 'last_observed_release': last,
            'first_observed_period_end': next((s['period_end'] for s in state if s['present']), None),
            'last_observed_period_end': next((s['period_end'] for s in reversed(state) if s['present']), None), 'items': state}


class Comparison(BaseModel):
    domain: Name
    competitors: list[Name] = Field(min_length=1, max_length=4)
    release: str | None = Field(default=None, pattern=r'^[a-z0-9][a-z0-9-]{0,99}$')
    limit: int = Field(default=50, ge=1, le=200)
    offset: int = Field(default=0, ge=0, le=3000)
    group: Literal['opportunity', 'shared', 'unique', 'all'] = 'opportunity'
    include_history: bool = False


@router.post('/gap')
@router.post('/compare')
def compare(data: Comparison):
    target = valid(data.domain)
    competitors = list(dict.fromkeys(valid(item) for item in data.competitors))
    if target in competitors:
        raise HTTPException(422, 'Укажите разные домены для сравнения')
    snaps = available('domain')
    index = next((i for i, row in enumerate(snaps) if not data.release or row['release_id'] == data.release), None)
    if index is None:
        if data.release:
            raise HTTPException(404, 'Этот уровень релиза не опубликован')
        return {'items': [], 'profiles': [], **provenance(None, 'domain')}
    snap = snaps[index]
    previous = snaps[index + 1] if index + 1 < len(snaps) else None
    sets = {}
    histories = {}
    with query_slot():
        profiles = [summary(snap, name, 'domain', previous) for name in [target, *competitors]]
        if data.include_history:
            for name in [target, *competitors]:
                histories[name] = [{**provenance(item, 'domain'), 'incoming': degree(item, names_to_ids(item, [name]))}
                                   for item in reversed(snaps[index:index + 6])]
        for profile in profiles:
            if not profile['observed']:
                return {'items': [], 'profiles': profiles, 'coverage_complete': False, **provenance(snap, 'domain')}
            name = profile['name']
            donors = bounded_map(snap, names_to_ids(snap, [name]))
            if donors is None:
                raise HTTPException(422, f'Профиль {name} превышает лимит сравнения в {PROFILE_CAP} доноров')
            sets[name] = set(donors)
        union = sorted(set.union(*(sets[c] for c in competitors)))
        own = sets[target]
        metrics = ranks(snap, union)
        items = []
        for donor in union:
            presence = [c for c in competitors if donor in sets[c]]
            shared = donor in own
            rank = rank_strength(metrics.get(donor), snap['vertices'])
            if data.group == 'opportunity' and shared or data.group == 'shared' and not shared or data.group == 'unique' and (shared or len(presence) != 1):
                continue
            support = len(presence) / len(competitors)
            opportunity = None if shared else round(100 * (0.55 * (rank or 0) + 0.45 * support), 1)
            items.append({'name': donor, 'competitors': presence, 'shared': shared, 'centrality_score': rank,
                          'opportunity_score': opportunity, 'confidence': 'partial' if rank is None else 'graph_only'})
    items.sort(key=lambda d: (-(d['opportunity_score'] or 0), -len(d['competitors']), d['name']))
    return {**provenance(snap, 'domain'), 'coverage_complete': True, 'items': items[data.offset:data.offset+data.limit],
            'total': len(items), 'profiles': profiles, 'profile_histories': histories, 'opportunity_version': '1.0',
            'overlap': [{'name': c, 'shared': len(own & sets[c]), 'unique_to_competitor': len(sets[c] - own),
                         'jaccard': round(len(own & sets[c]) / max(1, len(own | sets[c])), 4)} for c in competitors]}


@router.get('/distribution')
def distribution(domain: DomainInput, release: Release = None):
    name = valid(domain)
    snaps = available('domain', release)
    if not snaps:
        return {'tlds': {}, 'centrality': {}, **provenance(None, 'domain')}
    snap = snaps[0]
    with query_slot():
        ids = names_to_ids(snap, [name])
        donors = bounded_map(snap, ids)
        if donors is None:
            raise HTTPException(422, f'Распределение доступно для профилей до {PROFILE_CAP} доноров')
        zones = Counter(d['tld'] for d in donors.values())
        metrics = ranks(snap, list(donors))
        buckets = Counter('no_data' if d not in metrics else str(min(80, int(5 * rank_strength(metrics[d], snap['vertices'])) * 20)) for d in donors)
        return {'tlds': zones, 'centrality': buckets, 'indexed_dns_donors': len(donors), 'observed': bool(ids),
                'tld_concentration_hhi': sum((n / len(donors)) ** 2 for n in zones.values()) if donors else None,
                **provenance(snap, 'domain')}


class Verification(BaseModel):
    domain: Name
    source_url: str = Field(min_length=8, max_length=2048)


@router.post('/verify', status_code=202)
def verify(data: Verification):
    if os.getenv('BACKLINK_VERIFY_ENABLED') != 'true':
        raise HTTPException(409, 'Локальная проверка URL выключена')
    domain = valid(data.domain)
    try:
        url, host = page_url(data.source_url)
    except ValueError:
        raise HTTPException(422, 'Укажите публичный HTTP(S) адрес страницы донора') from None
    if domain_parts(host)[0] == domain:
        raise HTTPException(422, 'Страница донора должна быть на другом домене')
    with db() as con:
        con.execute('SELECT pg_advisory_xact_lock(45005)')
        existing = con.execute('''SELECT id,status FROM backlink_verifications WHERE domain=%s AND source_url=%s AND source='crawler'
            AND (status IN ('queued','running') OR queued_at>now()-interval '10 minutes') ORDER BY id DESC LIMIT 1''', (domain, url)).fetchone()
        if existing:
            return existing
        current = con.execute('''SELECT count(*) FILTER (WHERE queued_at>now()-interval '1 hour') AS recent,
            count(*) FILTER (WHERE status IN ('queued','running')) AS pending FROM backlink_verifications WHERE source='crawler' ''').fetchone()
        if current['pending'] >= 30 or current['recent'] >= 60:
            raise HTTPException(429, 'Достигнут локальный лимит проверок URL')
        return con.execute('INSERT INTO backlink_verifications(domain,source_url,source_host) VALUES (%s,%s,%s) RETURNING id,status', (domain, url, host)).fetchone()


@router.get('/verified')
def verified(domain: DomainInput, before: Annotated[int | None, Query(ge=1, lt=2**63)] = None,
             limit: Annotated[int, Query(ge=1, le=100)] = 20):
    name = valid(domain)
    with db() as con:
        rows = con.execute('''SELECT v.id,v.source_url,v.http_status,v.source,v.status,v.error,v.queued_at,v.checked_at,v.observed_at,
            v.evidence,(v.source='crawler' AND v.status='not_observed' AND v.previous_id IS NOT NULL) AS confirmed_removed,
            (SELECT min(coalesce(x.observed_at,x.checked_at)) FROM backlink_verifications x
                WHERE x.domain=v.domain AND x.source_url=v.source_url AND x.status='present') AS first_page_observed_at
            FROM backlink_verifications v WHERE v.domain=%s AND (%s::bigint IS NULL OR v.id<%s)
            ORDER BY v.id DESC LIMIT %s''', (name, before, before, limit + 1)).fetchall()
        return {'name': name, 'granularity': 'url', 'items': rows[:limit], 'next_cursor': str(rows[limit - 1]['id']) if len(rows) > limit else None}


@router.get('/data-sources')
def data_sources():
    with db() as con:
        control = con.execute('SELECT * FROM backlink_control').fetchone()
        releases = con.execute('''SELECT r.release_id,r.period_start,r.period_end,r.stats,r.manifest IS NOT NULL AS manifest_ready,r.manifest_error,
            coalesce(jsonb_object_agg(p.kind,jsonb_build_object('active',p.active,'ranks',p.ranks IS NOT NULL)) FILTER(WHERE p.kind IS NOT NULL),'{}') AS levels
            FROM backlink_releases r LEFT JOIN backlink_publications p USING(release_id) GROUP BY r.release_id
            ORDER BY r.period_end DESC NULLS LAST,r.release_id DESC''').fetchall()
        imports = con.execute('''SELECT i.release_id,i.kind,i.phase,i.status,i.error,i.created_at,i.finished_at,
            coalesce(sum(f.downloaded),0) AS downloaded,coalesce(sum(f.records),0) AS records,
            count(*) FILTER(WHERE f.status='validated') AS ready,count(f.url) AS files,
            coalesce(sum(f.bytes),0) AS bytes,
            coalesce(sum(f.downloaded),0) / greatest(1,extract(epoch FROM coalesce(i.finished_at,now())-i.created_at)) AS avg_bytes_per_sec
            FROM backlink_imports i LEFT JOIN backlink_files f USING(generation)
            GROUP BY i.generation ORDER BY i.created_at DESC LIMIT 12''').fetchall()
    return {'source': 'common_crawl_web_graph', 'catalogue': 'https://index.commoncrawl.org/graphinfo.json',
            'restricted_to_local_instance': True, 'verification_enabled': os.getenv('BACKLINK_VERIFY_ENABLED') == 'true',
            'control': control, 'releases': releases, 'imports': imports,
            'published_levels': sum(v.get('active', False) for r in releases for v in r['levels'].values()),
            'published_releases': sum(any(v.get('active', False) for v in r['levels'].values()) for r in releases)}
