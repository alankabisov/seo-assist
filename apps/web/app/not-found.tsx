import Link from 'next/link';

export default function NotFound() {
  return <main className="main"><section className="panel empty"><img src="/mark.svg" width="40" height="40" alt="SEO Assist"/><h1>Страница не найдена</h1><p>Проверьте адрес или вернитесь к обзору рабочего пространства.</p><Link className="primary" href="/">Вернуться к обзору</Link></section></main>;
}
