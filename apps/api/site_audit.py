"""Versioned deterministic checks over observations. Rule evaluation never fetches data."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urlsplit

from site_audit_facts import header_noindex

VERSION = 1
SOURCE = 'raw_http'
GOOGLE = 'https://developers.google.com/search/docs/'
HTTP = 'https://www.rfc-editor.org/rfc/rfc9110.html'
HTML = 'https://html.spec.whatwg.org/multipage/'
ROBOTS = 'https://www.rfc-editor.org/rfc/rfc9309'
SITEMAP = 'https://www.sitemaps.org/protocol.html'
CANONICAL = GOOGLE + 'crawling-indexing/consolidate-duplicate-urls'
DIRECTIVES = GOOGLE + 'crawling-indexing/robots-meta-tag'
TITLES = GOOGLE + 'appearance/title-link'
SNIPPETS = GOOGLE + 'appearance/snippet'
LINKS = GOOGLE + 'crawling-indexing/links-crawlable'
HREFLANG = GOOGLE + 'specialty/international/localized-versions'
OPEN_GRAPH = 'https://ogp.me/'
IMAGE = HTML + 'embedded-content.html#the-img-element'


@dataclass(frozen=True)
class Rule:
    id: str
    scope: str
    kind: str
    severity: str
    title: str
    fix: str
    source: str
    evaluate: Callable
    version: int = 1

    def describe(self):
        return {k: v for k, v in vars(self).items() if k != 'evaluate'}


def result(issue, **evidence):
    return ('issue' if issue else 'pass', evidence)


def unknown(reason):
    return 'not_measured', {'reason': reason}


def na(reason):
    return 'not_applicable', {'reason': reason}


def status_test(predicate):
    def check(_, page):
        code = page['status']
        return result(predicate(code), status=code, effective_url=page['effective_url'], chain=page['redirect_chain']) if code is not None else unknown('no_http_status')
    return check


def redirect_test(state):
    def check(_, page):
        if not page['redirect_chain'] and page['status'] not in (301, 302, 303, 307, 308):
            return na('no_observed_redirect') if page['status'] else unknown('no_observed_response')
        if page['state'] in {'blocked', 'out_of_scope', 'unavailable'} and page['state'] != state:
            return unknown('redirect_not_followed_to_completion')
        return result(page['state'] == state, state=page['state'], chain=page['redirect_chain'])
    return check


def html(test):
    def check(context, page):
        facts = page.get('html')
        if facts is None:
            if page['status'] == 200 and page.get('content_type') and page['content_type'] != 'text/html':
                return na('not_html')
            return unknown('html_not_parsed')
        return test(context, page, facts)
    return check


def field_test(field, predicate, *, require=False, where='counts', detail='count'):
    def check(_, __, facts):
        if require and not facts['counts'].get(field):
            return na('element_absent')
        observed = facts[where].get(field, 0)
        return result(predicate(observed), field=field, **{detail: observed})
    return html(check)


def canonical_target(_, page, facts):
    if len(facts['canonical']) != 1 or not facts['canonical'][0] or facts['counts']['canonical'] != 1:
        return None
    target = facts['canonical'][0]
    return target if target != page['url'] else None


def canonical_test(property_test):
    def check(context, page, facts):
        target = canonical_target(context, page, facts)
        if not target:
            return na('no_distinct_valid_html_canonical')
        if urlsplit(target).hostname != context['host']:
            return na('cross_host_canonical')
        return property_test(context, {'target_url': target})
    return html(check)


def canonical_host(context, page, facts):
    target = canonical_target(context, page, facts)
    if not target:
        return na('no_distinct_valid_html_canonical')
    return result(urlsplit(target).hostname != context['host'], target=target)


def canonical_cycles(arcs):
    cycles, finished = {}, set()
    for url in arcs:
        offsets, path = {}, []
        while url in arcs and url not in offsets and url not in finished:
            offsets[url] = len(path)
            path.append(url)
            url = arcs[url]
        if url in offsets:
            cycle = path[offsets[url]:]
            start = cycle.index(min(cycle))
            cycle = cycle[start:] + cycle[:start]
            for member in cycle:
                cycles[member] = cycle
        finished.update(path)
    return cycles


@html
def canonical_chain(context, page, facts):
    url = page['url']
    if url in context['cycles']:
        return na('reported_as_canonical_cycle')
    target = context['canonical_graph'].get(url)
    if not target:
        return na('no_distinct_local_canonical')
    if target not in context['eligible_chain_targets']:
        return unknown('canonical_target_html_not_comparable')
    observed = context['eligible_chain_targets'][target]
    second = canonical_target(context, observed, observed['html'])
    return result(second is not None, first=target, second=second)


@html
def canonical_cycle(context, page, facts):
    url = page['url']
    if url in context['cycles']:
        return result(True, cycle=context['cycles'][url])
    if url not in context['canonical_graph']:
        return na('no_distinct_local_canonical')
    if not context['complete']:
        return unknown('comparison_coverage_limited')
    return result(False)


def target_test(test):
    def check(context, entity):
        url = entity['target_url']
        observed = context['checked'].get(url)
        if not observed:
            return unknown('target_not_observed')
        status, evidence = test(observed)
        return status, {'target': url, **evidence}
    return check


def target_http(page):
    return (result(400 <= page['status'] < 600, status=page['status'], effective_url=page['effective_url'])
            if page['status'] is not None else unknown('target_http_status_unavailable'))


def target_redirect(page):
    if page['redirect_chain'] or page['status'] in (301, 302, 303, 307, 308):
        return result(True, effective_url=page['effective_url'], chain=page['redirect_chain'])
    return result(False, status=page['status']) if page['status'] is not None else unknown('target_http_status_unavailable')


def observed_noindex(page):
    header = page.get('header_noindex')
    if header is None:
        header = header_noindex(page.get('x_robots', ''))
    if header:
        return result(True, via='x-robots-tag')
    if page.get('html') is not None:
        return result(page['html']['noindex'], via='meta robots / x-robots-tag')
    if page['status'] == 200 and page.get('content_type') and page['content_type'] != 'text/html':
        return result(False, via='x-robots-tag')
    return unknown('index_directives_not_observed')


def noindex_on_sitemap(context, entity):
    observed = context['checked'].get(entity['target_url'])
    if observed and observed['redirect_chain']:
        return na('listed_url_redirects')
    return target_test(observed_noindex)(context, entity)


def duplicate(field):
    @html
    def check(context, page, facts):
        key = facts['duplicate_keys'].get(field)
        if not key:
            return na('requires_one_nonempty_value_on_observed_indexable_html')
        if observed_noindex(page)[0] == 'issue':
            return na('observed_noindex')
        urls = context['duplicates'][field].get(key, [])
        if len(urls) > 1:
            return result(True, matching_urls=urls)
        if not context['complete']:
            return unknown('comparison_coverage_limited')
        return result(False, matching_urls=urls)
    return check


def sitemap_locations(_, row):
    invalid = row.get('invalid_loc', 0)
    if invalid or row['state'] == 'parsed':
        return result(bool(invalid), invalid_loc=invalid)
    return unknown('sitemap_entries_not_fully_read')


def sitemap_state(_, row):
    if row['state'] in {'invalid_xml', 'invalid_gzip', 'unsupported_root'}:
        return result(True, observed=row['state'])
    if row['state'] == 'parsed':
        return result(False, observed=row['state'])
    return unknown(row['state'])


def markup_test(field, predicate=bool, *, require=None):
    @html
    def check(_, __, facts):
        if 'markup' not in facts:
            return unknown('markup_not_observed')
        counts = facts['markup']
        if require and not counts.get(require, facts['counts'].get(require, 0)):
            return na('element_absent')
        count = counts.get(field, 0)
        return result(predicate(count), signal=field, count=count)
    return check


def sitemap_detail(field, predicate=bool):
    def check(_, row):
        if field not in row:
            return unknown('sitemap_detail_not_observed')
        value = row[field]
        issue = predicate(value)
        if not issue and row['state'] != 'parsed' and field != 'namespace_valid':
            return unknown('sitemap_entries_not_fully_read')
        return result(issue, **{field: value})
    return check


def response_test(field, predicate):
    def check(_, page):
        if page['status'] != 200 or page['state'] not in {'fetched', 'links_capped', 'unparsed'}:
            return unknown('successful_response_not_observed')
        if field not in page:
            return unknown('response_detail_not_observed')
        return result(predicate(page[field]), **{field: page[field]})
    return check


@html
def href_missing_or_invalid(_, __, facts):
    if 'alternates' not in facts:
        return unknown('alternates_not_observed')
    alternates = facts['alternates']
    declared = facts['markup'].get('hreflang', 0)
    if not declared:
        return na('no_hreflang')
    invalid = sum(url is None for _, url in alternates)
    if not invalid and len(alternates) < declared:
        return unknown('alternates_capped')
    return result(bool(invalid), declarations=declared, checked=len(alternates), invalid=invalid)


@html
def canonical_missing(_, page, facts):
    if page['redirect_chain'] or observed_noindex(page)[0] == 'issue':
        return na('redirect_or_observed_noindex')
    return result(not facts['counts'].get('canonical'), declarations=facts['counts'].get('canonical', 0))


def preferred_alternates(check):
    @html
    def run(context, page, facts):
        if 'alternates' not in facts:
            return unknown('alternates_not_observed')
        declared = facts['markup'].get('hreflang', 0)
        if not declared:
            return na('no_hreflang')
        if len(facts['alternates']) < declared or any(not url for _, url in facts['alternates']):
            return unknown('alternates_incomplete')
        return check(context, page, facts['alternates'])
    return run


@preferred_alternates
def alternate_locale_conflict(_, __, alternates):
    by_language = defaultdict(set)
    for language, target in alternates:
        if language:
            by_language[language].add(target)
    conflicts = sorted(lang for lang, targets in by_language.items() if len(targets) > 1)
    return result(bool(conflicts), locales=conflicts)


@preferred_alternates
def alternate_self(_, page, alternates):
    return result(not any(url == page['url'] for _, url in alternates), declared=len(alternates))


@preferred_alternates
def alternate_return(context, page, alternates):
    local = {u for _, u in alternates if u != page['url'] and urlsplit(u).hostname == context['host']}
    if not local:
        return na('no_local_alternate_target')
    missing, incomplete = [], 0
    for url in sorted(local):
        row = context['checked'].get(url) or {}
        facts = row.get('html') or {}
        peers = facts.get('alternates')
        if row.get('redirect_chain') or peers is None or len(peers) < facts.get('markup', {}).get('hreflang', 0):
            incomplete += 1
        elif not any(peer == page['url'] for _, peer in peers):
            if any(peer is None for _, peer in peers):
                incomplete += 1
            else:
                missing.append(url)
    if not missing and incomplete:
        return unknown('alternate_target_not_fully_observed')
    return result(bool(missing), checked=len(local) - incomplete, unobserved=incomplete, targets_missing_return=missing)


@html
def click_depth(context, page, _):
    depth = (context['graph'].get(page['url']) or {}).get('depth')
    if depth is None or not context['complete']:
        return unknown('shortest_path_not_confirmed')
    return result(depth >= 5, shortest_click_depth=depth, advisory_threshold=5)


@html
def dead_end(context, page, _):
    if page['state'] != 'fetched' or page['redirect_chain']:
        return unknown('source_links_not_fully_observed')
    count = len(context['outbound'].get(page['url'], ()))
    return result(not count, internal_targets=count)


def tag_count(field, where='counts'):
    return lambda facts: facts[where].get(field, 0)


RULES = (
    Rule('HTTP.NOT_FOUND', 'PAGE', 'hard', 'high', 'URL возвращает 404 или 410', 'Если URL должен работать, восстановите страницу или замените ссылки на актуальный эквивалент. Для намеренно удалённой страницы уберите внутренние ссылки и запись из sitemap.', HTTP, status_test(lambda n: n in (404, 410))),
    Rule('HTTP.SERVER_ERROR', 'PAGE', 'hard', 'high', 'Ошибка сервера 5xx', 'Проверьте журнал приложения и прокси для URL; повторите запрос после исправления.', HTTP, status_test(lambda n: 500 <= n < 600)),
    Rule('HTTP.ACCESS_RESTRICTED', 'PAGE', 'advisory', 'info', 'HTTP доступ ограничен', 'Проверьте, должен ли URL быть публичным. Не открывайте намеренно закрытые страницы.', HTTP, status_test(lambda n: n in (401, 403))),
    Rule('HTTP.RATE_LIMITED', 'PAGE', 'advisory', 'info', 'Сервер ограничил частоту запросов', 'Проверьте ограничения сервера и повторите измерение позже; 429 не доказывает постоянную недоступность.', HTTP, status_test(lambda n: n == 429)),
    Rule('HTTP.REDIRECT_LOOP', 'PAGE', 'hard', 'high', 'Цикл перенаправлений', 'Уберите циклические правила и направьте исходный URL на конечную страницу.', HTTP, redirect_test('redirect_loop')),
    Rule('HTTP.REDIRECT_LIMIT', 'PAGE', 'advisory', 'medium', 'Достигнут лимит переходов', 'Проверьте последовательность перенаправлений и сократите путь к конечному URL.', HTTP, redirect_test('redirect_limit')),
    Rule('HTTP.REDIRECT_MISSING_LOCATION', 'PAGE', 'hard', 'high', 'Перенаправление без Location', 'Настройте корректный заголовок Location на перенаправляющем ответе.', HTTP, redirect_test('redirect_missing_location')),
    Rule('HTTP.REDIRECT_INVALID_LOCATION', 'PAGE', 'hard', 'high', 'Перенаправление на неподдерживаемый адрес', 'Проверьте Location и укажите корректный HTTP(S) URL на стандартном порту.', HTTP, redirect_test('redirect_invalid_location')),
    Rule('INDEX.ROBOTS_BLOCKED', 'PAGE', 'advisory', 'info', 'Отказ по правилам robots.txt', 'Уточните назначение URL и правило для краулера. Блокировка обхода не равна отсутствию в поиске.', ROBOTS,
         lambda _, p: result(p.get('reason') == 'robots_disallowed', effective_url=p['effective_url'], chain=p['redirect_chain'])
         if p.get('reason') == 'robots_disallowed' or p['status'] else unknown(p.get('reason') or p['state'])),
    Rule('INDEX.NOINDEX_OBSERVED', 'PAGE', 'advisory', 'info', 'Наблюдается директива noindex', 'Сверьте директиву с назначением URL. Удаляйте её только для страниц, которые должны индексироваться.', DIRECTIVES,
         lambda _, p: observed_noindex(p) if not p['redirect_chain'] else na('requested_url_redirects')),
    Rule('CANONICAL.INVALID', 'PAGE', 'hard', 'medium', 'Пустой или неподдерживаемый canonical', 'Задайте действительный HTTP(S) URL в rel=canonical. Предпочтителен абсолютный URL.', CANONICAL,
         html(lambda _, __, f: result(None in f['canonical'], inspected=len(f['canonical']), total=f['counts']['canonical'])
              if f['canonical'] and (None in f['canonical'] or len(f['canonical']) == f['counts']['canonical']) else
              unknown('canonical_sample_capped') if f['canonical'] else na('canonical_absent'))),
    Rule('CANONICAL.MULTIPLE', 'PAGE', 'hard', 'medium', 'Несколько HTML canonical', 'Оставьте одну согласованную декларацию canonical; проверьте шаблон и плагины.', CANONICAL, field_test('canonical', lambda n: n > 1, require=True)),
    Rule('CANONICAL.CROSS_HOST', 'PAGE', 'advisory', 'info', 'Canonical указывает на другой хост', 'Убедитесь, что это намеренная консолидация и целевой документ эквивалентен исходному.', CANONICAL, html(canonical_host)),
    Rule('CANONICAL.TARGET_HTTP_ERROR', 'PAGE', 'hard', 'high', 'Canonical ведёт на HTTP ошибку', 'Перенесите canonical на рабочий эквивалентный URL или восстановите целевую страницу.', CANONICAL, canonical_test(target_test(target_http))),
    Rule('CANONICAL.TARGET_REDIRECT', 'PAGE', 'heuristic', 'medium', 'Целевой URL canonical перенаправляется', 'Если конечная страница эквивалентна исходной, укажите её напрямую.', CANONICAL, canonical_test(target_test(target_redirect))),
    Rule('CANONICAL.TARGET_NOINDEX', 'PAGE', 'heuristic', 'medium', 'Цель canonical содержит noindex', 'Согласуйте canonical с политикой индексирования целевой страницы.', CANONICAL, canonical_test(noindex_on_sitemap)),
    Rule('CANONICAL.CHAIN', 'PAGE', 'heuristic', 'medium', 'Последовательность canonical', 'Укажите конечную предпочтительную страницу напрямую, если документы эквивалентны.', CANONICAL, canonical_chain),
    Rule('CANONICAL.CYCLE', 'PAGE', 'hard', 'high', 'Цикл HTML canonical', 'Выберите один предпочтительный URL и устраните циклические декларации.', CANONICAL, canonical_cycle),
    Rule('SITEMAP.INVALID_DOCUMENT', 'SITEMAP', 'hard', 'medium', 'Карта сайта не разбирается', 'Проверьте формат XML, корневой элемент и целостность gzip. Повторно выгрузите карту.', SITEMAP, sitemap_state),
    Rule('SITEMAP.INVALID_LOC', 'SITEMAP', 'hard', 'medium', 'В карте сайта отсутствует допустимый loc', 'Для каждой записи укажите корректный абсолютный HTTP(S) URL в loc.', SITEMAP, sitemap_locations),
    Rule('SITEMAP.URL_HTTP_ERROR', 'SITEMAP_URL', 'hard', 'high', 'URL из sitemap возвращает HTTP ошибку', 'Уберите недоступный URL из карты или восстановите предполагаемую целевую страницу.', SITEMAP, target_test(target_http)),
    Rule('SITEMAP.URL_REDIRECT', 'SITEMAP_URL', 'heuristic', 'medium', 'URL из sitemap перенаправляется', 'Добавляйте в sitemap только предпочтительные конечные URL.', SITEMAP, target_test(target_redirect)),
    Rule('SITEMAP.URL_NOINDEX', 'SITEMAP_URL', 'heuristic', 'medium', 'URL из sitemap содержит noindex', 'Удалите URL из карты либо снимите noindex, если страницу действительно нужно индексировать.', DIRECTIVES, noindex_on_sitemap),
    Rule('LINK.BROKEN_INTERNAL', 'LINK', 'hard', 'high', 'Внутренняя ссылка ведёт на 404 или 410', 'Обновите href на подходящую рабочую страницу или удалите устаревшую ссылку.', LINKS,
         target_test(lambda p: result(p['status'] in (404, 410), status=p['status'], effective_url=p['effective_url'])
                     if p['status'] is not None else unknown('target_http_status_unavailable'))),
    Rule('LINK.REDIRECT_INTERNAL', 'LINK', 'heuristic', 'medium', 'Внутренняя ссылка ведёт через редирект', 'Проверьте назначение ссылки и укажите конечный URL напрямую, если он предпочтительный.', LINKS, target_test(target_redirect)),
    Rule('LINK.BROKEN_EXTERNAL', 'EXTERNAL_URL', 'hard', 'low', 'Исходящий URL из выборки возвращает 404 или 410', 'Замените ссылки на доступный первоисточник либо уберите устаревшую ссылку.', HTTP,
         lambda _, p: result(p['status'] in (404, 410), status=p['status'], effective_url=p['effective_url'])
         if p['status'] is not None else unknown('external_http_status_unavailable')),
    Rule('ONPAGE.TITLE_MISSING', 'PAGE', 'hard', 'medium', 'Нет элемента title', 'Добавьте осмысленный title в head документа.', TITLES, field_test('title', lambda n: n == 0)),
    Rule('ONPAGE.TITLE_EMPTY', 'PAGE', 'hard', 'medium', 'Пустой title', 'Заполните title текстом, который отличает эту страницу.', TITLES, field_test('title', bool, where='empty', require=True)),
    Rule('ONPAGE.TITLE_MULTIPLE', 'PAGE', 'hard', 'medium', 'Несколько элементов title', 'Оставьте один title в head документа.', HTML + 'semantics.html#the-title-element', field_test('title', lambda n: n > 1, require=True)),
    Rule('ONPAGE.TITLE_LONG', 'PAGE', 'advisory', 'info', 'Title длиннее 65 символов', 'Поставьте важную информацию в начало. Это порог редакторской подсказки, а не ограничение поисковика.', TITLES, field_test('title', lambda n: n > 65, where='length', require=True, detail='characters')),
    Rule('ONPAGE.TITLE_DUPLICATE', 'PAGE', 'heuristic', 'medium', 'Одинаковый title на нескольких URL', 'Проверьте, нужны ли разные URL. Для самостоятельных страниц уточните title.', TITLES, duplicate('title')),
    Rule('ONPAGE.DESCRIPTION_MISSING', 'PAGE', 'advisory', 'info', 'Нет meta description', 'Для важных страниц добавьте точное описание, если оно полезно пользователю.', SNIPPETS, field_test('description', lambda n: n == 0)),
    Rule('ONPAGE.DESCRIPTION_EMPTY', 'PAGE', 'advisory', 'info', 'Пустой meta description', 'Заполните описание для важных страниц либо уберите пустую декларацию.', SNIPPETS, field_test('description', bool, where='empty', require=True)),
    Rule('ONPAGE.DESCRIPTION_MULTIPLE', 'PAGE', 'hard', 'low', 'Несколько meta description', 'Оставьте одно описание; проверьте плагины и шаблон head.', HTML + 'semantics.html#meta-description', field_test('description', lambda n: n > 1, require=True)),
    Rule('ONPAGE.DESCRIPTION_DUPLICATE', 'PAGE', 'advisory', 'info', 'Одинаковое описание на нескольких URL', 'Напишите отдельные описания для важных самостоятельных страниц.', SNIPPETS, duplicate('description')),
    Rule('ONPAGE.H1_MISSING', 'PAGE', 'advisory', 'info', 'Нет H1 в исходном HTML', 'Убедитесь, что основной видимый заголовок понятен и отражён в структуре документа.', TITLES, field_test('h1', lambda n: n == 0)),
    Rule('ONPAGE.H1_EMPTY', 'PAGE', 'advisory', 'info', 'Пустой H1 в исходном HTML', 'Удалите пустой заголовок или заполните его видимым текстом.', HTML + 'sections.html#headings-and-outlines', field_test('h1', bool, where='empty', require=True)),
    Rule('ONPAGE.H1_MULTIPLE', 'PAGE', 'advisory', 'info', 'Несколько H1 в исходном HTML', 'Проверьте, ясно ли выделен главный заголовок. Само количество H1 не доказывает проблему с ранжированием.', TITLES, field_test('h1', lambda n: n > 1, require=True)),
    Rule('ONPAGE.H1_DUPLICATE', 'PAGE', 'advisory', 'info', 'Одинаковый H1 на нескольких URL', 'Проверьте самостоятельные страницы на шаблонные заголовки и уточните тему каждой.', TITLES, duplicate('h1')),
    Rule('ONPAGE.LANG_MISSING', 'PAGE', 'advisory', 'info', 'Не задан lang у корневого элемента', 'Укажите язык документа с помощью атрибута lang на html.', HTML + 'dom.html#the-lang-and-xml:lang-attributes',
         html(lambda _, __, f: result(not f['locale_declared'], lang_present=f['locale_declared']))),
    Rule('MOBILE.VIEWPORT_MISSING', 'PAGE', 'advisory', 'info', 'Нет непустого meta viewport', 'Для адаптивной страницы задайте viewport с шириной устройства; проверьте вид на мобильном.', 'https://web.dev/articles/responsive-web-design-basics',
         html(lambda _, __, f: result(tag_count('viewport')(f) == tag_count('viewport', 'empty')(f),
                                       declarations=tag_count('viewport')(f), empty=tag_count('viewport', 'empty')(f)))),
    Rule('MEDIA.IMAGE_ALT_MISSING', 'PAGE', 'advisory', 'info', 'Изображения без атрибута alt', 'Опишите значимые изображения. Для сугубо декоративных используйте alt="".', GOOGLE + 'appearance/google-images',
         html(lambda _, __, f: result(bool(tag_count('missing_alt')(f)), missing=tag_count('missing_alt')(f), images=tag_count('images')(f))
              if tag_count('images')(f) else na('no_images'))),
    Rule('SCHEMA.JSONLD_INVALID_SYNTAX', 'PAGE', 'hard', 'medium', 'Синтаксическая ошибка JSON-LD', 'Исправьте синтаксис блоков application/ld+json и проверьте их валидатором. Этот результат не проверяет право на расширенный сниппет.', GOOGLE + 'appearance/structured-data/intro-structured-data',
         html(lambda _, __, f: result(bool(tag_count('invalid_jsonld')(f)), invalid=tag_count('invalid_jsonld')(f), blocks=tag_count('jsonld')(f))
              if tag_count('jsonld')(f) else na('no_jsonld'))),
    Rule('HTTP.FINAL_CLEARTEXT', 'PAGE', 'advisory', 'medium', 'Ответ получен по HTTP без TLS', 'Проверьте эквивалентный HTTPS URL и настройте прямой переход на него.', HTTP,
         response_test('effective_url', lambda url: urlsplit(url).scheme == 'http')),
    Rule('HTTP.EMPTY_BODY', 'PAGE', 'heuristic', 'medium', 'Пустое тело ответа 200', 'Если URL должен показывать документ, проверьте шаблон и серверный ответ. Для намеренно пустого ответа уточните статус.', HTTP,
         response_test('body_bytes', lambda n: n == 0)),
    Rule('HTTP.CONTENT_TYPE_MISSING', 'PAGE', 'advisory', 'info', 'Не указан тип ответа', 'Отправляйте Content-Type, соответствующий фактическому документу.', HTTP,
         response_test('content_type', lambda value: not value)),
    Rule('CANONICAL.HTML_MISSING', 'PAGE', 'advisory', 'info', 'Нет HTML canonical', 'При наличии дубликатов проверьте, задан ли предпочтительный URL в HTML или HTTP-заголовке. Для уникального URL тег необязателен.', CANONICAL, canonical_missing),
    Rule('CANONICAL.HTTPS_TO_HTTP', 'PAGE', 'heuristic', 'medium', 'Canonical с HTTPS указывает на HTTP', 'Используйте HTTPS-эквивалент, если он предпочтительный и доступен.', CANONICAL,
         html(lambda _, p, f: result(urlsplit(f['canonical'][0]).scheme == 'http', target=f['canonical'][0])
              if len(f['canonical']) == f['counts'].get('canonical') == 1 and f['canonical'][0] and urlsplit(p['effective_url']).scheme == 'https'
              else na('no_single_canonical_on_https'))),
    Rule('SITEMAP.XML_NAMESPACE', 'SITEMAP', 'hard', 'medium', 'Неверное пространство имён sitemap', 'Используйте namespace http://www.sitemaps.org/schemas/sitemap/0.9 для корневого элемента.', SITEMAP,
         sitemap_detail('namespace_valid', lambda valid: not valid)),
    Rule('SITEMAP.EMPTY', 'SITEMAP', 'advisory', 'info', 'Нет записей в карте сайта', 'Если карта должна перечислять URL или дочерние карты, проверьте её генератор.', SITEMAP,
         sitemap_detail('entries', lambda count: not count)),
    Rule('SITEMAP.DUPLICATE_LOC', 'SITEMAP', 'advisory', 'info', 'Повторяющийся loc в одной карте', 'Оставьте одну запись для каждого URL внутри файла.', SITEMAP, sitemap_detail('duplicate_loc')),
    Rule('SITEMAP.MULTIPLE_LOC_PER_ENTRY', 'SITEMAP', 'hard', 'medium', 'Несколько loc внутри одной записи', 'Объявляйте ровно один loc внутри каждой записи url или sitemap.', SITEMAP, sitemap_detail('multiple_loc')),
    Rule('SITEMAP.INVALID_LASTMOD', 'SITEMAP', 'hard', 'low', 'Неверный формат lastmod', 'Передайте корректную дату YYYY-MM-DD или дату со временем и часовым поясом; если дата неизвестна, не указывайте lastmod.', SITEMAP, sitemap_detail('invalid_lastmod')),
    Rule('LINK.EMPTY_HREF', 'PAGE', 'advisory', 'info', 'Пустой href у ссылки', 'Укажите адрес назначения или используйте кнопку для действия без навигации.', LINKS, markup_test('anchor_empty')),
    Rule('LINK.SCRIPT_HREF', 'PAGE', 'advisory', 'info', 'Переход задан через javascript: в href', 'Для доступных краулеру страниц используйте обычный href. Для действия без навигации используйте кнопку.', LINKS, markup_test('anchor_script')),
    Rule('ONPAGE.LANG_MALFORMED', 'PAGE', 'advisory', 'info', 'Подозрительный формат lang', 'Проверьте языковой тег BCP 47, например ru или en-GB. Проверяется форма, а не язык текста.', HTML + 'dom.html#the-lang-and-xml:lang-attributes', markup_test('lang_invalid')),
    Rule('ONPAGE.HEADING_LEVEL_SKIP', 'PAGE', 'advisory', 'info', 'Пропуск уровня при переходе к подзаголовку', 'Проверьте логическую вложенность заголовков. Пропуск при возврате к родителю не считается ошибкой.', 'https://www.w3.org/WAI/tutorials/page-structure/headings/', markup_test('heading_skip')),
    Rule('ONPAGE.META_REFRESH', 'PAGE', 'advisory', 'info', 'Используется meta refresh', 'Проверьте, нужен ли автоматический переход или обновление. Для постоянного переезда предпочтителен серверный редирект.', GOOGLE + 'crawling-indexing/301-redirects', markup_test('refresh')),
    Rule('MOBILE.VIEWPORT_ZOOM_DISABLED', 'PAGE', 'advisory', 'info', 'Viewport запрещает масштабирование', 'Не запрещайте пользователям масштабировать страницу; проверьте на мобильном.', 'https://www.w3.org/WAI/standards-guidelines/act/rules/b4f0c3/', markup_test('viewport_zoom_disabled')),
    Rule('MEDIA.IMAGE_NO_SOURCE', 'PAGE', 'advisory', 'info', 'У изображения нет src и srcset в исходном HTML', 'Проверьте, доступна ли картинка через img или picture. Если её добавляет JavaScript, проверьте отрисованную страницу.', IMAGE, markup_test('img_no_source', require='images')),
    Rule('MEDIA.IMAGE_DIMENSIONS_MISSING', 'PAGE', 'advisory', 'info', 'У изображения не заданы оба HTML-размера', 'Проверьте, зарезервировано ли место под изображение через размеры или CSS. Отсутствие атрибутов само по себе не доказывает CLS.', 'https://web.dev/articles/optimize-cls', markup_test('img_no_dimensions', require='images')),
    Rule('INTL.HREFLANG_MALFORMED', 'PAGE', 'hard', 'medium', 'Некорректная форма hreflang', 'Используйте языковой код и при необходимости регион либо x-default. Проверка формы не заменяет проверку поддерживаемых кодов.', HREFLANG, markup_test('hreflang_malformed', require='hreflang')),
    Rule('INTL.HREFLANG_INVALID_TARGET', 'PAGE', 'hard', 'medium', 'У hreflang нет поддерживаемого URL', 'Укажите абсолютный HTTP(S) URL альтернативной страницы в href.', HREFLANG, href_missing_or_invalid),
    *(Rule(f'SOCIAL.{field.upper().replace(":", "_")}_MISSING', 'PAGE', 'advisory', 'info', f'В разметке Open Graph нет {field}',
           f'Добавьте непустое свойство {field}, если нужна корректная карточка для публикации.', OPEN_GRAPH,
           markup_test(field, lambda count: not count, require='og'))
      for field in ('og:title', 'og:type', 'og:image', 'og:url')),
    Rule('INTL.HREFLANG_LOCALE_CONFLICT', 'PAGE', 'hard', 'medium', 'Один hreflang ведёт на разные URL', 'Оставьте один URL на язык и регион в наборе альтернатив.', HREFLANG, alternate_locale_conflict),
    Rule('INTL.HREFLANG_MISSING_SELF', 'PAGE', 'advisory', 'info', 'В hreflang нет ссылки на текущую страницу', 'Добавьте текущий URL в набор альтернатив с подходящим языковым кодом.', HREFLANG, alternate_self),
    Rule('INTL.HREFLANG_MISSING_RETURN', 'PAGE', 'hard', 'medium', 'У альтернативы нет обратного hreflang в HTML', 'Добавьте обратную декларацию. Если ссылки заданы в sitemap или HTTP, проверьте согласованность источников.', HREFLANG, alternate_return),
    Rule('LINK.TARGET_SERVER_ERROR', 'LINK', 'hard', 'high', 'Внутренняя ссылка ведёт на ответ 5xx', 'Восстановите целевую страницу или замените ссылку; повторите обход для подтверждения.', HTTP,
         target_test(lambda p: result(500 <= p['status'] < 600, status=p['status']) if p['status'] is not None else unknown('target_http_status_unavailable'))),
    Rule('LINK.TARGET_NOINDEX', 'LINK', 'advisory', 'info', 'Ссылка ведёт на страницу с noindex', 'Сверьте назначение ссылки и страницы. Рабочая навигация на намеренно закрытые от поиска URL допустима.', DIRECTIVES, noindex_on_sitemap),
    Rule('LINK.DEEP_CLICK_PATH', 'PAGE', 'heuristic', 'info', 'До страницы не менее пяти переходов', 'Если страница важна, добавьте уместную ссылку с более доступной страницы. Порог — эвристика.', LINKS, click_depth),
    Rule('LINK.NO_INTERNAL_OUTBOUND', 'PAGE', 'advisory', 'info', 'В исходном HTML нет ссылок на другие страницы сайта', 'Проверьте доступность навигации и полезных следующих шагов; учтите ссылки, добавляемые скриптами.', LINKS, dead_end),
    Rule('CONTENT.EXACT_MAIN_DUPLICATE', 'PAGE', 'heuristic', 'medium', 'Совпадает основной текст двух или более страниц', 'Проверьте назначение совпадающих страниц. Объединяйте только действительно эквивалентные URL.', CANONICAL, duplicate('main')),
)


def _evaluate_rules(observation, rules):
    """Replay rules over stored observations, retaining exact entity identities."""
    checked = {p['url']: p for p in observation['checked']}
    pages = list(checked.values())
    duplicates = defaultdict(lambda: defaultdict(list))
    for page in pages:
        if page.get('html') and observed_noindex(page)[0] != 'issue':
            for field, key in page['html']['duplicate_keys'].items():
                duplicates[field][key].append(page['url'])
    for keys in duplicates.values():
        for urls in keys.values():
            urls.sort()
    # The edge data is preserved separately, even when checks are per distinct source→target pair.
    links = sorted({(edge['source_url'], edge['target_url']) for edge in observation['edges']})
    scopes = {'PAGE': ((p['url'], p) for p in pages),
              'SITEMAP': ((row['url'], row) for row in observation['sitemaps']),
              'SITEMAP_URL': ((url, {'target_url': url}) for url in observation['sitemap_urls']),
              'EXTERNAL_URL': ((row['url'], row) for row in observation['outgoing_checks']),
              'LINK': (((src, dst), {'source_url': src, 'target_url': dst}) for src, dst in links)}
    scopes = {scope: list(rows) for scope, rows in scopes.items()}
    outbound = defaultdict(set)
    for source, target in links:
        if source != target:
            outbound[source].add(target)
    context = {'host': observation['scope'], 'checked': checked, 'complete': observation['coverage_complete'], 'duplicates': duplicates,
               'graph': {p['url']: p for p in observation.get('pages', ())}, 'outbound': outbound}
    eligible = {p['url']: p for p in pages if p.get('html') is not None and not p['redirect_chain']
                and (not p['html']['canonical'] or len(p['html']['canonical']) == p['html']['counts']['canonical'] == 1 and p['html']['canonical'][0])}
    arcs = {url: target for url, p in eligible.items() if (target := canonical_target(context, p, p['html']))
            and urlsplit(target).hostname == context['host']}
    context.update(canonical_graph=arcs, cycles=canonical_cycles(arcs), eligible_chain_targets=eligible)
    for rule in rules:
        yield rule, _evaluate_entities(rule, context, scopes[rule.scope])


def _evaluate_entities(rule, context, rows):
    for key, row in rows:
        try:
            state, evidence = rule.evaluate(context, row)
            if state == 'issue':
                state = 'fail' if rule.kind == 'hard' else 'warn'
        except (ValueError, KeyError, TypeError, RecursionError):
            state, evidence = 'error', {'reason': 'evaluation_failed'}
        yield key, state, evidence


def evaluate(observation):
    """Compare only directly observed HTML; evaluate internal targets by requested identity."""
    report = []
    for rule, entities in _evaluate_rules(observation, RULES):
        counts = dict.fromkeys(('pass', 'fail', 'warn', 'not_measured', 'not_applicable', 'error'), 0)
        findings = []
        unavailable = Counter()
        for key, state, evidence in entities:
            counts[state] += 1
            if state in {'fail', 'warn'}:
                findings.append({'url': key[0] if rule.scope == 'LINK' else key, 'evidence': evidence})
            elif state in {'not_measured', 'not_applicable', 'error'}:
                unavailable[evidence['reason']] += 1
        report.append({**rule.describe(), 'counts': counts, 'findings': findings, 'unavailable_reasons': dict(unavailable)})
    return {'version': VERSION, 'source': SOURCE, 'rules': report}


if __name__ == '__main__':
    import json

    print(json.dumps({'version': VERSION, 'rules': [rule.describe() for rule in RULES]}, ensure_ascii=False, indent=2))
