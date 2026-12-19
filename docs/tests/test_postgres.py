import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import psycopg
from fastapi import HTTPException
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb

import main
import worker
from providers import SOURCE


@unittest.skipUnless(os.getenv('TEST_DATABASE_URL'), 'requires TEST_DATABASE_URL (isolated schema)')
class PostgresTests(unittest.TestCase):
    def test_migration_reservation_worker_and_matched_panel(self):
        dsn = os.environ['TEST_DATABASE_URL']
        schema = 'test_' + uuid4().hex
        with psycopg.connect(dsn, autocommit=True) as admin:
            admin.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
            self.addCleanup(self.drop_schema, dsn, schema)
        config = {'DATABASE_URL': make_conninfo(dsn, options=f'-csearch_path={schema}'),
                  'PAID_API_ENABLED': 'true', 'YANDEX_CLOUD_FOLDER_ID': 'test', 'YANDEX_SEARCH_API_KEY': 'test',
                  'YANDEX_SEARCH_MAX_DAILY_REQUESTS': '2'}
        with patch.dict('os.environ', config), patch('providers.httpx.stream') as network:
            historical, duplicate, example = uuid4(), uuid4(), uuid4()
            stale, archived, old_live = uuid4(), uuid4(), uuid4()
            with main.db() as con:
                path = Path(main.__file__).with_name('migrations') / '001.sql'
                con.execute(path.read_text())
                con.execute('CREATE TABLE schema_versions (name text PRIMARY KEY)')
                con.execute('INSERT INTO schema_versions VALUES (%s)', (path.name,))
                con.execute("INSERT INTO projects (id,domain,keywords,engine,device,region) VALUES (%s,'target.example',%s,'yandex','desktop','')",
                            (historical, Jsonb(['alpha'])))
                con.execute("INSERT INTO projects VALUES (%s,'target.example',%s,'yandex','desktop','',now() - interval '1 day')",
                            (duplicate, Jsonb(['alpha', 'beta'])))
                con.execute("INSERT INTO projects (id,domain,keywords,engine,device,region) VALUES (%s,'edumaia.ru',%s,'google','desktop','')",
                            (example, Jsonb(['егэ математика профиль'])))
                for identifier, status in ((stale, 'queued'), (archived, 'done')):
                    con.execute("INSERT INTO jobs (id,project_id,mode,status,requests,keywords,token) VALUES (%s,%s,'live',%s,2,%s,%s)",
                                (identifier, duplicate, status, Jsonb(['alpha', 'beta']), uuid4()))
                con.execute('INSERT INTO snapshots (job_id,keyword,results) VALUES (%s,%s,%s)', (archived, 'alpha', Jsonb([])))
                source_migration = path.with_name('002_job_sources.sql')
                con.execute(source_migration.read_text())
                con.execute('INSERT INTO schema_versions VALUES (%s)', (source_migration.name,))
                con.execute('''INSERT INTO jobs (id,project_id,mode,source,status,finished_at,requests,keywords,token)
                    VALUES (%s,%s,'live',%s,'done',now() - interval '2 days',1,%s,%s)''',
                            (old_live, duplicate, SOURCE, Jsonb(['alpha']), uuid4()))
                con.execute('INSERT INTO snapshots (job_id,keyword,results) VALUES (%s,%s,%s)',
                            (old_live, 'alpha', Jsonb([{'host': 'old.example', 'rank': i} for i in range(1, 11)])))
            main.migrate()
            main.migrate()
            self.assertEqual(main.get_job(stale)['status'], 'failed')
            self.assertTrue(main.get_project(example)['hidden'])
            self.assertEqual(main.get_project(duplicate)['canonical_id'], historical)
            self.assertEqual(main.get_project(historical)['keywords'], ['alpha', 'beta'])
            self.assertEqual(main.create(main.Scope(domain='https://TARGET.example/path'))['id'], historical)
            self.assertIn(archived, [item['id'] for item in main.job_history(historical, 'archive')])
            self.assertEqual(main.project_report(historical, 'archive', archived)['covered'], 1)
            self.assertEqual(main.project_report(historical, 'archive')['covered'], 1)
            self.assertEqual(main.get_job(old_live)['requested_depth'], 10)
            old_report = main.project_report(historical, 'live', old_live)
            self.assertEqual((old_report['requested_depth'], old_report['rows'][0]['state']), (10, 'outside_top_10'))
            self.assertEqual(main.job_history(historical, 'live')[0]['requested_depth'], 10)
            with self.assertRaises(HTTPException) as error:
                main.project_report(historical, 'live', archived)
            self.assertEqual(error.exception.status_code, 404)
            another = main.create(main.Scope(domain='second.example', keywords=['alpha', 'beta'], region='213'))['id']
            google = main.create(main.Scope(domain='second.example', keywords=['alpha'], engine='google', region='1011969'))['id']
            self.assertEqual({p['id']: (p['region'], p['region_name']) for p in main.projects()}, {
                historical: ('', None), another: ('213', 'Москва'), google: ('1011969', 'Moscow, Moscow, Russia'),
            })
            for project_id, approved, maximum in ((historical, False, 2), (historical, True, 1), (google, True, 1)):
                with self.assertRaises(HTTPException) as error:
                    main.create_job(project_id, main.Run(mode='live', token=uuid4(), approved=approved, max_requests=maximum))
                self.assertEqual(error.exception.status_code, 409)

            def reserve(project_id):
                approval = main.Run(mode='live', token=uuid4(), approved=True, max_requests=2)
                try:
                    job = main.create_job(project_id, approval)
                except HTTPException as exc:
                    return exc.status_code
                self.assertEqual(main.create_job(project_id, approval)['id'], job['id'])
                return job

            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(reserve, (historical, another)))
            self.assertEqual(results.count(409), 1)
            job = next(row for row in results if isinstance(row, dict))
            self.assertEqual((job['source'], job['requests'], job['requested_depth']), (SOURCE, 2, 100))
            claimed = worker.next_job()
            self.assertEqual(claimed['id'], job['id'])
            item = job['project_id']
            host = main.get_project(item)['domain']
            rows = [{'host': host if i == 23 else 'rival.example', 'rank': i} for i in range(1, 101)]
            with patch('worker.collect', side_effect=[rows, []]) as collect:
                worker.execute(claimed)
                self.assertEqual([call.args[-1] for call in collect.call_args_list], [100, 100])
            checked = main.project_report(item, 'live')
            self.assertEqual((checked['covered'], checked['requested_depth'], checked['rows'][0]['rank']), (2, 100, 23))
            newer = uuid4()
            with main.db() as con:
                con.execute('''INSERT INTO jobs (id,project_id,mode,source,status,finished_at,requests,keywords,token)
                               VALUES (%s,%s,'live',%s,'cancelled',now(),2,%s,%s)''', (newer, item, SOURCE, Jsonb(['alpha', 'beta']), uuid4()))
                con.execute('INSERT INTO snapshots (job_id,keyword,error) VALUES (%s,%s,%s)', (newer, 'alpha', 'quota'))
            latest = main.project_report(item, 'live')
            self.assertEqual((latest['source'], latest['job_id'], latest['covered']), (SOURCE, newer, 0))
            self.assertEqual([row['state'] for row in latest['rows']], ['error', 'no_snapshot'])
            self.assertEqual(main.project_report(item, 'live', job['id'])['covered'], 2)
            exported = main.export(item, 'live', job['id']).body
            self.assertIn(b'returned_depth,requested_depth', exported)
            self.assertIn(f'{SOURCE},100,100'.encode(), exported)

            with ThreadPoolExecutor(max_workers=2) as pool:
                created = list(pool.map(lambda key: main.create(main.Scope(domain='concurrent.example', keywords=[key])), ('alpha', 'beta')))
            profile_id = created[0]['id']
            self.assertEqual(created[1]['id'], profile_id)
            self.assertCountEqual(main.get_project(profile_id)['keywords'], ['alpha', 'beta'])
            self.assertNotEqual(main.create(main.Scope(domain='concurrent.example', device='mobile'))['id'], profile_id)
            self.assertNotEqual(main.create(main.Scope(domain='concurrent.example', region='213'))['id'], profile_id)
            restored = main.create(main.Scope(domain='edumaia.ru', engine='google'))
            self.assertEqual(restored['id'], example)
            self.assertFalse(restored['hidden'])
            network.assert_not_called()

    @staticmethod
    def drop_schema(dsn, schema):
        with psycopg.connect(dsn, autocommit=True) as admin:
            admin.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
