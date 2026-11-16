import { describe, expect, it, vi } from 'vitest'

import { detectLanguage } from '@/i18n'

import { browserLanguage, pagePath, parsePublicPath, PUBLIC_PAGES, publicPageOf, SEO_LANGS, switchPath } from './publicPaths'

describe('addresses of the public pages', () => {
  it('gives Ukrainian no prefix and the others /ru and /en, the home pages with a trailing slash', () => {
    expect(PUBLIC_PAGES.map((p) => pagePath('uk', p))).toEqual(['/', '/terms', '/privacy', '/login', '/register'])
    expect(PUBLIC_PAGES.map((p) => pagePath('ru', p))).toEqual(['/ru/', '/ru/terms', '/ru/privacy', '/ru/login', '/ru/register'])
    expect(PUBLIC_PAGES.map((p) => pagePath('en', p))).toEqual(['/en/', '/en/terms', '/en/privacy', '/en/login', '/en/register'])
  })

  it('reads every address back to its language and page, with or without a trailing slash', () => {
    for (const lang of SEO_LANGS) {
      for (const page of PUBLIC_PAGES) {
        const path = pagePath(lang, page)
        expect(parsePublicPath(path)).toEqual({ lang, page })
        expect(parsePublicPath(path.endsWith('/') ? path.slice(0, -1) || '/' : `${path}/`)).toEqual({ lang, page })
      }
    }
  })

  it('does not take the panel for a public page', () => {
    for (const path of ['/accounts', '/ru/accounts', '/en/terms/x', '/uk/', '/de/', '/ru/ru/', '/analytics/accounts', '/faq']) {
      expect(parsePublicPath(path), path).toBeNull()
    }
  })

  it('switches a page to another language and a panel address to the home page', () => {
    expect(switchPath('/terms', 'ru')).toBe('/ru/terms')
    expect(switchPath('/ru/privacy', 'uk')).toBe('/privacy')
    expect(switchPath('/en/', 'ru')).toBe('/ru/')
    expect(switchPath('/', 'en')).toBe('/en/')
  })
})

describe('the browser language', () => {
  it('is the first of the preferred languages the site has', () => {
    vi.stubGlobal('navigator', { language: 'de', languages: ['de-DE', 'ru-RU', 'en'] })
    expect(browserLanguage()).toBe('ru')
    vi.stubGlobal('navigator', { language: 'fr', languages: ['fr'] })
    expect(browserLanguage()).toBeNull()
    vi.unstubAllGlobals()
  })
})

describe('the home page of a logged-in user is the panel', () => {
  it('is not a public page for a logged-in user, only for a visitor', () => {
    expect(publicPageOf('/', false)).toEqual({ lang: 'uk', page: 'home' })
    expect(publicPageOf('/', true)).toBeNull()
    expect(publicPageOf('/ru/', true)).toEqual({ lang: 'ru', page: 'home' }) // the landing page of another language
    expect(publicPageOf('/terms', true)).toEqual({ lang: 'uk', page: 'terms' })
  })

  it("keeps the panel's language there instead of forcing Ukrainian", () => {
    localStorage.setItem('language', 'ru')
    expect(detectLanguage('/', true)).toBe('ru')
    expect(detectLanguage('/', false)).toBe('uk')
    localStorage.removeItem('language')
  })
})
