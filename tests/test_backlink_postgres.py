import csv
import io
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
import psycopg
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb

import main
from backlink_providers import BacklinkProviderRegistry, MockBacklinkProvider, SERankingProvider
from backlink_service import work_once
from backlink_verify import schedule
from internal_link_audit import run_next_audit, schedule_audits
from providers import SOURCE
from test_backlinks import SRC, TARGET, VENDOR


@unittest.skipUnless(os.getenv('TEST_DATABASE_URL'), 'requires TEST_DATABASE_URL (isolated schema)')
class BacklinkDatabaseTests(unittest.TestCase):
    def setUp(self):
        dsn, schema = os.environ['TEST_DATABASE_URL'], 'link_test_' + uuid4().hex
        with psycopg.connect(dsn, autocommit=True) as con:
            con.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
        self.addCleanup(self.drop, dsn, schema)
        env = patch.dict(os.environ, {'DATABASE_URL': make_conninfo(dsn, options=f'-csearch_path={schema}'), 'PAID_API_ENABLED': 'true',
                                      'BACKLINK_PROVIDER': 'se_ranking', 'BACKLINK_API_MONTHLY_CREDIT_LIMIT': '5',
                                      'BACKLINK_PROJECT_MONTHLY_CREDIT_LIMIT': '3', 'BACKLINK_RETENTION_DAYS': '7',
                                      'BACKLINK_MAX_RECORDS_PER_REQUEST': '10', 'BACKLINK_MAX_RECORDS_PER_ANALYSIS': '50',
                                      'BACKLINK_VERIFY_ENABLED': 'true'})
        env.start()
        self.addCleanup(env.stop)
        self.client = TestClient(main.app)

    @staticmethod
    def drop(dsn, schema):
        with psycopg.connect(dsn, autocommit=True) as con:
            con.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))

    def test_migrate_and_preserve_crawler_evidence(self):
        migrations = Path(main.__file__).with_name('migrations')
        with main.db() as con:
            con.execute('CREATE TABLE schema_versions (name text PRIMARY KEY)')
            for path in sorted(migrations.glob('00[1-4]*.sql')):
                con.execute(path.read_text())
                con.execute('INSERT INTO schema_versions VALUES (%s)', (path.name,))
            preserved = con.execute("""INSERT INTO backlink_verifications(domain,source_url,source_host,source,status,evidence)
                VALUES ('example.ru',%s,'news.example','webmaster_export','reported','[{"archive":"evidence"}]') RETURNING id""", (SRC,)).fetchone()['id']
        main.migrate()
        main.migrate()
        project = '/' + str(main.create(main.Scope(domain='example.ru'))['id'])
        path = '/api/v1/projects' + project + '/links'
        history = self.client.get(path + '/monitors').json()['items']
        self.assertEqual((history[0]['id'], history[0]['evidence']), (preserved, [{'archive': 'evidence'}]))
        self.assertEqual(self.client.get('/api/v1/backlinks/data-sources').status_code, 404)
        added = self.client.post(path + '/monitors', json={'source_url': SRC, 'target_url': TARGET, 'interval_hours': 24})
        self.assertEqual(added.status_code, 202)
        self.assertEqual(self.client.post(path + '/monitors', json={'source_url': SRC, 'target_url': 'https://other.ru/'}).status_code, 422)
        sibling = main.create(main.Scope(domain='example.ru', device='mobile'))['id']
        sibling_path = f'/api/v1/projects/{sibling}/links'
        sibling_history = self.client.get(sibling_path + '/monitors').json()['items']
        self.assertEqual([row['monitor_id'] for row in sibling_history], [added.json()['id'], None])
        self.assertEqual(sibling_history[-1]['id'], preserved)
        updated = self.client.post(sibling_path + '/monitors', json={'source_url': SRC, 'target_url': TARGET, 'interval_hours': 48})
        self.assertEqual(updated.json()['id'], added.json()['id'])
        audit_job = self.client.post(path + '/internal-audit', json={})
        self.assertEqual(audit_job.status_code, 202)
        self.assertEqual(self.client.post(sibling_path + '/internal-audit', json={}).json()['id'], audit_job.json()['id'])
        brand_path = path + '/mentions'
        self.assertEqual(self.client.post(brand_path, json={'brand': 'SEO Assist'}).status_code, 202)
        with main.db() as con:
            self.assertEqual(con.execute('SELECT count(*) AS n FROM backlink_control').fetchone()['n'], 1)
            # The two crawls share the existing local queue but have separate reports.
            for source, url in ((SOURCE, SRC), ('demo', 'https://no-example.test/')):
                identifier = uuid4()
                con.execute('''INSERT INTO jobs(id,project_id,mode,status,requests,keywords,token,source)
                    VALUES (%s,%s,%s,'done',1,'[]',%s,%s)''',
                            (identifier, sibling, 'live' if source == SOURCE else 'demo', uuid4(), source))
                con.execute('INSERT INTO snapshots(job_id,keyword,results) VALUES (%s,%s,%s)',
                            (identifier, 'SEO Assist отзывы', Jsonb([{'url': url}])))
            con.execute("UPDATE link_monitors SET next_due=now()-interval '1 second' WHERE id=%s", (added.json()['id'],))
            schedule(con)
            self.assertEqual(con.execute('SELECT count(*) AS n FROM backlink_verifications WHERE monitor_id=%s',
                                         (added.json()['id'],)).fetchone()['n'], 1)
            with patch('internal_link_audit.run_audit', return_value={'pages': []}), patch('brand_mentions.verify_mentions',
                    side_effect=lambda candidates, *_: {'checked': [{'domain': 'news.example', **row} for row in candidates]}) as verify:
                self.assertTrue(run_next_audit(con))
                self.assertTrue(run_next_audit(con))
                self.assertEqual([row['source_url'] for row in verify.call_args[0][0]], [SRC])
            mentions = self.client.get(brand_path).json()
            self.assertEqual(mentions['result']['checked'][0]['source_url'], SRC)
            self.assertEqual(self.client.get(sibling_path + '/mentions').json(), mentions)

    def test_audit_queue_history_project_scope_and_exports(self):
        main.migrate()
        def path(domain):
            return f"/api/v1/projects/{main.create(main.Scope(domain=domain))['id']}/links/internal-audit"
        own, other = path('audit.example'), path('other.example')
        with patch.dict(os.environ, {'BACKLINK_VERIFY_ENABLED': 'false'}):
            self.assertEqual(self.client.post(own, json={}).status_code, 409)
        job = self.client.post(own, json={})
        self.assertEqual(job.status_code, 202)
        run_id = job.json()['id']
        query = f'?run_id={run_id}'
        self.assertEqual(self.client.get(own + '/export' + query).status_code, 409)
        addresses = [(None, None, None, None, ('93.184.216.34', 443))]
        calls = []
        def fetch(request):
            calls.append(request.url.path)
            body = {'/robots.txt': 'User-agent: *', '/sitemap.xml': '<urlset/>', '/': '<html lang="ru"><body><h1>Page</h1></body></html>'}
            return httpx.Response(200, headers={'Content-Type': 'text/html'}, stream=httpx.ByteStream(body[request.url.path].encode()))
        with main.db() as con, patch('backlink_verify.socket.getaddrinfo', return_value=addresses), \
             patch('backlink_verify.time.sleep'), patch('internal_link_audit.http_client', return_value=httpx.Client(transport=httpx.MockTransport(fetch))):
            self.assertTrue(run_next_audit(con))
            self.assertFalse(run_next_audit(con))
        self.assertEqual(calls, ['/robots.txt', '/', '/sitemap.xml'])
        saved = self.client.get(own + query).json()
        self.assertEqual(saved, self.client.get(own).json())
        self.assertEqual(saved['status'], 'done')
        self.assertEqual(self.client.get(own + '/history').json()[0]['id'], run_id)
        self.assertEqual(self.client.get(own + f'/history?before={run_id}').json(), [])
        self.assertEqual(self.client.get(other + '/history').json(), [])
        self.assertEqual(self.client.get(other + query).status_code, 404)
        self.assertEqual(self.client.get(other + '/export' + query).status_code, 404)
        data = self.client.get(own + '/export' + query)
        self.assertIn('attachment', data.headers['content-disposition'])
        self.assertEqual(saved['result'], data.json()['result'])
        csv_data = self.client.get(own + '/export' + query + '&format=csv')
        issues = list(csv.DictReader(io.StringIO(csv_data.text)))
        title_issue = next(row for row in issues if row['rule_id'] == 'ONPAGE.TITLE_MISSING')
        self.assertEqual((title_issue['status'], title_issue['url']), ('fail', 'https://audit.example/'))
        self.assertEqual(len(issues), sum(len(r['findings']) for r in saved['result']['technical']['rules']))

    def test_audit_schedule_claims_once_and_compares_completed_runs(self):
        main.migrate()
        project = main.create(main.Scope(domain='audit.example'))['id']
        other = main.create(main.Scope(domain='other.example'))['id']
        parent = f'/api/v1/projects/{project}/links/internal-audit'
        sibling = main.create(main.Scope(domain='audit.example', device='mobile'))['id']
        self.assertEqual(self.client.post(parent + '/schedule', json={'interval_hours': 12}).status_code, 422)
        self.assertEqual(self.client.post(parent + '/schedule', json={'interval_hours': 48}).json()['interval_hours'], 48)
        self.assertEqual(self.client.get(f'/api/v1/projects/{sibling}/links/internal-audit/schedule').json()['interval_hours'], 48)
        with main.db() as con:
            con.execute('UPDATE site_audit_schedules SET next_due=now()')
            schedule(con)
            schedule_audits(con)
            schedule_audits(con)
            row = con.execute("SELECT id,status FROM internal_link_audits WHERE project_id=%s", (project,)).fetchall()
            self.assertEqual(len(row), 1)
            first_id = row[0]['id']
            self.assertEqual(row[0]['status'], 'queued')
            con.execute("UPDATE internal_link_audits SET status='done',finished_at=now(),result='{}' WHERE id=%s", (first_id,))
            second_id = con.execute("INSERT INTO internal_link_audits(project_id,status,result) VALUES (%s,'done','{}') RETURNING id", (project,)).fetchone()['id']
        response = self.client.get(parent + f'/compare?run_id={second_id}').json()
        self.assertEqual((response['baseline_id'], response['comparison']['reason']), (first_id, 'missing_technical_report'))
        self.assertEqual(self.client.get(f'/api/v1/projects/{other}/links/internal-audit/compare?run_id={second_id}').status_code, 404)
        self.assertIsNone(self.client.post(parent + '/schedule', json={'interval_hours': None}).json()['next_due'])

    def test_external_evidence_explicit_refresh_cache_and_domain_scope(self):
        main.migrate()
        path = lambda domain: f"/api/v1/projects/{main.create(main.Scope(domain=domain))['id']}/audit-sources"
        own, outside = path('audit.example'), path('outside.example')
        evidence = {'source': 'crux', 'status': 'done', 'evidence': {'kind': 'field', 'p75': {'inp_ms': 123}}}
        with patch.dict(os.environ, {'AUDIT_ENRICHMENT_ENABLED': 'false', 'CRUX_API_KEY': 'offline-test'}), \
             patch('audit_sources_api.collect', return_value=evidence) as collect:
            self.assertFalse(self.client.get(own).json()['enabled'])
            self.assertEqual(self.client.post(own, json={'source': 'crux'}).status_code, 409)
            collect.assert_not_called()
            with patch.dict(os.environ, {'AUDIT_ENRICHMENT_ENABLED': 'true'}):
                self.assertEqual(self.client.post(own, json={'source': 'crux', 'url': 'https://outside.example/'}).status_code, 422)
                self.assertEqual(self.client.post(own, json={'source': 'crux', 'url': 'https://audit.example/?query=test'}).status_code, 422)
                collect.assert_not_called()
                row = self.client.post(own, json={'source': 'crux'}).json()
                self.assertEqual(row['evidence'], evidence)
                self.assertEqual(self.client.post(own, json={'source': 'crux'}).json(), row)
                collect.assert_called_once_with('crux', 'https://audit.example/', 'mobile', project_host='audit.example')
                self.assertEqual(self.client.get(outside).json()['items'], [])
            self.assertEqual(self.client.get(own).json()['items'], [row])

    def test_host_visibility_and_paid_dr_use_distinct_cached_observations(self):
        main.migrate()
        pid = main.create(main.Scope(domain='audit.example'))['id']
        path = f'/api/v1/projects/{pid}/audit-sources'
        env = {'AUDIT_ENRICHMENT_ENABLED': 'true', 'PAID_API_ENABLED': 'false', 'AHREFS_API_KEY': 'offline-test',
               'YANDEX_WEBMASTER_ACCESS_TOKEN': 'offline-yandex', 'YANDEX_WEBMASTER_HOST_ID': 'https:audit.example:443',
               'YANDEX_WEBMASTER_USER_ID': '1'}
        rating = {'source': 'ahrefs_dr', 'confirm_paid': True}
        with patch.dict(os.environ, env), patch('audit_sources_api.collect', return_value={'status': 'done'}) as fetch:
            self.assertEqual(self.client.post(path, json=rating).status_code, 409)
            fetch.assert_not_called()
            yandex = self.client.post(path, json={'source': 'yandex_visibility', 'url': 'https://audit.example/child'}).json()
            fetch.assert_called_once_with('yandex_visibility', 'https://audit.example/', 'desktop', project_host='audit.example')
            fetch.reset_mock()
            with patch.dict(os.environ, {'PAID_API_ENABLED': 'true'}):
                self.assertEqual(self.client.post(path, json={'source': 'ahrefs_dr'}).status_code, 422)
                self.assertEqual(self.client.post(path, json=rating | {'url': 'https://other.example/'}).status_code, 422)
                self.assertEqual(self.client.post(path, json=rating | {'url': 'https://audit.example/?token=test'}).status_code, 422)
                fetch.assert_not_called()
                first = self.client.post(path, json=rating | {'url': 'http://audit.example/details'}).json()
                self.assertEqual(self.client.post(path, json=rating).json(), first)
                fetch.assert_called_once_with('ahrefs_dr', 'https://audit.example/', 'desktop', project_host='audit.example')
            self.assertEqual(self.client.get(path).json()['items'], [first, yandex])

    def test_queue_credit_cache_filter_and_source_switch(self):
        main.migrate()
        names = ['example.ru', 'second.ru', 'third.ru']
        paths = [f"/api/v1/projects/{main.create(main.Scope(domain=name))['id']}/links" for name in names]
        calls = []
        def upstream(request):
            calls.append(request)
            row = VENDOR | {'url_to': 'https://' + request.url.params['target'] + '/page'}
            return httpx.Response(200, json={'backlinks': [row, row | {'url_from': 'https://news.example/second', 'nofollow': True}]})

        with patch.dict(BacklinkProviderRegistry.providers, {'se_ranking': lambda: SERankingProvider('mock-only', retries=0,
                                                                                                    transport=httpx.MockTransport(upstream)),
                                                            'mock': lambda: MockBacklinkProvider({})}):
            report = {'report': 'backlinks', 'records': 3}
            self.assertEqual(self.client.get(paths[0] + '/report?report=backlinks&records=3').json()['status'], 'not_fetched')
            self.assertEqual(self.client.post(paths[0] + '/estimate', json=report).json()['max_credits'], 3)
            self.assertFalse(calls)
            payload = {**report, 'max_credits': 3, 'approved': True}
            with ThreadPoolExecutor(max_workers=2) as executor:
                responses = list(executor.map(lambda path: self.client.post(path + '/refresh', json={**payload, 'token': str(uuid4())}), paths[:2]))
            self.assertEqual(sorted(res.status_code for res in responses), [202, 409])
            index = next(i for i, res in enumerate(responses) if res.status_code == 202)
            path, outsider = paths[index], paths[1 - index]
            job_id = responses[index].json()['id']
            self.assertEqual(self.client.get(outsider + '/jobs/' + job_id).status_code, 404)
            self.assertEqual(self.client.post(outsider + '/refresh', json={**payload, 'token': str(uuid4()), 'target': names[index]}).status_code, 429)
            sibling_id = main.create(main.Scope(domain=names[index], device='mobile'))['id']
            sibling = f'/api/v1/projects/{sibling_id}/links'
            self.assertEqual(self.client.get(sibling + '/jobs/' + job_id).json()['id'], job_id)
            self.assertEqual(self.client.post(sibling + '/refresh', json={**payload, 'token': str(uuid4())}).json()['id'], job_id)
            self.assertTrue(work_once())
            self.assertEqual(len(calls), 1)
            self.assertEqual(self.client.get(path + '/jobs/' + job_id).json()['charged'], 2)
            result = self.client.get(path + '/report?report=backlinks&records=3&limit=1').json()
            self.assertEqual((result['loaded'], result['next_offset']), (2, 1))
            nofollow = self.client.get(path + '/report?report=backlinks&records=3&follow=nofollow').json()
            self.assertEqual(nofollow['filtered'], 1)
            self.assertIn(b"'=example", self.client.get(path + '/report?report=backlinks&records=3&format=csv').content)
            self.assertEqual(self.client.get(outsider + f'/report?report=backlinks&records=3&target={names[index]}').json()['status'], 'not_fetched')
            self.assertEqual(self.client.post(sibling + '/refresh', json={**payload, 'token': str(uuid4())}).json()['status'], 'cached')
            self.assertEqual(self.client.get(sibling + '/capabilities').json()['usage']['available'], 1)
            self.assertEqual(self.client.post(sibling + '/refresh', json={**payload, 'token': str(uuid4()), 'target': 'other.ru'}).status_code, 409)
            with main.db() as con:
                # Older versions stored reports on whichever search profile was active.
                con.execute('UPDATE link_reports SET project_id=%s', (sibling_id,))
            self.assertEqual(self.client.get(path + '/report?report=backlinks&records=3&limit=1').json(), result)
            token = str(uuid4())
            next_job = self.client.post(outsider + '/refresh', json={**payload, 'token': token}).json()['id']
            self.assertEqual(self.client.post(outsider + '/refresh', json={**payload, 'token': token}).json()['id'], next_job)
            with patch('backlink_service.time.sleep') as sleeper:
                self.assertTrue(work_once())
                self.assertGreater(sleeper.call_args[0][0], 0)
            self.assertEqual(len(calls), 2)
            with patch.dict(os.environ, {'BACKLINK_PROVIDER': 'mock'}):
                self.assertEqual(self.client.get(path + '/report?report=backlinks&records=3').json()['status'], 'not_fetched')
                self.assertIn('referring_domains', self.client.get(path + '/capabilities').json()['reports'])
            with main.db() as con:
                con.execute("UPDATE link_reports SET expires_at=now()-interval '1 second'")
            self.assertEqual(self.client.get(path + '/report?report=backlinks&records=3').json()['status'], 'not_fetched')
            self.assertFalse(work_once())
            with main.db() as con:
                self.assertEqual(con.execute('SELECT count(*) AS n FROM link_reports').fetchone()['n'], 0)
