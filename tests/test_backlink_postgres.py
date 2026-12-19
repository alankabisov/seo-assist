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
from internal_link_audit import run_next_audit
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
