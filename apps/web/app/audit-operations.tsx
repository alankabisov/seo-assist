'use client';

import { useEffect, useState } from 'react';

type Request = <T>(path: string, body?: object) => Promise<T>;
type Schedule = { interval_hours: number | null; next_due: string | null };
type Diff = { baseline_id: number | null; comparison: { comparable: boolean; reason?: string; counts: Record<string, number>;
  changes: { rule_id: string; entity: { url?: string; source_url?: string; target_url?: string }; status: string; previous: {state: string}; current: {state: string} }[] } | null };
const states: Record<string, string> = { new: 'Новые', persistent: 'Без изменения', resolved: 'Исправлены', worsened: 'Ухудшились', improved: 'Улучшились', unchecked: 'Не перепроверены', not_comparable: 'Несопоставимы' };

export default function AuditOperations({ path, request, runId, crawler }: { path: string; request: Request; runId?: number; crawler: boolean }) {
  const [schedule, setSchedule] = useState<Schedule>();
  const [interval, setIntervalHours] = useState('24');
  const [diff, setDiff] = useState<Diff>();
  const [limit, setLimit] = useState(25);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let active = true;
    request<Schedule>(`${path}/schedule`).then(data => { if (active) { setSchedule(data); setIntervalHours(String(data.interval_hours ?? 24)); } })
      .catch(err => { if (active) setError(err.message); });
    return () => { active = false; };
  }, [path, request]);
  useEffect(() => {
    if (!runId) return;
    let active = true;
    request<Diff>(`${path}/compare?run_id=${runId}`).then(data => { if (active) { setDiff(data); setLimit(25); } })
      .catch(err => { if (active) setError(err.message); });
    return () => { active = false; };
  }, [path, request, runId]);
  async function save(hours: number | null) {
    setError(''); setBusy(true);
    try { setSchedule(await request<Schedule>(`${path}/schedule`, {interval_hours: hours})); }
    catch (err) { setError((err as Error).message); } finally { setBusy(false); }
  }
  return <section className="panel linkPanel" aria-label="Изменения и мониторинг"><h2>Изменения и мониторинг</h2>
    {error && <p role="alert">{error}</p>}
    <p className="linkMeta">Расписание создаёт обычный HTTP обход. Неизмеренный URL не считается исправленным.</p>
    <form className="linkControls" onSubmit={event => { event.preventDefault(); void save(Number(interval)); }}>
      <label className="linkField">Интервал, ч<input type="number" required min={24} max={720} value={interval} onChange={event => setIntervalHours(event.target.value)}/></label>
      <button type="submit" className="secondary" disabled={!crawler || busy || !schedule}>Сохранить расписание</button>
      {schedule?.interval_hours && <button type="button" className="secondary" disabled={busy} onClick={() => void save(null)}>Остановить расписание</button>}
    </form>
    {schedule?.next_due && <p>Следующий обход не раньше {new Date(schedule.next_due).toLocaleString('ru-RU')}.</p>}
    {!runId ? <p>Для сравнения нужны два завершённых обхода.</p> : !diff ? <p>Загрузка сравнения…</p> : !diff.baseline_id ?
      <p>Предыдущего завершённого обхода ещё нет.</p> : !diff.comparison?.comparable ? <p>Обходы несопоставимы: {diff.comparison?.reason}.</p> :
      <><p>Сравнение с запуском #{diff.baseline_id}: {Object.entries(diff.comparison.counts).filter(([, value]) => value > 0).map(([key, value]) => `${states[key]}: ${value}`).join(' · ') || 'замечаний для сравнения нет'}.</p>
        {!!diff.comparison.changes.length && <details><summary>Изменения по URL</summary><div className="tableScroll"><table><thead><tr><th scope="col">Правило</th><th scope="col">URL</th><th scope="col">Результат</th></tr></thead><tbody>
          {diff.comparison.changes.slice(0, limit).map(({ rule_id, entity, status }, i) => <tr key={i}><td>{rule_id}</td><td className="linkUrl">{entity.url ?? `${entity.source_url} → ${entity.target_url}`}</td><td>{states[status]}</td></tr>)}
        </tbody></table></div>{diff.comparison.changes.length > limit && <button type="button" className="secondary" onClick={() => setLimit(limit + 25)}>Ещё 25</button>}</details>}</>}
  </section>;
}
