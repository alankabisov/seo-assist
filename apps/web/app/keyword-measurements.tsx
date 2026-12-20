'use client';

import { useEffect, useState } from 'react';
import type { Project } from './overview';

type Api = <T>(path: string, body?: object) => Promise<T>;
export type MeasurementScope = { domain: string; engine: string; region: string; device: string; keywords: string[] };
export type Estimate = {
  available: boolean;
  calls: { yandex: number; google: number; wordstat: number };
  rank_reason: string | null;
  wordstat_reason: string | null;
};
type Summary = { id: string; status: string; created_at: string };
type Measurement = {
  history: Summary[];
  run: (Summary & { source: string; error: string | null; measurement: Estimate & { google_period?: { startDate: string; endDate: string } } }) | null;
  rows: { keyword: string; position: number | null; position_state: string; position_error: string | null;
    wordstat_count: number | null; wordstat_error: string | null; observed_at: string | null }[];
};

export function useMeasurementEstimate(request: Api, scope?: MeasurementScope): { estimate?: Estimate; error?: string; loading?: boolean } {
  const input = scope?.keywords.length ? JSON.stringify(scope) : '';
  const [result, setResult] = useState<{ input: string; estimate?: Estimate; error?: string }>();
  useEffect(() => {
    if (!input) return;
    let stale = false;
    const timer = setTimeout(() => {
      request<Estimate>('/keyword-measurements/estimate', JSON.parse(input))
        .then(estimate => { if (!stale) setResult({ input, estimate }); })
        .catch((e: Error) => { if (!stale) setResult({ input, error: e.message }); });
    }, 180);
    return () => { stale = true; clearTimeout(timer); };
  }, [input, request]);
  if (!input) return {};
  return result?.input === input ? result : { loading: true };
}

export function MeasurementEstimate({ estimate, loading, error }: { estimate?: Estimate; loading?: boolean; error?: string }) {
  if (error) return <p className="formError" role="alert">{error}</p>;
  if (loading) return <p className="rankCheckNote" role="status">Считаем вызовы…</p>;
  if (!estimate) return null;
  const { yandex, google, wordstat } = estimate.calls;
  return <div className="rankCheckNote" role="status">
    <p>Платные вызовы: Яндекс Поиск — {yandex}, Wordstat — {wordstat}.{google > 0 && ` Google Search Console — ${google} без оплаты.`}</p>
    {estimate.rank_reason && <p>Позиции: {estimate.rank_reason}</p>}
    {estimate.wordstat_reason && <p>Частотность: {estimate.wordstat_reason}</p>}
  </div>;
}

const states: Record<string, string> = {
  outside_requested_depth: 'Вне топ 100', not_in_returned_depth: 'Нет в полученной выдаче', no_results: 'Нет результатов поиска',
  no_google_data: 'Нет данных Search Console', no_snapshot: 'Не собрано', error: 'Ошибка источника',
};
const stateNames: Record<string, string> = { queued: 'В очереди', running: 'Выполняется', done: 'Завершён', failed: 'Ошибка', cancelled: 'Отменён' };
const count = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 });
const time = (value: string) => new Date(value).toLocaleString('ru-RU');

export default function KeywordMeasurements({ project, request }: { project: Project; request: Api }) {
  const [selected, setSelected] = useState('');
  const [status, setStatus] = useState<Measurement>();
  const [error, setError] = useState('');
  useEffect(() => {
    let stale = false;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const value = await request<Measurement>(`/projects/${project.id}/measurements${selected ? `?job_id=${selected}` : ''}`);
        if (stale) return;
        setStatus(value); setError('');
        if (value.run && ['queued', 'running'].includes(value.run.status)) timer = setTimeout(refresh, 1000);
      } catch (e) { if (!stale) setError((e as Error).message); }
    }
    void refresh();
    return () => { stale = true; clearTimeout(timer); };
  }, [project.id, request, selected]);
  const run = status?.run;
  const rows = status?.rows ?? [];
  const isGoogle = project.engine === 'google';
  const period = run?.measurement.google_period;
  const running = run && ['queued', 'running'].includes(run.status);
  return <section className="panel linkPanel" aria-labelledby="keyword-measurement-title">
    <div className="panelHead"><div><h2 id="keyword-measurement-title">Позиции и частотность</h2><p>
      {isGoogle ? 'Google Search Console: средняя позиция подтверждённого сайта.' : 'Яндекс Поиск: позиция в выдаче API.'} Wordstat: число запросов в Яндексе за последние 30 дней.
    </p></div>
    {!!status?.history.length && <label className="linkField">История расчётов<select value={selected} onChange={event => setSelected(event.target.value)}><option value="">Последний расчёт</option>{status.history.map(item => <option key={item.id} value={item.id}>{time(item.created_at)} · {stateNames[item.status]}</option>)}</select></label>}</div>
    {error && <p className="error" role="alert">{error}</p>}
    {!status && !error && <div className="skeleton" role="status" aria-label="Загрузка расчётов"/>}
    {status && !run && <p className="linkMeta">Расчётов пока нет. Добавьте фразы или рассчитайте статистику для сохранённых.</p>}
    {run && <>
      <div className="scopeActions"><p className="linkMeta" role="status">{stateNames[run.status]} · {time(run.created_at)}
        {running && ` · ${rows.filter(row => row.observed_at).length} из ${rows.length}`}{period && ` · период Google: ${period.startDate} — ${period.endDate}`}
      </p>{running && <button className="secondary" onClick={() => request(`/jobs/${run.id}/cancel`, {}).catch((e: Error) => setError(e.message))}>Отменить</button>}</div>
      {run.error && <p className="error" role="alert">{run.error}</p>}
      <div className="tableScroll"><table aria-label="Сохранённые показатели по фразам"><thead><tr><th scope="col">Фраза</th><th scope="col">{isGoogle ? 'Средняя позиция Google' : 'Позиция в Яндексе'}</th><th scope="col">Запросы в Яндексе</th><th scope="col">Собрано</th></tr></thead><tbody>
        {rows.map(row => <tr key={row.keyword}><td className="linkUrl">{row.keyword}</td><td className="linkUrl">{row.position !== null ? count.format(row.position) : row.position_error || states[row.position_state] || '—'}</td><td className="linkUrl">{row.wordstat_count !== null ? count.format(row.wordstat_count) : row.wordstat_error || '—'}</td><td>{row.observed_at ? time(row.observed_at) : '—'}</td></tr>)}
      </tbody></table></div>
    </>}
  </section>;
}
