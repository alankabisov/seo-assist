"""Single optional lab worker; only the HTTP gateway, not Chrome, can reach the web."""
import gzip
import json
import os
import secrets
import time
from threading import Thread

import httpx
from psycopg.types.json import Jsonb

from backlink_service import db
from backlink_targets import page_url
from backlink_verify import http_client
from browser_gateway import BrowserGateway, GatewayServer
from performance_observations import compare_rendered, summarize_lhr

PROFILE = 'same_host_get_gateway_v1'
MAX_REPORT = 12 << 20


def enabled():
    return os.getenv('LIGHTHOUSE_ENABLED') == 'true'


def measure(gateway, url, device, browser):
    _, host = page_url(url)
    token = secrets.token_hex(32)
    with http_client() as web:
        gate = BrowserGateway(web, host, token)
        gateway.gate = gate
        try:
            with browser.stream('POST', '/run', json={'url': url, 'token': token, 'device': device}) as response:
                if response.status_code != 200:
                    raise ValueError('browser_busy' if response.status_code == 409 else 'browser_unavailable')
                chunks = bytearray()
                for chunk in response.iter_raw():
                    if len(chunks) + len(chunk) > MAX_REPORT:
                        raise ValueError('report_budget')
                    chunks.extend(chunk)
            return json.loads(chunks)
        finally:
            gate.stop()
            gateway.gate = None


def work_once(con, observe):
    row = con.execute("""UPDATE lighthouse_jobs SET status='running', attempts=attempts+1 WHERE id=(
        SELECT id FROM lighthouse_jobs WHERE status='queued' AND due_at<=now() ORDER BY due_at,id
        LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING *""").fetchone()
    con.commit()
    if not row:
        return False
    raw = []
    if row['crawl_id']:
        stored = con.execute('SELECT result FROM internal_link_audits WHERE id=%s', (row['crawl_id'],)).fetchone()
        raw = (stored['result'] or {}).get('checked', []) if stored else []
    previous = {sample['number']: sample['summary'] for sample in con.execute(
        'SELECT number,summary FROM lighthouse_samples WHERE job_id=%s', (row['id'],))}
    con.commit()
    error = None
    for number in range(1, row['samples'] + 1):
        if number in previous:
            continue
        try:
            observation = observe(row['url'], row['device'])
            lhr = observation['lhr']
            browser = observation['browser_version']
            summary = summarize_lhr(lhr, device=row['device'], source='local_lighthouse', browser_version=browser,
                                    gateway={'profile': row['profile'], 'attempted': observation['gateway_attempted'],
                                             'blocked': observation['gateway_blocked']})
            summary['rendered'] = compare_rendered(raw, observation.get('rendered'))
            report = gzip.compress(json.dumps(lhr, ensure_ascii=True, separators=(',', ':')).encode(), mtime=0)
        except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            error = 'lab_measurement_unavailable'
            break
        con.execute('INSERT INTO lighthouse_samples(job_id,number,summary,report_gzip) VALUES (%s,%s,%s,%s)',
                    (row['id'], number, Jsonb(summary), report))
        con.commit()
        previous[number] = summary
    if error and row['attempts'] < 2:
        con.execute("UPDATE lighthouse_jobs SET status='queued', due_at=now()+interval '1 minute', error=%s WHERE id=%s", (error, row['id']))
    else:
        successes = sum(1 for result in previous.values() if not result['runtime_error'] and result['metrics'])
        state = 'done' if successes == row['samples'] else 'partial' if successes else 'failed'
        if not error and state != 'done':
            error = 'lighthouse_report_has_no_measurement'
        con.execute('UPDATE lighthouse_jobs SET status=%s, finished_at=now(), error=%s WHERE id=%s', (state, error, row['id']))
    con.commit()
    return True


def maintenance(con):
    con.execute("UPDATE lighthouse_jobs SET status='failed',error='queue_expired',finished_at=now() WHERE status='queued' AND created_at<now()-interval '1 day'")
    con.execute("UPDATE lighthouse_samples SET report_gzip=NULL WHERE report_gzip IS NOT NULL AND observed_at<now()-interval '14 days'")
    con.commit()


def worker():
    if not enabled():
        return
    with db() as con:
        if not con.execute('SELECT pg_try_advisory_lock(45011) AS ok').fetchone()['ok']:
            return
        con.execute("""UPDATE lighthouse_jobs SET status=CASE WHEN attempts<2 THEN 'queued' ELSE 'failed' END,
                    finished_at=CASE WHEN attempts>=2 THEN now() END,error='worker_interrupted' WHERE status='running'""")
        con.commit()
        with GatewayServer('/ipc/fetch.sock') as gateway, httpx.Client(
                transport=httpx.HTTPTransport(uds='/ipc/runner.sock'), base_url='http://lighthouse', timeout=83, trust_env=False) as browser:
            servicing = Thread(target=gateway.serve_forever, daemon=True)
            servicing.start()
            hourly_at = 0
            try:
                while True:
                    if time.monotonic() >= hourly_at:
                        maintenance(con)
                        hourly_at = time.monotonic() + 3600
                    if not work_once(con, lambda url, device: measure(gateway, url, device, browser)):
                        time.sleep(3)
            finally:
                gateway.shutdown()
                servicing.join(timeout=3)


if __name__ == '__main__':
    worker()
