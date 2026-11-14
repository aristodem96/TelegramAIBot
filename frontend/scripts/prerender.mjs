// Prerender: after `vite build` (the panel, dist/app.html) and `vite build --config vite.ssr.config.ts` (dist-ssr), writes
// the public pages as static HTML, one per page and language (docs/modules/seo.md):
//
//   dist/_pages/<lang>/<page>.html   5 pages x 3 languages, each with its own <head> and the full text
//   dist/404.html                    the page for an address that does not exist (noindex)
//   dist/sitemap.xml                 only the pages a search engine may index, with hreflang
//
// The domain is not known here: addresses are written with the placeholder __SITE_URL__ and nginx puts the real one in
// when it serves the file (deploy/nginx/default.conf.template).
//
// The tariffs are fetched from PRERENDER_PLANS_URL (the live API) so the HTML has the real prices; if that is not set or
// does not answer, the snapshot scripts/plans.fallback.json is used (and the build says so).

import { mkdir, readFile, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

import { readManifest, stalePages } from './seo-content.mjs'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const dist = path.join(root, 'dist')
const SITE = '__SITE_URL__'

const server = await import(pathToFileURL(path.join(root, 'dist-ssr', 'entry-server.js')).href)
const { PUBLIC_PAGES, SEO_LANGS, INDEXABLE_PAGES, pagePath, renderPage } = server

async function loadPlans() {
  const url = process.env.PRERENDER_PLANS_URL
  if (url) {
    try {
      const response = await fetch(url, { signal: AbortSignal.timeout(15000), headers: { accept: 'application/json' } })
      const plans = await response.json()
      if (response.ok && Array.isArray(plans) && plans.length > 0 && plans.every((p) => p && typeof p.code === 'string')) {
        console.log(`prerender: ${plans.length} tariffs from ${new URL(url).host}`)
        return plans
      }
      console.warn(`prerender: ${url} did not give a list of tariffs (HTTP ${response.status}); using the snapshot`)
    } catch (error) {
      console.warn(`prerender: ${url} is not reachable (${error.message}); using the snapshot`)
    }
  } else {
    console.warn('prerender: PRERENDER_PLANS_URL is not set; the tariffs come from the snapshot scripts/plans.fallback.json')
  }
  return JSON.parse(await readFile(path.join(root, 'scripts', 'plans.fallback.json'), 'utf8'))
}

const shell = await readFile(path.join(dist, 'app.html'), 'utf8')
if (!shell.includes('<!--app-head-->') || !shell.includes('<!--/app-head-->')) throw new Error('dist/app.html has no <!--app-head--> markers')
const plans = await loadPlans()
const plansJson = JSON.stringify(plans).replace(/</g, '\\u003c')

function page(lang, head, key, body) {
  const html = shell
    .replace(/<!--app-head-->[\s\S]*?<!--\/app-head-->/, head)
    .replace('<html lang="uk"', `<html lang="${lang}" data-seo="${key}"`)
    .replace('<div id="root"></div>', `<div id="root">${body}</div>\n    <script type="application/json" id="prerendered-plans">${plansJson}</script>`)
  if (html === shell || !html.includes(`data-seo="${key}"`) || !html.includes(`<html lang="${lang}"`)) throw new Error(`prerender: the template did not take ${key}`)
  return html
}

const written = []
for (const lang of SEO_LANGS) {
  for (const name of PUBLIC_PAGES) {
    const url = pagePath(lang, name)
    const { body, head, key } = await renderPage(lang, name, url, plans)
    if (!/<h1[\s>]/.test(body)) throw new Error(`prerender: ${url} has no <h1>`)
    if (head.includes('name="robots"')) throw new Error(`prerender: ${url} is a public page that must be indexed but has a robots tag`)
    const file = path.join(dist, '_pages', lang, `${name}.html`)
    await mkdir(path.dirname(file), { recursive: true })
    await writeFile(file, page(lang, head, key, body))
    written.push(`${url} -> ${path.relative(dist, file)} (${Math.round(body.length / 1024)} KB of markup)`)
  }
}

// ---- 404 ----
const NOT_FOUND = {
  uk: ['Сторінку не знайдено', 'Такої адреси немає.', 'На головну'],
  ru: ['Страница не найдена', 'Такого адреса нет.', 'На главную'],
  en: ['Page not found', 'There is no such address.', 'Go to the home page'],
}
const notFound = `<!doctype html>
<html lang="uk">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <meta name="robots" content="noindex" />
    <title>404 — Telebot</title>
    <link rel="icon" type="image/svg+xml" href="/favicon.svg" />
    <style>
      body { font-family: system-ui, sans-serif; margin: 0; min-height: 100vh; display: grid; place-items: center; color: #1c1917; background: #fff; }
      @media (prefers-color-scheme: dark) { body { color: #fafaf9; background: #0c0a09; } a { color: #a78bfa; } }
      main { max-width: 32rem; padding: 2rem; }
      h1 { font-size: 3rem; margin: 0 0 1rem; }
      section { margin: 0 0 1.5rem; }
      p { margin: 0.25rem 0; } a { color: #6d28d9; }
    </style>
  </head>
  <body>
    <main>
      <h1>404</h1>
${SEO_LANGS.map((l) => `      <section lang="${l}"><p><strong>${NOT_FOUND[l][0]}</strong></p><p>${NOT_FOUND[l][1]} <a href="${pagePath(l, 'home')}">${NOT_FOUND[l][2]}</a></p></section>`).join('\n')}
    </main>
  </body>
</html>
`
await writeFile(path.join(dist, '404.html'), notFound)

// ---- sitemap ----
// The date the content of a page really changed (seo-content.json, kept honest by a test), never the date of the build.
const manifest = await readManifest()
const stale = await stalePages()
if (stale.length) console.warn(`prerender: the content of ${stale.join(', ')} changed but seo-content.json was not updated (node scripts/seo-content.mjs --update)`)
const lastmod = Object.fromEntries(Object.entries(manifest).map(([name, entry]) => [name, entry.lastmod]))
const links = (name) =>
  [...SEO_LANGS.map((l) => [l, pagePath(l, name)]), ['x-default', pagePath('uk', name)]]
    .map(([hreflang, p]) => `    <xhtml:link rel="alternate" hreflang="${hreflang}" href="${SITE}${p}"/>`)
    .join('\n')
const urls = []
for (const name of INDEXABLE_PAGES) {
  for (const lang of SEO_LANGS) {
    urls.push(`  <url>\n    <loc>${SITE}${pagePath(lang, name)}</loc>\n    <lastmod>${lastmod[name]}</lastmod>\n${links(name)}\n  </url>`)
  }
}
await writeFile(
  path.join(dist, 'sitemap.xml'),
  `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">\n${urls.join('\n')}\n</urlset>\n`,
)

console.log(`prerender: ${written.length} pages, 404.html, sitemap.xml (${urls.length} addresses)\n  ${written.join('\n  ')}`)
