"""HTTP access to ClickHouse. PostgreSQL holds the publication pointers."""
from functools import lru_cache
import gzip
import json
import os
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


SCHEMA = {
    'vertices': '''snapshot UUID, id UInt64 CODEC(Delta, ZSTD(1)), name String, registered String,
        tld LowCardinality(String), raw String,
        PROJECTION by_name (SELECT * ORDER BY (snapshot,name,id)),
        PROJECTION by_domain (SELECT * ORDER BY (snapshot,registered,id))
        ''',
    'edges': '''snapshot UUID, src UInt64 CODEC(Delta, ZSTD(1)), dst UInt64 CODEC(Delta, ZSTD(1)),
        PROJECTION incoming (SELECT * ORDER BY (snapshot,dst,src)),
        PROJECTION out_degree (SELECT snapshot,src,countIf(src != dst) GROUP BY snapshot,src),
        PROJECTION in_degree (SELECT snapshot,dst,countIf(src != dst) GROUP BY snapshot,dst)''',
    'ranks': '''snapshot UUID, name String, harmonic_pos UInt64, harmonic Float64,
        pagerank_pos UInt64, pagerank Float64, raw String''',
}
ORDER = {'vertices': 'snapshot,id', 'edges': 'snapshot,src,dst', 'ranks': 'snapshot,name'}


class IndexUnavailable(RuntimeError):
    pass


def ch(sql, params=None, *, payload=None, etl=False):
    url = os.getenv('BACKLINK_CH_URL')
    if not url:
        raise IndexUnavailable('ClickHouse is not configured')
    args = {'database': os.getenv('BACKLINK_CH_DATABASE', 'backlinks'), 'wait_end_of_query': 1, 'log_queries': 0,
            'max_execution_time': 7200 if etl else 8, 'max_threads': 4 if etl else 2,
            'max_memory_usage': 4 << 30 if etl else 512 << 20}
    for key, val in (params or {}).items():
        args['param_' + key] = str(val)
    header = {'X-ClickHouse-User': os.getenv('BACKLINK_CH_USER', 'backlinks'),
              'X-ClickHouse-Key': os.getenv('BACKLINK_CH_PASSWORD', 'backlinks-local')}
    if payload is None:
        body = sql.encode()
    else:
        args['query'] = sql
        header['Content-Encoding'] = 'gzip'
        body = gzip.compress(payload, compresslevel=1)
    try:
        with urlopen(Request(url.rstrip('/') + '/?' + urlencode(args), data=body, headers=header), timeout=7250 if etl else 12) as response:
            raw = response.read((24 << 20) + 1)
    except HTTPError as exc:
        if etl:
            raise IndexUnavailable(exc.read(1500).decode(errors='replace')) from None
        raise IndexUnavailable('graph query exceeded limits or index is unavailable') from None
    except OSError:
        raise IndexUnavailable('cannot connect to link index') from None
    if len(raw) > 24 << 20:
        raise IndexUnavailable('graph response exceeded limit')
    return [json.loads(line) for line in raw.splitlines()] if raw.strip() else []


def select(sql, params=None, *, etl=False):
    return ch(sql + ' FORMAT JSONEachRow', params, etl=etl)


@lru_cache(maxsize=256)
def point_query(sql, snapshot, names):
    # Publication IDs are immutable and change on reimport; no target-only cache keys.
    return select(sql, {'s': snapshot, 'names': name_array(names)})


def init_index():
    for table, schema in SCHEMA.items():
        ch(f'''CREATE TABLE IF NOT EXISTS {table} ({schema}) ENGINE=MergeTree
            PARTITION BY snapshot ORDER BY ({ORDER[table]}) SETTINGS index_granularity=4096''', etl=True)


def drop_generation(generation, phase):
    for table in ('vertices', 'edges') if phase == 'topology' else ('ranks',):
        ch(f'ALTER TABLE {table} DROP PARTITION {{generation:UUID}}', {'generation': generation}, etl=True)


def tsv_row(values):
    return ('\t'.join(str(x).replace('\\', '\\\\').replace('\t', '\\t').replace('\r', '\\r').replace('\n', '\\n').replace('\x00', '\\0') for x in values) + '\n').encode()


def insert(table, payload):
    ch(f'INSERT INTO {table} FORMAT TabSeparated', payload=payload, etl=True)


def snapshots(con, kind, release=None):
    return con.execute('''SELECT p.release_id,p.kind,p.topology,p.ranks,r.crawl_ids,r.period_start,r.period_end,
        i.finished_at AS imported_at,i.vertices,i.edges,r.index_url
        FROM backlink_publications p JOIN backlink_releases r USING(release_id)
        JOIN backlink_imports i ON i.generation=p.topology
        WHERE p.active AND p.kind=%s AND (%s::text IS NULL OR p.release_id=%s)
        ORDER BY r.period_end DESC NULLS LAST,p.release_id DESC''', (kind, release, release)).fetchall()


def name_array(names):
    return '[' + ','.join("'" + name.replace('\\', '\\\\').replace("'", "\\'") + "'" for name in names) + ']'


def names_to_ids(snapshot, names, column='name', cap=4096):
    if not names:
        return []
    sql = f'''SELECT id FROM vertices WHERE snapshot={{s:UUID}} AND {column} IN {{names:Array(String)}} LIMIT {cap + 1}'''
    rows = point_query(sql, snapshot['topology'], tuple(names)) if column == 'name' and len(names) <= 5 else select(sql, {'s': snapshot['topology'], 'names': name_array(names)})
    if len(rows) > cap:
        raise IndexUnavailable('too many graph vertices for this request; use an exact host')
    return [int(row['id']) for row in rows]


def ids_to_names(snapshot, ids):
    if not ids:
        return {}
    result = {}
    for pos in range(0, len(ids), 1000):
        rows = select('''SELECT id,name,registered,tld FROM vertices WHERE snapshot={s:UUID}
            AND id IN {ids:Array(UInt64)} AND name != '' ''', {'s': snapshot['topology'], 'ids': json.dumps(ids[pos:pos+1000])})
        result.update((int(row['id']), row) for row in rows)
    return result


def degree(snapshot, ids, outgoing=False):
    if not ids:
        return None
    src, dst = ('src', 'dst') if outgoing else ('dst', 'src')
    if len(ids) == 1:
        return int(select(f'''SELECT countIf(src != dst) AS n FROM edges WHERE snapshot={{s:UUID}} AND {src}={{id:UInt64}}''',
                          {'s': snapshot['topology'], 'id': ids[0]})[0]['n'])
    return int(select(f'''SELECT uniqExact({dst}) AS n FROM edges WHERE snapshot={{s:UUID}}
        AND {src} IN {{ids:Array(UInt64)}} AND {dst} NOT IN {{ids:Array(UInt64)}}''',
                      {'s': snapshot['topology'], 'ids': json.dumps(ids)})[0]['n'])


def neighbors(snapshot, ids, outgoing=False, *, after=-1, limit=100, exclude=()):
    if not ids:
        return []
    src, dst = ('src', 'dst') if outgoing else ('dst', 'src')
    range_sql = f'AND {dst} > {{after:UInt64}}' if after >= 0 else ''
    rows = select(f'''SELECT DISTINCT {dst} AS id FROM edges WHERE snapshot={{s:UUID}}
        AND {src} IN {{ids:Array(UInt64)}} AND {dst} NOT IN {{exclude:Array(UInt64)}} {range_sql}
        ORDER BY id LIMIT {{limit:UInt64}}''', {'s': snapshot['topology'], 'ids': json.dumps(ids),
                                              'exclude': json.dumps([*ids, *exclude]), 'limit': limit,
                                              **({'after': after} if after >= 0 else {})})
    return [int(row['id']) for row in rows]


def ranks(snapshot, names):
    if not names or not snapshot['ranks']:
        return {}
    result = {}
    for pos in range(0, len(names), 400):
        sql = '''SELECT name,min(harmonic_pos) harmonic_pos,max(harmonic) harmonic,
            min(pagerank_pos) pagerank_pos,max(pagerank) pagerank FROM ranks
            WHERE snapshot={s:UUID} AND name IN {names:Array(String)} GROUP BY name'''
        chunk = names[pos:pos+400]
        rows = point_query(sql, snapshot['ranks'], tuple(chunk)) if len(chunk) <= 5 else select(sql, {'s': snapshot['ranks'], 'names': name_array(chunk)})
        result.update((r['name'], r) for r in rows)
    return result


def adjacent_members(snapshot, endpoints, candidates, *, outgoing=False):
    if not endpoints or not candidates:
        return set()
    key, other = ('src', 'dst') if outgoing else ('dst', 'src')
    return {int(row['id']) for row in select(f'''SELECT DISTINCT {other} AS id FROM edges WHERE snapshot={{s:UUID}}
        AND {key} IN {{endpoints:Array(UInt64)}} AND {other} IN {{candidates:Array(UInt64)}}''',
        {'s': snapshot['topology'], 'endpoints': json.dumps(endpoints), 'candidates': json.dumps(candidates)})}


def anomalous_vertices(snapshot, ids):
    if not ids:
        return set()
    counts = []
    params = {'s': snapshot['topology'], 'ids': json.dumps(ids)}
    for key in ('dst', 'src'):
        rows = select(f'''SELECT {key} AS id,count() AS n FROM edges WHERE snapshot={{s:UUID}}
            AND {key} IN {{ids:Array(UInt64)}} AND src != dst GROUP BY {key}''', params)
        counts.append({int(row['id']): int(row['n']) for row in rows})
    inbound, outbound = counts
    return {i for i, n in outbound.items() if n > 100 and n > 20 * max(1, inbound.get(i, 0))}


def present_sources(snapshot, target, names):
    candidates = names_to_ids(snapshot, names)
    ids = adjacent_members(snapshot, names_to_ids(snapshot, [target]), candidates)
    return {row['name'] for row in ids_to_names(snapshot, sorted(ids)).values()}
