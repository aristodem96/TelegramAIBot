/** The <head> of a public page: title, description, canonical, hreflang, Open Graph, robots, JSON-LD (docs/modules/seo.md).
 *
 * ONE description of the tags serves both the build (the prerender writes them as HTML into every page) and the browser
 * (`applyHead` puts the same tags in when the visitor moves to another page without a reload). On the first load the
 * tags are already right, so nothing is changed: `<html data-seo="home:ru">` says which page they are for. */

import type { TFunction } from 'i18next'

import { INDEXABLE_PAGES, pagePath, SEO_LANGS, type PublicPage, type SeoLang } from './publicPaths'

/** Replaced by nginx with the real address of the site (the build does not know the domain). */
export const SITE_PLACEHOLDER = '__SITE_URL__'

const OG_LOCALE: Record<SeoLang, string> = { uk: 'uk_UA', ru: 'ru_RU', en: 'en_US' }

export type Tag = { tag: 'meta' | 'link'; attrs: Record<string, string> }
export type Head = {
  key: string // `home:ru`, or `app` for the panel
  lang: SeoLang | null
  title: string
  tags: Tag[]
  jsonLd: object | null
}

const meta = (attrs: Record<string, string>): Tag => ({ tag: 'meta', attrs })
const link = (attrs: Record<string, string>): Tag => ({ tag: 'link', attrs })

/** The head of the panel: not for search engines. */
export function appHead(title: string): Head {
  return { key: 'app', lang: null, title, tags: [meta({ name: 'robots', content: 'noindex' })], jsonLd: null }
}

function textsFor(t: TFunction, page: PublicPage): { title: string; description: string } {
  if (page === 'home') return { title: t('landing.meta.title'), description: t('landing.meta.description') }
  return { title: t(`seo.${page}.title`), description: t(`seo.${page}.description`) }
}

/** The head of a public page in a language; `t` must speak that language. `site` is the address without a trailing slash. */
export function publicHead(page: PublicPage, lang: SeoLang, t: TFunction, site: string): Head {
  const { title, description } = textsFor(t, page)
  const url = site + pagePath(lang, page)
  const image = `${site}/og-image-${lang}.jpg` // the picture says its words in the language of the page
  const tags: Tag[] = [
    meta({ name: 'description', content: description }),
    ...(INDEXABLE_PAGES.includes(page) ? [] : [meta({ name: 'robots', content: 'noindex, follow' })]),
    link({ rel: 'canonical', href: url }),
    ...SEO_LANGS.map((code) => link({ rel: 'alternate', hreflang: code, href: site + pagePath(code, page) })),
    link({ rel: 'alternate', hreflang: 'x-default', href: site + pagePath('uk', page) }),
    meta({ property: 'og:type', content: 'website' }),
    meta({ property: 'og:site_name', content: 'Telebot' }),
    meta({ property: 'og:locale', content: OG_LOCALE[lang] }),
    ...SEO_LANGS.filter((code) => code !== lang).map((code) => meta({ property: 'og:locale:alternate', content: OG_LOCALE[code] })),
    meta({ property: 'og:url', content: url }),
    meta({ property: 'og:title', content: title }),
    meta({ property: 'og:description', content: description }),
    meta({ property: 'og:image', content: image }),
    meta({ property: 'og:image:type', content: 'image/jpeg' }),
    meta({ property: 'og:image:width', content: '1200' }),
    meta({ property: 'og:image:height', content: '630' }),
    meta({ property: 'og:image:alt', content: title }),
    meta({ name: 'twitter:card', content: 'summary_large_image' }),
    meta({ name: 'twitter:title', content: title }),
    meta({ name: 'twitter:description', content: description }),
    meta({ name: 'twitter:image', content: image }),
  ]
  return { key: `${page}:${lang}`, lang, title, tags, jsonLd: jsonLd(page, lang, title, description, url, site) }
}

function jsonLd(page: PublicPage, lang: SeoLang, name: string, description: string, url: string, site: string): object | null {
  if (!INDEXABLE_PAGES.includes(page)) return null
  if (page === 'home') {
    return {
      '@context': 'https://schema.org',
      '@type': 'WebApplication',
      name: 'Telebot',
      url,
      image: `${site}/og-image-${lang}.jpg`,
      description,
      inLanguage: lang,
      applicationCategory: 'BusinessApplication',
      operatingSystem: 'Web',
      publisher: { '@type': 'Organization', name: 'Telebot', url: `${site}/`, email: 'telebot.my@gmail.com', logo: `${site}/pwa-512.png` },
    }
  }
  return {
    '@context': 'https://schema.org',
    '@type': 'WebPage',
    name,
    url,
    description,
    inLanguage: lang,
    isPartOf: { '@type': 'WebSite', name: 'Telebot', url: `${site}/` },
  }
}

// ---- as HTML (the prerender) ----

const escapeAttr = (value: string) => value.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
const escapeText = (value: string) => value.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')

export function headHtml(head: Head): string {
  const lines = [`<title data-seo>${escapeText(head.title)}</title>`]
  for (const { tag, attrs } of head.tags) {
    lines.push(`<${tag} ${Object.entries(attrs).map(([k, v]) => `${k}="${escapeAttr(v)}"`).join(' ')} data-seo />`)
  }
  if (head.jsonLd) {
    // "</" must not end the script early; the JSON stays valid with the escaped slash.
    lines.push(`<script type="application/ld+json" data-seo>${JSON.stringify(head.jsonLd).replace(/</g, '\\u003c')}</script>`)
  }
  return lines.join('\n    ')
}

// ---- in the browser (moving between pages without a reload) ----

/** Puts the head of the page in the document. Does nothing when the document already has it (the first load of a
 * prerendered page): the tags the build wrote are never rewritten. */
export function applyHead(head: Head, doc: Document = document) {
  const root = doc.documentElement
  if (root.dataset.seo === head.key) return
  doc.head.querySelectorAll('[data-seo]').forEach((el) => el.remove())
  doc.head.querySelectorAll('meta[name="description"], link[rel="canonical"], link[rel="alternate"][hreflang]').forEach((el) => el.remove())
  const title = doc.createElement('title')
  title.setAttribute('data-seo', '')
  title.textContent = head.title
  doc.head.querySelector('title')?.remove()
  doc.head.append(title)
  for (const { tag, attrs } of head.tags) {
    const el = doc.createElement(tag)
    for (const [name, value] of Object.entries(attrs)) el.setAttribute(name, value)
    el.setAttribute('data-seo', '')
    doc.head.append(el)
  }
  if (head.jsonLd) {
    const script = doc.createElement('script')
    script.type = 'application/ld+json'
    script.setAttribute('data-seo', '')
    script.textContent = JSON.stringify(head.jsonLd)
    doc.head.append(script)
  }
  root.dataset.seo = head.key
  if (head.lang) root.lang = head.lang
}
