'use client';

import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import type { Project } from './overview';

export type WordstatStatus = { available: boolean; reason: string | null; daily_request_cap: number };
type Request = <T>(path: string, body?: object) => Promise<T>;
type Region = { id: string; name: string };
type Term = { phrase: string; count: number };
type Result = { phrase: string; collected_at: string } & (
  { report: 'phrases'; total_count: number; top: Term[]; similar: Term[] }
  | { report: 'dynamics'; points: { date: string; count: number; share: number }[] }
  | { report: 'regions'; regions: { id: string; name: string | null; count: number; share: number; affinity: number }[] }
);
const reports = { phrases: 'Популярные и похожие фразы', dynamics: 'Динамика спроса', regions: 'География спроса' } as const;
const devices = { all: 'Все устройства', desktop: 'Компьютеры', phone: 'Телефоны', tablet: 'Планшеты' } as const;
const number = new Intl.NumberFormat('ru-RU', { maximumSignificantDigits: 5 });
const counts = new Intl.NumberFormat('ru-RU');

export default function Wordstat({ status, request, project, importKeywords, onIntegrations, renderProjectPicker }: {
  status?: WordstatStatus; request: Request; project?: Project; importKeywords: (id: string, keywords: string[]) => Promise<void>;
  onIntegrations: () => void; renderProjectPicker: (saving: boolean) => ReactNode;
}) {
  const [phrase, setPhrase] = useState('');
  const [report, setReport] = useState<keyof typeof reports>('phrases');
  const [device, setDevice] = useState<keyof typeof devices>('all');
  const [region, setRegion] = useState('');
  const [suggestions, setSuggestions] = useState<Region[]>([]);
  const [result, setResult] = useState<{ data: Result; region: string; device: string }>();
  const [selected, setSelected] = useState<string[]>([]);
  const [busy, setBusy] = useState<'run' | 'import'>();
  const [error, setError] = useState('');
  const [saved, setSaved] = useState('');
  const running = useRef(false);
  const available = status?.available === true;
  const regionFilter = report !== 'regions';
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
    if (!available || running.current || !phrase.trim()) return;
    const label = region.trim();
    const matches = suggestions.filter(item => item.name.toLowerCase() === label.toLowerCase());
    const id = !regionFilter || !label ? '' : /^\d{1,10}$/.test(label) ? label : label.match(/ \((\d{1,10})\)$/)?.[1] ?? (matches.length === 1 ? matches[0].id : undefined);
    if (id === undefined || (id && !Number(id))) { setError('Выберите регион из подсказок, введите его код или оставьте поле пустым.'); return; }
    running.current = true; setBusy('run'); setError(''); setSaved(''); setResult(undefined); setSelected([]);
    try {
      const data = await request<Result>('/wordstat', { phrase: phrase.trim(), report, device, region: id, approved: true, token: crypto.randomUUID() });
      setResult({ data, region: id ? label : 'Все регионы', device: devices[device] });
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
      <form className="linkBar" onSubmit={run}>
        <label className="linkField">Поисковая фраза<input required maxLength={400} value={phrase} onChange={event => setPhrase(event.target.value)} placeholder="Например, подготовка к ЕГЭ" disabled={!available || !!busy}/></label>
        <label className="linkField">Отчёт<select value={report} onChange={event => setReport(event.target.value as typeof report)} disabled={!available || !!busy}>{Object.entries(reports).map(([key, name]) => <option value={key} key={key}>{name}</option>)}</select></label>
        {regionFilter && <label className="linkField">Регион<input list="wordstat-regions" autoComplete="off" maxLength={160} value={region} onChange={event => { setRegion(event.target.value); setSuggestions([]); }} placeholder="Все регионы" disabled={!available || !!busy}/></label>}
        <datalist id="wordstat-regions">{suggestions.map(item => <option key={item.id} value={`${item.name} (${item.id})`}/>)}</datalist>
        <label className="linkField">Устройства<select value={device} onChange={event => setDevice(event.target.value as typeof device)} disabled={!available || !!busy}>{Object.entries(devices).map(([key, name]) => <option value={key} key={key}>{name}</option>)}</select></label>
        <button className="primary" disabled={!available || !!busy || !phrase.trim()}>{busy === 'run' ? 'Запрашиваем…' : 'Подтвердить 1 платный вызов'}</button>
      </form>
      <p className="linkMeta">{report === 'phrases' ? 'Запросы за последние 30 дней.' : report === 'dynamics' ? '12 завершённых месяцев. Из операторов поиска поддерживается только «+».' : 'Распределение спроса по регионам за последние 30 дней.'} Повторный запрос тоже расходует лимит.</p>
    </section>
    {busy === 'run' && <div className="skeleton" role="status" aria-label="Загрузка данных Wordstat"/>}
    {result && data && <section className="panel linkPanel" aria-labelledby="wordstat-result">
      <div className="panelHead"><div><h2 id="wordstat-result">{reports[data.report]}</h2><p className="linkMeta">«{data.phrase}» · {result.region} · {result.device} · Получено {new Date(data.collected_at).toLocaleString('ru-RU')}</p></div></div>
      {data.report === 'phrases' && <>
        <p>Всего запросов, содержащих фразу: <strong>{counts.format(data.total_count)}</strong></p>
        {(data.top.length > 0 || data.similar.length > 0) && <>
          <div className="projectFields">{renderProjectPicker(busy === 'import')}</div>
          <div className="scopeActions"><button className="secondary" onClick={save} disabled={!project || !selected.length || !!busy}>{busy === 'import' ? 'Сохраняем…' : `Добавить в профиль (${selected.length})`}</button>
            <span className="linkMeta">Импорт не вызывает Wordstat. В профиле до 100 фраз.</span></div>
        </>}
        {([['Популярные запросы', data.top], ['Похожие запросы', data.similar]] as const).map(([title, rows]) => <div key={title}>
          <h3>{title}</h3>
          {rows.length ? <div className="tableScroll"><table aria-label={title}><thead><tr><th>Фраза</th><th>Запросы</th></tr></thead><tbody>{rows.map(({ phrase: term, count }, i) => <tr key={`${i}:${term}`}><td className="linkUrl">{Array.from(term).length > 240 ? <>{term} <small>(слишком длинная для профиля)</small></> : <label><input type="checkbox" checked={selected.includes(term)} disabled={!!busy} onChange={event => {
            const checked = event.target.checked; setSaved('');
            setSelected(values => checked ? [...values, term] : values.filter(value => value !== term));
          }}/> {term}</label>}</td><td>{counts.format(count)}</td></tr>)}</tbody></table></div> : <p className="linkMeta">Нет данных для выбранных условий.</p>}
        </div>)}
      </>}
      {data.report === 'dynamics' && (data.points.length ? <div className="tableScroll"><table aria-label="Динамика спроса"><thead><tr><th>Месяц</th><th>Запросы</th><th>Доля запросов</th></tr></thead><tbody>{data.points.map(row => <tr key={row.date}><td>{row.date.slice(0, 7)}</td><td>{counts.format(row.count)}</td><td>{number.format(row.share)}</td></tr>)}</tbody></table></div> : <p>Нет данных для выбранных условий.</p>)}
      {data.report === 'regions' && (data.regions.length ? <div className="tableScroll"><table aria-label="География спроса"><thead><tr><th>Регион</th><th>Запросы</th><th>Доля запросов</th><th>Индекс интереса</th></tr></thead><tbody>{data.regions.map(row => <tr key={row.id}><td className="linkUrl">{row.name ?? row.id}</td><td>{counts.format(row.count)}</td><td>{number.format(row.share)}</td><td>{number.format(row.affinity)} %</td></tr>)}</tbody></table></div> : <p>Нет данных для выбранных условий.</p>)}
      {saved && <p role="status">{saved}</p>}
    </section>}
    {error && <p className="error" role="alert">{error}</p>}
  </div>;
}
