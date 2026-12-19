"""PostgreSQL repository, credit reservations and on-demand report worker."""
import hashlib
import json
import logging
import os
import time
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from psycopg.types.json import Jsonb

from backlink_providers import LinkQuery, ProviderError, provider_factory, setting
from backlink_targets import query_name

LOG = logging.getLogger(__name__)
DATED = {'changes', 'domain_changes', 'history', 'change_counts', 'domain_change_counts',
         'domain_authority_history', 'page_authority_history'}
LISTS = {'backlinks', 'raw', 'referring_domains', 'anchors', 'changes', 'domain_changes', 'ips', 'pages'}


def db():
    from main import db as connect
    return connect()


def domain_profiles(con, identifier):
    return con.execute('''SELECT id,domain,keywords FROM projects WHERE domain=(SELECT domain FROM projects WHERE id=%s)
        ORDER BY created_at,id''', (identifier,)).fetchall()


def utcnow():
    return datetime.now(timezone.utc)


def month():
    return utcnow().date().replace(day=1)


def provider_name():
    return os.getenv('BACKLINK_PROVIDER', 'disabled')


def budget():
    return setting('BACKLINK_API_MONTHLY_CREDIT_LIMIT', 0, 0, 100_000_000)


def project_budget():
    return min(budget(), setting('BACKLINK_PROJECT_MONTHLY_CREDIT_LIMIT', budget(), 0, 100_000_000))


def retention():
    return setting('BACKLINK_RETENTION_DAYS', 0, 0, 365)


def ttl():
    return setting('BACKLINK_CACHE_TTL', 86400, 60, 30 * 86400)


def current_provider():
    name = provider_name()
    if name == 'se_ranking' and (os.getenv('PAID_API_ENABLED') != 'true' or not budget() or not retention()):
        raise ProviderError('provider_disabled')
    return provider_factory(name)


def make_query(report, target, mode, limit=None, start=None, end=None):
    target = '' if report == 'balance' else query_name(target, mode)
    max_records = min(setting('BACKLINK_MAX_RECORDS_PER_REQUEST', 200, 1, 1000),
                      setting('BACKLINK_MAX_RECORDS_PER_ANALYSIS', 1000, 1, 5000))
    if report in DATED:
        today = utcnow().date()
        end = end or today
        start = start or end - timedelta(days=min(29, max_records - 1))
        if start > end or end > today or (end - start).days >= min(90, max_records):
            raise ValueError('Допустимый период: до 90 дней в пределах лимита строк, не позже сегодня')
    elif start or end:
        raise ValueError('Этот отчёт не принимает период')
    if report == 'balance':
        mode = 'domain'
    if report in LISTS and limit is not None and limit > max_records:
        raise ValueError(f'Лимит строк на сбор: {max_records}')
    return LinkQuery(report, target, mode, (limit or max_records) if report in LISTS else 1,
                     start.isoformat() if start else None, end.isoformat() if end else None)


def query_key(query):
    return hashlib.sha256(json.dumps(asdict(query), sort_keys=True).encode()).hexdigest()


class BacklinkRepository:
    @staticmethod
    def cached(con, profile_ids, provider, query):
        return con.execute('''SELECT result, fetched_at, fetched_at > now() - make_interval(secs => %s) AS fresh
            FROM link_reports WHERE project_id=ANY(%s) AND provider=%s AND query_key=%s AND expires_at>now()
            ORDER BY fetched_at DESC,project_id LIMIT 1''', (ttl(), profile_ids, provider, query_key(query))).fetchone()

    @staticmethod
    def save(con, job, result):
        days = retention() or 1
        con.execute('''INSERT INTO link_reports(project_id,provider,query_key,query,result,expires_at)
            VALUES (%s,%s,%s,%s,%s,now() + make_interval(days => %s))
            ON CONFLICT (project_id,provider,query_key) DO UPDATE SET result=excluded.result,fetched_at=excluded.fetched_at,expires_at=excluded.expires_at''',
                    (job['project_id'], job['provider'], job['query_key'], Jsonb(job['query']), Jsonb(asdict(result)), days))
        if job['query']['report'] == 'summary' and len(result.items) == 1:
            metrics = {k: v for k, v in result.items[0].items() if type(v) is int}
            con.execute('''INSERT INTO link_summary_history VALUES (%s,%s,%s,%s,now(),now() + make_interval(days => %s),%s)
                ON CONFLICT (project_id,provider,query_key,day) DO UPDATE SET metrics=excluded.metrics,
                fetched_at=excluded.fetched_at,expires_at=excluded.expires_at''',
                        (job['project_id'], job['provider'], job['query_key'], utcnow().date(), days, Jsonb(metrics)))

    @staticmethod
    def history(con, profile_ids, provider, query):
        return con.execute('''SELECT DISTINCT ON (day) day,fetched_at,metrics FROM link_summary_history
            WHERE project_id=ANY(%s) AND provider=%s AND query_key=%s AND expires_at>now()
            ORDER BY day DESC,fetched_at DESC,project_id LIMIT 90''', (profile_ids, provider, query_key(query))).fetchall()

    @staticmethod
    def usage(con, profile_ids):
        row = con.execute('''SELECT coalesce(sum(charged),0) AS accounted,
            coalesce(sum(reserved) FILTER (WHERE charged IS NULL),0) AS held,
            coalesce(sum(coalesce(charged,reserved)) FILTER (WHERE project_id=ANY(%s)),0) AS project_spent
            FROM link_report_jobs WHERE month=%s''', (profile_ids, month())).fetchone()
        return {**row, 'monthly_limit': budget(), 'project_limit': project_budget(), 'month': month(),
                'available': max(0, min(budget() - row['accounted'] - row['held'], project_budget() - row['project_spent']))}


class BacklinkService:
    @staticmethod
    def provider(query):
        provider = current_provider()
        if query.mode not in provider.get_capabilities().get(query.report, ()):
            raise ProviderError('unsupported')
        return provider

    @staticmethod
    def enqueue(con, profile_ids, query, token, approved_max):
        name = provider_name()
        key = query_key(query)
        con.execute('SELECT pg_advisory_xact_lock(45010)')
        existing = con.execute('''SELECT id,status,error,query_key,provider FROM link_report_jobs
            WHERE project_id=ANY(%s) AND token=%s ORDER BY created_at,id LIMIT 1''', (profile_ids, token)).fetchone()
        if existing:
            if existing['query_key'] != key or existing['provider'] != name:
                raise ProviderError('token_conflict')
            return {k: existing[k] for k in ('id', 'status', 'error')}
        if (cached := BacklinkRepository.cached(con, profile_ids, name, query)) and cached['fresh']:
            return {'id': None, 'status': 'cached', 'error': None}
        pending = con.execute('''SELECT id,project_id,status FROM link_report_jobs WHERE provider=%s AND query_key=%s
            AND status IN ('queued','running')''', (name, key)).fetchone()
        if pending:
            if pending['project_id'] not in profile_ids:
                raise ProviderError('busy')
            return {'id': pending['id'], 'status': pending['status'], 'error': None}
        provider = BacklinkService.provider(query)
        estimate = provider.estimate(query)
        if approved_max < estimate:
            raise ProviderError('approval')
        if estimate > BacklinkRepository.usage(con, profile_ids)['available']:
            raise ProviderError('budget')
        loads = con.execute('''SELECT count(*) FILTER (WHERE status IN ('queued','running')) AS pending,
            count(*) FILTER (WHERE project_id=ANY(%s)) AS recent FROM link_report_jobs
            WHERE status IN ('queued','running') OR created_at>now()-interval '1 minute' ''', (profile_ids,)).fetchone()
        if loads['pending'] >= 20 or loads['recent'] >= 10:
            raise ProviderError('busy')
        return con.execute('''INSERT INTO link_report_jobs(id,project_id,token,provider,query_key,query,month,reserved)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id,status,error''',
                           (uuid4(), profile_ids[0], token, provider.name, key, Jsonb(asdict(query)), month(), estimate)).fetchone()


def work_once():
    """Single cross-process provider slot; interrupted in-flight work is never replayed."""
    with db() as slot:
        if not slot.execute('SELECT pg_try_advisory_lock(45011) AS locked').fetchone()['locked']:
            return False
        slot.execute('DELETE FROM link_reports WHERE expires_at<=now()')
        slot.execute('DELETE FROM link_summary_history WHERE expires_at<=now()')
        slot.execute('''UPDATE link_report_jobs SET status='failed',finished_at=now(),error='interrupted',
            charged=CASE WHEN attempts=0 THEN 0 ELSE reserved END WHERE status='running' ''')
        slot.execute('''UPDATE link_report_jobs SET status='failed',finished_at=now(),error='expired',charged=0
            WHERE status='queued' AND (month<>%s OR created_at<now()-interval '30 minutes')''', (month(),))
        job = slot.execute('''UPDATE link_report_jobs SET status='running',started_at=now() WHERE id=(
            SELECT id FROM link_report_jobs WHERE status='queued' ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1)
            RETURNING *''').fetchone()
        slot.commit()
        if not job:
            return False

        def attempt():
            last = slot.execute('SELECT max(last_attempt_at) AS last FROM link_report_jobs WHERE last_attempt_at IS NOT NULL').fetchone()['last']
            slot.commit()
            if last:
                time.sleep(max(0, 1.1 - (utcnow() - last).total_seconds()))
            # Don't start an operation across a UTC month boundary; its reservation is month-specific.
            if job['month'] != month() or (utcnow() + timedelta(minutes=2)).date().replace(day=1) != month():
                raise ProviderError('expired')
            if provider_name() != job['provider']:
                raise ProviderError('provider_disabled')
            slot.execute('SELECT pg_advisory_xact_lock(45010)')
            usage = BacklinkRepository.usage(slot, [profile['id'] for profile in domain_profiles(slot, job['project_id'])])
            if (usage['project_spent'] > usage['project_limit'] or usage['accounted'] + usage['held'] > usage['monthly_limit']):
                raise ProviderError('budget')
            slot.execute('UPDATE link_report_jobs SET attempts=attempts+1,last_attempt_at=clock_timestamp() WHERE id=%s', (job['id'],))
            slot.commit()

        try:
            if provider_name() != job['provider']:
                raise ProviderError('provider_disabled')
            query = LinkQuery(**job['query'])
            provider = BacklinkService.provider(query)
            if provider.estimate(query) > job['reserved']:
                raise ProviderError('approval')
            result, spent = provider.fetch(query, attempt, job['reserved'])
            BacklinkRepository.save(slot, job, result)
            status, error = 'done', None
        except ProviderError as exc:
            status, error, spent = 'failed', exc.code, exc.charged
        slot.execute('UPDATE link_report_jobs SET status=%s,finished_at=now(),charged=%s,error=%s WHERE id=%s',
                     (status, spent, error, job['id']))
        LOG.info('link report job=%s provider=%s report=%s status=%s credits_accounted=%s',
                 job['id'], job['provider'], job['query']['report'], status, spent)
        return True
