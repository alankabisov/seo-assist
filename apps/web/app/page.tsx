'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { ArrowDown, ArrowRight, ArrowUp, ArrowUpRight, ChartBar, ChartLineUp, Check, CircleHalf, Crosshair, DownloadSimple, FileText, FolderSimple, GlobeHemisphereEast, House, LinkSimple, List, MagnifyingGlass, Moon, Plugs, Plus, Scan, SlidersHorizontal, Sparkle, SquaresFour, Sun, Target, X } from '@phosphor-icons/react';
import Overview, { engineName, type Project, type Report, type Section } from './overview';
import Backlinks from './backlinks';
import Wordstat, { type WordstatStatus } from './wordstat';

const groups = [
  { label: 'Пространство', items: [{ id: 'overview', title: 'Обзор', Icon: House }, { id: 'projects', title: 'Проекты', Icon: FolderSimple }] },
  { label: 'Аналитика', items: [{ id: 'competitors', title: 'Конкуренты', Icon: ChartBar }, { id: 'keywords', title: 'Ключевые слова', Icon: MagnifyingGlass }, { id: 'wordstat', title: 'Wordstat', Icon: ChartLineUp }, { id: 'niches', title: 'Поиск ниш', Icon: Target }, { id: 'rankings', title: 'Позиции', Icon: Crosshair }, { id: 'links', title: 'Ссылки', Icon: LinkSimple }, { id: 'audit', title: 'Аудит сайта', Icon: Scan }, { id: 'ai', title: 'Видимость в ИИ', Icon: Sparkle }, { id: 'content', title: 'Контент', Icon: FileText }] },
  { label: 'Управление', items: [{ id: 'reports', title: 'Отчёты', Icon: ChartLineUp }, { id: 'integrations', title: 'Интеграции', Icon: Plugs }, { id: 'settings', title: 'Настройки', Icon: SlidersHorizontal }] },
] as const;
const pages = groups.flatMap(group => [...group.items]);
const planned: Partial<Record<Section, { text: string; source: string; detail: string }>> = {
  niches: { text: 'Проверяйте спрос, силу выдачи и коммерческий интент по наблюдаемым данным.', source: 'Wordstat и Yandex Search API', detail: 'Автоматической оценки ниш пока нет. Изучайте спрос в Wordstat, а пересечения доменов смотрите в разделе конкурентов.' },
  ai: { text: 'Измеряйте упоминания и цитаты бренда в ответах ИИ на неизменной панели вопросов.', source: 'Прямые API моделей', detail: 'Наблюдения за ответами ChatGPT и Алисы ещё не собираются.' },
  content: { text: 'Собирайте доказательную базу для брифов и редакционных решений.', source: 'Контентное исследование', detail: 'Брифы и редакционная очередь пока не реализованы. Используйте Keyword Gap для ручного поиска тем.' },
};
const states: Record<string, string> = { ranked: 'В выдаче', outside_top_10: 'Вне топ 10', not_in_returned_depth: 'Не найден в полученной выдаче', no_results: 'API не нашёл результатов', no_snapshot: 'Нет среза', error: 'Не собрано' };
const sources = { live: 'Yandex Search API', archive: 'Архив XMLRiver' };
type Integration = { yandex_search: boolean; yandex_search_reason: string | null; daily_request_cap: number; google_competitor_reason: string; wordstat: WordstatStatus };
type Job = { id: string; status: string; completed?: number; keywords: string[]; error?: string };
type Region = { id: string; name: string };
type PastJob = Pick<Job, 'id' | 'status'> & { created_at: string; requested_depth: number | null };

function positionStatus(row: Report['rows'][number], depth: Report['requested_depth'] = null) {
  if (row.state === 'outside_requested_depth') return `Вне топ ${depth ?? row.returned_depth}`;
  return states[row.state];
}

async function api<T>(path: string, body?: object): Promise<T> {
  const response = await fetch(`/api/v1${path}`, body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : { cache: 'no-store' });
  if (!response.ok) {
    const json = await response.json().catch(() => null);
    throw new Error(typeof json?.detail === 'string' ? json.detail : 'Не удалось выполнить запрос. Проверьте данные и доступность API.');
  }
  return response.json();
}

function parseKeywords(raw: string) {
  return raw.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
}

function profileName(project: Project) {
  const region = project.region_name ?? (project.region ? `Регион ${project.region}` : 'Без региона');
  return `${engineName(project.engine)} · ${region} · ${project.device === 'mobile' ? 'Мобильные' : 'Компьютеры'}`;
}

function ProjectPicker({ project, projects, onSelect, disabled, domainOnly = false }: { project: Project; projects: Project[]; onSelect: (project: Project) => void; disabled: boolean; domainOnly?: boolean }) {
  const domains = Array.from(new Set(projects.map(item => item.domain))).sort();
  const profiles = projects.filter(item => item.domain === project.domain);
  return <div className="projectFields">
    <label className="linkField">Домен<select disabled={disabled} value={project.domain} onChange={event => {
      const next = projects.find(item => item.domain === event.target.value);
      if (next) onSelect(next);
    }}>{domains.map(domain => <option key={domain}>{domain}</option>)}</select></label>
    {!domainOnly && <label className="linkField">Профиль поиска<select disabled={disabled} value={project.id} onChange={event => {
      const next = profiles.find(item => item.id === event.target.value);
      if (next) onSelect(next);
    }}>{profiles.map(item => <option value={item.id} key={item.id}>{profileName(item)}</option>)}</select></label>}
  </div>;
}

export default function Page() {
  const [section, setSection] = useState<Section>('overview');
  const [dark, setDark] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectsLoading, setProjectsLoading] = useState(true);
  const [project, setProject] = useState<Project>();
  const [integration, setIntegration] = useState<Integration>();
  const [report, setReport] = useState<Report>();
  const [reportLoading, setReportLoading] = useState(false);
  const [mode, setMode] = useState<keyof typeof sources>('live');
  const [job, setJob] = useState<Job>();
  const [pastJobs, setPastJobs] = useState<PastJob[]>([]);
  const [historyId, setHistoryId] = useState('');
  const [error, setError] = useState('');
  const [formError, setFormError] = useState('');
  const [pending, setPending] = useState(false);
  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState('');
  const [gap, setGap] = useState('');
  const [sort, setSort] = useState<'input' | 'asc' | 'desc'>('input');
  const [pageNumber, setPageNumber] = useState(0);
  const [detail, setDetail] = useState<Report['rows'][number]>();
  const [domain, setDomain] = useState('');
  const [addingProfile, setAddingProfile] = useState(false);
  const [terms, setTerms] = useState('');
  const [region, setRegion] = useState('');
  const [regions, setRegions] = useState<Region[]>([]);
  const [regionError, setRegionError] = useState(false);
  const [device, setDevice] = useState('desktop');
  const [importValue, setImportValue] = useState('');
  const startingJob = useRef(false);
  const createDialog = useRef<HTMLDialogElement>(null);
  const searchDialog = useRef<HTMLDialogElement>(null);
  const importDialog = useRef<HTMLDialogElement>(null);
  const detailDialog = useRef<HTMLDialogElement>(null);
  const projectId = project?.id;
  const jobActive = job?.status === 'queued' || job?.status === 'running';
  const settledJob = jobActive ? undefined : job?.id;
  const requestCount = project?.keywords.length ?? 0;
  const reportQuery = `mode=${mode}${historyId ? `&job_id=${historyId}` : ''}`;

  function go(target: Section) {
    setSection(target); setMobileOpen(false); setFilter(''); setGap(''); setPageNumber(0);
    history.pushState(null, '', target === 'overview' ? location.pathname : `#${target}`);
    window.scrollTo(0, 0);
  }
  useEffect(() => {
    const sync = () => { const hash = location.hash.slice(1); setSection(pages.find(item => item.id === hash)?.id ?? 'overview'); setFilter(''); setGap(''); setPageNumber(0); };
    sync(); window.addEventListener('popstate', sync);
    setDark(localStorage.getItem('kontur-theme') === 'dark');
    function keys(event: KeyboardEvent) {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') { event.preventDefault(); if (!document.querySelector('dialog[open]')) searchDialog.current?.showModal(); }
    }
    window.addEventListener('keydown', keys);
    return () => { window.removeEventListener('popstate', sync); window.removeEventListener('keydown', keys); };
  }, []);
  useEffect(() => { document.documentElement.dataset.theme = dark ? 'dark' : 'light'; }, [dark]);
  const inWorkspace = section !== 'overview';
  useEffect(() => {
    if (!inWorkspace) return;
    let stale = false;
    api<Project[]>('/projects').then(data => {
      if (!stale) { setProjects(data); setProject(old => old ? (data.find(item => item.id === old.id) ?? old) : data[0]); }
    }).catch(e => { if (!stale) setError(e.message); }).finally(() => { if (!stale) setProjectsLoading(false); });
    api<Integration>('/integrations').then(data => { if (!stale) setIntegration(data); }).catch(() => {});
    return () => { stale = true; };
  }, [inWorkspace]);

  useEffect(() => {
    const q = region.trim();
    if (!q || /\(\d+\)$/.test(q)) return;
    let stale = false;
    const timer = setTimeout(() => {
      api<Region[]>(`/search-regions?q=${encodeURIComponent(q)}`).then(items => {
        if (!stale) setRegions(items);
      }).catch(() => { if (!stale) setRegionError(true); });
    }, 160);
    return () => { stale = true; clearTimeout(timer); };
  }, [region]);

  const refreshReport = useCallback(async () => {
    if (!projectId) return;
    return api<Report>(`/projects/${projectId}/report?${reportQuery}`);
  }, [projectId, reportQuery]);
  useEffect(() => {
    if (!projectId) return;
    let stale = false;
    setPastJobs([]);
    api<PastJob[]>(`/projects/${projectId}/jobs?mode=${mode}`).then(data => { if (!stale) setPastJobs(data.filter(item => !['queued', 'running'].includes(item.status))); }).catch(e => { if (!stale) setError(e.message); });
    return () => { stale = true; };
  }, [projectId, mode, settledJob]);
  useEffect(() => {
    if (!projectId) { setReport(undefined); return; }
    let stale = false;
    setReport(undefined); setReportLoading(true);
    refreshReport().then(value => { if (!stale) setReport(value); }).catch(e => { if (!stale) setError(e.message); }).finally(() => { if (!stale) setReportLoading(false); });
    return () => { stale = true; };
  }, [projectId, requestCount, refreshReport, settledJob]);
  useEffect(() => {
    if (!jobActive || !job?.id) return;
    let stale = false;
    const id = job.id;
    const timer = setInterval(async () => {
      try {
        const value = await api<Job>(`/jobs/${id}`);
        if (stale) return;
        setJob(value);
        if (!['queued', 'running'].includes(value.status)) {
          clearInterval(timer);
        }
      } catch (e) { if (!stale) setError((e as Error).message); }
    }, 900);
    return () => { stale = true; clearInterval(timer); };
  }, [job?.id, jobActive]);
  function openProject(value = '', addProfile = false) {
    setDomain(value); setAddingProfile(addProfile); setTerms(''); setRegion(''); setRegions([]); setRegionError(false);
    setDevice('desktop'); setFormError(''); createDialog.current?.showModal();
  }
  async function create(event: React.FormEvent) {
    event.preventDefault(); setFormError('');
    const text = region.trim();
    const exact = regions.filter(item => item.name.toLowerCase() === text.toLowerCase());
    const regionId = /^\d{0,10}$/.test(text) ? text : text.match(/ \((\d{1,10})\)$/)?.[1] ?? (exact.length === 1 ? exact[0].id : undefined);
    if (regionId === undefined) { setFormError('Выберите регион из подсказок, введите его код или оставьте поле пустым.'); return; }
    setPending(true);
    try {
      const value = await api<Project>('/projects', { domain, keywords: parseKeywords(terms), device, region: regionId });
      setProjects(list => [value, ...list.filter(item => item.id !== value.id)]); selectProject(value); createDialog.current?.close(); if (section !== 'wordstat') go('projects');
    } catch (e) { setFormError((e as Error).message); } finally { setPending(false); }
  }
  function selectProject(value: Project) { setProject(value); setError(''); setJob(undefined); setHistoryId(''); setMode(value.engine === 'yandex' ? 'live' : 'archive'); setPageNumber(0); setGap(''); }
  async function saveKeywords(id: string, keywords: string[]) {
    const value = await api<Project>(`/projects/${id}/keywords/import`, { keywords });
    setProject(current => current?.id === value.id ? value : current);
    setProjects(list => list.map(item => item.id === value.id ? value : item));
  }
  async function importTerms(event: React.FormEvent) {
    event.preventDefault(); if (!projectId) return;
    setPending(true); setFormError('');
    try {
      await saveKeywords(projectId, parseKeywords(importValue)); importDialog.current?.close();
    } catch (e) { setFormError((e as Error).message); } finally { setPending(false); }
  }
  async function startJob() {
    if (!projectId || project?.engine !== 'yandex' || !integration?.yandex_search || !requestCount || jobActive || pending || startingJob.current) return;
    startingJob.current = true; setPending(true); setError('');
    try {
      const value = await api<Job>(`/projects/${projectId}/jobs`, { mode: 'live', approved: true, max_requests: requestCount, token: crypto.randomUUID() });
      setJob(value); setHistoryId(''); setMode('live'); setPageNumber(0);
    } catch (e) { setError((e as Error).message); } finally { startingJob.current = false; setPending(false); }
  }
  function toggleTheme() { setDark(!dark); localStorage.setItem('kontur-theme', dark ? 'light' : 'dark'); }
  const current = pages.find(item => item.id === section)!;
  const plannedItem = planned[section];
  const table = ['projects', 'rankings', 'keywords', 'competitors', 'reports'].includes(section);
  const filtered = (report?.rows ?? []).filter(row => {
    const outsideTop10 = row.rank !== null ? row.rank > 10 : row.state === 'outside_top_10' || (row.returned_depth ?? 0) >= 10;
    return row.keyword.toLowerCase().includes(filter.toLowerCase()) && (!gap || (outsideTop10 && row.results.some(result => result.host === gap && result.rank <= 10)));
  });
  if (sort !== 'input') filtered.sort((a, b) => a.rank === null ? Number(b.rank !== null) : b.rank === null ? -1 : (a.rank - b.rank) * (sort === 'asc' ? 1 : -1));
  const lastPage = Math.max(0, Math.ceil(filtered.length / 12) - 1);
  const shownPage = Math.min(pageNumber, lastPage);
  const liveReason = project?.engine === 'google' ? integration?.google_competitor_reason ?? 'Сбор позиций Google недоступен.' : integration?.yandex_search_reason;

  return <div className="app">
    <a className="skip" href="#main">К содержанию</a>
    {mobileOpen && <button className="backdrop" aria-label="Закрыть меню" onClick={() => setMobileOpen(false)}/>}
    <aside className={`sidebar ${mobileOpen ? 'opened' : ''}`}>
      <button className="brand" onClick={() => go('overview')}><img src="/mark.svg" width="36" height="36" alt=""/><span>SEO Assist<span>seo-assist.pro</span></span></button>
      <button className="workspace" onClick={() => go('projects')}><span className="workspaceIcon"><SquaresFour size={17} weight="fill"/></span><span><strong>Моё пространство</strong><small>Рабочая область</small></span><SquaresFour size={15} className="workspaceEnd"/></button>
      <nav aria-label="Разделы приложения">{groups.map(group => <div className="navGroup" key={group.label}><p>{group.label}</p>{group.items.map(({ id, title, Icon }) => <button key={id} className={section === id ? 'selected' : ''} aria-current={section === id ? 'page' : undefined} onClick={() => go(id)}><Icon size={19} weight={section === id ? 'duotone' : 'regular'}/><span>{title}</span>{id === 'ai' && <span className="aiLabel">GEO</span>}</button>)}</div>)}</nav>
      <div className="sideBottom"><div className="avatar" aria-hidden="true">S</div><div><strong>Локальная область</strong><small>SEO Assist</small></div><button className="iconButton" aria-label="Переключить тему" onClick={toggleTheme}>{dark ? <Sun size={19}/> : <Moon size={19}/>}</button></div>
    </aside>
    <div className="mainShell">
      <header className="topbar"><div className="crumb"><button className="iconButton menuToggle" onClick={() => setMobileOpen(!mobileOpen)} aria-label="Меню" aria-expanded={mobileOpen}><List size={22}/></button><GlobeHemisphereEast className="crumbIcon" size={19}/><span className="crumbBase">Пространство</span><span className="slash">/</span><strong>{current.title}</strong></div><div className="topActions"><button aria-label="Поиск по разделам" className="quickSearch" onClick={() => { setSearch(''); searchDialog.current?.showModal(); }}><MagnifyingGlass size={18}/><span>Поиск</span><kbd>⌘ K</kbd></button>{(table || section === 'links' || section === 'audit') && <span className="demoBadge"><i/> {table ? sources[mode] : section === 'audit' ? 'HTTP и HTML' : 'Ссылочные данные'}</span>}<button className="primary newProject" aria-label="Новый проект" onClick={() => openProject()}><Plus size={18}/> <span>Новый проект</span></button></div></header>
      <main id="main" className="main" tabIndex={-1}>
        {section === 'overview' ? <Overview go={go} openProject={openProject}/> : <>
          <div className="pageTitle"><span className="tile purple"><current.Icon size={21}/></span><div><h1>{current.title}</h1><p>{plannedItem?.text ?? (section === 'projects' ? 'Выберите домен и профиль поиска, чтобы настроить запросы и проверить позиции.' : section === 'competitors' ? 'Пересечение доменов по одному набору поисковых наблюдений.' : section === 'links' ? 'Изучайте ссылки, сравнивайте наблюдаемые профили и проверяйте страницы доноров.' : section === 'audit' ? 'Запустите обход и проверьте технические замечания, их доказательства и покрытие.' : section === 'wordstat' ? 'Проверяйте спрос в Яндексе, находите похожие запросы и добавляйте нужные фразы в проект.' : section === 'integrations' ? 'Статус источников и ограничения локальной среды.' : section === 'settings' ? 'Настройки рабочего пространства и ограничения сбора.' : 'Наблюдения в рамках выбранного проекта и контекста поиска.')}</p></div></div>
          {error && !plannedItem && <div className="error" role="alert">{error}<button className="iconButton" aria-label="Скрыть сообщение" onClick={() => setError('')}><X size={17}/></button></div>}
          {(section === 'links' || section === 'audit') && (project ? <>
            <div className="panel projectScope"><ProjectPicker {...{ project, projects }} onSelect={selectProject} disabled={pending} domainOnly/></div>
            <Backlinks key={`${project.domain}:${section}`} project={project} request={api} initialTab={section === 'audit' ? 'internal' : 'overview'}/>
          </> : projectsLoading ? <div className="skeleton" role="status" aria-label="Загрузка проектов"/> : <section className="panel empty"><h2>Выберите сайт для анализа</h2><p>Сохраните проект, чтобы собирать и сравнивать ссылочные отчёты.</p><button className="primary" onClick={() => openProject()}>Создать проект</button></section>)}
          {section === 'wordstat' && <Wordstat status={integration?.wordstat} request={api} project={project} importKeywords={saveKeywords} onIntegrations={() => go('integrations')} renderProjectPicker={saving => project ? <ProjectPicker {...{ project, projects }} onSelect={selectProject} disabled={pending || saving}/> : <button className="secondary" onClick={() => openProject()}>Создать проект для фраз</button>}/>}
          {section === 'keywords' && <div className="panel projectScope"><button className="textButton" onClick={() => go('wordstat')}>Исследовать спрос в Wordstat <ArrowRight size={16}/></button></div>}
          {plannedItem ? <section className="panel empty"><span className="tile purple"><current.Icon size={23}/></span><h2>{plannedItem.source}</h2><p>{plannedItem.detail}</p><button className="secondary" onClick={() => go(section === 'niches' ? 'wordstat' : 'integrations')}>{section === 'niches' ? 'Открыть Wordstat' : 'Статус интеграций'} <ArrowRight size={17}/></button></section> : null}
          {section === 'integrations' && <div className="integrationList">{[['Yandex Search API', integration ? integration.yandex_search ? 'Настроен' : 'Недоступен' : 'Статус неизвестен', integration?.yandex_search_reason ?? 'Официальная выдача API по выбранным фразам. Не является копией выдачи Яндекса в браузере.'], ['Позиции конкурентов Google', 'Недоступны', integration?.google_competitor_reason ?? 'GSC показывает только данные сайтов, доступных владельцу.'], ['Wordstat', integration ? integration.wordstat.available ? 'Настроен' : 'Недоступен' : 'Статус неизвестен', integration?.wordstat.reason ?? 'Популярные и похожие фразы, динамика и география спроса.'], ['SE Ranking Data API', 'Ссылки', 'Проверить настройки и бюджет можно в разделе ссылок.'], ['OpenAI / Yandex AI Studio', 'Не реализованы', 'Панель запросов и наблюдения на поверхности API.']].map(([title, status, text]) => <section className="panel integration" key={title}><div><h2>{title}</h2><p>{text}</p>{title === 'Wordstat' && <button className="textButton" onClick={() => go('wordstat')}>Открыть Wordstat <ArrowRight size={16}/></button>}</div><span className="miniBadge">{status}</span></section>)}</div>}
          {section === 'settings' && <div className="integrationList"><section className="panel integration"><div><h2>Оформление</h2><p>Предпочтение сохраняется в этом браузере.</p></div><button className="secondary" onClick={toggleTheme}>{dark ? <Sun size={17}/> : <CircleHalf size={17}/>} {dark ? 'Светлая тема' : 'Тёмная тема'}</button></section><section className="panel integration"><div><h2>Лимит Yandex Search API</h2><p>Вызовов за скользящие 24 часа с консервативным резервированием.</p></div><span className="miniBadge">{integration?.daily_request_cap ?? 'Неизвестно'}</span></section></div>}
          {table && <>
            {!project ? projectsLoading ? <div className="skeleton" role="status" aria-label="Загрузка проектов"/> : <section className="panel empty"><span className="tile purple"><FolderSimple size={23}/></span><h2>Добавьте свой первый домен</h2><p>Настройте поисковый профиль и добавьте фразы, по которым хотите проверить позиции сайта.</p><button className="primary" onClick={() => openProject()}>Новый проект</button></section> : <>
              <div className="panel projectScope">
                <div className="projectScopeRow"><ProjectPicker {...{ project, projects }} onSelect={selectProject} disabled={pending}/>{section === 'projects' && <button className="secondary" onClick={() => openProject(project.domain, true)}><Plus size={17}/> Добавить профиль</button>}</div>
                <div className="scopeActions">
                  <button className="secondary" onClick={() => { setImportValue(''); setFormError(''); importDialog.current?.showModal(); }}><Plus size={17}/> Импорт фраз</button>
                  {project.engine === 'yandex' && <button className="primary" aria-describedby="rank-check-note" disabled={!requestCount || jobActive || pending || !integration?.yandex_search} onClick={startJob}>Проверить позиции{requestCount > 0 && ` · запросов: ${requestCount}`} <ArrowRight size={16}/></button>}
                </div>
                <p className="rankCheckNote" id="rank-check-note">{liveReason || (!integration ? 'Проверяем подключение к Yandex Search API.' : requestCount ? 'Один платный вызов Yandex Search API на фразу. Дополнительные страницы не запрашиваются.' : 'Добавьте хотя бы одну фразу для проверки.')}</p>
              </div>
              {job && <div className="statusLine" role="status"><span>{job.status === 'queued' ? 'В очереди' : job.status === 'running' ? `Проверено: ${job.completed ?? 0} из ${job.keywords.length}` : job.status === 'done' ? 'Проверка завершена.' : job.status === 'cancelled' ? 'Проверка отменена.' : (job.error || 'Проверка не завершена.')}</span>{jobActive && <button className="secondary" onClick={() => api(`/jobs/${job.id}/cancel`, {}).catch(e => setError(e.message))}>Отменить</button>}</div>}
              <section className="panel reportPanel" aria-busy={reportLoading}>
                <div className="panelHead"><div><h2>{section === 'competitors' ? 'Пересечение в топ 10' : 'Запросы и позиции'}</h2><p>{report ? `Покрытие: ${report.covered} из ${report.total}${report.job_id && report.requested_depth ? ` · глубина до ${report.requested_depth}` : ''}` : 'Подготовка отчёта'}</p></div>{report && <a className="secondary" href={`/api/v1/projects/${project.id}/export?${report.job_id && mode === 'live' ? `mode=live&job_id=${report.job_id}` : reportQuery}`}><DownloadSimple size={17}/> CSV позиций</a>}</div>
                <div className="tableTools scopeActions">
                  <select aria-label="Источник результатов" value={mode} onChange={event => { setMode(event.target.value as keyof typeof sources); setHistoryId(''); setGap(''); setPageNumber(0); }}>{Object.entries(sources).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select>
                  {!!pastJobs.length && <select aria-label="История сборов" value={historyId} onChange={event => { setHistoryId(event.target.value); setPageNumber(0); setGap(''); }}><option value="">{mode === 'live' ? 'Последний завершённый сбор' : 'Последние по каждому запросу'}</option>{pastJobs.map(item => <option key={item.id} value={item.id}>{new Date(item.created_at).toLocaleString('ru')}{item.requested_depth ? ` · до ${item.requested_depth}` : ''} {item.status === 'failed' ? '· ошибка' : item.status === 'cancelled' ? '· отменён' : ''}</option>)}</select>}
                </div>
                {reportLoading ? <div className="skeleton" aria-label="Загрузка отчёта"/> : report && <>
                  {section === 'competitors' && <><div className="tableScroll"><table><thead><tr><th>Домен</th><th>Видимых запросов</th><th>Общих запросов</th><th>Средняя позиция</th><th>Сравнение</th></tr></thead><tbody>{report.competitors.map(item => <tr key={item.domain}><td>{item.domain}</td><td>{item.coverage}</td><td>{item.overlap}</td><td>{item.avg_rank.toLocaleString('ru')}</td><td><button className="textButton" aria-pressed={gap === item.domain} onClick={() => { setGap(gap === item.domain ? '' : item.domain); setPageNumber(0); }}>Показать Gap <ArrowUpRight size={16}/></button></td></tr>)}</tbody></table></div>{!report.competitors.length && <p className="tableEmpty">Нет валидных срезов с другими доменами. Запустите проверку позиций.</p>}</>}
                  {(section !== 'competitors' || gap) && <><div className="tableTools"><label className="tableSearch"><MagnifyingGlass size={17}/><input aria-label="Фильтр запросов" value={filter} onChange={event => { setFilter(event.target.value); setPageNumber(0); }} placeholder="Фильтр запросов"/></label>{gap && <button className="secondary" onClick={() => setGap('')}>Gap: {gap} <X size={15}/></button>}</div><div className="tableScroll"><table><thead><tr><th>Запрос</th><th><button className="textButton" onClick={() => setSort(sort === 'asc' ? 'desc' : 'asc')}>Позиция {sort === 'desc' ? <ArrowUp size={14}/> : <ArrowDown size={14}/>}</button></th><th>Статус</th><th>Наблюдение</th></tr></thead><tbody>{filtered.slice(shownPage * 12, (shownPage + 1) * 12).map(row => <tr key={row.keyword}><td><button className="textButton" onClick={() => { setDetail(row); detailDialog.current?.showModal(); }}>{row.keyword}</button></td><td>{row.rank ?? '—'}</td><td>{positionStatus(row, report.requested_depth)}{report.requested_depth && row.returned_depth !== null ? ` · результатов: ${row.returned_depth} из ${report.requested_depth}` : ''}</td><td>{row.observed_at ? new Date(row.observed_at).toLocaleString('ru') : '—'}</td></tr>)}</tbody></table></div>{!filtered.length && <p className="tableEmpty">{gap ? 'Нет запросов, где конкурент виден, а проект вне топ 10.' : 'Нет запросов по текущему фильтру. Добавьте семантику или измените фильтр.'}</p>}{lastPage > 0 && <div className="tableTools"><button className="secondary" disabled={shownPage === 0} onClick={() => setPageNumber(shownPage - 1)}>Назад</button><span>{shownPage + 1} / {lastPage + 1}</span><button className="secondary" disabled={shownPage === lastPage} onClick={() => setPageNumber(shownPage + 1)}>Дальше</button></div>}</>}
                </>}
              </section>
            </>}
          </>}
        </>}
        <footer className="footer"><span>SEO Assist · Поисковая аналитика</span><button className="textButton" onClick={() => go('integrations')}>Источники данных <ArrowUpRight size={14}/></button></footer>
      </main>
    </div>
    <dialog ref={createDialog}><form onSubmit={create}>
      <DialogHead title={addingProfile ? 'Новый профиль поиска' : 'Новый проект'} close={() => createDialog.current?.close()}/>
      <p>Если такой профиль уже есть, откроется он. Новые фразы добавятся к сохранённым.</p>
      <label>Домен<input required readOnly={addingProfile} maxLength={2048} value={domain} onChange={event => setDomain(event.target.value)} placeholder="example.ru"/></label>
      <label>Регион поиска в Яндексе<input list="search-regions" autoComplete="off" maxLength={160} aria-describedby="region-hint" value={region} onChange={event => { setRegion(event.target.value); setRegions([]); setRegionError(false); }} placeholder="Название или код региона"/></label>
      <datalist id="search-regions">{regions.map(item => <option key={item.id} value={`${item.name} (${item.id})`}/>)}</datalist>
      <p className="rankCheckNote" id="region-hint" role="status">{regionError ? 'Подсказки недоступны. Можно ввести код региона.' : 'Если оставить поле пустым, Яндекс использует регион по умолчанию.'}</p>
      <label>Устройство<select value={device} onChange={event => setDevice(event.target.value)}><option value="desktop">Компьютеры</option><option value="mobile">Мобильные</option></select></label>
      <label>Ключевые фразы<textarea value={terms} onChange={event => setTerms(event.target.value)} placeholder="Одна фраза на строку" rows={4}/></label>
      {formError && <p className="formError" role="alert">{formError}</p>}<button className="primary" disabled={pending}>{pending ? 'Сохраняем…' : 'Сохранить профиль'} <ArrowRight size={17}/></button>
    </form></dialog>
    <dialog ref={importDialog}><form onSubmit={importTerms}><DialogHead title="Импорт фраз" close={() => importDialog.current?.close()}/><p>Вставьте фразы по одной на строку или загрузите CSV из одной колонки без заголовка.</p><label>Файл UTF‑8<input type="file" accept=".csv,.txt" onChange={async event => { const file = event.target.files?.[0]; if (!file) return; if (file.size > 65000) { setFormError('Файл слишком большой'); return; } const raw = await file.text(); setImportValue(raw.replace(/^\uFEFF/, '').split(/\r?\n/).map(line => line.startsWith('"') && line.endsWith('"') ? line.slice(1, -1).replaceAll('""', '"') : line).join('\n')); setFormError(''); }}/></label><label>Ключевые фразы<textarea value={importValue} onChange={event => setImportValue(event.target.value)} rows={6} required/></label>{formError && <p className="formError" role="alert">{formError}</p>}<button className="primary" disabled={pending}>Импортировать <Check size={17}/></button></form></dialog>
    <dialog ref={detailDialog}><DialogHead title={detail?.keyword ?? 'Срез выдачи'} close={() => detailDialog.current?.close()}/>{detail && <><p>{positionStatus(detail, report?.requested_depth)} · {sources[mode]}{report?.requested_depth && detail.returned_depth !== null ? ` · результатов: ${detail.returned_depth} из ${report.requested_depth}` : ''}</p>{detail.error && <p>{detail.error}</p>}<ol className="evidence">{detail.results.map(result => <li key={`${result.rank}-${result.url}`} value={result.rank}><strong>{result.title || result.host}</strong><small>{result.url}</small>{result.snippet && <p>{result.snippet}</p>}</li>)}</ol></>}</dialog>
    <dialog ref={searchDialog}><DialogHead title="Поиск по разделам" close={() => searchDialog.current?.close()}/><label className="tableSearch"><MagnifyingGlass size={18}/><input aria-label="Название раздела" autoFocus value={search} onChange={event => setSearch(event.target.value)} placeholder="Например, позиции"/></label><div className="searchResults">{pages.filter(item => item.title.toLowerCase().includes(search.toLowerCase())).map(({ id, title, Icon }) => <button key={id} onClick={() => { searchDialog.current?.close(); go(id); }}><Icon size={19}/>{title}<ArrowRight size={16}/></button>)}{!pages.some(item => item.title.toLowerCase().includes(search.toLowerCase())) && <p>Раздел не найден.</p>}</div></dialog>
  </div>;
}

function DialogHead({ title, close }: { title: string; close: () => void }) {
  return <div className="dialogHead"><h2>{title}</h2><button className="iconButton" type="button" onClick={close} aria-label="Закрыть"><X size={22}/></button></div>;
}
