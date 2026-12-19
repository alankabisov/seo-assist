'use client';

import { Fragment, useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import type { Project } from './overview';

export type WordstatStatus = { available: boolean; reason: string | null; daily_request_cap: number; batch_limit: number };
type Request = <T>(path: string, body?: object) => Promise<T>;
type Region = { id: string; name: string };
type Term = { phrase: string; count: number };
type Result = { phrase: string; collected_at: string } & (
  { report: 'phrases'; total_count: number; top: Term[]; similar: Term[] }
  | { report: 'dynamics'; points: { date: string; count: number; share: number }[] }
  | { report: 'regions'; regions: { id: string; name: string | null; count: number; share: number; affinity: number }[] }
);
type PhraseResult = Extract<Result, { report: 'phrases' }>;
type BatchRow = PhraseResult | { phrase: string; error: string };
type Filters = { region: string; device: string };
const reports = { phrases: 'Популярные и похожие фразы', dynamics: 'Динамика спроса', regions: 'География спроса' } as const;
const devices = { all: 'Все устройства', desktop: 'Компьютеры', phone: 'Телефоны', tablet: 'Планшеты' } as const;
const number = new Intl.NumberFormat('ru-RU', { maximumSignificantDigits: 5 });
const counts = new Intl.NumberFormat('ru-RU');

export default function Wordstat({ status, request, project, importKeywords, onIntegrations, renderProjectPicker }: {
  status?: WordstatStatus; request: Request; project?: Project; importKeywords: (id: string, keywords: string[]) => Promise<void>;
  onIntegrations: () => void; renderProjectPicker: (saving: boolean) => ReactNode;
}) {
  const [mode, setMode] = useState<'single' | 'batch'>('single');
  const [phrase, setPhrase] = useState('');
  const [phraseList, setPhraseList] = useState('');
  const [report, setReport] = useState<keyof typeof reports>('phrases');
  const [device, setDevice] = useState<keyof typeof devices>('all');
  const [region, setRegion] = useState('');
  const [suggestions, setSuggestions] = useState<Region[]>([]);
  const [result, setResult] = useState<{ data: Result } & Filters>();
  const [batchResult, setBatchResult] = useState<{ rows: BatchRow[] } & Filters>();
  const [expanded, setExpanded] = useState<string>();
  const [selected, setSelected] = useState<string[]>([]);
  const [busy, setBusy] = useState<'run' | 'import'>();
  const [error, setError] = useState('');
  const [saved, setSaved] = useState('');
  const running = useRef(false);
  const available = status?.available === true;
  const isBatch = mode === 'batch';
  const phrases = [...new Set(phraseList.split(/\r?\n/).map(line => line.trim()).filter(Boolean))];
  const batchLimit = Math.min(status?.batch_limit ?? 0, status?.daily_request_cap ?? 0);
  const listError = phrases.length > batchLimit ? `В одном отчёте доступно фраз: ${batchLimit}.` :
    phrases.some(value => Array.from(value).length > 400) ? 'Каждая фраза должна содержать не более 400 символов.' : '';
  const canRun = available && (isBatch ? phrases.length > 0 && !listError : !!phrase.trim());
  const regionFilter = isBatch || report !== 'regions';
  useEffect(() => {
    const q = region.trim();
    if (!available || !regionFilter || !q || /\(\d+\)$/.test(q)) return;
    let stale = false;
    const timer = setTimeout(() => {
      request<Region[]>(`/search-regions?q=${encodeURIComponent(q)}`).then(rows => { if (!stale) setSuggestions(rows); }).catch(() => {});
    }, 160);
    return () => { stale = true; clearTimeout(timer); };
  }, [available, region, regionFilter, request]);

  async function run(event: FormEvent) {
    event.preventDefault();
    if (!canRun || running.current) return;
    const label = region.trim();
    const matches = suggestions.filter(item => item.name.toLowerCase() === label.toLowerCase());
    const id = !regionFilter || !label ? '' : /^\d{1,10}$/.test(label) ? label : label.match(/ \((\d{1,10})\)$/)?.[1] ?? (matches.length === 1 ? matches[0].id : undefined);
    if (id === undefined || (id && !Number(id))) { setError('Выберите регион из подсказок, введите его код или оставьте поле пустым.'); return; }
    running.current = true; setBusy('run'); setError(''); setSaved(''); setResult(undefined); setBatchResult(undefined); setSelected([]); setExpanded(undefined);
    try {
      const options = { device, region: id, approved: true, token: crypto.randomUUID() };
      const filters = { region: id ? label : 'Все регионы', device: devices[device] };
      if (isBatch) {
        const data = await request<{ rows: BatchRow[] }>('/wordstat/batch', { ...options, phrases, max_requests: phrases.length });
        setBatchResult({ ...data, ...filters });
      } else {
        const data = await request<Result>('/wordstat', { ...options, phrase: phrase.trim(), report });
        setResult({ data, ...filters });
      }
    } catch (e) { setError((e as Error).message); }
    finally { running.current = false; setBusy(undefined); }
  }

  async function save() {
    if (!project || !selected.length || running.current) return;
    running.current = true; setBusy('import'); setError(''); setSaved('');
    try {
      await importKeywords(project.id, selected);
      setSelected([]); setSaved(`Выбранные фразы сохранены в профиле ${project.domain}.`);
    } catch (e) { setError((e as Error).message); }
    finally { running.current = false; setBusy(undefined); }
  }

  const data = result?.data;
  return <div className="linkWorkspace">
    <section className="panel linkPanel" aria-labelledby="wordstat-query">
      <div className="panelHead"><div><h2 id="wordstat-query">Проверить спрос</h2><p>Источник: официальный Wordstat API Яндекса.</p></div>
        {status && <span className="miniBadge">Лимит: {status.daily_request_cap} за 24 ч</span>}</div>
      {!available && <div><p role="status">{status?.reason ?? 'Статус Wordstat пока недоступен.'}</p><button className="textButton" onClick={onIntegrations}>Открыть интеграции</button></div>}
      <div className="chartTabs linkTabs" role="group" aria-label="Режим Wordstat">
        <button type="button" disabled={!!busy} aria-pressed={!isBatch} onClick={() => { setMode('single'); setError(''); }}>Одна фраза</button>
        <button type="button" disabled={!!busy} aria-pressed={isBatch} onClick={() => { setMode('batch'); setError(''); }}>Список фраз</button>
      </div>
      <form className="linkBar" onSubmit={run}>
        {isBatch ? <div className="linkField wordstatList"><label htmlFor="wordstat-list">Ключевые фразы</label><textarea id="wordstat-list" rows={5} required value={phraseList} onChange={event => setPhraseList(event.target.value)} placeholder={'подготовка к ЕГЭ\nкурсы математики'} aria-describedby="wordstat-list-help" aria-invalid={!!listError} disabled={!available || !!busy}/>
          <span id="wordstat-list-help">По одной фразе на строку. Повторы и пустые строки не считаются. {listError || `Уникальных фраз: ${phrases.length} из ${batchLimit}.`}</span></div> : <>
          <label className="linkField">Поисковая фраза<input required maxLength={400} value={phrase} onChange={event => setPhrase(event.target.value)} placeholder="Например, подготовка к ЕГЭ" disabled={!available || !!busy}/></label>
          <label className="linkField">Отчёт<select value={report} onChange={event => setReport(event.target.value as typeof report)} disabled={!available || !!busy}>{Object.entries(reports).map(([key, name]) => <option value={key} key={key}>{name}</option>)}</select></label>
        </>}
        {regionFilter && <label className="linkField">Регион<input list="wordstat-regions" autoComplete="off" maxLength={160} value={region} onChange={event => { setRegion(event.target.value); setSuggestions([]); }} placeholder="Все регионы" disabled={!available || !!busy}/></label>}
        <datalist id="wordstat-regions">{suggestions.map(item => <option key={item.id} value={`${item.name} (${item.id})`}/>)}</datalist>
        <label className="linkField">Устройства<select value={device} onChange={event => setDevice(event.target.value as typeof device)} disabled={!available || !!busy}>{Object.entries(devices).map(([key, name]) => <option value={key} key={key}>{name}</option>)}</select></label>
        <button className="primary" disabled={!canRun || !!busy}>{busy === 'run' ? 'Запрашиваем…' : isBatch ? `Подтвердить платные вызовы (${phrases.length})` : 'Подтвердить 1 платный вызов'}</button>
      </form>
      <p className="linkMeta">{isBatch ? 'Один платный вызов на фразу. Просмотр деталей не расходует лимит.' : `${report === 'phrases' ? 'Запросы за последние 30 дней.' : report === 'dynamics' ? '12 завершённых месяцев. Из операторов поиска поддерживается только «+».' : 'Распределение спроса по регионам за последние 30 дней.'} Повторный запрос тоже расходует лимит.`}</p>
    </section>
    {busy === 'run' && <div className="skeleton" role="status" aria-label="Загрузка данных Wordstat"/>}
    {batchResult && <section className="panel linkPanel" aria-labelledby="wordstat-batch-result">
      <div className="panelHead"><div><h2 id="wordstat-batch-result">Частотность за 30 дней</h2><p>{batchResult.region} · {batchResult.device}</p></div></div>
      <div className="tableScroll wordstatBatch"><table aria-labelledby="wordstat-batch-result"><thead><tr><th scope="col">Фраза</th><th scope="col">Запросы</th><th scope="col">Детали</th></tr></thead><tbody>
        {batchResult.rows.map(row => <Fragment key={row.phrase}>
          <tr><td className="linkUrl">{row.phrase}</td><td>{'error' in row ? '—' : counts.format(row.total_count)}</td><td>
            {'error' in row ? <span className="linkMeta">{row.error}</span> : <button className="textButton" aria-expanded={expanded === row.phrase} aria-label={`Детали: ${row.phrase}`} onClick={() => setExpanded(expanded === row.phrase ? undefined : row.phrase)}>{expanded === row.phrase ? 'Свернуть' : 'Показать'}</button>}
          </td></tr>
          {expanded === row.phrase && !('error' in row) && <tr><td colSpan={3} className="wordstatDetails"><PhraseTables data={row}/></td></tr>}
        </Fragment>)}
      </tbody></table></div>
    </section>}
    {result && data && <section className="panel linkPanel" aria-labelledby="wordstat-result">
      <div className="panelHead"><div><h2 id="wordstat-result">{reports[data.report]}</h2><p className="linkMeta">«{data.phrase}» · {result.region} · {result.device} · Получено {new Date(data.collected_at).toLocaleString('ru-RU')}</p></div></div>
      {data.report === 'phrases' && <>
        <p>Всего запросов, содержащих фразу: <strong>{counts.format(data.total_count)}</strong></p>
        {(data.top.length > 0 || data.similar.length > 0) && <>
          <div className="projectFields">{renderProjectPicker(busy === 'import')}</div>
          <div className="scopeActions"><button className="secondary" onClick={save} disabled={!project || !selected.length || !!busy}>{busy === 'import' ? 'Сохраняем…' : `Добавить в профиль (${selected.length})`}</button>
            <span className="linkMeta">Импорт не вызывает Wordstat. В профиле до 100 фраз.</span></div>
        </>}
        <PhraseTables data={data} renderPhrase={term => Array.from(term).length > 240 ? <>{term} <small>(слишком длинная для профиля)</small></> : <label><input type="checkbox" checked={selected.includes(term)} disabled={!!busy} onChange={event => {
          const checked = event.target.checked; setSaved('');
          setSelected(values => checked ? [...values, term] : values.filter(value => value !== term));
        }}/> {term}</label>}/>
      </>}
      {data.report === 'dynamics' && (data.points.length ? <div className="tableScroll"><table aria-label="Динамика спроса"><thead><tr><th>Месяц</th><th>Запросы</th><th>Доля запросов</th></tr></thead><tbody>{data.points.map(row => <tr key={row.date}><td>{row.date.slice(0, 7)}</td><td>{counts.format(row.count)}</td><td>{number.format(row.share)}</td></tr>)}</tbody></table></div> : <p>Нет данных для выбранных условий.</p>)}
      {data.report === 'regions' && (data.regions.length ? <div className="tableScroll"><table aria-label="География спроса"><thead><tr><th>Регион</th><th>Запросы</th><th>Доля запросов</th><th>Индекс интереса</th></tr></thead><tbody>{data.regions.map(row => <tr key={row.id}><td className="linkUrl">{row.name ?? row.id}</td><td>{counts.format(row.count)}</td><td>{number.format(row.share)}</td><td>{number.format(row.affinity)} %</td></tr>)}</tbody></table></div> : <p>Нет данных для выбранных условий.</p>)}
      {saved && <p role="status">{saved}</p>}
    </section>}
    {error && <p className="error" role="alert">{error}</p>}
  </div>;
}

function PhraseTables({ data, renderPhrase = term => term }: { data: PhraseResult; renderPhrase?: (term: string) => ReactNode }) {
  return ([['Популярные запросы', data.top], ['Похожие запросы', data.similar]] as const).map(([title, rows]) => <div key={title}>
    <h3>{title}</h3>
    {rows.length ? <div className="tableScroll"><table aria-label={title}><thead><tr><th scope="col">Фраза</th><th scope="col">Запросы</th></tr></thead><tbody>{rows.map(({ phrase, count }, i) => <tr key={`${i}:${phrase}`}><td className="linkUrl">{renderPhrase(phrase)}</td><td>{counts.format(count)}</td></tr>)}</tbody></table></div> : <p className="linkMeta">Нет данных для выбранных условий.</p>}
  </div>);
}
