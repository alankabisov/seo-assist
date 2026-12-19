'use client';

import { useEffect, useState, type FormEvent, type ReactNode } from 'react';
import AuditLab from './audit-lab';
import AuditOperations from './audit-operations';
import AuditSources from './audit-sources';
import type { Project } from './overview';

const tabs = {
  overview: 'Обзор', links: 'Обратные ссылки', domains: 'Ссылающиеся домены', anchors: 'Анкорный список',
  changes: 'Новые и потерянные', competitors: 'Ссылки конкурентов', gap: 'Backlink Gap', risk: 'Аудит ссылок',
  monitors: 'Мониторинг', opportunities: 'Возможности линкбилдинга', internal: 'Внутренняя перелинковка',
};
type Tab = keyof typeof tabs;
const reports: Record<string, string> = {
  summary: 'Сводка', metrics: 'Основные метрики', backlinks: 'Список ссылок', raw: 'Первая ограниченная порция без сортировки',
  referring_domains: 'Домены', anchors: 'Анкоры', changes: 'Новые и потерянные ссылки', domain_changes: 'Новые и потерянные домены',
  history: 'Активные ссылки по дням', change_counts: 'Новые и потерянные ссылки по дням', domain_change_counts: 'Новые и потерянные домены по дням',
  ips: 'Ссылающиеся IP', subnets: 'Число подсетей', pages: 'Страницы со ссылками', domain_authority: 'Авторитетность домена',
  page_authority: 'Авторитетность страницы', domain_authority_history: 'История авторитетности домена', page_authority_history: 'История авторитетности страницы',
};
const reportTabs: Partial<Record<Tab, string[]>> = {
  overview: ['summary', 'metrics', 'history', 'pages', 'ips', 'subnets', 'domain_authority', 'page_authority', 'domain_authority_history', 'page_authority_history'],
  links: ['backlinks', 'raw'], domains: ['referring_domains'], anchors: ['anchors'],
  changes: ['changes', 'domain_changes', 'change_counts', 'domain_change_counts'], competitors: ['referring_domains', 'backlinks', 'summary', 'pages'],
  risk: ['backlinks', 'changes'],
};
const dated = new Set(['changes', 'domain_changes', 'history', 'change_counts', 'domain_change_counts', 'domain_authority_history', 'page_authority_history']);
const listReports = new Set(['backlinks', 'raw', 'referring_domains', 'anchors', 'changes', 'domain_changes', 'ips', 'pages']);
const linkReports = new Set(['backlinks', 'raw', 'changes']);
const labels: Record<string, string> = {
  source_url: 'Страница донора', source_domain: 'Домен донора', target_url: 'Целевая страница', anchor_text: 'Анкор',
  domain: 'Домен', first_seen_at: 'Обнаружено', last_seen_at: 'Последний обход', lost_at: 'Потеря по индексу', is_follow: 'Follow',
  backlinks: 'Ссылки', referring_domains: 'Домены', domain_authority: 'Авторитетность домена', page_authority: 'Авторитетность страницы',
  follow: 'Follow', nofollow: 'Nofollow', ips: 'Ссылающиеся IP', subnets: 'Подсети', linked_pages: 'Страницы со ссылками',
  source_domain_authority: 'Авторитетность домена донора', source_page_authority: 'Авторитетность страницы донора', status: 'Статус', date: 'Дата',
  new: 'Новые', lost: 'Потерянные', category: 'Категория', ip: 'IP', url: 'Страница', event_at: 'Дата изменения',
  risk_score: 'Сигнал риска', reasons: 'Основания', recommendation: 'Что проверить', checked_at: 'Проверено', http_status: 'HTTP',
  source: 'Источник', interval_hours: 'Интервал, ч', events: 'События', crawl_details: 'Наблюдение', observed_at: 'Дата свидетельства',
  label: 'Значение', count: 'Количество', excerpt: 'Контекст упоминания', serp_observed_at: 'Снимок выдачи', evidence: 'Свидетельства',
  priority: 'Приоритет', confidence: 'Уверенность', expected_effect: 'Ожидаемый результат',
  depth: 'Глубина', incoming: 'Входящие', relative_weight: 'Вес в выборке', redirect_chain: 'Цепочка адресов', state: 'Результат',
  effective_url: 'Ответивший адрес', reason: 'Основание', target: 'Целевой адрес', content_type: 'Тип ответа', x_robots: 'X-Robots-Tag',
  invalid_loc: 'Некорректные loc', outside_scope: 'За пределами хоста',
};
const words: Record<string, string> = {
  queued: 'В очереди', running: 'Выполняется', done: 'Готово', failed: 'Ошибка', present: 'Найдена в HTML', reported: 'Импортировано',
  not_observed: 'Не найдена в HTML', inaccessible: 'Недоступна', blocked: 'Обход ограничен', indexed_active: 'Активна по индексу',
  new: 'Новая по индексу', lost: 'Потеряна по индексу', crawler: 'Локальная проверка', webmaster_export: 'Импорт вебмастера',
  common_crawl_wat: 'Архив Common Crawl WAT', common_crawl_warc: 'Архив Common Crawl WARC',
  empty: 'Без анкора', url: 'URL', brand: 'Брендовый', exact_keyword: 'Точное вхождение', partial_keyword: 'Частичное вхождение',
  commercial: 'Коммерческий', informational: 'Информационный', generic: 'Общий', unclassified: 'Не классифицирован',
  donor_concentration: 'Концентрация ссылок с одного донора', commercial_anchor_concentration: 'Концентрация коммерческого анкора',
  provider_observed_redirect: 'Редирект в индексе', low_provider_authority: 'Низкий InLink Rank донора',
  link_observed: 'Ссылка обнаружена', link_not_observed_twice: 'Ссылка не найдена в двух обходах', anchor_text_changed: 'Анкор изменился',
  rel_changed: 'Атрибуты rel изменились', http_status_changed: 'HTTP статус изменился', source_access_changed: 'Доступность изменилась',
  redirect_loop: 'Цикл перенаправлений', redirect_limit: 'Лимит перенаправлений', out_of_scope: 'За пределами хоста',
  fetched: 'Получен ответ', unavailable: 'Нет ответа', unparsed: 'HTML не разобран', unlinked_mention: 'Упоминание без ссылки',
  unverified: 'Не проверено', brand_not_observed: 'Бренд не найден', already_linked: 'Ссылка уже есть', own_site: 'Собственный сайт',
  high: 'Высокий', review: 'Проверить', sample_heuristic: 'Эвристика выборки',
};
const stages: Record<string, string> = { discovered: 'Найдена', shortlisted: 'В отборе', planned: 'Запланирована', contacted: 'Отправлено обращение', in_progress: 'В работе', link_placed: 'Ссылка размещена', verified: 'Проверена', rejected: 'Отклонена' };
const providerNames: Record<string, string> = { se_ranking: 'SE Ranking', disabled: 'Источник выключен' };
const number = new Intl.NumberFormat('ru-RU');

type Row = Record<string, unknown>;
type Request = <T>(path: string, body?: object) => Promise<T>;
type Usage = { available: number; monthly_limit: number; accounted: number; held: number; project_limit: number; month: string };
type Capabilities = { provider: string; reason?: string; reports: Record<string, string[]>; usage: Usage; provider_balance?: { remaining_provider_credits: number; fetched_at: string }; verification_enabled: boolean; unlinked_mentions: string; ai: string };
type ReportData = { status: string; provider: string; target: string; items: Row[]; loaded: number; received?: number; filtered?: number; fetched_at?: string; fresh?: boolean; next_offset?: number | null; snapshots?: { day: string; metrics: Row }[]; metric_names?: Record<string, string>; start?: string; end?: string };
type Quote = { max_credits: number; usage: Usage; cache_hit: boolean; report: string; mode: string; target: string; records: number; start?: string; end?: string };
type Job = { id: string | null; status: string; message?: string; charged?: number };
type MonitorData = { items: Row[]; next_cursor?: number };
type Mentions = { status: string; result?: { brand: string; checked: Row[]; has_candidates: boolean } };
type AuditRule = { id: string; title: string; severity: string; kind: string; fix: string; source: string; findings: Row[]; counts: Record<string, number>; unavailable_reasons: Record<string, number> };
type AuditRun = { id: number; status: string; created_at: string };
type Internal = { id?: number; status: string; finished_at?: string; result?: { scope: string; max_pages: number; attempted?: number; remaining_known?: number; coverage_complete: boolean; pages: Row[]; checked: Row[]; edges: Row[]; outgoing_checks: Row[]; sitemaps?: Row[]; orphan_candidates: string[]; suggestions: Row[]; anchors: [string, number][]; technical?: { version: number; rules: AuditRule[] } } };
type Gap = { provider: string; coverage_complete: boolean; total: number; profiles: { target: string; loaded: number; total: number | null; fetched_at?: string; complete: boolean }[]; matrix: { target: string; counts: number[] }[]; items: { domain: string; competitors: string[]; shared: boolean | null; score: number | null; stage: string; action?: string; reasons: string[] }[] };

function value(data: unknown): ReactNode {
  if (data === null || data === undefined) return '—';
  if (typeof data === 'number') return number.format(data);
  if (typeof data === 'boolean') return data ? 'Да' : 'Нет';
  if (typeof data === 'string') return typeof words[data] === 'string' ? words[data] : data || 'Без анкора';
  if (Array.isArray(data)) return data.length ? <ul>{data.map((item, i) => <li key={i}>{value(item)}</li>)}</ul> : '—';
  if (typeof data === 'object') {
    const item = data as Row;
    if (item.signal) return <>{value(item.signal)}: {value(item.evidence)}</>;
    if (item.type) return <>{value(item.type)}{item.after != null ? <>: {value(item.after)}</> : null}</>;
    return <details><summary>Показать</summary><dl>{Object.entries(item).filter(([, v]) => v != null && v !== '').map(([k, v]) => <div key={k}><dt>{labels[k] || k}</dt><dd>{value(v)}</dd></div>)}</dl></details>;
  }
  return '—';
}

function Table({ columns, rows, action, metrics }: { columns: string[]; rows: Row[]; action?: (row: Row) => ReactNode; metrics?: Record<string, string> }) {
  return <div className="tableScroll"><table><thead><tr>{columns.map(col => <th scope="col" key={col}>{metrics?.[col] ?? labels[col] ?? col}</th>)}{action && <th scope="col">Действие</th>}</tr></thead><tbody>
    {rows.map((row, i) => <tr key={String(row.id ?? i)}>{columns.map(col => <td className={col.includes('url') ? 'linkUrl' : undefined} key={col}>{value(row[col])}</td>)}{action && <td>{action(row)}</td>}</tr>)}
  </tbody></table></div>;
}

const auditCategories: Record<string, string> = { HTTP: 'HTTP', INDEX: 'Индексируемость', CANONICAL: 'Canonical', SITEMAP: 'Карты сайта', LINK: 'Ссылки', ONPAGE: 'Разметка страницы', MOBILE: 'Мобильные', MEDIA: 'Изображения', SCHEMA: 'Структурированные данные', INTL: 'Языковые версии', SOCIAL: 'Социальные карточки', CONTENT: 'Контент' };
const auditStates: Record<string, string> = { fail: 'Нарушения', warn: 'Наблюдения', pass: 'Без замечаний', not_measured: 'Не измерено', not_applicable: 'Неприменимо', error: 'Ошибка правила' };
const auditSeverity: Record<string, string> = { high: 'Высокая', medium: 'Средняя', low: 'Низкая', info: 'Информация' };

function AuditRuleDetails({ rule, search }: { rule: AuditRule; search: string }) {
  const [open, setOpen] = useState(false);
  const [offset, setOffset] = useState(0);
  const showAll = `${rule.title} ${rule.id}`.toLowerCase().includes(search);
  const findings = rule.findings.filter(row => showAll || JSON.stringify(row).toLowerCase().includes(search));
  return <details onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>{rule.title} · {rule.counts.fail + rule.counts.warn} · {auditSeverity[rule.severity]}</summary>
    {open && <><p className="linkMeta">{rule.id} · {Object.entries(rule.counts).filter(([, count]) => count > 0).map(([state, count]) => `${auditStates[state]}: ${count}`).join(' · ') || 'Нет объектов для проверки'}</p>
      <p>{rule.fix} <a href={rule.source} target="_blank" rel="noreferrer">Источник критерия</a></p>
      {Object.keys(rule.unavailable_reasons).length > 0 && <details><summary>Причины отсутствия оценки</summary>{value(rule.unavailable_reasons)}</details>}
      {findings.length > 0 && <Table rows={findings.slice(offset, offset + 25)} columns={['url', 'evidence']}/>}
      {findings.length > 25 && <div className="linkControls"><button type="button" className="secondary" disabled={offset === 0} onClick={() => setOffset(offset - 25)}>Назад</button>
        <span>{offset + 1}–{Math.min(offset + 25, findings.length)} / {findings.length}</span><button type="button" className="secondary" disabled={offset + 25 >= findings.length} onClick={() => setOffset(offset + 25)}>Далее</button></div>}
    </>}
  </details>;
}

function AuditFindings({ report, path }: { report: Internal; path: string }) {
  const [category, setCategory] = useState('');
  const [state, setState] = useState('issues');
  const [severity, setSeverity] = useState('');
  const [search, setSearch] = useState('');
  const technical = report.result?.technical;
  if (!technical) return <p>В этом сохранённом запуске есть только данные по ссылкам. Для технических правил запустите новый обход.</p>;
  const term = search.trim().toLowerCase();
  const rules = technical.rules.filter(rule => (!category || rule.id.startsWith(category + '.')) && (!severity || rule.severity === severity) &&
    (!state || (state === 'issues' ? rule.counts.fail + rule.counts.warn : rule.counts[state]) > 0) &&
    (!term || `${rule.title} ${rule.id}`.toLowerCase().includes(term) || rule.findings.some(row => JSON.stringify(row).toLowerCase().includes(term))));
  const count = (status: string) => technical.rules.reduce((total, rule) => total + rule.counts[status], 0);
  return <section aria-label="Технические проверки"><h3>Технические проверки</h3>
    <p className="linkMeta">Правил: {technical.rules.length} · версия {technical.version} · исходный HTML и HTTP. Проверка не определяет, есть ли URL в индексе.</p>
    <p>Нарушения: {count('fail')} · Наблюдения: {count('warn')} · Не измерено: {count('not_measured')}</p>
    {report.id && <p>Выгрузить запуск: <a href={`/api/v1${path}/internal-audit/export?run_id=${report.id}&format=csv`}>CSV замечаний</a> · <a href={`/api/v1${path}/internal-audit/export?run_id=${report.id}`}>Полный JSON</a></p>}
    <div className="linkControls">
      <label className="linkField">Категория<select value={category} onChange={event => setCategory(event.target.value)}><option value="">Все</option>{Object.entries(auditCategories).map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select></label>
      <label className="linkField">Результат<select value={state} onChange={event => setState(event.target.value)}><option value="issues">Нарушения и наблюдения</option><option value="">Все правила</option>{Object.entries(auditStates).map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select></label>
      <label className="linkField">Важность<select value={severity} onChange={event => setSeverity(event.target.value)}><option value="">Любая</option>{Object.entries(auditSeverity).map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select></label>
      <label className="linkField">Поиск<input type="search" value={search} onChange={event => setSearch(event.target.value)} placeholder="URL, название или код"/></label>
    </div>
    {rules.length ? rules.map(rule => <AuditRuleDetails key={`${rule.id}:${term}`} rule={rule} search={term}/>) : <p role="status">Нет правил с выбранными результатами. Это не подтверждает отсутствие проблем вне выборки.</p>}
  </section>;
}

function Trend({ points }: { points: { date: string; value: number }[] }) {
  const maximum = Math.max(...points.map(point => point.value), 1);
  const xy = points.map((point, i) => [16 + 368 * i / Math.max(points.length - 1, 1), 100 - 84 * point.value / maximum]);
  return <div><svg viewBox="0 0 400 112" className="linkTrend" role="img" aria-label={`Динамика: ${points[0].value} → ${points.at(-1)?.value}`}>
    <polyline fill="none" stroke="currentColor" strokeWidth="2" points={xy.map(([x, y]) => `${x},${y}`).join(' ')}/>
    {xy.map(([x, y], i) => <circle key={i} cx={x} cy={y} r="2" fill="currentColor"><title>{points[i].date}: {points[i].value}</title></circle>)}
  </svg><p className="linkMeta">{points[0].date} · {points.at(-1)?.date}</p></div>;
}

const defaults = { search: '', follow: '', state: '', authority: '', since: '', destination: '', sort: 'default', group: false };
const statusText = (provider: string) => providerNames[provider] ?? provider;

export default function Backlinks({ project, request, initialTab = 'overview' }: { project: Project; request: Request; initialTab?: Tab }) {
  const path = `/projects/${project.id}/links`;
  const [tab, setTab] = useState<Tab>(initialTab);
  const [type, setType] = useState(reportTabs[initialTab]?.[0] ?? 'summary');
  const [target, setTarget] = useState('');
  const [mode, setMode] = useState('domain');
  const [records, setRecords] = useState('');
  const [start, setStart] = useState('');
  const [end, setEnd] = useState('');
  const [scope, setScope] = useState<{ target: string; mode: string; records?: number; start?: string; end?: string }>({ target: '', mode: 'domain' });
  const [filters, setFilters] = useState(defaults);
  const [ready, setReady] = useState(false);
  const [offset, setOffset] = useState(0);
  const [caps, setCaps] = useState<Capabilities>();
  const [data, setData] = useState<ReportData>();
  const [loading, setLoading] = useState(false);
  const [revision, reload] = useState(0);
  const [notice, setNotice] = useState('');
  const [err, setError] = useState('');
  const [quote, setQuote] = useState<Quote>();
  const [job, setJob] = useState<Job>();
  const [busy, setBusy] = useState(false);
  const [donor, setDonor] = useState('');
  const [destination, setDestination] = useState('');
  const [interval, setIntervalHours] = useState('');
  const [monitors, setMonitors] = useState<MonitorData>();
  const [before, setBefore] = useState<number>();
  const [internal, setInternal] = useState<Internal>();
  const [auditRun, setAuditRun] = useState<number>();
  const [auditHistory, setAuditHistory] = useState<AuditRun[]>([]);
  const [brand, setBrand] = useState('');
  const [mentions, setMentions] = useState<Mentions>();
  const [competitors, setCompetitors] = useState('');
  const [comparison, setComparison] = useState<Gap>();
  const [gapOffset, setGapOffset] = useState(0);
  const [submittedRivals, setSubmittedRivals] = useState<string[]>([]);

  const pending = job?.status === 'queued' || job?.status === 'running';
  const configKey = `links-filters:domain:${project.domain}`;
  const oldConfigKey = `links-filters:${project.id}`;
  useEffect(() => {
    try { setFilters({ ...defaults, ...JSON.parse(localStorage.getItem(configKey) ?? localStorage.getItem(oldConfigKey) ?? '{}') }); } catch { /* default filters */ }
    setReady(true);
  }, [configKey, oldConfigKey]);
  useEffect(() => { if (ready) try { localStorage.setItem(configKey, JSON.stringify(filters)); } catch { /* browser storage optional */ } }, [configKey, filters, ready]);
  useEffect(() => {
    let active = true;
    request<Capabilities>(path + '/capabilities').then(result => { if (active) setCaps(result); }).catch(e => { if (active) setError(e.message); });
    return () => { active = false; };
  }, [path, request, revision]);

  const query = new URLSearchParams({ report: type, target: scope.target, mode: scope.mode, offset: String(offset), limit: '25' });
  if (scope.records && listReports.has(type)) query.set('records', String(scope.records));
  if (dated.has(type)) {
    if (scope.start) query.set('start', scope.start);
    if (scope.end) query.set('end', scope.end);
  }
  if (tab !== 'overview') {
    query.set('sort', filters.sort);
    if (filters.search) query.set('q', filters.search);
    if (filters.authority) query.set('authority', filters.authority);
    if (linkReports.has(type)) {
      if (filters.follow) query.set('follow', filters.follow);
      if (filters.state && (type === 'changes') === (filters.state !== 'indexed_active')) query.set('state', filters.state);
      if (filters.destination) query.set('target_url', filters.destination);
      if (filters.since) query.set('found_since', filters.since);
      if (filters.group && tab !== 'risk') query.set('group', 'true');
    }
  }
  if (tab === 'risk') query.set('review', 'true');
  const params = query.toString();
  useEffect(() => {
    if (!reportTabs[tab]) return;
    let active = true;
    setLoading(true);
    setData(undefined);
    request<ReportData>(path + '/report?' + params).then(result => { if (active) setData(result); })
      .catch(e => { if (active) setError(e.message); }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [tab, params, revision, path, request]);

  useEffect(() => {
    if (!pending || !job?.id) return;
    let active = true;
    const timer = window.setTimeout(() => request<Job>(`${path}/jobs/${job.id}`).then(result => {
      if (!active) return;
      setJob(result);
      if (result.status === 'done') reload(n => n + 1);
    }).catch(e => { if (active) { setError(e.message); setJob(undefined); } }), 1500);
    return () => { active = false; window.clearTimeout(timer); };
  }, [job, pending, request, path]);

  useEffect(() => {
    if (tab !== 'monitors' && tab !== 'internal' && tab !== 'opportunities') return;
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function get() {
      try {
        if (tab === 'monitors') {
          const result = await request<MonitorData>(path + '/monitors' + (before ? `?before=${before}` : ''));
          if (active) setMonitors(result);
        } else if (tab === 'internal') {
          const result = await request<Internal>(path + '/internal-audit' + (auditRun ? `?run_id=${auditRun}` : ''));
          if (active) setInternal(result);
          if (!['queued', 'running'].includes(result.status) || auditRun) {
            const history = await request<AuditRun[]>(path + '/internal-audit/history');
            if (active) setAuditHistory(history);
            return;
          }
        } else {
          const result = await request<Mentions>(path + '/mentions');
          if (active) setMentions(result);
        }
        if (active && !before) timer = setTimeout(get, 5000);
      } catch (e) { if (active) setError((e as Error).message); }
    }
    void get();
    return () => { active = false; clearTimeout(timer); };
  }, [tab, before, revision, request, path, auditRun]);

  function choose(next: Tab) {
    setTab(next); setType(reportTabs[next]?.[0] ?? 'summary'); setOffset(0); setError(''); setQuote(undefined); setNotice('');
    setData(undefined); setComparison(undefined); setBefore(undefined);
  }
  function applyScope(e: FormEvent) {
    e.preventDefault(); setError(''); setQuote(undefined); setComparison(undefined); setOffset(0);
    setScope({ target: target.trim(), mode, records: records ? Number(records) : undefined, start: start || undefined, end: end || undefined });
  }
  function filter(key: keyof typeof defaults, term: string | boolean) { setOffset(0); setError(''); setFilters(old => ({ ...old, [key]: term })); }
  async function action(fn: () => Promise<void>) {
    setBusy(true); setError(''); setNotice('');
    try { await fn(); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  async function estimate(report = type) {
    await action(async () => {
      setQuote(await request<Quote>(path + '/estimate', { report, target: scope.target, mode: scope.mode,
        records: listReports.has(report) ? scope.records : undefined, start: dated.has(report) ? scope.start : undefined, end: dated.has(report) ? scope.end : undefined }));
    });
  }
  async function confirm() {
    if (!quote) return;
    await action(async () => {
      const result = await request<Job>(path + '/refresh', { ...quote, token: crypto.randomUUID(), approved: true });
      setJob(result); setQuote(undefined);
      if (result.status === 'cached') { setNotice('Сохранённый отчёт ещё актуален. Кредиты не списаны.'); reload(n => n + 1); }
    });
  }
  const rivals = competitors.trim().split(/[\s,;]+/).filter(Boolean);
  async function compare(nextOffset = 0, selected = rivals) {
    await action(async () => {
      setComparison(await request<Gap>(path + '/gap', { target: scope.target, competitors: selected, records: scope.records, offset: nextOffset, opportunities: tab === 'opportunities' }));
      setGapOffset(nextOffset); setSubmittedRivals(selected);
    });
  }
  function openMonitor(row: Row) { setDonor(String(row.source_url)); setDestination(String(row.target_url)); choose('monitors'); }

  const overviewRow = data?.items[0];
  const numericCols = type === 'summary' || type === 'metrics' || type === 'subnets' || type.endsWith('_authority');
  const overviewMetric = ['domain_authority_history', 'page_authority_history'].includes(type) ? type.replace('_history', '') : 'backlinks';
  const points = (type === 'summary' ? (data?.snapshots ?? []).map(({ day, metrics }) => ({ date: day, value: metrics.backlinks }))
    : (data?.items ?? []).map(row => ({ date: String(row.date), value: row[overviewMetric] })))
    .filter((p): p is { date: string; value: number } => typeof p.value === 'number').sort((a, b) => a.date.localeCompare(b.date));
  const listings = linkReports.has(type) && !filters.group;
  const columns = tab === 'risk' ? ['source_url', 'target_url', 'risk_score', 'confidence', 'priority', 'reasons', 'recommendation', 'expected_effect'] : listings
    ? ['source_url', 'target_url', 'anchor_text', 'is_follow', 'source_domain_authority', 'first_seen_at', 'status', 'lost_at']
    : type === 'anchors' ? ['anchor_text', 'category', 'backlinks', 'referring_domains', 'follow', 'nofollow']
    : type === 'ips' ? ['ip', 'backlinks', 'referring_domains', 'first_seen_at']
    : type === 'pages' ? ['url', 'backlinks', 'referring_domains', 'follow', 'nofollow']
    : dated.has(type) && !listReports.has(type) ? ['date', ...(type.endsWith('counts') ? ['new', 'lost'] : [overviewMetric])]
    : ['domain', 'backlinks', 'follow', 'domain_authority', 'first_seen_at', ...(type === 'domain_changes' ? ['status', 'event_at'] : [])];

  return <div className="linkWorkspace">
    {initialTab !== 'internal' && <nav className="chartTabs linkTabs" aria-label="Ссылочные отчёты">{Object.entries(tabs).map(([key, title]) => <button key={key} type="button" aria-pressed={tab === key} onClick={() => choose(key as Tab)}>{title}</button>)}</nav>}
    {err && <div role="alert" className="error">{err}</div>}
    {notice && <p role="status" className="linkMeta">{notice}</p>}
    {job && job.status !== 'cached' && <p role="status" className="linkMeta">Задание: {words[job.status] ?? job.status}{job.message ? `. ${job.message}` : ''}{job.charged != null ? `. Учтено кредитов: ${job.charged}` : ''}.</p>}
    {(reportTabs[tab] || tab === 'gap' || tab === 'opportunities') && <form className="panel linkBar" onSubmit={applyScope}>
      <label className="linkField">Сайт или URL<input value={target} onChange={e => setTarget(e.target.value)} placeholder={project.domain} maxLength={2048}/></label>
      {reportTabs[tab] && <label className="linkField">Область<select value={mode} onChange={e => setMode(e.target.value)}><option value="domain">Домен и поддомены</option><option value="host">Точный хост</option><option value="url">Точный URL</option></select></label>}
      {(listReports.has(type) || !reportTabs[tab]) && <label className="linkField">Строк на сбор<input value={records} onChange={e => setRecords(e.target.value)} type="number" min={1} max={1000} placeholder="По настройкам"/></label>}
      {dated.has(type) && <><label className="linkField">С даты<input type="date" value={start} onChange={e => setStart(e.target.value)}/></label><label className="linkField">По дату<input type="date" value={end} onChange={e => setEnd(e.target.value)}/></label></>}
      <button className="secondary">Применить область</button>
    </form>}
    {caps && (reportTabs[tab] || tab === 'gap' || tab === 'opportunities') && <section className="panel linkPanel" aria-label="Бюджет ссылочных данных">
      <div className="panelHead"><h2>{statusText(caps.provider)}</h2>{!caps.reason && <button className="secondary" disabled={busy || pending} onClick={() => void estimate('balance')}>Проверить остаток у провайдера</button>}</div>
      <p className="linkMeta">{caps.reason ?? `Доступно для домена: ${number.format(caps.usage.available)} кредитов. В рабочем пространстве учтено ${number.format(caps.usage.accounted)} из ${number.format(caps.usage.monthly_limit)}, в резерве ${number.format(caps.usage.held)}.`}
        {caps.provider_balance && ` Баланс провайдера: ${number.format(caps.provider_balance.remaining_provider_credits)} · ${new Date(caps.provider_balance.fetched_at).toLocaleString('ru-RU')}.`}</p>
    </section>}
    {quote && <section className="panel linkPanel" aria-label="Подтверждение обновления"><h2>Подтверждение сбора</h2>
      <p>{reports[quote.report] ?? 'Баланс'}{quote.target && ` · ${quote.target}`} · до <strong>{quote.max_credits} кредитов</strong>{quote.start && ` · ${quote.start} — ${quote.end}`}. {quote.cache_hit ? 'Будет использован сохранённый срез.' : 'Включая возможные повторы.'}</p>
      <div className="linkControls"><button className="primary" disabled={busy || quote.max_credits > quote.usage.available} onClick={() => void confirm()}>Подтвердить сбор</button><button className="secondary" disabled={busy} onClick={() => setQuote(undefined)}>Отменить</button></div>
    </section>}
    {reportTabs[tab] && <section className="panel linkPanel">
      <div className="panelHead"><h2>{tabs[tab]}</h2><button className="primary" disabled={busy || pending || !caps?.reports[type]?.includes(scope.mode)} onClick={() => void estimate()}>Оценить обновление</button></div>
      <p className="linkMeta">Область: {scope.target || project.domain}. Индекс поставщика не подтверждает наличие ссылки в живом HTML.{tab === 'risk' && ' Сигналы относятся к выборке, не доказывают спам или санкции.'}</p>
      {reportTabs[tab]!.length > 1 && <label className="linkField">Отчёт<select value={type} onChange={e => { setType(e.target.value); setQuote(undefined); setOffset(0); setError(''); }}>{reportTabs[tab]!.map(key => <option key={key} value={key}>{reports[key]}</option>)}</select></label>}
      {caps && !caps.reason && !caps.reports[type]?.includes(scope.mode) && <p className="linkMeta">Отчёт недоступен для этой области. Измените режим анализа.</p>}
      {(listReports.has(type) && tab !== 'overview') && <div className="linkControls" aria-label="Фильтры сохранённой выборки">
        <label className="linkField">Поиск в выборке<input value={filters.search} maxLength={200} onChange={e => filter('search', e.target.value)}/></label>
        <label className="linkField">Сортировка<select value={filters.sort} onChange={e => filter('sort', e.target.value)}><option value="default">Как у источника</option><option value="authority">По авторитетности</option><option value="recent">По дате</option><option value="links">По количеству ссылок</option></select></label>
        {type !== 'anchors' && <label className="linkField">Минимум: {data?.metric_names?.source_domain_authority ?? data?.metric_names?.domain_authority ?? 'авторитетность домена'}<input type="number" min={0} max={100} value={filters.authority} onChange={e => filter('authority', e.target.value)}/></label>}
        {linkReports.has(type) && <><label className="linkField">Follow<select value={filters.follow} onChange={e => filter('follow', e.target.value)}><option value="">Любые</option><option value="follow">Follow</option><option value="nofollow">Nofollow</option></select></label>
          {type === 'changes' && <label className="linkField">Статус<select value={filters.state} onChange={e => filter('state', e.target.value)}><option value="">Любой</option><option value="new">Новые</option><option value="lost">Потерянные</option></select></label>}
          <label className="linkField">Обнаружены с<input type="date" value={filters.since} onChange={e => filter('since', e.target.value)}/></label>
          <label className="linkField">Точный целевой URL<input type="url" value={filters.destination} onChange={e => filter('destination', e.target.value)}/></label>
          {tab !== 'risk' && <label><input type="checkbox" checked={filters.group} onChange={e => filter('group', e.target.checked)}/> По донорам</label>}</>}
      </div>}
      {loading && <div className="skeleton" role="status" aria-label="Загрузка отчёта"/>}
      {!loading && data?.status === 'not_fetched' && <div className="empty"><h3>Срез ещё не собран</h3><p>Выберите область и оцените обновление. Открытие вкладки не расходует кредиты.</p></div>}
      {data?.fetched_at && <><p className="linkMeta">{statusText(data.provider)} · {new Date(data.fetched_at).toLocaleString('ru-RU')} · сохранено {data.loaded} из {data.received ?? data.loaded} полученных записей{data.status === 'partial' ? ' · неполная выборка' : ''}{!data.fresh ? ' · кеш устарел' : ''}{data.start ? ` · ${data.start} — ${data.end}` : ''}.</p>
        {points.length > 1 && <Trend points={points}/>}
        {points.length > 1 && type === 'summary' && <p>Изменение к предыдущему срезу: {number.format(points.at(-1)!.value - points.at(-2)!.value)} ссылок.</p>}
        {numericCols && overviewRow && <><div className="linkNumbers">{Object.keys(labels).filter(key => key in overviewRow && !Array.isArray(overviewRow[key])).map(key => <div key={key}><span>{data.metric_names?.[key] ?? labels[key]}</span><strong>{value(overviewRow[key])}</strong></div>)}</div>
          {Object.entries({ top_anchors: 'Ведущие анкоры по ссылкам', top_anchor_domains: 'Ведущие анкоры по доменам', top_pages: 'Ведущие страницы', top_tlds: 'Ведущие доменные зоны', top_countries: 'Ведущие страны' }).map(([key, title]) => Array.isArray(overviewRow[key]) && <details key={key}><summary>{title}</summary><Table rows={overviewRow[key] as Row[]} columns={['label', 'count']}/></details>)}</>}
        {!numericCols && data.items.length > 0 && <Table rows={data.items} columns={columns} metrics={data.metric_names} action={(listings || tab === 'risk') && caps?.verification_enabled ? row => <button type="button" className="secondary" onClick={() => openMonitor(row)}>В мониторинг</button> : undefined}/>}
        {data.items.length === 0 && <p>{tab === 'risk' ? 'В этой выборке нет сигналов по текущим правилам.' : 'По выбранным условиям нет строк.'}</p>}
        {!numericCols && <div className="linkControls"><button className="secondary" disabled={offset === 0} onClick={() => setOffset(n => Math.max(0, n - 25))}>Назад</button><button className="secondary" disabled={data.next_offset == null} onClick={() => setOffset(data.next_offset!)}>Далее</button>
          <a className="secondary" href={`/api/v1${path}/report?${params}&format=csv`} download>CSV этой страницы</a></div>}
      </>}
    </section>}
    {(tab === 'gap' || tab === 'opportunities') && <section className="panel linkPanel">
      <h2>{tabs[tab]}</h2><p className="linkMeta">Сравнение использует только сохранённые отчёты «Ссылающиеся домены» для того же домена и объёма. Соберите их для {scope.target || project.domain} и конкурентов. Сводки помогают подтвердить охват.</p>
      <form className="linkControls" onSubmit={e => { e.preventDefault(); void compare(); }}><label className="linkField">До 4 доменов через пробел<input value={competitors} onChange={e => setCompetitors(e.target.value)} required maxLength={1024}/></label><button className="primary" disabled={busy || rivals.length > 4}>Сравнить сохранённые выборки</button></form>
      {tab === 'opportunities' && <p className="linkMeta">{caps?.ai} {caps?.unlinked_mentions}</p>}
      {comparison && <><p role="status">{comparison.coverage_complete ? 'Объёмы сверены со сводками провайдера.' : 'Неполное покрытие: отсутствие донора в выборке не означает отсутствие ссылки.'}</p>
        <div className="tableScroll"><table><caption>Наблюдаемые пересечения</caption><thead><tr><th scope="col">Профиль</th>{comparison.profiles.map(profile => <th scope="col" key={profile.target}>{profile.target}</th>)}</tr></thead><tbody>{comparison.matrix.map((row, i) => <tr key={row.target}><th scope="row">{row.target} · {comparison.profiles[i].loaded} / {comparison.profiles[i].total ?? '—'}</th>{row.counts.map((count, j) => <td key={j}>{count}</td>)}</tr>)}</tbody></table></div>
        {comparison.items.length ? <div className="tableScroll"><table><thead><tr><th>Донор</th><th>У конкурентов</th><th>У сайта</th><th>Покрытие конкурентов, 0–100</th>{tab === 'opportunities' && <th>Стадия</th>}</tr></thead><tbody>{comparison.items.map(row => <tr key={row.domain}><td>{row.domain}</td><td>{row.competitors.join(', ')}</td><td>{row.shared === null ? 'Не подтверждено' : row.shared ? 'Наблюдался' : 'Нет в сверенной выборке'}</td><td>{row.score ?? '—'}<p className="linkMeta">{row.reasons.join('. ')}. {row.action}</p></td>{tab === 'opportunities' && <td><label className="linkField">Стадия {row.domain}<select value={row.stage} disabled={busy} onChange={e => { const stage = e.target.value; void action(async () => {
          await request(path + '/opportunities', { target: scope.target, donor: row.domain, stage });
          setComparison(old => old && { ...old, items: old.items.map(item => item.domain === row.domain ? { ...item, stage } : item) });
        }); }}>{Object.entries(stages).map(([key, label]) => <option value={key} key={key}>{label}</option>)}</select></label></td>}</tr>)}</tbody></table></div> : <p>Нет наблюдаемых кандидатов в сохранённых выборках.</p>}
        <div className="linkControls"><button className="secondary" disabled={!gapOffset || busy} onClick={() => void compare(gapOffset - 50, submittedRivals)}>Назад</button><button className="secondary" disabled={gapOffset + 50 >= comparison.total || busy} onClick={() => void compare(gapOffset + 50, submittedRivals)}>Далее</button></div>
      </>}
    </section>}
    {tab === 'opportunities' && <section className="panel linkPanel"><h2>Упоминания бренда без ссылки</h2>
      <p className="linkMeta">Кандидаты берутся из сохранённой выдачи всех профилей домена. Новые поисковые запросы не запускаются.</p>
      <form className="linkControls" onSubmit={e => { e.preventDefault(); void action(async () => { setMentions(await request<Mentions>(path + '/mentions', { brand })); reload(n => n + 1); }); }}>
        <label className="linkField">Бренд<input value={brand} onChange={e => setBrand(e.target.value)} minLength={2} maxLength={80} required/></label>
        <button className="primary" disabled={busy || !caps?.verification_enabled || ['queued', 'running'].includes(mentions?.status ?? '')}>Проверить сохранённую выдачу</button>
      </form>
      {!caps?.verification_enabled && <p>Для проверки страниц нужен локальный краулер.</p>}
      {mentions && mentions.status !== 'not_fetched' && <p role="status">{words[mentions.status]}{mentions.result && ` · ${mentions.result.brand}`}</p>}
      {mentions?.result && (!mentions.result.has_candidates ? <p>Нет сохранённых кандидатов из реальной выдачи по запросам с этим брендом.</p> : <Table rows={mentions.result.checked} columns={['domain', 'effective_url', 'status', 'excerpt', 'serp_observed_at']} action={row => row.status === 'unlinked_mention' && <label className="linkField">Стадия {String(row.domain)}<select disabled={busy} value={String(row.stage)} onChange={e => { const stage = e.target.value; void action(async () => {
        await request(path + '/opportunities', { target: project.domain, donor: row.domain, stage }); reload(n => n + 1);
      }); }}>{Object.entries(stages).map(([key, text]) => <option value={key} key={key}>{text}</option>)}</select></label>}/>)}
    </section>}
    {tab === 'monitors' && <section className="panel linkPanel"><h2>Мониторинг и журнал проверок</h2><p className="linkMeta">Результат статического HTML отделён от индекса. Сетевой сбой не считается потерей ссылки.</p>
      {!caps?.verification_enabled && <p>Краулер выключен. Сохранённые наблюдения доступны ниже.</p>}
      <form className="linkControls" onSubmit={e => { e.preventDefault(); void action(async () => {
        await request(path + '/monitors', { source_url: donor, target_url: destination, interval_hours: interval ? Number(interval) : null }); setBefore(undefined); reload(n => n + 1); setNotice('Проверка поставлена в очередь.');
      }); }}><label className="linkField">Страница донора<input type="url" required value={donor} onChange={e => setDonor(e.target.value)} maxLength={2048}/></label>
        <label className="linkField">Точная страница проекта<input type="url" required value={destination} onChange={e => setDestination(e.target.value)} maxLength={2048}/></label>
        <label className="linkField">Период, часы<input type="number" min={1} max={720} placeholder="Пусто: один раз" value={interval} onChange={e => setIntervalHours(e.target.value)}/></label><button className="primary" disabled={busy || !caps?.verification_enabled}>Сохранить и проверить</button></form>
      {monitors?.items.length ? <Table rows={monitors.items} columns={['source_url', 'target_url', 'source', 'status', 'http_status', 'observed_at', 'checked_at', 'interval_hours', 'events', 'evidence', 'crawl_details']} action={row => row.target_url ? <button className="secondary" onClick={() => { setDonor(String(row.source_url)); setDestination(String(row.target_url)); setIntervalHours(String(row.interval_hours ?? '')); }}>Настроить</button> : null}/> : <p>{monitors ? 'Проверок пока нет.' : 'Загрузка наблюдений…'}</p>}
      <div className="linkControls">{before && <button className="secondary" onClick={() => setBefore(undefined)}>Последние</button>}{monitors?.next_cursor && <button className="secondary" onClick={() => setBefore(monitors.next_cursor)}>Ранее</button>}</div>
    </section>}
    {tab === 'internal' && <section className="panel linkPanel"><div className="panelHead"><h2>Технический аудит и перелинковка</h2><button className="primary" disabled={busy || !caps?.verification_enabled || ['queued', 'running'].includes(internal?.status ?? '')} onClick={() => void action(async () => { setInternal(await request<Internal>(path + '/internal-audit', {})); setAuditRun(undefined); reload(n => n + 1); })}>Запустить обход</button></div>
      <p className="linkMeta">Обход точного хоста {project.domain} без платных API. Браузер и внешние данные о производительности не используются.</p>
      {!caps?.verification_enabled && <p>Для запуска нужен включённый локальный краулер.</p>}
      {auditHistory.length > 0 && <label className="linkField">Запуск<select value={auditRun ?? ''} onChange={event => { setAuditRun(event.target.value ? Number(event.target.value) : undefined); setInternal(undefined); setError(''); }}>
        <option value="">Последний запуск</option>{auditHistory.map(run => <option key={run.id} value={run.id}>#{run.id} · {new Date(run.created_at).toLocaleString('ru-RU')} · {words[run.status]}</option>)}
      </select></label>}
      {!internal && <p role="status">Загрузка запусков…</p>}
      {internal?.status === 'not_fetched' && <p>Обходов пока нет.</p>}
      {internal && internal.status !== 'not_fetched' && <p role="status">{words[internal.status]}{internal.finished_at && ` · ${new Date(internal.finished_at).toLocaleString('ru-RU')}`}</p>}
      {internal?.result && <><p>{internal.result.pages.length} HTML страниц · до {internal.result.max_pages} проверок хоста. {internal.result.coverage_complete ? 'Обход наблюдаемого контура завершён.' : 'Покрытие ограничено.'}{internal.result.remaining_known != null && ` Известных URL вне проверенной выборки: ${internal.result.remaining_known}.`}</p>
        <AuditFindings key={internal.id} report={internal} path={path}/>
        {!!internal.result.sitemaps?.length && <details><summary>Карты сайта</summary><Table rows={internal.result.sitemaps} columns={['url', 'status', 'state', 'invalid_loc', 'outside_scope']}/></details>}
        <details><summary>Страницы и глубина клика · {internal.result.pages.length}</summary><Table rows={internal.result.pages} columns={['url', 'depth', 'incoming', 'relative_weight']}/></details>
        {Object.entries({ checked: 'HTTP статусы и перенаправления', outgoing_checks: 'Выборка исходящих URL', edges: 'Рёбра графа', suggestions: 'Куда добавить внутренние ссылки' }).map(([key, label]) => {
          const rows = internal.result![key as 'checked' | 'outgoing_checks' | 'edges' | 'suggestions'];
          return <details key={key}><summary>{label} · {rows.length}</summary>{rows.length > 0 ? <Table rows={rows.slice(0, 100)} columns={key === 'edges' ? ['source_url', 'target_url', 'anchor_text', 'rel', 'location'] : key === 'suggestions' ? ['source_url', 'target_url', 'reason'] : key === 'checked' ? ['url', 'status', 'state', 'reason', 'redirect_chain', 'effective_url', 'content_type', 'canonical', 'robots', 'x_robots'] : ['url', 'status', 'state', 'redirect_chain', 'effective_url']}/> : <p>Нет наблюдений.</p>}</details>;
        })}
        <details><summary>Возможные страницы сироты · {internal.result.orphan_candidates.length}</summary>{value(internal.result.orphan_candidates)}</details>
        <details><summary>Частые внутренние анкоры</summary>{value(internal.result.anchors.map(([anchor, count]) => `${anchor} · ${count}`))}</details>
      </>}
    </section>}
    {initialTab === 'internal' && <>
      <AuditLab path={`/projects/${project.id}/lighthouse`} request={request} crawlId={internal?.status === 'done' ? internal.id : undefined}/>
      <AuditOperations key={internal?.id} path={path + '/internal-audit'} request={request}
        runId={internal?.status === 'done' ? internal.id : undefined} crawler={!!caps?.verification_enabled}/>
      <AuditSources path={`/projects/${project.id}/audit-sources`} request={request}/>
    </>}
  </div>;
}
