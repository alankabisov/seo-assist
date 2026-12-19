"""Bounded upstream format/throughput check, never writes to the index.

PYTHONPATH=apps/api python tests/probe_common_crawl.py edumaia.ru google.com wikipedia.org
"""
import argparse
import json
import time
import zlib

from backlink_catalog import discover, fetch, manifest, query_name, rank_record, select, topology_record


def probe(row, kind, domains):
    out = {'release': row['id'], 'kind': kind, 'assets': {}, 'ranks_in_prefix': {name: None for name in domains}}
    assets = select(manifest(row)[kind], row['id'])
    for role in ('vertices', 'edges', 'ranks'):
        asset = next((a for a in assets if a.role == role), None)
        if not asset:
            continue
        start = time.monotonic()
        with fetch(asset.url, {'Range': 'bytes=0-262143'}) as stream:
            raw = stream.read(262144)
            content_range = stream.headers.get('Content-Range')
        elapsed = time.monotonic() - start
        payload = zlib.decompressobj(31).decompress(raw, 1 << 20)
        entries = [line.split(b'\t') for line in payload.split(b'\n')[:-1] if line and not line.startswith(b'#')]
        assert entries, f'empty {role} sample'
        out['assets'][role] = {'checked_rows': len(entries), 'network_bytes': len(raw), 'content_range': content_range,
                               'sample_mbps': round(len(raw) * 8 / elapsed / 1e6, 2)}
        if role == 'ranks':
            for fields in entries:
                name, hc_pos, hc, pr_pos, pr, _ = rank_record(fields)
                if name in out['ranks_in_prefix']:
                    out['ranks_in_prefix'][name] = {'pagerank': pr, 'harmonic_centrality': hc, 'pagerank_position': pr_pos, 'harmonic_position': hc_pos}
        else:
            for fields in entries:
                topology_record(fields, role, row['stats'][kind]['nodes'], asset.transpose)
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('domain', nargs='*')
    args = parser.parse_args()
    domains = list(dict.fromkeys(query_name(d, 'domain') for d in args.domain))
    releases = discover()
    print(json.dumps({'scope': 'a prefix of each asset, not graph coverage', 'registered_releases': len(releases),
                      'samples': [probe(releases[0], 'domain', domains), probe(releases[0], 'host', domains), probe(releases[-1], 'host', domains)]}, indent=2))


if __name__ == '__main__':
    main()
