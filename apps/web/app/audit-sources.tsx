'use client';

import { useEffect, useState } from 'react';

type Request = <T>(path: string, body?: object) => Promise<T>;
type Observation = { id: number; source: string; url: string; device: string; status: string; finished_at?: string;
  evidence?: { evidence?: { domain_rating?: number; as_of?: string; sqi?: number; host_data_status?: string; searchable_pages_count?: number; excluded_pages_count?: number } | null } };
type Sources = { enabled: boolean; configured: Record<string, boolean>; items: Observation[] };
const labels: Record<string, string> = { psi: 'PageSpeed Insights · лаборатория', crux: 'CrUX · полевые данные', gsc: 'Google Search Console', yandex_webmaster: 'Яндекс Вебмастер · диагностика', yandex_visibility: 'Яндекс Вебмастер · ИКС и индексация', ahrefs_dr: 'Ahrefs · Domain Rating (платный API)' };
const hostStatuses: Record<string, string> = { OK: 'Сайт проиндексирован, данные доступны', NOT_INDEXED: 'Сайт ещё не проиндексирован', NOT_LOADED: 'Данные ещё не загружены' };
const statuses: Record<string, string> = { ok: 'Получено', done: 'Получено', not_measured: 'Нет измерения', not_configured: 'Не настроено', error: 'Источник недоступен', running: 'Выполняется' };

export default function AuditSources({ path, request }: { path: string; request: Request }) {
  const [data, setData] = useState<Sources>();
  const [source, setSource] = useState('');
  const [url, setUrl] = useState('');
  const [device, setDevice] = useState('mobile');
  const [confirmPaid, setConfirmPaid] = useState(false);
  const isPaid = source === 'ahrefs_dr';
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [revision, reload] = useState(0);
  useEffect(() => {
    let active = true;
    request<Sources>(path).then(value => { if (active) setData(value); }).catch(err => { if (active) setError(err.message); });
    return () => { active = false; };
  }, [path, request, revision]);
  return <section className="panel linkPanel" aria-label="Внешние наблюдения"><h2>Внешние наблюдения</h2>
    <p className="linkMeta">Ручное обновление отправляет адрес страницы или домен выбранному поставщику. Эти данные не входят в технический аудит или Lighthouse.</p>
    {data && !data.enabled && <p>Внешние запросы выключены. Для просмотра истории включать их не нужно.</p>}
    {error && <p role="alert">{error}</p>}
    {data?.enabled && <form className="linkControls" onSubmit={async event => {
      event.preventDefault(); setError(''); setBusy(true);
      try {
        await request(path, { source, url: !isPaid && url.trim() ? url.trim() : undefined, device, confirm_paid: isPaid && confirmPaid });
        setConfirmPaid(false); reload(n => n + 1);
      }
      catch (err) { setError((err as Error).message); } finally { setBusy(false); }
    }}>
      <label className="linkField">Источник<select required value={source} onChange={event => { setSource(event.target.value); setConfirmPaid(false); }}>
        <option value="">Выберите источник</option>{Object.entries(labels).map(([key, label]) => <option key={key} value={key} disabled={!data.configured[key]}>{label}{!data.configured[key] && ' · не настроен'}</option>)}
      </select></label>
      {!isPaid && <label className="linkField">URL<input type="url" value={url} onChange={event => setUrl(event.target.value)} placeholder="Пусто: главная" maxLength={2048}/></label>}
      {(source === 'psi' || source === 'crux') && <label className="linkField">Устройство<select value={device} onChange={event => setDevice(event.target.value)}><option value="mobile">Телефон</option><option value="desktop">Компьютер</option></select></label>}
      {isPaid && <label><input type="checkbox" required checked={confirmPaid} onChange={event => setConfirmPaid(event.target.checked)}/> Подтверждаю расход API units Ahrefs при новом запросе</label>}
      <button className="secondary" type="submit" disabled={busy || !source || !data.configured[source] || (isPaid && !confirmPaid)}>Запросить данные</button>
    </form>}
    {data && !data.items.length && <p>Сохранённых наблюдений пока нет.</p>}
    {data?.items.map(item => {
      const observed = item.evidence?.evidence;
      return <details key={item.id}><summary>{labels[item.source]} · {statuses[item.status] ?? item.status} · {item.finished_at ? new Date(item.finished_at).toLocaleString('ru-RU') : '—'}</summary>
        <p className="linkMeta">{item.url}</p>
        {observed && item.source === 'ahrefs_dr' && <p>Ahrefs Domain Rating: {observed.domain_rating ?? '—'} из 100 · на дату {observed.as_of ?? '—'}</p>}
        {observed && item.source === 'yandex_visibility' && <dl>
          <div><dt>ИКС</dt><dd>{observed.sqi ?? 'Нет данных'}</dd></div>
          <div><dt>Страниц в поиске Яндекса</dt><dd>{observed.searchable_pages_count ?? 'Нет данных'}</dd></div>
          <div><dt>Исключённых страниц</dt><dd>{observed.excluded_pages_count ?? 'Нет данных'}</dd></div>
          <div><dt>Статус сайта</dt><dd>{hostStatuses[observed.host_data_status ?? ''] ?? 'Нет данных'}</dd></div>
        </dl>}
        {item.evidence && <div className="tableScroll"><pre>{JSON.stringify(item.evidence, null, 2)}</pre></div>}</details>;
    })}
  </section>;
}
