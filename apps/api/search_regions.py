import gzip
from functools import cache
from pathlib import Path

# shortcut: list countries with an explicit Wordstat ID, extend the map when another country is needed.
COUNTRY_WORDSTAT = {'arm': '168', 'aus': '211', 'aze': '167', 'blr': '149', 'can': '95', 'deu': '96',
                    'esp': '204', 'fra': '124', 'gbr': '102', 'geo': '169', 'ind': '994', 'isr': '181',
                    'ita': '205', 'kaz': '159', 'kgz': '207', 'mda': '208', 'rus': '225', 'srb': '180',
                    'tjk': '209', 'tkm': '170', 'tur': '983', 'ukr': '187', 'usa': '84', 'uzb': '171'}


def search_countries():
    names = region_names('yandex')
    return sorted(({'id': code, 'name': names[region]} for code, region in COUNTRY_WORDSTAT.items()), key=lambda row: row['name'])


def with_region_name(project):
    engine, region = project['engine'], project['region']
    if engine == 'google' and region in COUNTRY_WORDSTAT:
        name = region_names('yandex')[COUNTRY_WORDSTAT[region]]
    else:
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
