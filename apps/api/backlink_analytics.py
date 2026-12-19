"""Deterministic analytics over saved, bounded observations (not search-engine penalties)."""
import re
from collections import Counter

from backlink_targets import domain_parts, query_name

STAGES = ('discovered', 'shortlisted', 'planned', 'contacted', 'in_progress', 'link_placed', 'verified', 'rejected')


def anchor_class(anchor, target, keywords=(), brand=''):
    if anchor is None:
        return None
    anchor = ' '.join(anchor.casefold().split())
    if not anchor:
        return 'empty'
    if re.fullmatch(r'(?:https?://)?(?:[\w-]+\.)+[\w-]+(?:[/:?#]\S*)?', anchor):
        return 'url'
    name = (brand or domain_parts(query_name(target, 'host'))[0].split('.')[0]).casefold()
    if name and re.search(r'(?<!\w)' + re.escape(name) + r'(?!\w)', anchor):
        return 'brand'
    terms = {' '.join(k.casefold().split()) for k in keywords if k.strip()}
    if anchor in terms:
        return 'exact_keyword'
    if any(re.search(r'(?<!\w)' + re.escape(k) + r'(?!\w)', anchor) for k in terms):
        return 'partial_keyword'
    words = set(re.findall(r'\w+', anchor))
    if words & {'купить', 'цена', 'заказать', 'стоимость', 'buy', 'price', 'order'}:
        return 'commercial'
    if words & {'как', 'почему', 'что', 'инструкция', 'guide', 'how', 'tutorial'}:
        return 'informational'
    if anchor in {'здесь', 'тут', 'сайт', 'источник', 'подробнее', 'перейти', 'читать', 'click here', 'read more', 'website'}:
        return 'generic'
    return 'unclassified'


def gap(profiles):
    """Preserve exact provider donor names; never infer absence from a trimmed sample."""
    matched = {key: {row['domain'] for row in profile['rows']} for key, profile in profiles.items()}
    names = list(profiles)
    own, *rivals = names
    own_complete = profiles[own]['complete']
    items = []
    for donor in sorted(set().union(*(matched[key] for key in rivals))):
        hits = [key for key in rivals if donor in matched[key]]
        shared = donor in matched[own]
        reasons = [f'Наблюдался у {len(hits)} из {len(rivals)} конкурентов']
        if not shared and not own_complete:
            reasons.append('Отсутствие ссылки на ваш сайт не подтверждено: выборка неполная')
        items.append({'domain': donor, 'competitors': hits, 'shared': True if shared else False if own_complete else None,
                      'score': None if shared else round(100 * len(hits) / len(rivals)), 'reasons': reasons,
                      'confidence': 'observed' if own_complete else 'partial',
                      'action': 'Проверьте тему сайта и контекст размещения вручную.' if not shared else None})
    items.sort(key=lambda row: (row['shared'] is True, -len(row['competitors']), row['domain']))
    return {'items': items, 'coverage_complete': all(profile['complete'] for profile in profiles.values()),
            'matrix': [{'target': key, 'counts': [len(matched[key] & matched[other]) for other in names]} for key in names],
            'profiles': [{k: v for k, v in profile.items() if k != 'rows'} | {'target': key} for key, profile in profiles.items()]}


def audit(items, target, keywords):
    donors = Counter(row['source_domain'] for row in items)
    anchors = Counter((row['anchor_text'] or '').casefold() for row in items)
    output = []
    for row in items:
        reasons = []
        donor_links = donors[row['source_domain']]
        if donor_links >= 5 and donor_links / max(1, len(items)) >= .30:
            reasons.append({'signal': 'donor_concentration', 'weight': 35, 'evidence': donor_links})
        anchor = (row['anchor_text'] or '').casefold()
        if anchor_class(anchor, target, keywords) == 'commercial' and anchors[anchor] >= 5 and anchors[anchor] / len(items) >= .25:
            reasons.append({'signal': 'commercial_anchor_concentration', 'weight': 30, 'evidence': anchors[anchor]})
        if row.get('is_redirect') is True:
            reasons.append({'signal': 'provider_observed_redirect', 'weight': 20, 'evidence': True})
        if not reasons:
            continue
        authority = row.get('source_domain_authority')
        if authority is not None and authority < 10:
            reasons.append({'signal': 'low_provider_authority', 'weight': 10, 'evidence': authority})
        score = min(100, sum(reason['weight'] for reason in reasons))
        output.append({**row, 'risk_score': score, 'reasons': reasons, 'confidence': 'sample_heuristic',
                       'priority': 'high' if score >= 60 else 'review',
                       'recommendation': 'Откройте страницу донора и проверьте контекст, анкор и назначение ссылки.',
                       'expected_effect': 'Подтверждение или исключение сигнала перед принятием решения.'})
    return sorted(output, key=lambda row: -row['risk_score'])
