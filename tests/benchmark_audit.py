"""Offline rule-evaluation benchmark; does not benchmark crawling, browser work or storage."""
import json
import resource
import sys
from time import perf_counter

from site_audit import evaluate


def run(size):
    host = 'benchmark.example'
    root = f'https://{host}/'
    urls = [f'{root}{n}' for n in range(size)]
    pages = [{'url': url, 'effective_url': url, 'state': 'fetched', 'status': 200, 'redirect_chain': [],
              'html': {'counts': {'title': 1, 'h1': 1, 'description': 1, 'viewport': 1}, 'empty': {}, 'length': {},
                       'canonical': [], 'locale_declared': True, 'noindex': False,
                       'duplicate_keys': {'title': str(n // 5), 'h1': str(n), 'description': str(n)}}}
             for n, url in enumerate(urls)]
    edges = [{'source_url': urls[n - 1], 'target_url': urls[n]} for n in range(size)]
    observation = {'checked': pages, 'edges': edges, 'sitemaps': [], 'sitemap_urls': [], 'outgoing_checks': [],
                   'scope': host, 'coverage_complete': True}
    start = perf_counter()
    rules = evaluate(observation)['rules']
    evaluations = sum(sum(rule['counts'].values()) for rule in rules)
    seconds = perf_counter() - start
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == 'darwin' else 1024)
    return {'synthetic_pages': size, 'edges': len(edges), 'rules': len(rules), 'evaluations': evaluations,
            'seconds': round(seconds, 4), 'peak_process_rss_mib': round(rss / 2**20, 1)}


if __name__ == '__main__':
    size = int(sys.argv[1])
    if not 1 <= size <= 10_000:
        raise SystemExit('Use a fixture size from 1 to 10000')
    print(json.dumps(run(size)))
