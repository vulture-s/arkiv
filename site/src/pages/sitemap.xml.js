// Every page of the site, for search engines. Read from the same two places the pages come from.
import { PUBLISHED_DOCS } from '../lib/published-docs.mjs';

const own = Object.keys(import.meta.glob('./*.astro')).map((f) => f.slice(2, -'.astro'.length)).filter((n) => !n.startsWith('['));

export function GET({ site }) {
  const base = import.meta.env.BASE_URL.replace(/\/$/, '');
  const urls = [...own, ...Object.keys(PUBLISHED_DOCS)]
    .map((id) => new URL(`${base}/${id === 'index' ? '' : `${id}.html`}`, site).href)
    .sort();
  return new Response(`<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
${urls.map((u) => `  <url><loc>${u}</loc></url>`).join('\n')}
</urlset>
`);
}
