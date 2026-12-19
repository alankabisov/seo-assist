"""Compare compatible saved technical audits without fetching or persisting new data."""
from collections import Counter

from site_audit import RULES, SOURCE, VERSION, _evaluate_rules

_BUDGETS = ('max_pages', 'max_external')
_COVERAGE = (*_BUDGETS, 'attempted', 'remaining_known', 'coverage_complete', 'sitemap_read', 'known_sitemap_urls')
_OBSERVATIONS = ('checked', 'edges', 'sitemaps', 'sitemap_urls', 'outgoing_checks')
_ISSUES = {'fail', 'warn'}
_CHANGES = ('new', 'persistent', 'resolved', 'worsened', 'improved', 'unchecked', 'not_comparable')
# Only evidence with a known direction of impact is compared by magnitude.
_MAGNITUDES = {
    'CANONICAL.MULTIPLE': 'count',
    'ONPAGE.TITLE_EMPTY': 'count',
    'ONPAGE.TITLE_MULTIPLE': 'count',
    'ONPAGE.TITLE_LONG': 'characters',
    'ONPAGE.DESCRIPTION_EMPTY': 'count',
    'ONPAGE.DESCRIPTION_MULTIPLE': 'count',
    'ONPAGE.H1_EMPTY': 'count',
    'ONPAGE.H1_MULTIPLE': 'count',
    'MEDIA.IMAGE_ALT_MISSING': 'missing',
    'SCHEMA.JSONLD_INVALID_SYNTAX': 'invalid',
}


def _manifest(technical):
    rules = technical.get('rules')
    if not isinstance(rules, list) or not all(isinstance(rule, dict) and isinstance(rule.get('id'), str) for rule in rules):
        return None
    manifest = {rule['id']: rule for rule in rules}
    return manifest if len(rules) == len(manifest) else None


def _status(rule_id, previous, current):
    before, before_evidence = previous
    after, after_evidence = current
    if 'not_applicable' in (before, after):
        return 'not_comparable'
    if before == 'pass' and after in _ISSUES:
        return 'new'
    if before in _ISSUES and after == 'pass':
        return 'resolved'
    if before not in _ISSUES or after not in _ISSUES:
        return 'unchecked'
    metric = _MAGNITUDES.get(rule_id)
    old, new = before_evidence.get(metric), after_evidence.get(metric)
    if type(old) is int and type(new) is int and old != new:
        return 'worsened' if new > old else 'improved'
    return 'persistent'


def _changes(previous, current, rules):
    for (rule, before), (_, after) in zip(_evaluate_rules(previous, rules), _evaluate_rules(current, rules), strict=True):
        old = {key: (state, evidence) for key, state, evidence in before}
        new = {key: (state, evidence) for key, state, evidence in after}
        issues = {key for states in (old, new) for key, (state, _) in states.items() if state in _ISSUES}
        for key in sorted(issues):
            baseline, latest = old.get(key, ('absent', {})), new.get(key, ('absent', {}))
            entity = {'source_url': key[0], 'target_url': key[1]} if rule.scope == 'LINK' else {'url': key}
            yield {'rule_id': rule.id, 'rule_version': rule.version, 'scope': rule.scope, 'entity': entity,
                   'status': _status(rule.id, baseline, latest),
                   'previous': {'state': baseline[0], 'evidence': baseline[1]},
                   'current': {'state': latest[0], 'evidence': latest[1]}}


def compare_site_audits(previous, current):
    """Accept two stored result objects; return coverage, incompatible rules, and exact issue changes."""
    reports = (previous, current)
    coverage = {side: {key: report[key] for key in _COVERAGE if key in report} if isinstance(report, dict) else {}
                for side, report in zip(('previous', 'current'), reports)}
    diff = {'comparable': False, 'reason': None, 'coverage': coverage, 'incomparable_rules': {},
            'counts': dict.fromkeys(_CHANGES, 0), 'changes': []}
    if not all(isinstance(report, dict) and isinstance(report.get('technical'), dict) for report in reports):
        return {**diff, 'reason': 'missing_technical_report'}
    if not isinstance(previous.get('scope'), str) or not previous['scope'] or previous['scope'] != current.get('scope'):
        return {**diff, 'reason': 'scope_mismatch'}
    if not all(type(report.get(key)) is int and report[key] >= 0 for report in reports for key in _BUDGETS):
        return {**diff, 'reason': 'missing_crawl_config'}
    if any(previous[key] != current[key] for key in _BUDGETS):
        return {**diff, 'reason': 'crawl_config_mismatch'}
    old, new = previous['technical'], current['technical']
    if old.get('source') != new.get('source'):
        return {**diff, 'reason': 'provenance_mismatch'}
    if old.get('source') != SOURCE:
        return {**diff, 'reason': 'unsupported_provenance'}
    if old.get('version') != new.get('version'):
        return {**diff, 'reason': 'rule_set_version_mismatch'}
    if not all(type(technical.get('version')) is int and technical['version'] == VERSION for technical in (old, new)):
        return {**diff, 'reason': 'unsupported_rule_set_version'}
    before, after = _manifest(old), _manifest(new)
    if before is None or after is None:
        return {**diff, 'reason': 'invalid_rule_manifest'}
    if not all(type(report.get('coverage_complete')) is bool
               and all(isinstance(report.get(key), list) for key in _OBSERVATIONS) for report in reports):
        return {**diff, 'reason': 'invalid_observations'}

    registry = {rule.id: rule for rule in RULES}
    matching = []
    for rule_id in sorted(before.keys() | after.keys()):
        rule = registry.get(rule_id)
        entries = (before.get(rule_id), after.get(rule_id))
        if None in entries:
            reason = 'rule_missing'
        elif rule is None:
            reason = 'unsupported_rule'
        elif any(type(entry.get('version')) is not int or entry['version'] != rule.version for entry in entries):
            reason = 'rule_version_mismatch'
        elif any(entry.get('scope') != rule.scope or entry.get('kind') != rule.kind for entry in entries):
            reason = 'rule_definition_mismatch'
        else:
            matching.append(rule)
            continue
        diff['incomparable_rules'][rule_id] = reason
    if not matching:
        return {**diff, 'reason': 'no_comparable_rules'}
    try:
        changes = list(_changes(previous, current, matching))
    except (AttributeError, KeyError, TypeError, ValueError):
        return {**diff, 'reason': 'invalid_observations'}
    counts = Counter(change['status'] for change in changes)
    return {**diff, 'comparable': True, 'changes': changes, 'counts': diff['counts'] | counts}
