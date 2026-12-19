'use client';

import { useEffect, useState } from 'react';
import { ArrowRight, DownloadSimple, LinkSimple, MagnifyingGlass } from '@phosphor-icons/react';

type Requester = <T>(path: string, body?: object) => Promise<T>;
type Snapshot = { release_id: string; period_start: string | null; period_end: string | null; crawl_ids: string[]; imported_at: string };
type Point = { snapshot: Snapshot; incoming: number | null; outgoing: number | null; pagerank: number | null; harmonic_centrality: number | null; authority?: { score: number | null } };
type Profile = Omit<Point, 'snapshot' | 'authority'> & { snapshot: Snapshot | null; name: string; observed: boolean; authority?: { score: number | null; version: string; coverage: number; flags: string[]; features: Record<string, number> } };
type Relation = { name: string; registered_domain: string; tld: string; centrality_score: number | null; reciprocal: boolean; status: string; anomaly?: string | null };
type Page = { name?: string; items: Relation[]; snapshot: Snapshot | null; next_cursor: string | null; comparison_available?: boolean; previous_release?: string };
type Gap = { items: { name: string; competitors: string[]; shared: boolean; centrality_score: number | null; opportunity_score: number | null }[]; profiles: Profile[]; snapshot: Snapshot | null; coverage_complete?: boolean; total: number; profile_histories?: Record<string, Pick<Point, 'incoming' | 'snapshot'>[]>; overlap?: { name: string; shared: number; unique_to_competitor: number; jaccard: number }[] };
type Evidence = { source_url: string; target_url: string; anchor_text: string | null; rel: string[] | null; location: string | null };
type Verified = { items: { id: number; source_url: string; source: string; status: string; observed_at: string | null; checked_at: string | null; http_status: number | null; confirmed_removed: boolean; evidence: Evidence[]; error: string | null }[]; next_cursor: string | null };
type Source = { published_levels: number; published_releases: number; verification_enabled: boolean; control: { paused: boolean; checked_at: string | null; discovery_error: string | null }; releases: { release_id: string; period_end: string; manifest_ready: boolean; manifest_error: string | null; levels: Record<string, { active: boolean; ranks: boolean }> }[]; imports: { release_id: string; kind: string; phase: string; status: string; ready: number; files: number; downloaded: number; bytes: number; avg_bytes_per_sec: number; records: number; error: string | null; created_at: string; finished_at: string | null }[] };
const tabs = {
  overview: 'Профиль', 'referring-domains': 'Домены', 'referring-hosts': 'Хосты', outgoing: 'Исходящие',
  new: 'Новые наблюдения', lost: 'Перестали наблюдаться', history: 'История', authority: 'Авторитет', gap: 'Конкуренты и Gap',
  verified: 'Проверка URL', 'data-sources': 'Состояние индекса',
} as const;
type Tab = keyof typeof tabs;
const listTabs: Tab[] = ['referring-domains', 'referring-hosts', 'outgoing', 'new', 'lost'];
const number = (v?: number | null, digits?: number) => v == null ? '—' : Number(v).toLocaleString('ru', { maximumSignificantDigits: digits || 12 });
const day = (date?: string | null) => date ? new Intl.DateTimeFormat('ru', { dateStyle: 'medium', timeZone: 'UTC' }).format(new Date(date)) : '—';
const states: Record<string, string> = { queued: 'В очереди', running: 'В работе', present: 'Ссылка найдена', not_observed: 'При проверке не найдена', inaccessible: 'Нет результата проверки', blocked: 'Обход ограничен', failed: 'Ошибка', reported: 'Сообщено вебмастерским сервисом', paused: 'Приостановлено', published: 'Опубликовано', purged: 'Черновик удалён', first_in_imported_snapshots: 'Первое наблюдение', reobserved: 'Повторное наблюдение', observed_in_snapshot: 'Наблюдается', not_observed_in_snapshot: 'Не наблюдается', new_since_previous_snapshot: 'Не было в предыдущем срезе' };

function Period({ snapshot }: { snapshot: Snapshot }) {
  return <p className="linkMeta">Common Crawl · {snapshot.release_id} · период по неделям обхода: {day(snapshot.period_start)} — {day(snapshot.period_end)}. Периоды релизов могут пересекаться.</p>;
}

function History({ points }: { points: Point[] }) {
  const metrics = { incoming: 'Входящие вершины', outgoing: 'Исходящие вершины', pagerank: 'PageRank', harmonic_centrality: 'Harmonic Centrality', authority: 'SEO Assist Authority' } as const;
  const [metric, setMetric] = useState<keyof typeof metrics>('incoming');
  const measurement = (p: Point) => metric === 'authority' ? p.authority?.score : p[metric];
  const max = Math.max(...points.map(p => measurement(p) ?? 0), Number.EPSILON);
  const coords = points.map((p, i) => ({ x: 12 + i * 596 / Math.max(1, points.length - 1), y: measurement(p) == null ? null : 128 - 116 * (measurement(p)! / max) }));
  return <><label className="linkField">Метрика<select value={metric} onChange={e => setMetric(e.target.value as keyof typeof metrics)}>{Object.entries(metrics).map(([k, label]) => <option key={k} value={k}>{label}</option>)}</select></label>
    {coords.some(p => p.y !== null) && <svg className="linkTrend" viewBox="0 0 620 140" role="img" aria-label={`Наблюдения: ${metrics[metric]}. Точные значения приведены в таблице.`}>
      {[12, 51, 89, 128].map(y => <line key={y} className="gridline" x1="12" y1={y} x2="608" y2={y}/>)}
      {coords.map((p, i) => p.y === null ? null : <g key={points[i].snapshot.release_id}>{i > 0 && coords[i - 1].y !== null && <line x1={coords[i - 1].x} y1={coords[i - 1].y!} x2={p.x} y2={p.y} stroke="currentColor" strokeWidth="2"/>}<circle cx={p.x} cy={p.y} r="4" fill="currentColor"><title>{day(points[i].snapshot.period_end)}: {number(measurement(points[i]), 4)}</title></circle></g>)}
    </svg>}
    <div className="tableScroll"><table><thead><tr><th>Конец периода</th><th>Входящие</th><th>Исходящие</th><th>PageRank</th><th>Harmonic Centrality</th></tr></thead><tbody>{points.map((p, i) => <tr key={p.snapshot.release_id}><td>{day(p.snapshot.period_end)}<br/><small>{p.snapshot.release_id}</small></td><td>{number(p.incoming)}{p.incoming != null && i > 0 && points[i - 1].incoming != null && <small> ({Intl.NumberFormat('ru', { signDisplay: 'exceptZero' }).format(p.incoming - points[i - 1].incoming!)})</small>}</td><td>{number(p.outgoing)}</td><td>{number(p.pagerank, 4)}</td><td>{number(p.harmonic_centrality, 4)}</td></tr>)}</tbody></table></div></>;
}

function LocalGraph({ center, rows, outgoing }: { center: string; rows: Relation[]; outgoing: boolean }) {
  const links = rows.slice(0, 6);
  if (!links.length) return null;
  return <svg className="linkGraph" viewBox="0 0 620 180" role="img" aria-label={`${outgoing ? 'Исходящие связи' : 'Входящие связи'}: ${links.map(x => x.name).join(', ')}`}>
    {links.map((x, i) => { const y = (i + 1) * 180 / (links.length + 1); return <g key={`${x.name}-${i}`}><path d={`M230 ${y} C320 ${y} 315 90 400 90`} stroke="var(--line)" fill="none" strokeWidth="2"/><circle cx="230" cy={y} r="4" fill="currentColor"/><text x="217" y={y + 4} textAnchor="end">{x.name.length > 25 ? `${x.name.slice(0, 24)}…` : x.name}</text></g>; })}
    <circle cx="400" cy="90" r="7" fill="currentColor"/><text x="415" y="94">{center.length > 25 ? `${center.slice(0, 24)}…` : center}</text>
  </svg>;
}

export default function Backlinks({ projectDomain, request }: { projectDomain?: string; request: Requester }) {
  const [draft, setDraft] = useState<string>();
  const [domain, setDomain] = useState('');
  const [tab, setTab] = useState<Tab>('overview');
  const [kind, setKind] = useState('domain');
  const [release, setRelease] = useState('');
  const [zone, setZone] = useState('');
  const [sort, setSort] = useState('graph');
  const [reciprocal, setReciprocal] = useState(false);
  const [riskOnly, setRiskOnly] = useState(false);
  const [historyAuthority, setHistoryAuthority] = useState(false);
  const [cursors, setCursors] = useState<string[]>(['0']);
  const [profile, setProfile] = useState<Profile>();
  const [listing, setListing] = useState<Page>();
  const [history, setHistory] = useState<Point[]>();
  const [distribution, setDistribution] = useState<{ tlds: Record<string, number>; centrality: Record<string, number>; tld_concentration_hhi: number | null }>();
  const [edge, setEdge] = useState<{ source_entity: string; items: { release_id: string; status: string; period_end: string }[] }>();
  const [sources, setSources] = useState<Source>();
  const [evidence, setEvidence] = useState<Verified>();
  const [gap, setGap] = useState<Gap>();
  const [competitors, setCompetitors] = useState('');
  const [gapGroup, setGapGroup] = useState('opportunity');
  const [gapHistory, setGapHistory] = useState(false);
  const [url, setUrl] = useState('');
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const cursor = cursors.at(-1)!;
  const query = new URLSearchParams({ domain });
  const level = tab === 'referring-hosts' ? 'host' : ['referring-domains', 'gap'].includes(tab) ? 'domain' : kind;
  const qProfile = new URLSearchParams({ domain, kind: level, ...(release && { release }) }).toString();
  const qList = new URLSearchParams({ domain, kind: level, sort, reciprocal: String(reciprocal), risk_only: String(riskOnly), after: cursor, ...(zone && { zone }), ...(release && { release }) }).toString();
  const csvQuery = new URLSearchParams(qList);
  if (listing?.snapshot) csvQuery.set('release', listing.snapshot.release_id);
  csvQuery.set('format', 'csv');
  const activeReleases = sources?.releases.filter(row => row.levels[level]?.active) ?? [];
  const pageSnapshot = profile?.snapshot ?? listing?.snapshot ?? history?.at(-1)?.snapshot ?? gap?.snapshot;
  const canPrev = cursors.length > 1;

  useEffect(() => {
    let stale = false;
    request<Source>('/backlinks/data-sources').then(data => { if (!stale) setSources(data); }).catch(err => { if (!stale && tab === 'data-sources') setError(err.message); });
    return () => { stale = true; };
  }, [request, refresh, tab]);

  useEffect(() => {
    let stale = false;
    if (!domain || tab === 'data-sources' || tab === 'gap') return;
    setBusy(true); setError(''); setProfile(undefined); setListing(undefined); setHistory(undefined); setEvidence(undefined); setDistribution(undefined); setEdge(undefined);
    async function load() {
      if (tab === 'overview' || tab === 'authority') {
        const value = await request<Profile>(`/backlinks/${tab}?${qProfile}`);
        if (!stale) setProfile(value);
      } else if (tab === 'history') {
        const value = await request<{ items: Point[] }>(`/backlinks/history?domain=${encodeURIComponent(domain)}&kind=${level}&include_authority=${historyAuthority}`);
        if (!stale) setHistory(value.items);
      } else if (tab === 'verified') {
        const value = await request<Verified>(`/backlinks/verified?domain=${encodeURIComponent(domain)}${cursor === '0' ? '' : `&before=${cursor}`}`);
        if (!stale) setEvidence(value);
      } else {
        const value = await request<Page>(`/backlinks/${tab}?${qList}`);
        if (!stale) setListing(value);
      }
    }
    load().catch(err => { if (!stale) setError(err.message); }).finally(() => { if (!stale) setBusy(false); });
    return () => { stale = true; };
  }, [request, domain, level, tab, qProfile, qList, cursor, refresh, historyAuthority]);

  function choose(value: Tab) {
    setTab(value); setGap(undefined); setListing(undefined); setProfile(undefined); setHistory(undefined); setEvidence(undefined); setDistribution(undefined); setEdge(undefined);
    setRelease(''); setZone(''); setSort('graph'); setReciprocal(false); setRiskOnly(false); setHistoryAuthority(false); setError(''); setMessage(''); setBusy(false); setCursors(['0']);
  }
  async function compare(event: React.FormEvent, offset = 0) {
    event.preventDefault(); setBusy(true); setError(''); setGap(undefined);
    try { setGap(await request<Gap>('/backlinks/gap', { domain, competitors: competitors.split(/[\s,;]+/).filter(Boolean), group: gapGroup, offset, include_history: gapHistory, ...(release && { release }) })); setCursors([String(offset)]); }
    catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  async function enqueue(event: React.FormEvent) {
    event.preventDefault(); setVerifying(true); setError(''); setMessage('');
    try { await request('/backlinks/verify', { domain, source_url: url }); setMessage('Проверка добавлена в очередь. Обновите список для просмотра результата.'); setUrl(''); setCursors(['0']); setRefresh(x => x + 1); }
    catch (e) { setError((e as Error).message); } finally { setVerifying(false); }
  }
  async function showEdge(donor: string) {
    setError(''); setEdge(undefined);
    try { setEdge(await request(`/backlinks/edge-history?${new URLSearchParams({ domain, donor, kind: level })}`)); }
    catch (e) { setError((e as Error).message); }
  }

  return <div className="linkWorkspace">
    <form className="panel linkBar" onSubmit={e => { e.preventDefault(); const value = (draft ?? projectDomain ?? '').trim(); if (!value) return; setDomain(value); setGap(undefined); setCursors(['0']); setRelease(''); setError(''); setMessage(''); setRefresh(x => x + 1); if (tab === 'data-sources') choose('overview'); }}>
      <label className="linkField">Домен или хост<input value={draft ?? projectDomain ?? ''} onChange={e => setDraft(e.target.value)} placeholder="edumaia.ru" maxLength={2048} required /></label>
      <button className="primary" type="submit"><MagnifyingGlass size={17}/> Анализировать</button>
    </form>
    <nav className="chartTabs linkTabs" aria-label="Ссылочные отчёты">{Object.entries(tabs).map(([key, title]) => <button key={key} type="button" disabled={busy} aria-pressed={tab === key} onClick={() => choose(key as Tab)}>{title}</button>)}</nav>
    {error && <p className="error" role="alert">{error}</p>}
    {message && <p role="status">{message}</p>}
    {tab === 'data-sources' ? <section className="panel linkPanel"><div className="panelHead"><div><h2>Состояние индекса</h2><p>Common Crawl · проверка каталога: {day(sources?.control.checked_at)}</p></div><button className="secondary" onClick={() => setRefresh(x => x + 1)}>Обновить</button></div>
      {!sources ? <div className="skeleton" aria-label="Загрузка статуса"/> : <><p>{sources.releases.length} релизов · {sources.published_releases} опубликованных релизов ({sources.published_levels} уровней) · {sources.control.paused ? 'импорт приостановлен' : 'импорт не приостановлен'}</p>
        {sources.control.discovery_error && <p className="formError">{sources.control.discovery_error}</p>}
        <div className="tableScroll"><table><thead><tr><th>Задача</th><th>Состояние</th><th>Файлы</th><th>Загружено, МиБ</th><th>Записи</th><th>Ошибка</th></tr></thead><tbody>{sources.imports.map((job, i) => <tr key={`${job.release_id}-${i}`}><td>{job.release_id}<br/>{job.kind} · {job.phase}</td><td>{states[job.status] ?? job.status}</td><td>{job.ready} / {job.files}</td><td>{number(job.downloaded / 1048576, 4)}{job.bytes > 0 ? ` / ${number(job.bytes / 1048576, 4)}` : ''}{job.avg_bytes_per_sec > 0 && <><br/><small>{number(job.avg_bytes_per_sec / 1048576, 3)} МиБ/с в среднем по задаче</small></>}</td><td>{number(job.records)}</td><td>{job.error ?? '—'}</td></tr>)}</tbody></table></div>
        {!sources.imports.length && <p className="linkMeta">Задач импорта пока нет.</p>}
        <details><summary>Релизы Common Crawl</summary><div className="tableScroll"><table><thead><tr><th>Релиз</th><th>Период по</th><th>Манифест</th><th>Домены</th><th>Хосты</th></tr></thead><tbody>{sources.releases.map(r => <tr key={r.release_id}><td>{r.release_id}</td><td>{day(r.period_end)}</td><td>{r.manifest_error ?? (r.manifest_ready ? 'Готов' : 'Ожидает')}</td>{['domain','host'].map(k => <td key={k}>{r.levels[k]?.active ? r.levels[k].ranks ? 'Граф и ранги' : 'Граф' : 'Не опубликован'}</td>)}</tr>)}</tbody></table></div></details>
        <p className="linkMeta">Запуск, пауза, возобновление и откат доступны оператору через CLI на сервере.</p></>}
    </section> : !domain ? <section className="panel empty"><span className="tile purple"><LinkSimple size={21}/></span><h2>Чей ссылочный профиль посмотреть?</h2><p>Введите любой домен. Владение сайтом подтверждать не нужно. Графовые связи и проверенные гиперссылки показываются отдельно.</p></section> : <section className="panel linkPanel" aria-busy={busy}>
      <div className="panelHead"><div><h2>{tabs[tab]} · {domain}</h2><p>{tab === 'verified' ? 'Наблюдения на уровне конкретной страницы' : 'Наблюдаемые связи, не подтверждённые SEO ссылки'}</p></div>{listTabs.includes(tab) && listing?.snapshot && <a className="secondary" href={`/api/v1/backlinks/${tab}?${csvQuery}`}><DownloadSimple size={17}/> CSV страницы</a>}</div>
      {['overview','history','authority','outgoing','new','lost'].includes(tab) && <div className="scopeActions linkControls" aria-label="Уровень графа"><button className="secondary" aria-pressed={kind === 'domain'} disabled={busy} onClick={() => { setKind('domain'); setRelease(''); setCursors(['0']); }}>Домены</button><button className="secondary" aria-pressed={kind === 'host'} disabled={busy} onClick={() => { setKind('host'); setRelease(''); setCursors(['0']); }}>Точный хост</button></div>}
      {tab !== 'verified' && tab !== 'history' && activeReleases.length > 0 && <label className="linkField">Релиз<select value={release} onChange={e => { setRelease(e.target.value); setCursors(['0']); setGap(undefined); }}><option value="">Последний опубликованный</option>{activeReleases.map(r => <option value={r.release_id} key={r.release_id}>{r.release_id}</option>)}</select></label>}
      {busy && <div className="skeleton" aria-label="Загрузка ссылочных данных"/>}
      {pageSnapshot && !busy && <Period snapshot={pageSnapshot}/>}
      {profile && !profile.snapshot && <p className="tableEmpty">Ни одного среза для этого уровня пока не опубликовано. Это не означает, что связей нет.</p>}
      {profile?.snapshot && !profile.observed && <p className="tableEmpty">Домен или хост не наблюдался в этом срезе Common Crawl. Это не означает, что у него нет ссылок.</p>}
      {profile?.observed && <><div className="linkNumbers">{[['Входящие вершины', profile.incoming], ['Исходящие вершины', profile.outgoing], ['SEO Assist Authority', profile.authority?.score]].map(([label, value]) => <div key={String(label)}><span>{label}</span><strong>{number(value as number | null)}</strong></div>)}</div>
        <p className="linkMeta">PageRank: {number(profile.pagerank, 5)} · Harmonic Centrality: {number(profile.harmonic_centrality, 5)}. Вершины графа могут включать технические связи.</p>
        {profile.authority && <details open={tab === 'authority'}><summary>Как рассчитан авторитет</summary><p>Версия: {profile.authority.version}. Доля доступных признаков: {number(profile.authority.coverage * 100)}%. Отсутствующие признаки не считаются нулём.</p><dl className="linkTerms">{Object.entries(profile.authority.features).map(([name, value]) => <div key={name}><dt>{({ cc_centrality: 'Центральность Common Crawl', referring_entities: 'Число входящих вершин', donor_strength: 'Центральность доноров', tld_diversity: 'Разнообразие зон', degree_stability: 'Стабильность входящих вершин' } as Record<string, string>)[name] ?? name}</dt><dd>{number(value, 3)}</dd></div>)}</dl>{profile.authority.flags.length > 0 && <p>Исходящих связей необычно много относительно входящих. Это не доказательство спама.</p>}</details>}
        {level === 'domain' && tab === 'overview' && <button className="secondary" onClick={async () => { setError(''); try { setDistribution(await request(`/backlinks/distribution?${query}${release ? `&release=${release}` : ''}`)); } catch (e) { setError((e as Error).message); } }}>Показать распределение доноров</button>}
        {distribution && <details open><summary>Распределение доменов</summary><p>Концентрация по зонам (HHI): {number(distribution.tld_concentration_hhi, 4)}.</p><dl className="linkTerms">{Object.entries(distribution.tlds).sort((a,b) => b[1]-a[1]).slice(0,20).map(([name,n]) => <div key={name}><dt>.{name}</dt><dd>{number(n)}</dd></div>)}</dl><p>По центральности: {Object.entries(distribution.centrality).map(([k, n]) => `${k === 'no_data' ? 'нет ранга' : `${k}–${Number(k) + 20}`}: ${number(n)}`).join(' · ')}</p></details>}
      </>}
      {listTabs.includes(tab) && <div className="scopeActions linkControls"><label className="linkField">Зона<select value={zone} disabled={busy} onChange={e => { setZone(e.target.value); setCursors(['0']); }}>{['','ru','xn--p1ai','su','com','org','net','edu','io'].map(z => <option key={z} value={z}>{z ? `.${z === 'xn--p1ai' ? 'рф' : z}` : 'Все зоны'}</option>)}</select></label><label className="linkField">Порядок<select value={sort} disabled={busy} onChange={e => { setSort(e.target.value); setCursors(['0']); }}><option value="graph">Порядок графа</option><option value="authority">Центральность донора</option></select></label><label className="check"><input type="checkbox" checked={reciprocal} disabled={busy} onChange={e => { setReciprocal(e.target.checked); setCursors(['0']); }}/> Только взаимные</label><label className="check"><input type="checkbox" checked={riskOnly} disabled={busy} onChange={e => { setRiskOnly(e.target.checked); setCursors(['0']); }}/> Аномально много исходящих</label></div>}
      {listing && <>{!listing.snapshot ? <p className="tableEmpty">Срез ещё не опубликован.</p> : listing.comparison_available === false && ['new','lost'].includes(tab) ? <p className="tableEmpty">Для сравнения нужен ещё один опубликованный срез.</p> : <>
        {['new','lost'].includes(tab) && <p className="linkMeta">Сопоставление с {listing.previous_release}. Исчезновение ребра не доказывает удаления ссылки.</p>}
        {listing.items.length > 0 ? <><div className="tableScroll"><table><thead><tr><th>{tab === 'outgoing' ? 'Назначение' : 'Источник'}</th><th>Зона</th><th>Центральность</th><th>Взаимная</th><th>Наблюдение</th></tr></thead><tbody>{listing.items.map((r, i) => <tr key={`${r.name}-${i}`}><td>{['referring-domains','new','lost'].includes(tab) ? <button className="textButton" onClick={() => showEdge(r.name)}>{r.name}</button> : r.name}</td><td>.{r.tld}</td><td>{number(r.centrality_score == null ? null : r.centrality_score * 100, 3)}</td><td>{r.reciprocal ? 'Да' : 'Нет'}</td><td>{states[r.status]}{r.anomaly && <><br/><small>Аномальное соотношение исходящих и входящих</small></>}</td></tr>)}</tbody></table></div><LocalGraph rows={listing.items} center={listing.name ?? domain} outgoing={tab === 'outgoing'}/></> : <p className="tableEmpty">На этой странице по выбранным условиям нет DNS имён.</p>}
        {edge && <details open><summary>История наблюдений: {edge.source_entity}</summary><ul>{edge.items.map(e => <li key={e.release_id}>{day(e.period_end)} · {states[e.status]}</li>)}</ul></details>}
      </>}</>}
      {tab === 'history' && <label className="check"><input type="checkbox" checked={historyAuthority} disabled={busy} onChange={e => setHistoryAuthority(e.target.checked)}/> Рассчитать авторитет по последним шести срезам</label>}
      {history && (history.length ? <History points={history}/> : <p className="tableEmpty">История пока недоступна: нет опубликованных срезов.</p>)}
      {tab === 'gap' && <><form className="linkBar linkControls" onSubmit={compare}><label className="linkField">До четырёх конкурентов<input required maxLength={1024} value={competitors} onChange={e => { setCompetitors(e.target.value); setGap(undefined); }} placeholder="Домены через запятую"/></label><label className="linkField">Показать<select value={gapGroup} onChange={e => { setGapGroup(e.target.value); setGap(undefined); }}><option value="opportunity">Возможности</option><option value="shared">Общие доноры</option><option value="unique">Доноры одного конкурента</option><option value="all">Все доноры конкурентов</option></select></label><label className="check"><input type="checkbox" checked={gapHistory} onChange={e => { setGapHistory(e.target.checked); setGap(undefined); }}/> Добавить историю</label><button className="primary" disabled={busy}>Сравнить <ArrowRight size={16}/></button></form>
        {gap && (!gap.snapshot ? <p className="tableEmpty">Нет опубликованного доменного графа.</p> : <><div className="tableScroll"><table><thead><tr><th>Сайт</th><th>Входящие вершины</th><th>Авторитет</th><th>Общие доноры</th><th>Пересечение</th></tr></thead><tbody>{gap.profiles.map(p => { const o = gap.overlap?.find(x => x.name === p.name); return <tr key={p.name}><td>{p.name}</td><td>{number(p.incoming)}</td><td>{number(p.authority?.score)}</td><td>{number(o?.shared)}</td><td>{o ? `${number(o.jaccard * 100, 3)}%` : '—'}</td></tr>; })}</tbody></table></div>
        {gap.profile_histories && Object.keys(gap.profile_histories).length > 0 && <details><summary>Динамика входящих вершин</summary>{Object.entries(gap.profile_histories).map(([site, points]) => <p key={site}><strong>{site}</strong> · {points.map(p => `${day(p.snapshot.period_end)}: ${number(p.incoming)}`).join(' · ')}</p>)}</details>}
        {gap.coverage_complete === false ? <p className="tableEmpty">Не все сайты наблюдались в срезе. Отсутствие в графе нельзя считать отсутствием доноров.</p> : <><div className="tableScroll"><table><thead><tr><th>Донор</th><th>Конкуренты</th><th>Общий</th><th>Opportunity Score</th></tr></thead><tbody>{gap.items.map(r => <tr key={r.name}><td>{r.name}</td><td>{r.competitors.join(', ')}</td><td>{r.shared ? 'Да' : 'Нет'}</td><td>{number(r.opportunity_score)}</td></tr>)}</tbody></table></div>{!gap.items.length && <p className="tableEmpty">По выбранному фильтру доноров нет.</p>}{gap.total > 50 && <div className="scopeActions"><button className="secondary" disabled={cursor === '0'} onClick={e => compare(e, Number(cursor) - 50)}>Назад</button><button className="secondary" disabled={Number(cursor) + 50 >= gap.total} onClick={e => compare(e, Number(cursor) + 50)}>Дальше</button></div>}</>}
        </>)}</>}
      {tab === 'verified' && <><p className="linkMeta">Сначала найдите донора в графе. Укажите известный адрес его страницы: индекс не восстанавливает URL и анкоры по рёбрам.</p>
        {sources?.verification_enabled ? <form className="linkBar linkControls" onSubmit={enqueue}><label className="linkField">URL страницы донора<input type="url" required maxLength={2048} value={url} placeholder="https://…" onChange={e => setUrl(e.target.value)}/></label><button className="primary" disabled={verifying}>Поставить в очередь</button><button className="secondary" type="button" disabled={busy} onClick={() => setRefresh(x => x + 1)}>Обновить</button></form> : <p>Живая проверка отключена в настройках локального сервера.</p>}
        {evidence && (!evidence.items.length ? <p className="tableEmpty">Наблюдений на уровне страниц ещё нет.</p> : <div className="tableScroll"><table><thead><tr><th>Страница донора</th><th>Результат</th><th>Цель и анкор</th><th>Источник, дата</th></tr></thead><tbody>{evidence.items.map(item => <tr key={item.id}><td className="linkUrl">{item.source_url}</td><td>{item.confirmed_removed ? 'Ранее была. При повторном обходе не найдена' : states[item.status]}{item.http_status ? ` · HTTP ${item.http_status}` : ''}</td><td className="linkUrl">{item.evidence.map((r, i) => <div key={i}>{r.target_url}<br/>{r.anchor_text ?? 'Анкор неизвестен'}{r.rel?.length ? ` · ${r.rel.join(', ')}` : ''}</div>)}</td><td>{item.source}<br/>{day(item.observed_at ?? item.checked_at)}</td></tr>)}</tbody></table></div>)}</>}
      {(canPrev && (listing || evidence) || listing?.next_cursor || evidence?.next_cursor) && <div className="scopeActions"><button className="secondary" disabled={!canPrev} onClick={() => setCursors(cursors.slice(0,-1))}>Назад</button><button className="secondary" disabled={!(listing?.next_cursor || evidence?.next_cursor)} onClick={() => { if (listing?.snapshot) setRelease(listing.snapshot.release_id); setCursors([...cursors, (listing?.next_cursor || evidence?.next_cursor)!]); }}>Дальше</button></div>}
    </section>}
  </div>;
}