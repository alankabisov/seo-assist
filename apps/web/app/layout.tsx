import type { Metadata } from 'next';
import './style.css';

export const metadata: Metadata = {
  title: 'SEO Assist — пространство поисковой аналитики',
  applicationName: 'SEO Assist',
  description: 'Исследуйте поисковые позиции, конкурентов и видимость в ответах ИИ в одном рабочем пространстве.',
  robots: { index: false, follow: false },
  icons: { icon: '/mark.svg' },
};

export default function Layout({ children }: { children: React.ReactNode }) {
  return <html lang="ru"><body>{children}</body></html>;
}
