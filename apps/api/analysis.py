import re
import unicodedata
from urllib.parse import urlsplit


DEMO = {
    'тренажер егэ математика': ('edumaia.ru', 'stepik.example', 'vector.edu.example'),
    'егэ математика профиль': ('vector.edu.example', 'edumaia.ru', 'stepik.example'),
    'решение задач егэ по математике': ('stepik.example', 'vector.edu.example', 'formula.edu.example'),
    'ии репетитор по математике': ('formula.edu.example', 'vector.edu.example', 'edumaia.ru'),
    'пробник егэ по математике': ('stepik.example', 'vector.edu.example', 'formula.edu.example', 'edumaia.ru'),
    'тренажер егэ математика база': ('vector.edu.example', 'formula.edu.example', 'stepik.example'),
}


def hostname(value):
    parsed = urlsplit(value if '://' in value else f'https://{value}')
    if parsed.scheme not in ('http', 'https') or parsed.username is not None or parsed.port is not None:
        raise ValueError('Укажите домен или адрес HTTP(S) без порта')
    host = (parsed.hostname or '').rstrip('.').encode('idna').decode().lower()
    if len(host) > 253 or '.' not in host or not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?', host):
        raise ValueError('Укажите корректное доменное имя')
    return host


def normalize(lines):
    return list(dict.fromkeys(key for line in lines if (key := ' '.join(unicodedata.normalize('NFKC', line).lower().replace('ё', 'е').split()))))


def fixture(keyword):
    if keyword not in DEMO:
        raise ValueError('Для фразы нет демонстрационного среза')
    return [{'host': host, 'rank': rank, 'url': f'https://{host}/', 'title': host, 'snippet': ''} for rank, host in enumerate(DEMO[keyword], 1)]


def report(domain, keywords, snapshots, requested_depth=None):
    rows, rivals = [], {}
    for key in keywords:
        snap = snapshots.get(key) or {}
        results = snap.get('results')
        if results is None:
            rows.append({'keyword': key, 'rank': None, 'state': 'error' if snap.get('error') else 'no_snapshot', 'observed_at': snap.get('observed_at'), 'error': snap.get('error'), 'results': [], 'returned_depth': None})
            continue
        best = {}
        for row in sorted(results, key=lambda r: r['rank']):
            best.setdefault(row['host'], row['rank'])
        rank = best.pop(domain, None)
        in_top10 = rank is not None and rank <= 10
        for host, rival_rank in best.items():
            if rival_rank <= 10:
                rivals.setdefault(host, []).append((rival_rank, in_top10))
        if rank is not None:
            state = 'ranked'
        elif requested_depth is None or len(results) >= requested_depth:
            state = 'outside_requested_depth' if requested_depth and requested_depth > 10 else 'outside_top_10'
        else:
            state = 'not_in_returned_depth' if results else 'no_results'
        rows.append({'keyword': key, 'rank': rank, 'state': state, 'observed_at': snap.get('observed_at'), 'results': results, 'returned_depth': len(results)})
    competitors = sorted(({'domain': host, 'coverage': len(ranks), 'overlap': sum(r[1] for r in ranks), 'avg_rank': round(sum(r[0] for r in ranks)/len(ranks), 1)} for host, ranks in rivals.items()), key=lambda row: (-row['overlap'], -row['coverage'], row['avg_rank'], row['domain']))
    return {'rows': rows, 'competitors': competitors, 'total': len(rows), 'covered': sum(r['returned_depth'] is not None for r in rows), 'top3': sum(0 < (r['rank'] or 0) <= 3 for r in rows), 'top10': sum(0 < (r['rank'] or 0) <= 10 for r in rows)}


def csv_cell(value):
    return "'" + value if isinstance(value, str) and (value.startswith(('\t', '\r', '\n')) or value.lstrip().startswith(('=', '+', '-', '@'))) else value
