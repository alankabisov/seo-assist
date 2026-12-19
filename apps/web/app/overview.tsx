'use client';

import { useState } from 'react';
import { ArrowRight, Broadcast as RadarIcon, MagnifyingGlass } from '@phosphor-icons/react';
import Radar from './radar';

export type Section = 'overview' | 'projects' | 'competitors' | 'keywords' | 'wordstat' | 'niches' | 'rankings' | 'links' | 'audit' | 'ai' | 'content' | 'reports' | 'integrations' | 'settings';
export type Project = { id: string; domain: string; keywords: string[]; engine: string; region: string; region_name: string | null; device: string };
export type Report = { job_id: string | null; requested_depth: number | null; total: number; covered: number; top3: number; top10: number; rows: { keyword: string; rank: number | null; state: string; returned_depth: number | null; observed_at?: string; error?: string; results: { host: string; rank: number; url: string; title: string; snippet: string }[] }[]; competitors: { domain: string; coverage: number; overlap: number; avg_rank: number }[] };
export const engineName = (engine: string) => engine === 'yandex' ? 'Яндекс' : 'Google';

export default function Overview({ go, openProject }: { go: (section: Section) => void; openProject: (domain: string) => void }) {
  const [domain, setDomain] = useState('');
  return <>
    <section className="hero">
      <Radar/>
      <div className="heroCopy">
        <span className="heroBadge"><RadarIcon size={15}/> Поисковая разведка</span>
        <h1>Позиции вашего сайта в поиске</h1>
        <p>Добавьте домен, регион и ключевые фразы. Результаты проверки появятся в проекте.</p>
        <form className="domainForm" onSubmit={event => { event.preventDefault(); if (domain.trim()) openProject(domain.trim()); }}>
          <MagnifyingGlass size={20} aria-hidden="true"/><input aria-label="Домен для анализа" value={domain} onChange={event => setDomain(event.target.value)} placeholder="example.ru" required maxLength={2048}/><button type="submit">Добавить домен <ArrowRight size={17}/></button>
        </form>
      </div>
    </section>
    <div className="scopeActions overviewActions"><button className="secondary" onClick={() => go('projects')}>Мои проекты</button><button className="textButton" onClick={() => go('integrations')}>Настройки источников <ArrowRight size={16}/></button></div>
  </>;
}
