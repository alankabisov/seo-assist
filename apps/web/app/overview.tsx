'use client';

import { useId, useState } from 'react';
import { ArrowDownRight, ArrowRight, ArrowUpRight, ChartLineUp, Crosshair, GlobeHemisphereEast, LinkSimple, Sparkle, WarningCircle, CheckCircle, MagnifyingGlass, Broadcast as RadarIcon } from '@phosphor-icons/react';
import Radar from './radar';

export type Section = 'overview' | 'projects' | 'competitors' | 'keywords' | 'niches' | 'rankings' | 'links' | 'audit' | 'ai' | 'content' | 'reports' | 'integrations' | 'settings';
export type Project = { id: string; domain: string; keywords: string[]; engine: string; region: string; region_name: string | null; device: string };
export type Report = { job_id: string | null; total: number; covered: number; top3: number; top10: number; rows: { keyword: string; rank: number | null; state: string; returned_depth: number | null; observed_at?: string; error?: string; results: { host: string; rank: number; url: string; title: string; snippet: string }[] }[]; competitors: { domain: string; coverage: number; overlap: number; avg_rank: number }[] };
export const engineName = (engine: string) => engine === 'yandex' ? 'Яндекс' : 'Google';

const MONTH = [26, 29, 27, 35, 33, 40, 34, 36, 47, 43, 51, 47, 55, 51, 62, 56, 67, 64, 73, 69, 78, 75, 84, 78, 84, 92, 89, 96];
const chartOptions = ['Видимость', 'Ключевые слова', 'ИИ ответы'];
const rangeOptions = ['7 дней', '30 дней', '90 дней'];
const metricValues = (engine: string, range: string) => {
  const r = range === '7 дней' ? 1 : range === '90 дней' ? 2 : 0;
  return [engine === 'Google' ? [59.8, 60.4, 57.5][r] : [64.8, 65.2, 61.9][r], engine === 'Google' ? [1109, 1128, 1044][r] : [1284, 1291, 1219][r], [27.6, 26.9, 25.1][r]];
};
const formatMetric = (value: number, percent = false) => `${value.toLocaleString('ru', { maximumFractionDigits: percent ? 1 : 0 })}${percent ? '%' : ''}`;

function TrendChart({ engine, range }: { engine: string; range: string }) {
  const id = useId();
  const [metric, setMetric] = useState(0);
  const [active, setActive] = useState<number | null>(null);
  const factor = metric === 1 ? 16 : metric === 2 ? .4 : 1;
  const latest = metricValues(engine, range)[metric] / factor;
  const delta = [8.4, 124, -2.1][metric] / factor;
  const interval = range === '7 дней' ? 7 : range === '90 дней' ? 90 : 30;
  const input = interval === 7 ? MONTH.slice(-14) : interval === 90 ? [12, 17, 14, 20, 17, 24, ...MONTH] : MONTH;
  const values = input.map((x, i) => latest * (.35 + .65 * x / MONTH.at(-1)!) + (i === input.length - 1 ? 0 : Math.sin(i * (metric + 1) * .7) * 2));
  const coordinates = values.map((value, i) => [i * (620 / (values.length - 1)), 150 - value * 1.5]);
  const previous = values.map((value, i) => [coordinates[i][0], 150 - (value - delta + Math.sin(i - values.length + 1) * 3) * 1.5]);
  const path = (points: number[][]) => points.map(([x, y], i) => i ? `C${(points[i - 1][0] + x) / 2},${points[i - 1][1]} ${(points[i - 1][0] + x) / 2},${y} ${x},${y}` : `M${x},${y}`).join(' ');
  const first = path(coordinates);
  const format = (n: number) => formatMetric(n * factor, metric !== 1);
  const dates = [0, .25, .5, .75, 1].map(pos => new Intl.DateTimeFormat('ru', { day: 'numeric', month: 'short', timeZone: 'UTC' }).format(new Date(Date.UTC(2026, 5, 30) - (interval - 1) * (1 - pos) * 86400000)));
  const selected = active === null ? null : coordinates[Math.min(active, values.length - 1)];
  return <section className="panel trend" aria-labelledby="trend-title">
    <div className="panelHead"><div><h2 id="trend-title">Динамика видимости</h2><p>История наблюдений за проектом</p></div><span className="miniBadge">Пример</span></div>
    <div className="chartTabs" aria-label="Метрика">{chartOptions.map((label, i) => <button key={label} aria-pressed={i === metric} onClick={() => { setMetric(i); setActive(null); }}>{label}</button>)}</div>
    <div className="chart"><div className="yLabels">{[100, 75, 50, 25, 0].map(n => <span key={n}>{format(n)}</span>)}</div><div className="plot">
      <svg viewBox="0 0 620 150" preserveAspectRatio="none" role="img" aria-label={`Демо: ${chartOptions[metric]}, ${engine}; последнее значение ${format(values.at(-1)!)}`} tabIndex={0} onBlur={() => setActive(null)} onFocus={() => setActive(values.length - 1)} onKeyDown={event => { if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') { event.preventDefault(); setActive(i => Math.max(0, Math.min(values.length - 1, (i ?? 0) + (event.key === 'ArrowRight' ? 1 : -1)))); } }} onPointerMove={event => { const rect = event.currentTarget.getBoundingClientRect(); setActive(Math.max(0, Math.min(values.length - 1, Math.round((event.clientX - rect.left) / rect.width * (values.length - 1))))); }} onPointerLeave={() => setActive(null)}>
        <defs><linearGradient id={id} x1="0" y1="0" x2="0" y2="1"><stop stopColor="#784ef1" stopOpacity=".25"/><stop offset="1" stopColor="#784ef1" stopOpacity=".025"/></linearGradient></defs>
        {[0, 37.5, 75, 112.5, 150].map(y => <line key={y} x1="0" y1={y} x2="620" y2={y} className="gridline" />)}
        <path d={`${first} L620,150 L0,150 Z`} fill={`url(#${id})`}/><path d={path(previous)} className="previous"/><path d={first} className="trendline"/>
        {selected && <><line x1={selected[0]} x2={selected[0]} y1="0" y2="150" className="guide"/><circle cx={selected[0]} cy={selected[1]} r="4" fill="#6745ef" stroke="white" strokeWidth="2"/></>}
      </svg>
      {selected && <span className="chartTip" style={{ left: `${Math.min(85, Math.max(12, selected[0] / 6.2))}%` }}>{format(values[Math.min(active!, values.length - 1)])}</span>}
      <div className="dates">{dates.map(date => <span key={date}>{date}</span>)}</div>
    </div></div>
    <div className="legend"><span><i/> Текущий период</span><span><i/> Предыдущий период</span></div>
  </section>;
}

const actions = [
  { Icon: Crosshair, tone: 'purple', title: 'Запросы рядом с топом', desc: 'Найдите страницы, которые можно усилить.', tag: 'Позиции', page: 'rankings' },
  { Icon: Sparkle, tone: 'green', title: 'Где ИИ находит источники', desc: 'Разберите цитаты в ответах на вопросы.', tag: 'GEO', page: 'ai' },
  { Icon: WarningCircle, tone: 'orange', title: 'Проверьте метаданные', desc: 'Узнайте, что проверит аудит страниц.', tag: 'Аудит', page: 'audit' },
] as const;

export default function Overview({ engine, setEngine, range, setRange, go, openProject, onDemo }: { engine: string; setEngine: (s: string) => void; range: string; setRange: (s: string) => void; go: (s: Section) => void; openProject: (s: string) => void; onDemo: () => void }) {
  const [domain, setDomain] = useState('');
  const [visibility, keywords, ai] = metricValues(engine, range);
  const metrics = [
    { label: 'Видимость в поиске', number: formatMetric(visibility, true), delta: '+8,4 п.п.', Icon: ChartLineUp, tone: 'purple', page: 'rankings' },
    { label: 'Ключи в топ 10', number: formatMetric(keywords), delta: '+124', Icon: Crosshair, tone: 'blue', page: 'keywords' },
    { label: 'Ссылающиеся домены', number: '—', delta: '', Icon: LinkSimple, tone: 'orange', page: 'links' },
    { label: 'Упоминания в ИИ', number: formatMetric(ai, true), delta: '−2,1 п.п.', Icon: Sparkle, tone: 'green', page: 'ai' },
  ] as const;
  return <>
    <section className="hero">
      <Radar/>
      <svg className="radarMarks" viewBox="0 0 460 300" aria-hidden="true"><g fill="none" stroke="#e7dbff" strokeOpacity=".32" strokeWidth=".75"><circle cx="238" cy="147" r="109" strokeDasharray="2 7"/><circle cx="238" cy="147" r="130" strokeDasharray="1 11"/><path d="M238 9v30m0 215v30M100 147h33m211 0h32M322 62l21-21M132 252l21-21"/></g><path d="M260 147h-14m-16 0h-14m22-8v-14m0 44v-14" stroke="#e3ffab" strokeOpacity=".82"/><circle cx="238" cy="147" r="3" fill="#e3ffab"/><circle cx="326" cy="84" r="3" fill="#e3ffab"/><path d="M326 84h21l13-13h59M134 198h-17l-16 16H52" stroke="#e3ffab" strokeOpacity=".52" fill="none"/><circle cx="134" cy="198" r="3" fill="#e3ffab"/><text x="363" y="63">SERP SIGNAL</text><text x="52" y="229">GEO SIGNAL</text></svg>
      <div className="heroCopy">
        <span className="heroBadge"><RadarIcon size={15}/> Поисковая разведка</span>
        <h1>Поиск меняется.<br/>Держите его в фокусе.</h1>
        <p>Позиции, конкуренты и видимость в ответах ИИ.<br className="wide"/> Начните с домена, чтобы увидеть, где вас находят.</p>
        <form className="domainForm" onSubmit={event => { event.preventDefault(); openProject(domain.trim()); }}>
          <MagnifyingGlass size={20} aria-hidden="true"/><input aria-label="Домен для анализа" value={domain} onChange={event => setDomain(event.target.value)} placeholder="Например, edumaia.ru" required maxLength={2048}/><button type="submit">Анализировать <ArrowRight size={17}/></button>
        </form>
        <div className="heroHint"><span>Попробуйте на примере:</span><button onClick={onDemo}>edumaia.ru <ArrowUpRight size={12}/></button></div>
      </div>
      <div className="heroIndex" aria-hidden="true"><i/> Поиск и ИИ</div>
    </section>
    <div className="scope" id="workspace-overview"><div className="scopeTitle"><div className="domainIcon"><GlobeHemisphereEast size={22}/></div><div><h2>Обзор проекта</h2><p>edumaia.ru <span>·</span> Учебный пример</p></div></div><div className="scopeActions">
      <select aria-label="Поисковая система" value={engine} onChange={event => setEngine(event.target.value)}>{['Яндекс', 'Google'].map(option => <option key={option}>{option}</option>)}</select>
      <select aria-label="Период обзора" value={range} onChange={event => setRange(event.target.value)}>{rangeOptions.map(option => <option key={option}>{option}</option>)}</select>
    </div></div>
    <div className="metrics">{metrics.map(({ label, number, delta, Icon, tone, page }) => <button onClick={() => go(page)} className="metric" key={label}><div className="metricTop"><span className={`tile ${tone}`}><Icon size={18}/></span><ArrowUpRight className="cardArrow" size={17}/></div><span className="metricLabel">{label}</span><div className="metricBottom"><strong>{number}</strong>{delta ? <span className={delta.startsWith('−') ? 'delta down' : 'delta'}>{delta.startsWith('−') ? <ArrowDownRight size={13}/> : <ArrowUpRight size={13}/>} {delta}</span> : <span className="miniBadge">Ссылочные отчёты</span>}</div></button>)}</div>
    <div className="overviewGrid">
      <TrendChart engine={engine} range={range}/>
      <section className="panel priorities"><div className="panelHead"><div><h2>Куда двигаться</h2><p>От данных к следующим действиям</p></div><span className="tile purple"><Sparkle size={18}/></span></div>
        <div className="actionList">{actions.map(({ Icon, tone, title, desc, tag, page }) => <button key={page} onClick={() => go(page)}><span className={`tile ${tone}`}><Icon size={18}/></span><span className="actionText"><strong>{title}</strong><small>{desc}</small></span><span className="actionTag">{tag}</span><ArrowRight size={16} className="actionArrow"/></button>)}</div>
        <button className="actionFooter" onClick={() => go('competitors')}>Открыть конкурентную разведку <ArrowRight size={16}/></button>
      </section>
    </div>
    <div className="demoNote"><CheckCircle size={17}/> Демонстрационный обзор. Метрики и графики выше не получены из поисковых систем.</div>
  </>;
}
