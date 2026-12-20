import os
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg
from fastapi import HTTPException
from psycopg import sql
from psycopg.conninfo import make_conninfo

import main
import worker
from test_keyword_measurements import ENV


@unittest.skipUnless(os.getenv('TEST_DATABASE_URL'), 'requires TEST_DATABASE_URL (isolated schema)')
class KeywordMeasurementsTests(unittest.TestCase):
    def setUp(self):
        dsn = os.environ['TEST_DATABASE_URL']
        schema = 'test_measure_' + uuid4().hex
        self.identifier = sql.Identifier(schema)
        with psycopg.connect(dsn, autocommit=True) as admin:
            admin.execute(sql.SQL('CREATE SCHEMA {}').format(self.identifier))
        self.addCleanup(self.drop_schema, dsn)
        self.enterContext(patch.dict(os.environ, {**ENV, 'DATABASE_URL': make_conninfo(dsn, options=f'-csearch_path={schema}')}))
        main.migrate()
        main.migrate()

    def drop_schema(self, dsn):
        with psycopg.connect(dsn, autocommit=True) as admin:
            admin.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(self.identifier))

    def test_yandex_combined_run_saves_both_sources_and_respects_budget(self):
        data = main.MeasurementRun(domain='example.net', engine='yandex', region='213', device='all',
                                   keywords=['ремонт', 'хлеб', 'РЕМОНТ'], token=uuid4(), approved=True,
                                   calls={'yandex': 2, 'google': 0, 'wordstat': 2})
        with patch.dict(os.environ, {'YANDEX_WORDSTAT_MAX_DAILY_REQUESTS': '1'}):
            with self.assertRaises(HTTPException) as error:
                main.create_measurement(data)
            self.assertEqual(error.exception.status_code, 429)
            self.assertEqual(main.projects(), [])
        job = main.create_measurement(data)
        self.assertEqual(main.create_measurement(data)['id'], job['id'])
        saved = worker.next_job()
        self.assertEqual((saved['id'], saved['requests']), (job['id'], 2))
        with patch('worker.collect', side_effect=[[{'host': 'example.net', 'rank': 1}], ValueError('Search unavailable')]) as rank, \
             patch('wordstat.frequency', side_effect=[HTTPException(502, 'Wordstat unavailable'), 0]) as volume:
            worker.execute(saved)
            self.assertEqual(len(rank.call_args_list), 2)
            volume.assert_any_call('ремонт', 'all', '213')
        project_id = job['project']['id']
        out = main.project_measurements(project_id)
        self.assertEqual(out['run']['status'], 'done')
        first, last = out['rows']
        self.assertEqual((first['position'], first['wordstat_count'], first['wordstat_error']), (1, None, 'Wordstat unavailable'))
        self.assertEqual((last['position_error'], last['wordstat_count']), ('Search unavailable', 0))
        self.assertEqual(main.project_report(project_id)['rows'][0]['rank'], 1)
        self.assertEqual(main.project_measurements(project_id, job['id'])['rows'], out['rows'])
        with main.db() as con:
            self.assertEqual(con.execute('SELECT count(*) AS n FROM wordstat_requests').fetchone()['n'], 2)

    def test_google_uses_verified_source_and_yandex_country_for_frequency(self):
        data = main.MeasurementRun(domain='example.net', engine='google', region='rus', device='all', keywords=['ремонт'],
                                   token=uuid4(), approved=True, calls={'yandex': 0, 'google': 1, 'wordstat': 1})
        job = main.create_measurement(data)
        queued = worker.next_job()
        with patch('worker.collect') as yandex, patch('wordstat.frequency', return_value=19) as volume, \
             patch('google_console.position', return_value=7.25) as position:
            worker.execute(queued)
            yandex.assert_not_called()
            volume.assert_called_once_with('ремонт', 'all', '225')
            self.assertEqual(position.call_args.args[-1], 'sc-domain:example.net')
        result = main.project_measurements(job['project']['id'])
        self.assertEqual(result['run']['source'], 'google_search_console')
        self.assertEqual((result['rows'][0]['position'], result['rows'][0]['wordstat_count']), (7.25, 19))
        self.assertEqual(main.project_report(job['project']['id'])['covered'], 0)
