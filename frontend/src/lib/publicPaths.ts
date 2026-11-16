/** Addresses of the public pages in the three languages (SEO, docs/modules/seo.md).
 *
 * Ukrainian has no prefix (`/`, `/terms`), Russian and English have one (`/ru/`, `/en/terms`). The language of a public
 * page comes ONLY from its address: never from the browser, the IP or Accept-Language, so a search engine that comes as
 * an English-speaking visitor still sees (and indexes) all three versions. The panel behind the login has no such
 * addresses: its language is the user's choice. */

export const SEO_LANGS = ['uk', 'ru', 'en'] as const
export type SeoLang = (typeof SEO_LANGS)[number]

export const PUBLIC_PAGES = ['home', 'terms', 'privacy', 'login', 'register'] as const
export type PublicPage = (typeof PUBLIC_PAGES)[number]

/** Pages a search engine may index and the sitemap lists: all of them (people search for "telebot login" too). */
export const INDEXABLE_PAGES: readonly PublicPage[] = PUBLIC_PAGES

const TAIL: Record<PublicPage, string> = { home: '', terms: 'terms', privacy: 'privacy', login: 'login', register: 'register' }

export function isSeoLang(code: string | null | undefined): code is SeoLang {
  return !!code && (SEO_LANGS as readonly string[]).includes(code)
}

/** The path of a page in a language: `/` and `/ru/` for the home pages (a trailing slash), `/terms`, `/ru/terms` … */
export function pagePath(lang: SeoLang, page: PublicPage): string {
  const prefix = lang === 'uk' ? '' : `/${lang}`
  if (page === 'home') return lang === 'uk' ? '/' : `${prefix}/`
  return `${prefix}/${TAIL[page]}`
}

/** What a pathname is, if it is a public page. `/ru`, `/ru/` and `/terms/` are read the same as their normal form
 * (the server sends the others to the normal form with a 301). */
export function parsePublicPath(pathname: string): { lang: SeoLang; page: PublicPage } | null {
  const parts = pathname.split('/').filter(Boolean)
  let lang: SeoLang = 'uk'
  if (parts[0] === 'ru' || parts[0] === 'en') lang = parts.shift() as SeoLang
  if (parts.length === 0) return { lang, page: 'home' }
  if (parts.length > 1) return null
  const page = PUBLIC_PAGES.find((p) => p !== 'home' && TAIL[p] === parts[0])
  return page ? { lang, page } : null
}

export const isPublicPath = (pathname: string) => parsePublicPath(pathname) !== null

/** `/` is two pages: the public landing page for a visitor and the panel's home for a logged-in user (ADR-032). For
 * the panel's home this is null, so it gets the panel's language switch, language and head, like any page of the
 * panel. `loggedIn`: the user is logged in, or the browser had a session that is being restored. */
export function publicPageOf(pathname: string, loggedIn: boolean): { lang: SeoLang; page: PublicPage } | null {
  if (loggedIn && pathname === '/') return null
  return parsePublicPath(pathname)
}

/** The same page in another language, for the language links. */
export function switchPath(pathname: string, lang: SeoLang): string {
  const current = parsePublicPath(pathname)
  return current ? pagePath(lang, current.page) : pagePath(lang, 'home')
}

/** The first of the browser's preferred languages that the site has, or null. Used only for the hint banner and for
 * the panel (never to choose the language of a public page). */
export function browserLanguage(): SeoLang | null {
  if (typeof navigator === 'undefined') return null
  const preferred = navigator.languages?.length ? navigator.languages : [navigator.language]
  for (const tag of preferred) {
    const code = (tag ?? '').slice(0, 2).toLowerCase()
    if (isSeoLang(code)) return code
  }
  return null
}
