'use client';

import { useEffect, useState } from 'react';

type Request = <T>(path: string, body?: object) => Promise<T>;
type Observation = { id: number; source: string; url: string; device: string; status: string; finished_at?: string; evidence?: object };
type Sources = { enabled: boolean; configured: Record<string, boolean>; items: Observation[] };
const labels: Record<string, string> = { psi: 'PageSpeed Insights · лаборатория', crux: 'CrUX · полевые данные', gsc: 'Google Search Console', yandex_webmaster: 'Яндекс Вебмастер' };
const statuses: Record<string, string> = { ok: 'Получено', done: 'Получено', not_measured: 'Нет измерения', not_configured: 'Не настроено', error: 'Источник недоступен', running: 'Выполняется' };

export default function AuditSources({ path, request }: { path: string; request: Request }) {
  const [data, setData] = useState<Sources>();
  const [source, setSource] = useState('');
  const [url, setUrl] = useState('');
  const [device, setDevice] = useState('mobile');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [revision, reload] = useState(0);
  useEffect(() => {
    let active = true;
    request<Sources>(path).then(value => { if (active) setData(value); }).catch(err => { if (active) setError(err.message); });
    return () => { active = false; };
  }, [path, request, revision]);
  return <section className="panel linkPanel" aria-label="Внешние наблюдения"><h2>Внешние наблюдения</h2>
    <p className="linkMeta">Обновление отправляет выбранный URL официальному источнику. Данные получаются вручную и сохраняются отдельно от HTTP аудита и Lighthouse.</p>
    {data && !data.enabled && <p>Внешние запросы выключены. Для просмотра истории включать их не нужно.</p>}
    {error && <p role="alert">{error}</p>}
    {data?.enabled && <form className="linkControls" onSubmit={async event => {
      event.preventDefault(); setError(''); setBusy(true);
      try { await request(path, { source, url: url.trim() || undefined, device }); reload(n => n + 1); }
      catch (err) { setError((err as Error).message); } finally { setBusy(false); }
    }}>
      <label className="linkField">Источник<select required value={source} onChange={event => setSource(event.target.value)}>
        <option value="">Выберите источник</option>{Object.entries(labels).map(([key, label]) => <option key={key} value={key} disabled={!data.configured[key]}>{label}{!data.configured[key] && ' · не настроен'}</option>)}
      </select></label>
      <label className="linkField">URL<input type="url" value={url} onChange={event => setUrl(event.target.value)} placeholder="Пусто: главная" maxLength={2048}/></label>
      <label className="linkField">Устройство<select value={device} onChange={event => setDevice(event.target.value)}><option value="mobile">Телефон</option><option value="desktop">Компьютер</option></select></label>
      <button className="secondary" type="submit" disabled={busy || !source || !data.configured[source]}>Запросить данные</button>
    </form>}
    {data && !data.items.length && <p>Сохранённых наблюдений пока нет.</p>}
    {data?.items.map(item => <details key={item.id}><summary>{labels[item.source]} · {statuses[item.status] ?? item.status} · {item.finished_at ? new Date(item.finished_at).toLocaleString('ru-RU') : '—'}</summary>
      <p className="linkMeta">{item.url}</p>{item.evidence && <div className="tableScroll"><pre>{JSON.stringify(item.evidence, null, 2)}</pre></div>}</details>)}
  </section>;
}
