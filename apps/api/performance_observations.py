"""Extract versioned lab signals without conflating simulated or field metrics."""
import math
from statistics import median

from site_audit_facts import resolve_href, text_key

LAB_METRICS = {'first-contentful-paint': 'fcp_ms', 'largest-contentful-paint': 'lcp_ms', 'speed-index': 'speed_index_ms',
               'total-blocking-time': 'tbt_ms', 'cumulative-layout-shift': 'cls'}
ABSOLUTE_DELTAS = {'fcp_ms': 200, 'lcp_ms': 250, 'speed_index_ms': 200, 'tbt_ms': 100, 'cls': .025}
CATEGORIES = ('performance', 'seo', 'accessibility', 'best-practices')
OVERLAPPING = {'document-title', 'meta-description', 'is-crawlable', 'image-alt', 'http-status-code', 'crawlable-anchors', 'canonical', 'viewport'}


def number(value):
    return value if type(value) in (float, int) and math.isfinite(value) and value >= 0 else None


def safe_text(value, size):
    return value[:size].replace('\x00', '\ufffd') if isinstance(value, str) else None


def summarize_lhr(lhr, *, device, source, browser_version=None, gateway=None):
    if lhr['configSettings']['formFactor'] != device or not isinstance(lhr['lighthouseVersion'], str):
        raise ValueError('unexpected Lighthouse measurement configuration')
    categories, audits = lhr['categories'], lhr['audits']
    runtime_error = (lhr.get('runtimeError') or {}).get('code')
    metrics, scores, opportunities, resources = {}, {}, [], []
    if not runtime_error:
        for metric, key in LAB_METRICS.items():
            value = number(audits.get(metric, {}).get('numericValue'))
            if value is not None:
                metrics[key] = value
        for category in CATEGORIES:
            score = number(categories.get(category, {}).get('score'))
            if score is not None and score <= 1:
                scores[category] = score
        seen = set(OVERLAPPING)
        for category in CATEGORIES:
            for ref in categories.get(category, {}).get('auditRefs', []):
                audit_id = ref['id']
                audit = audits.get(audit_id, {})
                score = number(audit.get('score'))
                if audit_id in seen or score is None or score >= 1 or 'title' not in audit:
                    continue
                seen.add(audit_id)
                opportunities.append({'id': audit_id, 'category': category, 'score': score,
                                      'title': safe_text(audit['title'], 300), 'description': safe_text(audit.get('description'), 600)})
        opportunities.sort(key=lambda row: (row['score'], row['category'], row['id']))
        for row in (audits.get('network-requests', {}).get('details') or {}).get('items', []):
            size = number(row.get('transferSize'))
            if size is not None and isinstance(row.get('url'), str):
                resources.append({'url': safe_text(row['url'], 2048), 'transfer_bytes': size})
        resources.sort(key=lambda row: (-row['transfer_bytes'], row['url']))
    settings = lhr['configSettings']
    return {'source': source, 'device': device, 'lighthouse_version': safe_text(lhr['lighthouseVersion'], 40),
            'browser_version': safe_text(browser_version, 80), 'observed_at': safe_text(lhr.get('fetchTime'), 40),
            'requested_url': safe_text(lhr.get('requestedUrl'), 2048), 'final_url': safe_text(lhr.get('finalDisplayedUrl'), 2048),
            'runtime_error': safe_text(runtime_error, 80), 'scores': scores, 'metrics': metrics,
            'throttling_method': safe_text(settings.get('throttlingMethod'), 40), 'gateway': gateway,
            'opportunities': opportunities[:20], 'resources': resources[:10]}


def compare_rendered(raw_pages, rendered):
    if not isinstance(rendered, dict):
        return None
    result = {key: safe_text(rendered.get(key), 2048 if key in {'url', 'canonical'} else 500)
              for key in ('url', 'title', 'description', 'canonical', 'robots')}
    counts = {f'{field}_count': field for field in ('h1', 'title', 'description', 'canonical', 'jsonld')}
    result.update({key: number(rendered.get(key)) for key in (*counts, 'href_count', 'meta_noindex')})
    raw = next((row['html'] for row in raw_pages if row['url'] == result['url'] and row.get('html')), None)
    changes = {}
    if raw:
        for key, field in counts.items():
            if result[key] is not None:
                changes[key] = raw['counts'].get(field, 0) != result[key]
        for key in ('title', 'description'):
            if (result[f'{key}_count'] in (0, 1) and raw['counts'].get(key, 0) <= 1
                    and raw.get('length', {}).get(key, 0) <= 500 and len(result[key] or '') < 500):
                changes[key] = raw['duplicate_keys'].get(key) != text_key(result[key] or '')
        target = resolve_href(result['url'], result['canonical']) if result['canonical'] and len(result['canonical']) < 2048 else None
        if ((result['canonical_count'] == 0 or result['canonical_count'] == 1 and target)
                and raw['counts'].get('canonical', 0) <= 1 and None not in raw['canonical']):
            changes['canonical'] = next(iter(raw['canonical']), None) != target
        if result['meta_noindex'] in (0, 1) and type(raw.get('noindex')) is bool:
            changes['meta_noindex'] = raw['noindex'] != bool(result['meta_noindex'])
        if result['href_count'] is not None and 'markup' in raw:
            changes['href_count'] = raw['markup'].get('anchor_href', 0) != result['href_count']
    return {'observed': result, 'raw_comparable': raw is not None, 'changed': changes}


def aggregate(summaries):
    success = [row for row in summaries if row['metrics'] and not row['runtime_error']]
    if not success:
        return {'successful_samples': 0, 'metrics': {}, 'metric_sample_counts': {}}
    comparison_key = lambda s: (s['source'], s['device'], s['lighthouse_version'], s['browser_version'], s['throttling_method'], s['final_url'])
    if len({comparison_key(row) for row in success}) != 1:
        return {'successful_samples': len(success), 'metrics': {}, 'metric_sample_counts': {}, 'reason': 'incompatible_samples'}
    measured = {key: [row['metrics'][key] for row in success if key in row['metrics']] for key in LAB_METRICS.values()}
    return {'successful_samples': len(success), 'metrics': {key: median(values) for key, values in measured.items() if values},
            'metric_sample_counts': {key: len(values) for key, values in measured.items() if values}}


def lab_delta(previous, current):
    old = previous['metrics']
    delta = {key: value - old[key] for key, value in current['metrics'].items() if key in old}
    flags = [key for key, change in delta.items()
             if min(previous['metric_sample_counts'][key], current['metric_sample_counts'][key]) >= 3
             and change >= max(ABSOLUTE_DELTAS[key], old[key] * .10)]
    return {'delta': delta, 'possible_regressions': flags}
