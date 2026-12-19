import type { Metadata } from 'next';
import './style.css';

export const metadata: Metadata = {
  title: 'Findflare — пространство поисковой аналитики',
  applicationName: 'Findflare',
  description: 'Исследуйте поисковые позиции, конкурентов и видимость в ответах ИИ в одном рабочем пространстве.',
  robots: { index: false, follow: false },
  icons: { icon: '/mark.svg' },
};

export default function Layout({ children }: { children: React.ReactNode }) {
  return <html lang="ru"><body>{children}</body></html>;
}
