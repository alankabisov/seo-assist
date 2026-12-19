"""Requires existing PostgreSQL and a disposable ClickHouse database (see docs)."""
import gzip
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from backlink_etl import Paused, import_phase, validate_topology
from backlink_store import ch, drop_generation, init_index, neighbors, select
from main import app, db, migrate


@unittest.skipUnless(os.getenv('RUN_BACKLINK_INTEGRATION') == 'true', 'requires opt-in isolated ClickHouse database')
class GraphIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not os.getenv('BACKLINK_CH_DATABASE', '').startswith('test_'):
            raise ValueError('use a disposable test_* ClickHouse database')
        cls.schema = 'test_backlinks_' + uuid4().hex
        with db() as con:
            con.execute(f'CREATE SCHEMA {cls.schema}')
        cls.env = patch.dict(os.environ, {'PGOPTIONS': f'-c search_path={cls.schema}', 'BACKLINK_RESERVE_GIB': '0', 'BACKLINK_MAX_STORAGE_GIB': '2'})
        cls.env.start()
        migrate()
        init_index()

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        with db() as con:
            con.execute(f'DROP SCHEMA {cls.schema} CASCADE')

    def row(self, release, period, vertices, edges):
        stats = {'domain': {'nodes': len(vertices), 'arcs': len(edges)}}
        index = f'https://data.commoncrawl.org/projects/hyperlinkgraph/{release}/index.html'
        assets = [{'url': index.replace('index.html', f'{role}.txt.gz'), 'role': role} for role in ('vertices','edges','ranks')]
        manifest = {'domain': {'index': assets, 'selected': assets}}
        with db() as con:
            con.execute('''INSERT INTO backlink_releases(release_id,crawl_ids,index_url,period_end,stats,manifest)
                VALUES (%s,'[]',%s,%s,%s,%s)''', (release, index, period, Jsonb(stats), Jsonb(manifest)))
        row = dict(release_id=release, stats=stats, manifest=manifest)
        data = {
            'vertices': ''.join(f'{i}\t{".".join(reversed(name.split(".")))}\n' for i, name in enumerate(vertices)),
            'edges': ''.join(f'{a}\t{b}\n' for a, b in edges),
            'ranks': ''.join(f'{i+1}\t{90-i}\t{i+1}\t{.025/(i+1)}\t{".".join(reversed(name.split(".")))}\n' for i, name in enumerate(vertices)),
        }
        return row, data

    def load(self, row, data, *, force=False, pause=False):
        with TemporaryDirectory() as folder:
            paths = {role: Path(folder) / f'{role}.gz' for role in data}
            for role, path in paths.items():
                path.write_bytes(gzip.compress(data[role].encode()))
            def download(asset, _):
                if pause and asset.role == 'edges':
                    raise Paused()
                return paths[asset.role]
            with patch('backlink_etl.ROOT', Path(folder)), patch('backlink_etl.download', side_effect=download):
                for phase in ('topology','ranks'):
                    import_phase(row, 'domain', phase, workers=1, batch_size=2, force=force, keep=True)

    def test_publication_history_api_resume_and_dedup(self):
        start_row, start_data = self.row('old-graph', '2025-02-01', ['a.ru','example.ru','b.ru','other.ru','c.ru'], [(0,1),(0,3),(2,1),(4,3)])
        end_row, end_data = self.row('new-graph', '2025-03-01', ['c.ru','other.ru','b.ru','a.ru','example.ru'], [(0,4),(2,1),(3,4),(3,1),(4,3)])
        self.load(start_row, start_data)
        with self.assertRaises(Paused):
            self.load(end_row, end_data, pause=True)
        with TestClient(app) as client:
            old = client.get('/api/v1/backlinks/overview?domain=example.ru')
            self.assertEqual(old.status_code, 200, old.text)
            self.assertEqual(old.json()['snapshot']['release_id'], 'old-graph')
            self.load(end_row, end_data)
            self.load(end_row, end_data)
            bad = {**end_data, 'edges': '0\t4\n0\t4\n2\t1\n3\t1\n4\t3\n'}
            with self.assertRaisesRegex(ValueError, 'duplicate'):
                self.load(end_row, bad, force=True)
            for view, want in [('referring-domains', ['c.ru','a.ru']), ('outgoing',['a.ru']), ('new',['c.ru']), ('lost',['b.ru'])]:
                result = client.get(f'/api/v1/backlinks/{view}?domain=example.ru')
                self.assertEqual(result.status_code, 200, result.text)
                self.assertCountEqual([r['name'] for r in result.json()['items']], want)
            authority = client.get('/api/v1/backlinks/authority?domain=example.ru').json()['authority']['score']
            self.assertTrue(0 <= authority <= 100)
            result = client.get('/api/v1/backlinks/referring-domains?domain=example.ru&limit=1').json()
            self.assertEqual(result['items'][0]['name'], 'c.ru')
            next_ = client.get('/api/v1/backlinks/referring-domains', params={'domain':'example.ru','limit':1,'after':result['next_cursor']}).json()
            self.assertEqual(next_['items'][0]['name'], 'a.ru')
            response = client.get('/api/v1/backlinks/edge-history?domain=example.ru&donor=b.ru').json()
            self.assertEqual(response['first_observed_release'], 'old-graph')
            self.assertEqual([x['present'] for x in response['items']], [True, False])
            result = client.post('/api/v1/backlinks/gap', json={'domain':'example.ru','competitors':['other.ru']})
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual([r['name'] for r in result.json()['items']], ['b.ru'])
            csv = client.get('/api/v1/backlinks/referring-domains?domain=example.ru&format=csv')
            self.assertEqual(csv.status_code, 200, csv.text)
            self.assertIn('text/csv', csv.headers['Content-Type'])
            self.assertIn('common_crawl_web_graph', csv.text)
        with db() as con:
            self.assertEqual(con.execute("SELECT count(*) n FROM backlink_imports WHERE status='published'").fetchone()['n'], 4)
            failed = con.execute("SELECT generation,phase FROM backlink_imports WHERE status IN ('paused','failed')").fetchall()
        for item in failed:
            drop_generation(item['generation'], item['phase'])

    def test_inbound_scale(self):
        generation = uuid4()
        try:
            snap = {'topology': generation}
            count = 300_000
            ch('''INSERT INTO edges SELECT {s:UUID}, number, number % 10007 FROM numbers(300000)''', {'s': generation}, etl=True)
            start = time.monotonic()
            for target in range(1, 31):
                self.assertEqual(neighbors(snap, [target], limit=20), [target + 10007 * i for i in range(1, 21)])
            elapsed = time.monotonic() - start
            self.assertLess(elapsed, 15)
            explain = select('''EXPLAIN projections=1 SELECT DISTINCT src FROM edges WHERE snapshot={s:UUID}
                AND dst IN (400) AND src NOT IN (400) ORDER BY src LIMIT 20''', {'s': generation}, etl=True)
            print(f'Indexed lookups: 30 × {count:,} edges, {elapsed:.3f}s; EXPLAIN={explain[:10]}')
        finally:
            drop_generation(generation, 'topology')


if __name__ == '__main__':
    unittest.main()
