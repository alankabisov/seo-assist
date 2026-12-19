"""Run as a separate process: python backlink_etl.py --help."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
from http.client import IncompleteRead
import json
import logging
import os
from pathlib import Path
import re
import shutil
import time
from urllib.error import HTTPError
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from backlink_catalog import Asset, ID, asset_dict, discover, fetch, lines, manifest, rank_record, select as select_assets, topology_record
from backlink_store import drop_generation, init_index, insert, select, tsv_row
from main import db, migrate

LOG = logging.getLogger('backlink-etl')
ROOT = Path(os.getenv('BACKLINK_CACHE_DIR', '/var/cache/backlinks'))
GIB = 1 << 30
LOCK = 45003


class Paused(Exception):
    pass


def control():
    with db() as con:
        return con.execute('SELECT * FROM backlink_control').fetchone()


def check_paused():
    if control()['paused']:
        raise Paused('import paused')


def register(*, refresh=False, workers=3):
    catalogue = discover()
    with db() as con:
        for row in catalogue:
            con.execute('''INSERT INTO backlink_releases(release_id,crawl_ids,period_start,period_end,index_url,stats)
                VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT(release_id) DO UPDATE SET crawl_ids=excluded.crawl_ids,
                period_start=excluded.period_start,period_end=excluded.period_end,index_url=excluded.index_url,stats=excluded.stats''',
                        (row['id'], Jsonb(row['crawls']), row['period_start'], row['period_end'], row['index'], Jsonb(row['stats'])))
        needed = {row['release_id'] for row in con.execute('SELECT release_id FROM backlink_releases WHERE manifest IS NULL')}

    def add(row):
        if not refresh and row['id'] not in needed:
            return
        try:
            assets = manifest(row)
            full = {}
            for kind, group in assets.items():
                if not row['stats'].get(kind, {}).get('nodes'):
                    continue
                selection = select_assets(group, row['id'])
                full[kind] = {'index': asset_dict(group), 'selected': asset_dict(selection)}
                if not {'vertices', 'edges'} <= {a.role for a in selection}:
                    raise ValueError(f'{kind}: no complete text graph in official manifest')
            with db() as con:
                con.execute('UPDATE backlink_releases SET manifest=%s,manifest_error=NULL WHERE release_id=%s', (Jsonb(full), row['id']))
        except Exception as exc:
            LOG.warning('%s: discovery incomplete (%s)', row['id'], type(exc).__name__)
            with db() as con:
                con.execute('UPDATE backlink_releases SET manifest_error=%s WHERE release_id=%s', (str(exc)[:500], row['id']))

    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(add, catalogue))
    with db() as con:
        con.execute('UPDATE backlink_control SET checked_at=now(),discovery_error=NULL')


def local_path(asset):
    return ROOT / (hashlib.sha256(asset.url.encode()).hexdigest() + ('.gz' if asset.url.endswith('.gz') else '.txt'))


def disk_guard(required=0):
    reserve = int(os.getenv('BACKLINK_RESERVE_GIB', '20')) * GIB
    if shutil.disk_usage(ROOT).free - required < reserve:
        raise RuntimeError('insufficient space above backlink disk reserve')


def available_ram():
    physical = os.sysconf('SC_PHYS_PAGES') * os.sysconf('SC_PAGE_SIZE')
    cgroup = Path('/sys/fs/cgroup/memory.max')
    cap = cgroup.read_text().strip() if cgroup.exists() else 'max'
    return min(physical, int(cap)) if cap.isdecimal() else physical


def capacity_guard(required=0):
    budget = int(os.getenv('BACKLINK_MAX_STORAGE_GIB', '0')) * GIB
    if budget <= 0:
        raise RuntimeError('configure BACKLINK_MAX_STORAGE_GIB after checking the physical host disk')
    disk_guard(required)
    indexed = int(select('''SELECT sum(bytes_on_disk) AS size FROM system.parts
        WHERE database=currentDatabase()''', etl=True)[0]['size'])
    staged = sum(f.stat().st_size for f in ROOT.iterdir() if f.is_file())
    if indexed + staged + required > budget:
        raise RuntimeError('insufficient space within configured backlink index budget')


def update_file(generation, asset, **values):
    with db() as con:
        con.execute('UPDATE backlink_files SET ' + ','.join(f'{k}=%s' for k in values) + ',updated_at=now() WHERE generation=%s AND url=%s',
                    (*values.values(), generation, asset.url))


def download(asset, generation):
    path = local_path(asset)
    part = path.with_suffix('.partial')
    identity = path.with_suffix('.etag')
    # Completed files live in the private staging volume; gzip CRC is checked during parsing.
    if path.exists():
        update_file(generation, asset, downloaded=path.stat().st_size, bytes=path.stat().st_size, status='downloaded')
        return path
    max_bytes = (2 << 20) if asset.role in ('properties', 'stats') else int(os.getenv('BACKLINK_MAX_FILE_GIB', '256')) * GIB
    for attempt in range(4):
        try:
            check_paused()
            size = part.stat().st_size if part.exists() else 0
            etag = identity.read_text() if identity.exists() else ''
            if size and not etag:
                size = 0
            headers = {'Range': f'bytes={size}-', 'If-Range': etag} if size else {}
            with fetch(asset.url, {**headers, 'Cache-Control': 'no-cache'}) as stream:
                tag = stream.headers.get('ETag', '')
                if stream.status == 206:
                    content_range = re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)', stream.headers.get('Content-Range', ''))
                    if not content_range or (int(content_range[1]), int(content_range[2]) + 1) != (size, int(content_range[3])) or (size and tag != etag):
                        part.unlink(missing_ok=True)
                        raise ValueError('invalid resume range or object changed')
                    total = int(content_range[3])
                elif stream.status == 200:
                    total = int(stream.headers.get('Content-Length', '0'))
                    size = 0
                else:
                    raise ValueError('unexpected download status')
                if not size < total <= max_bytes:
                    raise ValueError('invalid or oversized compressed object')
                disk_guard(total - size)
                identity.write_text(tag)
                update_file(generation, asset, status='downloading', bytes=total, downloaded=size)
                checkpoint = size
                with part.open('ab' if size else 'wb') as target:
                    while block := stream.read(1 << 20):
                        size += len(block)
                        if size > total:
                            raise ValueError('download exceeds declared length')
                        target.write(block)
                        if size - checkpoint >= 8 << 20:
                            check_paused()
                            disk_guard()
                            update_file(generation, asset, downloaded=size)
                            checkpoint = size
                    target.flush()
                    os.fsync(target.fileno())
                if size != total:
                    raise OSError('download ended early')
            part.replace(path)
            update_file(generation, asset, downloaded=size, status='downloaded')
            return path
        except Paused:
            raise
        except (OSError, IncompleteRead, ValueError) as exc:
            if isinstance(exc, HTTPError) and exc.code == 416:
                part.unlink(missing_ok=True)
                identity.unlink(missing_ok=True)
            if attempt == 3:
                raise
            time.sleep(2 ** attempt)


def load_file(generation, asset, nodes, batch_size):
    path = download(asset, generation)
    with path.open('rb') as raw:
        digest = hashlib.file_digest(raw, 'sha256').hexdigest()
    if asset.role in ('properties', 'stats'):
        update_file(generation, asset, status='validated', sha256=digest, metadata=path.read_text(errors='replace'))
        return 0
    count = 0
    batch = bytearray()
    # Streaming gzip verifies CRC at EOF without materializing the graph.
    for fields in lines(path, max(1 << 20, path.stat().st_size * 256)):
        if asset.role == 'ranks':
            if count == 0 and fields[0].startswith(b'#'):
                continue
            record = rank_record(fields)
        else:
            record = topology_record(fields, asset.role, nodes, asset.transpose)
        batch += tsv_row((generation, *record))
        count += 1
        if count % batch_size == 0 or len(batch) >= 32 << 20:
            check_paused()
            disk_guard()
            insert(asset.role, batch)
            batch.clear()
            update_file(generation, asset, status='indexing', records=count)
    if batch:
        insert(asset.role, batch)
    update_file(generation, asset, status='validated', records=count, sha256=digest)
    return count


def validate_topology(generation, nodes, arcs):
    for table, expected, keys in (('vertices', nodes, 'snapshot,id'), ('edges', arcs, 'snapshot,src,dst')):
        params = {'s': generation}
        got = int(select(f'SELECT count() AS n FROM {table} WHERE snapshot={{s:UUID}}', params, etl=True)[0]['n'])
        if got != expected:
            raise ValueError(f'{table}: {got} records, expected {expected}')
        duplicate = select(f'''SELECT count() AS n FROM {table} WHERE snapshot={{s:UUID}} GROUP BY {keys}
            HAVING n>1 LIMIT 1 SETTINGS optimize_aggregation_in_order=1''', params, etl=True)
        if duplicate:
            raise ValueError(f'{table}: duplicate records in source graph')


def publish(generation, release, kind, phase, topology, totals):
    with db() as con:
        if con.execute('SELECT paused FROM backlink_control FOR UPDATE').fetchone()['paused']:
            raise Paused('import paused')
        if phase == 'topology':
            con.execute('''INSERT INTO backlink_publications(release_id,kind,topology) VALUES (%s,%s,%s)
                ON CONFLICT(release_id,kind) DO UPDATE SET topology=excluded.topology,ranks=NULL,active=true''',
                        (release, kind, generation))
        elif not con.execute('''UPDATE backlink_publications SET ranks=%s WHERE release_id=%s AND kind=%s AND topology=%s''',
                             (generation, release, kind, topology)).rowcount:
            raise RuntimeError('topology no longer matches')
        con.execute('''UPDATE backlink_imports SET status='published', finished_at=now(),vertices=%s,edges=%s WHERE generation=%s''',
                    (totals.get('vertices'), totals.get('edges'), generation))


def import_phase(row, kind, phase, *, force, workers, batch_size, keep):
    release = row['release_id']
    stats = row['stats'][kind]
    node_count, edge_count = stats['nodes'], stats['arcs']
    group = row['manifest'][kind]
    roles = ('vertices', 'edges', 'stats', 'properties') if phase == 'topology' else ('ranks',)
    assets = [Asset(**a) for a in group['selected'] if a['role'] in roles]
    if not assets:
        return
    with db() as con:
        previous = con.execute('SELECT * FROM backlink_publications WHERE release_id=%s AND kind=%s', (release, kind)).fetchone()
        if previous and previous[phase] and not (force and previous['active']):
            return
        if phase == 'ranks' and not previous:
            return
    # First capacity gate uses conservative uncompressed-width estimates; index volume needs its own quota.
    estimate = (node_count * 64 + edge_count * 16) if phase == 'topology' else node_count * 48
    downloading = sum(a.get('bytes') or 0 for a in group['index'] if a['role'].removesuffix('_paths') in roles)
    capacity_guard(estimate + downloading)
    generation = uuid4()
    topology = previous['topology'] if previous else None
    with db() as con:
        con.execute('INSERT INTO backlink_imports(generation,release_id,kind,phase,status,topology) VALUES (%s,%s,%s,%s,\'running\',%s)',
                    (generation, release, kind, phase, topology if phase == 'ranks' else None))
        with con.cursor() as cur:
            cur.executemany('INSERT INTO backlink_files(generation,url,role) VALUES (%s,%s,%s)', [(generation, a.url, a.role) for a in assets])
    try:
        totals = {}
        with ThreadPoolExecutor(workers) as pool:
            for offset in range(0, len(assets), workers):
                chunk = assets[offset:offset + workers]
                # Bounded prefetch window. Parsing/inserts are sequential to limit ClickHouse part growth.
                downloads = [pool.submit(download, asset, generation) for asset in chunk]
                for asset, future in zip(chunk, downloads):
                    try:
                        future.result()
                        totals[asset.role] = totals.get(asset.role, 0) + load_file(generation, asset, node_count, batch_size)
                    except (ValueError, EOFError, OSError, UnicodeError):
                        local_path(asset).unlink(missing_ok=True)
                        update_file(generation, asset, status='failed', errors=1)
                        raise
        if phase == 'topology':
            validate_topology(generation, node_count, edge_count)
        elif not 0 < totals.get('ranks', 0) <= node_count:
            raise ValueError('invalid number of rank rows')
        publish(generation, release, kind, phase, topology, totals)
    except BaseException as exc:
        with db() as con:
            # Do not purge after an ambiguous commit; the published state wins.
            con.execute('''UPDATE backlink_imports SET status=%s,finished_at=now(),error=%s
                WHERE generation=%s AND status='running' ''',
                        ('paused' if isinstance(exc, (Paused, KeyboardInterrupt)) else 'failed', str(exc)[:600], generation))
        raise
    if not keep:
        for asset in assets:
            local_path(asset).unlink(missing_ok=True)
            local_path(asset).with_suffix('.etag').unlink(missing_ok=True)
    LOG.info('published %s %s %s %s', release, kind, phase, totals)


def plan(release=None):
    with db() as con:
        return con.execute('''SELECT r.*,coalesce((SELECT jsonb_object_agg(kind,jsonb_build_object('active',active,'topology',topology,'ranks',ranks))
            FROM backlink_publications p WHERE p.release_id=r.release_id),'{}') AS publications
            FROM backlink_releases r WHERE (%s::text IS NULL OR release_id=%s) ORDER BY period_end DESC NULLS LAST, release_id DESC''', (release, release)).fetchall()


def assessment(rows, mbps):
    nodes = edges = compressed = 0
    for row in rows:
        for kind in (row['manifest'] or {}).values():
            index = [Asset(**a) for a in kind['index']]
            for role in ('vertices', 'edges', 'ranks'):
                items = [a for a in index if a.role in (role, role + '_paths')]
                items = [a for a in items if not a.transpose] or items
                path_lists = [a for a in items if a.role.endswith('_paths')]
                compressed += sum(a.bytes or 0 for a in path_lists or items)
        for stats in row['stats'].values():
            nodes += stats['nodes']
            edges += stats['arcs']
    usage = shutil.disk_usage(ROOT)
    return {'compressed_bytes_approx': compressed, 'vertices': nodes, 'edges': edges,
            'disk_free_bytes': usage.free, 'cpu_count': os.cpu_count(),
            'ram_available_to_runtime_bytes': available_ram(), 'storage_budget_gib': int(os.getenv('BACKLINK_MAX_STORAGE_GIB', '0')),
            'planning_disk_bytes_before_merge_headroom': nodes * 112 + edges * 16,
            'network_mbps_assumed': mbps, 'download_only_hours': round(compressed * 8 / mbps / 1e6 / 3600, 1),
            'releases_missing_manifest': sum(not r['manifest'] for r in rows)}


def run_import(args):
    with db() as lock:
        if not lock.execute('SELECT pg_try_advisory_lock(%s) AS locked', (LOCK,)).fetchone()['locked']:
            raise RuntimeError('another import is active')
        ROOT.mkdir(parents=True, exist_ok=True)
        check_paused()
        if available_ram() < 8 * GIB or (os.cpu_count() or 1) < 2:
            raise RuntimeError('backlink import requires at least 8 GiB runtime RAM and 2 logical CPUs')
        capacity_guard()
        init_index()
        lock.execute("UPDATE backlink_imports SET status='failed',finished_at=now(),error='interrupted before publication' WHERE status='running'")
        lock.commit()
        # Reclaim only invisible generations, never an old readable/rollback snapshot.
        for job in lock.execute("SELECT generation,phase FROM backlink_imports WHERE status IN ('failed','paused') ORDER BY created_at").fetchall():
            drop_generation(job['generation'], job['phase'])
            lock.execute("UPDATE backlink_imports SET status='purged' WHERE generation=%s", (job['generation'],))
        lock.commit()
        rows = plan(args.release)
        if not rows:
            raise ValueError('no registered releases; run discover')
        todo = []
        for row in rows:
            groups = [(row, k, p) for p in ('topology', 'ranks') for k in ('domain', 'host')
                      if (not args.kind or args.kind == k) and row['stats'].get(k, {}).get('nodes')]
            if not row['manifest']:
                LOG.warning('%s: release manifest unavailable', row['release_id'])
                continue
            todo.extend(groups)
        failed = False
        for row, kind, phase in todo:
            try:
                check_paused()
                import_phase(row, kind, phase, force=args.force, workers=args.workers, batch_size=args.batch, keep=args.keep)
            except Paused:
                LOG.info('paused; last published snapshots remain available')
                break
            except (OSError, EOFError, ValueError, RuntimeError) as exc:
                LOG.error('%s %s %s: %s', row['release_id'], kind, phase, exc)
                failed = True
                if 'space' in str(exc):
                    break
        if failed:
            raise RuntimeError('one or more imports did not complete; see status')


def dispatch(args):
    if args.command in ('discover', 'schedule'):
        while True:
            try:
                register(refresh=args.refresh, workers=args.workers)
                if args.command == 'schedule' and os.getenv('BACKLINK_AUTO_IMPORT') == 'true' and not control()['paused']:
                    run_import(args)
            except Exception as exc:
                LOG.error('%s', exc)
                with db() as con:
                    con.execute('UPDATE backlink_control SET discovery_error=%s', (str(exc)[:500],))
                if args.command == 'discover':
                    raise
            if args.command == 'discover':
                break
            time.sleep(86400)
    elif args.command in ('plan', 'status'):
        ROOT.mkdir(parents=True, exist_ok=True)
        rows = plan(args.release)
        if args.command == 'plan':
            print(json.dumps({'assessment': assessment(rows, args.mbps), 'releases': rows}, default=str, indent=2))
        else:
            with db() as con:
                jobs = con.execute('''SELECT i.*,f.downloaded,f.records,f.errors,f.files,f.ready FROM backlink_imports i
                    LEFT JOIN LATERAL (SELECT sum(downloaded) downloaded,sum(records) records,sum(errors) errors,
                    count(*) files,count(*) FILTER (WHERE status='validated') ready FROM backlink_files WHERE generation=i.generation) f ON true
                    ORDER BY created_at DESC LIMIT 100''').fetchall()
                print(json.dumps({'control': control(), 'assessment': assessment(rows, args.mbps), 'imports': jobs,
                                  'releases': [{k: v for k, v in r.items() if k != 'manifest'} for r in rows]}, default=str, indent=2))
    elif args.command == 'import':
        run_import(args)
    elif args.command in ('pause', 'resume'):
        with db() as con:
            con.execute('UPDATE backlink_control SET paused=%s', (args.command == 'pause',))
    elif args.command == 'rollback':
        with db() as con:
            if not con.execute('SELECT pg_try_advisory_xact_lock(%s) AS ok', (LOCK,)).fetchone()['ok']:
                raise RuntimeError('pause and stop the active importer first')
            if args.generation:
                row = con.execute("SELECT * FROM backlink_imports WHERE generation=%s AND status='published' AND phase='topology'", (args.generation,)).fetchone()
                if not row or (row['release_id'], row['kind']) != (args.release, args.kind):
                    raise ValueError('generation is not a published topology for this release/kind')
                con.execute('''UPDATE backlink_publications SET topology=%s,active=true,ranks=(SELECT generation FROM backlink_imports
                    WHERE topology=%s AND status='published' AND phase='ranks' ORDER BY finished_at DESC LIMIT 1)
                    WHERE release_id=%s AND kind=%s''', (args.generation, args.generation, args.release, args.kind))
            else:
                con.execute('UPDATE backlink_publications SET active=false WHERE release_id=%s AND kind=%s', (args.release, args.kind))


def main():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('discover', 'plan', 'import', 'status', 'schedule', 'pause', 'resume', 'rollback'))
    parser.add_argument('--release')
    parser.add_argument('--kind', choices=('domain','host'))
    parser.add_argument('--refresh', action='store_true')
    parser.add_argument('--force', action='store_true')
    parser.add_argument('--keep', action='store_true')
    parser.add_argument('--batch', type=int, default=250_000, choices=range(10_000, 1_000_001, 10_000), metavar='10000..1000000')
    parser.add_argument('--workers', type=int, default=3, choices=range(1, 9))
    parser.add_argument('--mbps', type=float, default=100)
    parser.add_argument('--generation', type=UUID)
    args = parser.parse_args()
    if args.mbps <= 0 or (args.release and not ID.fullmatch(args.release)) or (args.force and not args.release) or (args.command == 'rollback' and not (args.release and args.kind)):
        parser.error('invalid options; --force needs --release, rollback needs --release and --kind')
    migrate()
    dispatch(args)


if __name__ == '__main__':
    main()
