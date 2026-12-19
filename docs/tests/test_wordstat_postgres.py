import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from uuid import uuid4

import psycopg
from fastapi import HTTPException
from psycopg import sql
from psycopg.conninfo import make_conninfo

import main
from wordstat import Batch, Research


@unittest.skipUnless(os.getenv('TEST_DATABASE_URL'), 'requires TEST_DATABASE_URL (isolated schema)')
class WordstatBudgetTests(unittest.TestCase):
    def test_concurrent_confirmations_share_a_durable_budget(self):
        dsn = os.environ['TEST_DATABASE_URL']
        name = 'test_wordstat_' + uuid4().hex
        schema = sql.Identifier(name)
        with psycopg.connect(dsn, autocommit=True) as admin:
            admin.execute(sql.SQL('CREATE SCHEMA {}').format(schema))
        try:
            with patch.dict(os.environ, {
                'DATABASE_URL': make_conninfo(dsn, options=f'-csearch_path={name}'),
                'PAID_API_ENABLED': 'true', 'YANDEX_WORDSTAT_API_KEY': 'fixture-key',
                'YANDEX_CLOUD_FOLDER_ID': 'fixture-folder', 'YANDEX_WORDSTAT_MAX_DAILY_REQUESTS': '1',
            }), patch('wordstat.collect', side_effect=HTTPException(502, 'Provider error')) as collect:
                main.migrate()
                main.migrate()
                a, b = (Research(phrase='теннис', report='phrases', approved=True, token=uuid4()) for _ in range(2))

                def run(data):
                    try:
                        main.research_wordstat(data)
                    except HTTPException as exc:
                        return exc.status_code
                    self.fail('expected a simulated provider error or a reservation rejection')

                with ThreadPoolExecutor(max_workers=2) as pool:
                    outcomes = list(pool.map(run, (a, b)))
                self.assertCountEqual(outcomes, [502, 429])
                collect.assert_called_once()
                self.assertEqual(run((a, b)[outcomes.index(502)]), 409)
                self.assertEqual(collect.call_count, 1)
                with main.db() as con:
                    con.execute("UPDATE wordstat_requests SET reserved_at=now()-interval '25 hours'")
                self.assertEqual(run(b), 502)
                with main.db() as con:
                    self.assertEqual(con.execute('SELECT token FROM wordstat_requests').fetchall(), [{'token': b.token}])

                with patch.dict(os.environ, {'YANDEX_WORDSTAT_MAX_DAILY_REQUESTS': '3'}), patch('wordstat.collect_batch') as batch_collect:
                    token = uuid4()
                    too_large = Batch(phrases=['а', 'б', 'в'], max_requests=3, approved=True, token=token)
                    with self.assertRaises(HTTPException) as error:
                        main.research_wordstat_batch(too_large)
                    self.assertEqual(error.exception.status_code, 429)
                    batch_collect.assert_not_called()
                    self.assertEqual(collect.call_count, 2)
                    with main.db() as con:
                        self.assertEqual(con.execute('SELECT token FROM wordstat_requests').fetchall(), [{'token': b.token}])

                    batch = Batch(phrases=['а', 'б'], max_requests=2, approved=True, token=token)
                    main.research_wordstat_batch(batch)
                    with self.assertRaises(HTTPException) as error:
                        main.research_wordstat_batch(batch)
                    self.assertEqual(error.exception.status_code, 409)
                    batch_collect.assert_called_once_with(batch)
                    self.assertEqual(run(Research(phrase='одна', report='phrases', approved=True, token=uuid4())), 429)
                    with main.db() as con:
                        self.assertEqual(con.execute('SELECT count(*) AS n FROM wordstat_requests').fetchone()['n'], 3)
        finally:
            with psycopg.connect(dsn, autocommit=True) as admin:
                admin.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(schema))
