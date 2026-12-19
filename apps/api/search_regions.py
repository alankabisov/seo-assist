import gzip
from functools import cache
from pathlib import Path


def with_region_name(project):
    engine, region = project['engine'], project['region']
    name = region_names(engine).get(region.lstrip('0') or '0') if region and engine in ('yandex', 'google') else None
    return {**project, 'region_name': name}


def suggest_regions(query):
    term = query.strip().casefold().replace('ё', 'е')
    if not term:
        return []
    matches = []
    for identifier, name in region_names('yandex').items():
        value = identifier if term.isascii() and term.isdigit() else name.casefold().replace('ё', 'е')
        if term in value:
            matches.append((value != term, not value.startswith(term), name, identifier))
    return [{'id': identifier, 'name': name} for _, _, name, identifier in sorted(matches)[:12]]


@cache
def region_names(engine):
    with gzip.open(Path(__file__).with_name('search_regions') / f'{engine}.tsv.gz', 'rt', encoding='utf-8') as rows:
        return dict(line.rstrip('\n').split('\t', 1) for line in rows)
