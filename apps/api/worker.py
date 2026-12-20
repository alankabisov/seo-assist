import time
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from psycopg.types.json import Jsonb

import google_console
import wordstat

from backlink_service import work_once as work_links
from main import db, migrate, project
from providers import LEGACY_DEPTH, SOURCE, collect


def next_job():
    with db() as con:
        con.execute("UPDATE jobs SET status='failed', finished_at=now(), error='Worker не завершил задачу вовремя' WHERE status='running' AND started_at < now() - interval '2 hours'")
        return con.execute("""UPDATE jobs SET status='running', started_at=now() WHERE id=(
            SELECT id FROM jobs WHERE status='queued' AND source IN ('demo', %s, %s) ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1
        ) RETURNING *""", (SOURCE, google_console.SOURCE)).fetchone()


def measure_frequency(job, item, keyword, metrics):
    if datetime.now(timezone.utc) - job['created_at'] >= timedelta(hours=24):
        metrics['wordstat_error'] = 'Резерв Wordstat истёк. Запустите новый расчёт.'
        return
    device = {'desktop': 'desktop', 'mobile': 'phone', 'all': 'all'}[item['device']]
    try:
        metrics['wordstat_count'] = wordstat.frequency(keyword, device, job['measurement']['wordstat_region'])
    except HTTPException as exc:
        metrics['wordstat_error'] = exc.detail


def execute(job):
    identifier = job['id']
    depth = job['requested_depth'] or LEGACY_DEPTH
    with db() as con:
        item = project(con, job['project_id'])
    for keyword in job['keywords']:
        with db() as con:
            flags = con.execute('SELECT status, cancel_requested FROM jobs WHERE id=%s', (identifier,)).fetchone()
        if flags['cancel_requested'] or flags['status'] != 'running':
            break
        measurement = job.get('measurement')
        metrics = {} if measurement else None
        try:
            if job['source'] == google_console.SOURCE:
                if measurement['rank_reason']:
                    raise ValueError(measurement['rank_reason'])
                metrics['google_position'] = google_console.position(item, keyword, measurement['google_period'], measurement['google_property'])
                results, error = Jsonb([]), None
            else:
                results, error = Jsonb(collect(item, keyword, job['mode'], depth)), None
        except ValueError as exc:
            results, error = None, str(exc)
        if measurement:
            measure_frequency(job, item, keyword, metrics)
        with db() as con:
            con.execute('INSERT INTO snapshots (job_id, keyword, results, error, metrics) VALUES (%s,%s,%s,%s,%s)',
                        (identifier, keyword, results, error, Jsonb(metrics) if metrics is not None else None))
    with db() as con:
        con.execute("UPDATE jobs SET status=CASE WHEN cancel_requested THEN 'cancelled' ELSE 'done' END, finished_at=now() WHERE id=%s AND status='running'", (identifier,))


if __name__ == '__main__':
    migrate()
    while True:
        job = next_job()
        if job:
            execute(job)
        if not work_links() and not job:
            time.sleep(0.75)
