'use client';

import { useEffect, useState } from 'react';

type Request = <T>(path: string, body?: object) => Promise<T>;
type Job = { id: number; url: string; device: string; samples: number; status: string; error?: string; created_at: string };
type Snapshot = { number: number; download: boolean; summary: { lighthouse_version: string; browser_version: string;
  scores: Record<string, number>; metrics: Record<string, number>; runtime_error?: string;
  gateway?: { attempted: number; blocked: number }; rendered?: { raw_comparable: boolean; observed: Record<string, string | number | null>; changed: Record<string, boolean> };
  opportunities: { id: string; category: string; title: string; description: string }[]; resources: { url: string; transfer_bytes: number }[] } };
type Report = Job & { observations: Snapshot[]; median: { metrics: Record<string, number>; metric_sample_counts: Record<string, number>; reason?: string }; comparison?: { baseline_id: number; delta: Record<string, number>; possible_regressions: string[] } };
const statuses: Record<string, string> = { queued: 'В очереди', running: 'Измеряется', done: 'Готово', failed: 'Нет измерения', partial: 'Частичные данные' };
const metrics: Record<string, string> = { fcp_ms: 'FCP, мс', lcp_ms: 'LCP, мс', cls: 'CLS', tbt_ms: 'TBT, мс', speed_index_ms: 'Speed Index, мс' };
const renderedFields: Record<string, string> = { url: 'Адрес после JS', title: 'Заголовок страницы', description: 'Метаописание', canonical: 'Canonical', robots: 'Meta robots', meta_noindex: 'Meta noindex', title_count: 'Элементов title', description_count: 'Метаописаний', canonical_count: 'Элементов canonical', h1_count: 'Заголовков H1', href_count: 'Ссылок с href', jsonld_count: 'Блоков JSON-LD' };
const format = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 3 });
const devices: Record<string, string> = { mobile: 'Мобильный', desktop: 'Настольный' };

export default function AuditLab({ path, request, crawlId }: { path: string; request: Request; crawlId?: number }) {
  const [list, setList] = useState<{ enabled: boolean; items: Job[] }>();
  const [selection, setSelection] = useState<number>();
  const [report, setReport] = useState<Report>();
  const [device, setDevice] = useState('mobile');
  const [sampling, setSampling] = useState('homepage');
  const [url, setUrl] = useState('');
  const [samples, setSamples] = useState('1');
  const [refresh, setRefresh] = useState(false);
  const [revision, reload] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function load() {
      try {
        const data = await request<{ enabled: boolean; items: Job[] }>(path);
        if (!active) return;
        setList(data);
        const id = selection ?? data.items[0]?.id;
        const found = id == null ? undefined : await request<Report>(`${path}/${id}`);
        if (!active) return;
        setReport(found);
        if (data.items.some(job => ['queued', 'running'].includes(job.status))) timer = setTimeout(load, 4000);
      } catch (err) { if (active) setError((err as Error).message); }
    }
    void load();
    return () => { active = false; clearTimeout(timer); };
  }, [path, request, revision, selection]);
  return <section className="panel linkPanel" aria-label="Лабораторная производительность"><h2>Lighthouse и JS</h2>
    <p className="linkMeta">Лабораторная симуляция через ограниченный шлюз того же хоста. Внешние ресурсы и запросы кроме GET не загружаются. TBT не является INP.</p>
    {list && !list.enabled && <p>Запуск выключен. Для новых замеров включите профиль Lighthouse. Сохранённые отчёты доступны.</p>}
    {error && <p role="alert">{error}</p>}
    <form className="linkControls" onSubmit={async event => {
      event.preventDefault(); setBusy(true); setError('');
      try {
        const response = await request<{ items: Job[] }>(path, {device, sampling: sampling === 'url' ? 'homepage' : sampling,
          url: sampling === 'url' ? url.trim() : undefined, samples: Number(samples), refresh, crawl_id: crawlId});
        setSelection(response.items[0]?.id); setReport(undefined); reload(n => n + 1);
      } catch (err) { setError((err as Error).message); } finally { setBusy(false); }
    }}>
      <label className="linkField">Устройство<select value={device} onChange={event => setDevice(event.target.value)}>{Object.entries(devices).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
      <label className="linkField">Страницы<select value={sampling} onChange={event => setSampling(event.target.value)}>
        <option value="homepage">Главная</option><option value="path_groups" disabled={!crawlId}>По группе путей из обхода</option><option value="all_crawled" disabled={!crawlId}>Все HTML страницы из обхода</option><option value="url">Указать URL</option>
      </select></label>
      {sampling === 'url' && <label className="linkField">URL страницы<input type="url" required maxLength={2048} value={url} onChange={event => setUrl(event.target.value)}/></label>}
      <label className="linkField">Повторы<select value={samples} onChange={event => setSamples(event.target.value)}><option value="1">1</option><option value="3">3, с медианой</option></select></label>
      <label><input type="checkbox" checked={refresh} onChange={event => setRefresh(event.target.checked)}/> Не использовать свежий результат</label>
      <button type="submit" className="primary" disabled={busy || !list?.enabled}>Запустить Lighthouse</button>
    </form>
    {!!list?.items.length && <label className="linkField">История Lighthouse<select value={selection ?? ''} onChange={event => { setSelection(event.target.value ? Number(event.target.value) : undefined); setReport(undefined); }}>
      <option value="">Последний замер</option>{list.items.map(item => <option key={item.id} value={item.id}>#{item.id} · {devices[item.device]} · {statuses[item.status]} · {item.url}</option>)}
    </select></label>}
    {!report && list && !list.items.length && <p>Замеров пока нет.</p>}
    {report && <><p role="status">{statuses[report.status]} · {report.url} · получено отчётов: {report.observations.length} из {report.samples}.</p>
      {report.error && <p>Полный замер недоступен. Проверьте воркер, robots.txt и сетевую доступность хоста.</p>}
      {report.median.reason && <p>Объединённой медианы нет: условия повторов различались.</p>}
      {!!report.comparison?.possible_regressions.length && <p>Возможное ухудшение относительно #{report.comparison.baseline_id}: {report.comparison.possible_regressions.map(name => metrics[name] ?? name).join(', ')}.</p>}
      {!!Object.keys(report.median.metrics).length && <dl>{Object.entries(report.median.metrics).map(([name, value]) => <div key={name}><dt>{metrics[name] ?? name}</dt><dd>{format.format(value)} · замеров: {report.median.metric_sample_counts[name]}{report.comparison?.delta[name] != null && ` · разница ${format.format(report.comparison.delta[name])} к #${report.comparison.baseline_id}`}</dd></div>)}</dl>}
      {report.observations.map(({ number, download, summary }) => <details key={number}><summary>Замер {number} · Lighthouse {summary.lighthouse_version}</summary>
        <p className="linkMeta">{summary.browser_version} · перехвачено: {summary.gateway?.attempted ?? '—'} · не загружено: {summary.gateway?.blocked ?? '—'}</p>
        {summary.runtime_error && <p>Замер не состоялся: {summary.runtime_error}</p>}
        {download && <p><a href={`/api/v1${path}/${report.id}/report/${number}`}>Полный JSON Lighthouse</a></p>}
        <ul>{Object.entries(summary.scores).map(([category, score]) => <li key={category}>{category}: {format.format(score * 100)} / 100</li>)}</ul>
        {summary.rendered && <details><summary>Наблюдение после JS</summary><p>{summary.rendered.raw_comparable ? 'Изменения относительно сохранённого HTTP обхода:' : 'Сопоставимого исходного HTML в обходе нет.'}</p>
          <dl>{Object.entries(summary.rendered.observed).map(([key, value]) => <div key={key}><dt>{renderedFields[key] ?? key}{summary.rendered?.changed[key] && ' · изменилось'}</dt><dd className="linkMeta">{value == null ? '—' : key === 'meta_noindex' ? (value ? 'Есть' : 'Нет') : value}</dd></div>)}</dl></details>}
        {!!summary.opportunities.length && <details><summary>Проверить оптимизации</summary><ul>{summary.opportunities.map(item => <li key={item.id}><strong>{item.title}</strong><p>{item.description}</p></li>)}</ul></details>}
        {!!summary.resources.length && <details><summary>Крупные ресурсы в лабораторном отчёте</summary><ul>{summary.resources.map((item, i) => <li key={i} className="linkMeta">{item.url} · {format.format(item.transfer_bytes)} Б</li>)}</ul></details>}
      </details>)}
    </>}
  </section>;
}
